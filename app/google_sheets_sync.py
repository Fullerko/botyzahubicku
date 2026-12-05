"""Reliable export of paid BotyZaHubicku orders to the supplier Google Sheet.

The local shop database remains authoritative. The supplier owns only the
"Order Status", "Weight (g)" and "Tracking Number" columns in Google Sheets;
subsequent exports never overwrite those columns once a row exists.
"""

import json
import logging
import os
from contextlib import contextmanager
from datetime import datetime
from urllib.parse import urlparse

from flask import current_app
from sqlalchemy import or_

from . import db
from .color_translation import translate_color
from .models import Order

LOGGER = logging.getLogger(__name__)

DEFAULT_SPREADSHEET_ID = "1bpd1V39NY0_qN3rq18955iB1QurDEaBdi-L_ddGt3WU"
DEFAULT_SHEET_NAME = "List 1"
STORE_NAME = "BotyZaHubicku"

# New supplier-facing layout. Shipping Method has been removed. Products now
# contains clickable 1688 source links, with variant data in separate columns.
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
    "Customer Note",
    "Products",
    "Size",
    "Quantity",
    "Color",
    "Subtotal (CZK)",
    "Discount (CZK)",
    "Shipping (CZK)",
    "Total (CZK)",
    "Payment Status",
    "Order Status",
    "Weight (g)",
    "Tracking Number",
]

# Previous layout already in use before Tracking Number was added (A:U).
PREVIOUS_HEADERS = HEADERS[:-1]


