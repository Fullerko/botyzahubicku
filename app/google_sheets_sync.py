"""Reliable export of paid BotyZaHubicku orders to the supplier Google Sheet.

The shop database remains the source of truth. Failed exports are retried by the
scheduler; an existing order number in the sheet is updated instead of duplicated.
"""

import json
import logging
import os
from contextlib import contextmanager
from datetime import datetime

from flask import current_app
from sqlalchemy import or_

from . import db
from .models import Order

LOGGER = logging.getLogger(__name__)

DEFAULT_SPREADSHEET_ID = "1bpd1V39NY0_qN3rq18955iB1QurDEaBdi-L_ddGt3WU"
DEFAULT_SHEET_NAME = "List 1"
STORE_NAME = "BotyZaHubicku"

HEADERS = [
    "Order Number",
    "Store",
    "Order Date",
    "Customer Name",
    "Email",
    "Phone",
    "Street",
    "City",
    "Postal Code",
    "Shipping Method",
    "Customer Note",
    "Products",
    "Subtotal (CZK)",
    "Discount (CZK)",
    "Shipping (CZK)",
    "Total (CZK)",
    "Payment Status",
    "Order Status",
]


def _get_setting(name, default=""):
    return (os.environ.get(name) or default).strip()


def _spreadsheet_id():
    return _get_setting("GOOGLE_SHEETS_ID", DEFAULT_SPREADSHEET_ID)


def _sheet_name():
    return _get_setting("GOOGLE_SHEETS_TAB", DEFAULT_SHEET_NAME)


def _build_service():
    """Create an authenticated Sheets client from a Render secret or JSON file."""
    from google.oauth2.service_account import Credentials
    from googleapiclient.discovery import build

    raw_json = _get_setting("GOOGLE_SERVICE_ACCOUNT_JSON")
    credentials_file = _get_setting("GOOGLE_SERVICE_ACCOUNT_FILE")

    if raw_json:
        info = json.loads(raw_json)
        credentials = Credentials.from_service_account_info(
            info,
            scopes=["https://www.googleapis.com/auth/spreadsheets"],
        )
    elif credentials_file and os.path.isfile(credentials_file):
        credentials = Credentials.from_service_account_file(
            credentials_file,
            scopes=["https://www.googleapis.com/auth/spreadsheets"],
        )
    else:
        raise RuntimeError(
            "Google Sheets is not configured. Set GOOGLE_SERVICE_ACCOUNT_JSON "
            "in Render Environment."
        )

    return build("sheets", "v4", credentials=credentials, cache_discovery=False)


def _quoted_tab():
    return "'" + _sheet_name().replace("'", "''") + "'"


def _ensure_headers(service):
    tab = _quoted_tab()
    result = service.spreadsheets().values().get(
        spreadsheetId=_spreadsheet_id(),
        range=f"{tab}!A1:R1",
    ).execute()
    existing = result.get("values", [])

    if not existing or not any(str(value).strip() for value in existing[0]):
        service.spreadsheets().values().update(
            spreadsheetId=_spreadsheet_id(),
            range=f"{tab}!A1:R1",
            valueInputOption="RAW",
            body={"values": [HEADERS]},
        ).execute()
        return

    actual = [str(value).strip() for value in existing[0]]
    if actual[:len(HEADERS)] != HEADERS:
        raise RuntimeError(
            "The first row of the supplier sheet does not match the expected "
            "English headers. Keep the existing data and set row 1 to: "
            + " | ".join(HEADERS)
        )


def _order_products(order):
    lines = []
    for item in order.items:
        color = (getattr(item, "color", "") or "").strip()
        description = f"{item.product_name} / Size {item.size}"
        if color:
            description += f" / {color}"
        description += f" x {item.quantity}"
        lines.append(description)
    return "\n".join(lines)


def _order_values(order):
    created = order.created_at.strftime("%Y-%m-%d %H:%M") if order.created_at else ""
    return [
        str(order.order_number or ""),
        STORE_NAME,
        created,
        str(order.customer_name or ""),
        str(order.email or ""),
        str(order.phone or ""),
        str(order.street or ""),
        str(order.city or ""),
        str(order.postal_code or ""),
        str(order.shipping_method or ""),
        str(order.note or ""),
        _order_products(order),
        round(float(order.subtotal or 0), 2),
        round(float(order.discount_amount or 0), 2),
        round(float(order.shipping_price or 0), 2),
        round(float(order.total_price or 0), 2),
        str(order.payment_status or ""),
        str(order.status or ""),
    ]


def _find_existing_row(service, order_number):
    tab = _quoted_tab()
    result = service.spreadsheets().values().get(
        spreadsheetId=_spreadsheet_id(),
        range=f"{tab}!A2:A",
    ).execute()
    for row_number, values in enumerate(result.get("values", []), start=2):
        if values and str(values[0]).strip() == str(order_number):
            return row_number
    return None


def _write_order(service, order):
    tab = _quoted_tab()
    values = [_order_values(order)]
    existing_row = _find_existing_row(service, order.order_number)

    if existing_row:
        target = f"{tab}!A{existing_row}:R{existing_row}"
        service.spreadsheets().values().update(
            spreadsheetId=_spreadsheet_id(),
            range=target,
            valueInputOption="RAW",
            body={"values": values},
        ).execute()
        return existing_row

    result = service.spreadsheets().values().append(
        spreadsheetId=_spreadsheet_id(),
        range=f"{tab}!A:R",
        valueInputOption="RAW",
        insertDataOption="INSERT_ROWS",
        body={"values": values},
    ).execute()
    updated_range = result.get("updates", {}).get("updatedRange", "")
    # Example updatedRange: 'List 1'!A2:R2
    try:
        return int(updated_range.rsplit("!", 1)[-1].split(":", 1)[0][1:])
    except (ValueError, IndexError):
        return None


@contextmanager
def _process_lock():
    """Prevent duplicate scheduler runs across Gunicorn workers on Render."""
    lock_path = os.path.join(current_app.instance_path, "google_sheets_sync.lock")
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)
    handle = open(lock_path, "a+")
    try:
        try:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (ImportError, BlockingIOError):
            yield False
            return
        yield True
    finally:
        try:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except (ImportError, OSError):
            pass
        handle.close()


def sync_paid_orders_to_google_sheets(limit=50):
    """Export paid orders that have not yet synced. Safe to run repeatedly."""
    if _get_setting("GOOGLE_SHEETS_ENABLED", "1").lower() in {"0", "false", "no", "off"}:
        return {"ok": True, "sent": 0, "message": "Google Sheets sync disabled"}

    with _process_lock() as acquired:
        if not acquired:
            return {"ok": True, "sent": 0, "message": "Another sync process is running"}

        try:
            service = _build_service()
            _ensure_headers(service)
        except Exception as exc:
            current_app.logger.exception("Google Sheets connection/header check failed")
            return {"ok": False, "sent": 0, "message": str(exc)}

        paid_filter = or_(
            Order.payment_status == "paid",
            Order.status == "Zaplaceno",
            Order.paid_at.isnot(None),
        )
        pending_filter = or_(
            Order.google_sheets_sync_status.is_(None),
            Order.google_sheets_sync_status != "sent",
        )
        orders = (
            Order.query.filter(paid_filter, pending_filter)
            .order_by(Order.created_at.asc())
            .limit(limit)
            .all()
        )

        sent = 0
        errors = []
        for order in orders:
            try:
                row_number = _write_order(service, order)
                order.google_sheets_sync_status = "sent"
                order.google_sheets_synced_at = datetime.utcnow()
                order.google_sheets_sync_message = "Synced to Google Sheets"
                if row_number:
                    order.google_sheets_row = row_number
                db.session.commit()
                sent += 1
            except Exception as exc:
                db.session.rollback()
                failed_order = db.session.get(Order, order.id)
                if failed_order:
                    failed_order.google_sheets_sync_status = "error"
                    failed_order.google_sheets_sync_message = str(exc)[:1000]
                    db.session.commit()
                current_app.logger.exception(
                    "Google Sheets export failed for order %s", order.order_number
                )
                errors.append({"order": order.order_number, "error": str(exc)})

        return {
            "ok": not errors,
            "sent": sent,
            "checked": len(orders),
            "errors": errors,
        }