# Exact layout previously installed in the sheet. When detected, the first sync
# migrates existing rows from the database and removes the old Shipping Method
# column without requiring the user to clear the sheet manually.
LEGACY_HEADERS = [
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

ORDER_STATUS_TRANSLATIONS = {
    "nova": "New",
    "novy": "New",
    "zaplaceno": "Paid",
    "zaplacena": "Paid",
    "odeslana": "Shipped",
    "odeslano": "Shipped",
    "odeslan": "Shipped",
    "dokoncena": "Completed",
    "dokonceno": "Completed",
    "stornovano": "Cancelled",
    "stornovana": "Cancelled",
    "zruseno": "Cancelled",
    "vraceno": "Returned",
    "vracena": "Returned",
    "pending": "Pending",
    "paid": "Paid",
    "shipped": "Shipped",
    "sent": "Shipped",
    "completed": "Completed",
    "cancelled": "Cancelled",
    "canceled": "Cancelled",
    "returned": "Returned",
}

PAYMENT_STATUS_TRANSLATIONS = {
    "paid": "Paid",
    "pending": "Pending",
    "unpaid": "Unpaid",
    "failed": "Failed",
    "refunded": "Refunded",
    "zaplaceno": "Paid",
    "nezaplaceno": "Unpaid",
    "ceka na platbu": "Pending",
    "vraceno": "Refunded",
}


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


def _normal_status(value, translations):
    import unicodedata

    normalized = unicodedata.normalize("NFKD", str(value or ""))
    normalized = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    normalized = " ".join(normalized.casefold().strip().split())
    return translations.get(normalized, str(value or "").strip())


def _translate_order_status(value):
    return _normal_status(value, ORDER_STATUS_TRANSLATIONS)


def _translate_payment_status(value):
    return _normal_status(value, PAYMENT_STATUS_TRANSLATIONS)


def _valid_product_url(value):
    value = str(value or "").strip()
    if not value:
        return ""
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return ""
    return value


def _product_urls(order):
    urls = []
    for item in order.items:
        product = getattr(item, "product", None)
        url = _valid_product_url(getattr(product, "source_url", "") if product else "")
        if url:
            urls.append(url)
    return urls


def _products_formula(order):
    """Return clickable source links using Czech-locale formula separators.

    Product.source_url is the URL entered in Admin > Products > New > URL.
    Google Sheets in Czech locale expects semicolons between HYPERLINK args.
    """
    urls = _product_urls(order)
    if not urls:
        return ""
    formulas = []
    for url in urls:
        escaped = url.replace('"', '""')
        formulas.append(f'HYPERLINK("{escaped}";"{escaped}")')
    return "=" + '&CHAR(10)&'.join(formulas)


def _item_column_values(order, attribute, translator=None):
    values = []
    for item in order.items:
        value = getattr(item, attribute, "")
        if translator:
            value = translator(value)
        values.append(str(value if value is not None else ""))
    return "\n".join(values)


def _order_values(order):
    created = order.created_at.strftime("%Y-%m-%d %H:%M") if order.created_at else ""
    return [
        str(order.order_number or ""),                         # A Order Number
        STORE_NAME,                                             # B Store
        created,                                                 # C Order Date
        str(order.customer_name or ""),                         # D Customer Name
        str(order.email or ""),                                 # E Email
        str(order.phone or ""),                                 # F Phone
        str(order.street or ""),                                # G Street
        str(order.city or ""),                                  # H City
        str(order.postal_code or ""),                           # I Postal Code
        str(order.note or ""),                                  # J Customer Note
        "\n".join(_product_urls(order)),                       # K Products (formula written separately)
        _item_column_values(order, "size"),                     # L Size
        _item_column_values(order, "quantity"),                 # M Quantity
        _item_column_values(order, "color", translate_color),   # N Color
        round(float(order.subtotal or 0), 2),                    # O Subtotal
        round(float(order.discount_amount or 0), 2),             # P Discount
        round(float(order.shipping_price or 0), 2),              # Q Shipping
        round(float(order.total_price or 0), 2),                 # R Total
        _translate_payment_status(order.payment_status),         # S Payment Status
        _translate_order_status(order.status),                   # T Order Status (supplier-owned after creation)
        "",                                                      # U Weight (g), supplier-owned
        "",                                                      # V Tracking Number, supplier-owned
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


def _write_products_formula(service, row_number, order):
    formula = _products_formula(order)
    if not formula:
        # Clear a stale link if a product's source URL was removed.
        service.spreadsheets().values().clear(
            spreadsheetId=_spreadsheet_id(),
            range=f"{_quoted_tab()}!K{row_number}",
        ).execute()
        return
    service.spreadsheets().values().update(
        spreadsheetId=_spreadsheet_id(),
        range=f"{_quoted_tab()}!K{row_number}",
        valueInputOption="USER_ENTERED",
        body={"values": [[formula]]},
    ).execute()


def _write_order(service, order):
    tab = _quoted_tab()
    values = _order_values(order)
    existing_row = _find_existing_row(service, order.order_number)

    if existing_row:
        # A:S belongs to the shop. T:V belongs to the supplier and is never
        # overwritten by normal retries or later shop-side updates.
        service.spreadsheets().values().update(
            spreadsheetId=_spreadsheet_id(),
            range=f"{tab}!A{existing_row}:S{existing_row}",
            valueInputOption="RAW",
            body={"values": [values[:19]]},
        ).execute()
        supplier_fields = service.spreadsheets().values().get(
            spreadsheetId=_spreadsheet_id(),
            range=f"{tab}!T{existing_row}:V{existing_row}",
        ).execute().get("values", [[]])
        supplier_values = supplier_fields[0] if supplier_fields else []
        # Fill an empty status once, but preserve any value the supplier entered.
        if not supplier_values or not str(supplier_values[0] if supplier_values else "").strip():
            service.spreadsheets().values().update(
                spreadsheetId=_spreadsheet_id(),
                range=f"{tab}!T{existing_row}",
                valueInputOption="RAW",
                body={"values": [[values[19]]]},
            ).execute()
        _write_products_formula(service, existing_row, order)
        return existing_row

    result = service.spreadsheets().values().append(
        spreadsheetId=_spreadsheet_id(),
        range=f"{tab}!A:V",
        valueInputOption="RAW",
        insertDataOption="INSERT_ROWS",
        body={"values": [values]},
    ).execute()
    updated_range = result.get("updates", {}).get("updatedRange", "")
    try:
        row_number = int(updated_range.rsplit("!", 1)[-1].split(":", 1)[0][1:])
    except (ValueError, IndexError):
        row_number = _find_existing_row(service, order.order_number)
    if row_number:
        _write_products_formula(service, row_number, order)
    return row_number


def _legacy_row_to_new(row):
    """Best-effort conversion for a legacy row whose order is no longer local."""
    old = list(row or [])
    old += [""] * max(0, len(LEGACY_HEADERS) - len(old))
    return [
        old[0], old[1], old[2], old[3], old[4], old[5], old[6], old[7], old[8],
        old[10], old[11], "", "", "", old[12], old[13], old[14], old[15],
        old[16], _translate_order_status(old[17]), "", "",
    ]


def _migrate_legacy_sheet(service):
    """Remove Shipping Method and rebuild rows from current local order data."""
    tab = _quoted_tab()
    result = service.spreadsheets().values().get(
        spreadsheetId=_spreadsheet_id(),
        range=f"{tab}!A2:R",
    ).execute()
    existing_rows = result.get("values", [])
    if not existing_rows:
        service.spreadsheets().values().update(
            spreadsheetId=_spreadsheet_id(),
            range=f"{tab}!A1:V1",
            valueInputOption="RAW",
            body={"values": [HEADERS]},
        ).execute()
        current_app.logger.info("Google Sheets supplier columns migrated to the new layout.")
        return

    order_numbers = [str(row[0]).strip() for row in existing_rows if row and str(row[0]).strip()]
    orders = (
        Order.query.filter(Order.order_number.in_(order_numbers)).all()
        if order_numbers else []
    )
    orders_by_number = {str(order.order_number): order for order in orders}
    updates = []
    formula_updates = []
    for row_number, old_row in enumerate(existing_rows, start=2):
        order_number = str(old_row[0]).strip() if old_row else ""
        order = orders_by_number.get(order_number)
        if order:
            new_values = _order_values(order)
            # Preserve a supplier status already present in the old status column,
            # translating known Czech values to English.
            old_status = old_row[17] if len(old_row) > 17 else ""
            if str(old_status or "").strip():
                new_values[19] = _translate_order_status(old_status)
            formula = _products_formula(order)
            if formula:
                new_values[10] = ""
                formula_updates.append({
                    "range": f"{tab}!K{row_number}",
                    "values": [[formula]],
                })
        else:
            new_values = _legacy_row_to_new(old_row)
        updates.append({
            "range": f"{tab}!A{row_number}:U{row_number}",
            "values": [new_values],
        })

    if updates:
        service.spreadsheets().values().batchUpdate(
            spreadsheetId=_spreadsheet_id(),
            body={"valueInputOption": "RAW", "data": updates},
        ).execute()
    if formula_updates:
        service.spreadsheets().values().batchUpdate(
            spreadsheetId=_spreadsheet_id(),
            body={"valueInputOption": "USER_ENTERED", "data": formula_updates},
        ).execute()

    # Change the header only after all existing rows have been migrated.
    service.spreadsheets().values().update(
        spreadsheetId=_spreadsheet_id(),
        range=f"{tab}!A1:V1",
        valueInputOption="RAW",
        body={"values": [HEADERS]},
    ).execute()
    current_app.logger.info(
        "Google Sheets supplier layout migrated: %s legacy rows processed.",
        len(existing_rows),
    )


def _migrate_previous_sheet(service):
    """Add Tracking Number and refresh product URLs for the existing A:U layout.

    Rebuilds shop-owned columns from the database where possible, while keeping
    supplier-entered Order Status and Weight (g). Tracking Number is new and
    therefore starts empty. Rows without a matching database order are retained.
    """
    tab = _quoted_tab()
    result = service.spreadsheets().values().get(
        spreadsheetId=_spreadsheet_id(), range=f"{tab}!A2:U"
    ).execute()
    old_rows = result.get("values", [])
    order_numbers = [str(row[0]).strip() for row in old_rows if row and str(row[0]).strip()]
    orders = (
        Order.query.filter(Order.order_number.in_(list(dict.fromkeys(order_numbers)))).all()
        if order_numbers else []
    )
    orders_by_number = {str(order.order_number): order for order in orders}

    rebuilt_rows = []
    formula_updates = []
    for row_number, old_row in enumerate(old_rows, start=2):
        padded = list(old_row or []) + [""] * max(0, 21 - len(old_row or []))
        order_number = str(padded[0] or "").strip()
        order = orders_by_number.get(order_number)
        if order:
            values = _order_values(order)
            # Keep supplier-owned fields from their existing columns.
            values[19] = _translate_order_status(padded[19]) if str(padded[19] or "").strip() else _translate_order_status(order.status)
            values[20] = padded[20]
            formula = _products_formula(order)
            if formula:
                values[10] = ""
                formula_updates.append({"range": f"{tab}!K{row_number}", "values": [[formula]]})
        else:
            # Preserve an unmatched historical row and append the new blank field.
            values = padded[:21] + [""]
        rebuilt_rows.append(values)

    if rebuilt_rows:
        service.spreadsheets().values().update(
            spreadsheetId=_spreadsheet_id(),
            range=f"{tab}!A2:V{len(rebuilt_rows) + 1}",
            valueInputOption="RAW", body={"values": rebuilt_rows},
        ).execute()
    if formula_updates:
        service.spreadsheets().values().batchUpdate(
            spreadsheetId=_spreadsheet_id(),
            body={"valueInputOption": "USER_ENTERED", "data": formula_updates},
        ).execute()
    service.spreadsheets().values().update(
        spreadsheetId=_spreadsheet_id(), range=f"{tab}!A1:V1",
        valueInputOption="RAW", body={"values": [HEADERS]},
    ).execute()
    current_app.logger.info(
        "Google Sheets layout migrated to Tracking Number: %s rows processed.",
        len(rebuilt_rows),
    )


def _repair_marker_path():
    """Persistent one-time marker for the manual Render layout repair."""
    marker_dir = "/data" if os.path.isdir("/data") and os.access("/data", os.W_OK) else current_app.instance_path
    return os.path.join(marker_dir, ".google_sheets_layout_repaired_v4")


def _repair_requested():
    enabled = _get_setting("GOOGLE_SHEETS_REPAIR_LAYOUT", "0").lower() in {"1", "true", "yes", "on"}
    return enabled and not os.path.exists(_repair_marker_path())


def _rebuild_existing_sheet_from_database(service):
    """Rebuild the current sheet rows from authoritative local order records.

    This is intentionally explicit and one-shot. It fixes the case where a user
    manually changed the header row but the old row values stayed in their old
    columns. Supplier-owned Order Status and Weight values are preserved by
    order number before the sheet is rewritten.
    """
    tab = _quoted_tab()
    result = service.spreadsheets().values().get(
        spreadsheetId=_spreadsheet_id(),
        range=f"{tab}!A2:V",
    ).execute()
    old_rows = result.get("values", [])

    supplier_values_by_order = {}
    order_numbers = []
    for row in old_rows:
        row = list(row or [])
        row += [""] * max(0, 22 - len(row))
        order_number = str(row[0] or "").strip()
        if not order_number:
            continue
        order_numbers.append(order_number)
        supplier_values_by_order[order_number] = {
            "status": str(row[19] or "").strip(),
            "weight": str(row[20] or "").strip(),
            "tracking": str(row[21] or "").strip(),
        }

    unique_order_numbers = list(dict.fromkeys(order_numbers))
    orders = (
        Order.query.filter(Order.order_number.in_(unique_order_numbers))
        .order_by(Order.created_at.asc())
        .all()
        if unique_order_numbers else []
    )
    orders_by_number = {str(order.order_number): order for order in orders}

    missing = [number for number in unique_order_numbers if number not in orders_by_number]
    if missing:
        # Do not clear the sheet if even one existing order cannot be recovered.
        raise RuntimeError(
            "Google Sheets repair stopped safely. These order numbers were not "
            "found in the shop database: " + ", ".join(missing[:20])
        )

    rebuilt_rows = []
    formula_updates = []
    for row_number, order_number in enumerate(unique_order_numbers, start=2):
        order = orders_by_number[order_number]
        values = _order_values(order)
        supplier = supplier_values_by_order.get(order_number, {})
        supplier_status = supplier.get("status", "")
        supplier_weight = supplier.get("weight", "")

        # Preserve any value already entered by the supplier. If empty, use the
        # translated shop order status as the initial value.
        values[19] = _translate_order_status(supplier_status) if supplier_status else _translate_order_status(order.status)
        values[20] = supplier_weight
        values[21] = supplier.get("tracking", "")

        formula = _products_formula(order)
        if formula:
            values[10] = ""
            formula_updates.append({
                "range": f"{tab}!K{row_number}",
                "values": [[formula]],
            })
        rebuilt_rows.append(values)

    # Clear values only. Cell formatting, widths, filters and frozen rows remain.
    service.spreadsheets().values().clear(
        spreadsheetId=_spreadsheet_id(),
        range=f"{tab}!A2:V",
    ).execute()
    service.spreadsheets().values().update(
        spreadsheetId=_spreadsheet_id(),
        range=f"{tab}!A1:V1",
        valueInputOption="RAW",
        body={"values": [HEADERS]},
    ).execute()

    if rebuilt_rows:
        service.spreadsheets().values().update(
            spreadsheetId=_spreadsheet_id(),
            range=f"{tab}!A2:V{len(rebuilt_rows) + 1}",
            valueInputOption="RAW",
            body={"values": rebuilt_rows},
        ).execute()
    if formula_updates:
        service.spreadsheets().values().batchUpdate(
            spreadsheetId=_spreadsheet_id(),
            body={"valueInputOption": "USER_ENTERED", "data": formula_updates},
        ).execute()

    marker = _repair_marker_path()
    with open(marker, "w", encoding="utf-8") as marker_file:
        marker_file.write(datetime.utcnow().isoformat() + "Z")

    current_app.logger.warning(
        "Google Sheets layout repair completed. Rebuilt %s rows from the shop database.",
        len(rebuilt_rows),
    )
    return len(rebuilt_rows)


def _ensure_headers(service):
    tab = _quoted_tab()
    result = service.spreadsheets().values().get(
        spreadsheetId=_spreadsheet_id(),
        range=f"{tab}!A1:V1",
    ).execute()
    existing = result.get("values", [])

    if not existing or not any(str(value).strip() for value in existing[0]):
        service.spreadsheets().values().update(
            spreadsheetId=_spreadsheet_id(),
            range=f"{tab}!A1:V1",
            valueInputOption="RAW",
            body={"values": [HEADERS]},
        ).execute()
        return

    actual = [str(value).strip() for value in existing[0]]
    if actual[:len(HEADERS)] == HEADERS:
        return
    if actual[:len(PREVIOUS_HEADERS)] == PREVIOUS_HEADERS:
        _migrate_previous_sheet(service)
        return
    if actual[:len(LEGACY_HEADERS)] == LEGACY_HEADERS:
        _migrate_legacy_sheet(service)
        return

    raise RuntimeError(
        "The first row of the supplier sheet does not match the supported "
        "legacy or new English headers. Expected: " + " | ".join(HEADERS)
    )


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
            if _repair_requested():
                rebuilt_count = _rebuild_existing_sheet_from_database(service)
                return {
                    "ok": True,
                    "sent": rebuilt_count,
                    "checked": rebuilt_count,
                    "message": f"Google Sheets layout repaired from database: {rebuilt_count} rows",
                }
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
