"""Export paid BotyZaHubicku orders to the supplier Google Sheet.

The local shop database remains authoritative. Supplier-owned columns are
Order Status, Weight (g), and Tracking Number. They are never overwritten by
normal synchronization after the row has been created.
"""

import json
import logging
import os
import time
from contextlib import contextmanager
from datetime import datetime
from urllib.parse import quote, urlparse

from flask import current_app
from sqlalchemy import or_, func

from . import db
from .color_translation import translate_color
from .models import Order

LOGGER = logging.getLogger(__name__)
DEFAULT_SPREADSHEET_ID = "1bpd1V39NY0_qN3rq18955iB1QurDEaBdi-L_ddGt3WU"
DEFAULT_SHEET_NAME = "List 1"
DEFAULT_PUBLIC_SITE_URL = "https://botyzahubicku.cz"
STORE_NAME = "BotyZaHubicku"

# A:W. Product picture is placed between Color and Subtotal.
HEADERS = [
    "Order Number", "Store", "Order Date", "Customer Name", "Email", "Phone",
    "Street", "City", "Postal Code", "Customer Note", "Products", "Size",
    "Quantity", "Color", "Product picture", "Subtotal (CZK)",
    "Discount (CZK)", "Shipping (CZK)", "Total (CZK)", "Payment Status",
    "Order Status", "Weight (g)", "Tracking Number",
]

# Supported layouts previously deployed.
V22_HEADERS = [
    "Order Number", "Store", "Order Date", "Customer Name", "Email", "Phone",
    "Street", "City", "Postal Code", "Customer Note", "Products", "Size",
    "Quantity", "Color", "Subtotal (CZK)", "Discount (CZK)",
    "Shipping (CZK)", "Total (CZK)", "Payment Status", "Order Status",
    "Weight (g)", "Tracking Number",
]
V21_HEADERS = V22_HEADERS[:-1]
LEGACY_HEADERS = [
    "Order Number", "Store", "Order Date", "Customer Name", "Email", "Phone",
    "Street", "City", "Postal Code", "Shipping Method", "Customer Note",
    "Products", "Subtotal (CZK)", "Discount (CZK)", "Shipping (CZK)",
    "Total (CZK)", "Payment Status", "Order Status",
]

ORDER_STATUS_TRANSLATIONS = {
    "nova": "New", "novy": "New", "zaplaceno": "Paid", "zaplacena": "Paid",
    "odeslana": "Shipped", "odeslano": "Shipped", "odeslan": "Shipped",
    "dokoncena": "Completed", "dokonceno": "Completed", "stornovano": "Cancelled",
    "stornovana": "Cancelled", "zruseno": "Cancelled", "vraceno": "Returned",
    "vracena": "Returned", "pending": "Pending", "paid": "Paid",
    "shipped": "Shipped", "sent": "Shipped", "completed": "Completed",
    "cancelled": "Cancelled", "canceled": "Cancelled", "returned": "Returned",
}
PAYMENT_STATUS_TRANSLATIONS = {
    "paid": "Paid", "pending": "Pending", "unpaid": "Unpaid", "failed": "Failed",
    "refunded": "Refunded", "zaplaceno": "Paid", "nezaplaceno": "Unpaid",
    "ceka na platbu": "Pending", "vraceno": "Refunded",
}


def _get_setting(name, default=""):
    return (os.environ.get(name) or default).strip()


def _spreadsheet_id():
    return _get_setting("GOOGLE_SHEETS_ID", DEFAULT_SPREADSHEET_ID)


def _sheet_name():
    return _get_setting("GOOGLE_SHEETS_TAB", DEFAULT_SHEET_NAME)


def _build_service():
    from google.oauth2.service_account import Credentials
    from googleapiclient.discovery import build

    raw_json = _get_setting("GOOGLE_SERVICE_ACCOUNT_JSON")
    credentials_file = _get_setting("GOOGLE_SERVICE_ACCOUNT_FILE")
    scopes = ["https://www.googleapis.com/auth/spreadsheets"]
    if raw_json:
        credentials = Credentials.from_service_account_info(json.loads(raw_json), scopes=scopes)
    elif credentials_file and os.path.isfile(credentials_file):
        credentials = Credentials.from_service_account_file(credentials_file, scopes=scopes)
    else:
        raise RuntimeError("Set GOOGLE_SERVICE_ACCOUNT_JSON in Render Environment.")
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


def _phone_with_country_code(value):
    """Normalize Czech local phone numbers to +420; preserve other international codes."""
    raw = str(value or "").strip()
    if not raw:
        return ""
    compact = "".join(ch for ch in raw if ch.isdigit() or ch == "+")
    if compact.startswith("00"):
        compact = "+" + compact[2:]
    if compact.startswith("+"):
        return compact
    digits = "".join(ch for ch in compact if ch.isdigit())
    if digits.startswith("420") and len(digits) >= 12:
        return "+" + digits
    # The shop's default market is Czechia. A plain 9-digit number is Czech.
    if len(digits) == 9:
        return "+420" + digits
    return "+" + digits if digits else raw


def _valid_http_url(value):
    value = str(value or "").strip()
    if not value:
        return ""
    parsed = urlparse(value)
    return value if parsed.scheme in {"http", "https"} and parsed.netloc else ""


def _product_items(order):
    return list(getattr(order, "items", []) or [])


def _product_urls(order):
    urls = []
    for item in _product_items(order):
        product = getattr(item, "product", None)
        url = _valid_http_url(getattr(product, "source_url", "") if product else "")
        if url:
            urls.append(url)
    return urls


def _product_link_text_and_runs(order):
    """Create one separately clickable rich-text link per ordered product."""
    labels = []
    runs = []
    offset = 0
    for index, url in enumerate(_product_urls(order), start=1):
        label = "1688"
        labels.append(label)
        runs.append({
            "startIndex": offset,
            "format": {
                "link": {"uri": url},
                "foregroundColor": {"red": 0.12, "green": 0.36, "blue": 0.78},
                "underline": True,
            },
        })
        offset += len(label) + 1
    return "\n".join(labels), runs


def _public_product_image_url(order):
    """Resolve the first ordered product's main image to a public HTTPS URL."""
    items = _product_items(order)
    for item in items:
        product = getattr(item, "product", None)
        image = str(getattr(product, "image", "") if product else "").strip()
        if not image or image == "default-product.svg":
            continue
        valid = _valid_http_url(image)
        if valid:
            return valid
        filename = image.rsplit("/", 1)[-1]
        if not filename:
            continue
        base = _get_setting("PUBLIC_SITE_URL", DEFAULT_PUBLIC_SITE_URL).rstrip("/")
        return f"{base}/uploads/{quote(filename)}"
    return ""


def _item_column_values(order, attribute, translator=None):
    values = []
    for item in _product_items(order):
        value = getattr(item, attribute, "")
        if translator:
            value = translator(value)
        values.append(str(value if value is not None else ""))
    return "\n".join(values)


def _order_values(order):
    created = order.created_at.strftime("%Y-%m-%d %H:%M") if order.created_at else ""
    image_url = _public_product_image_url(order)
    return [
        str(order.order_number or ""), STORE_NAME, created,
        str(order.customer_name or ""), str(order.email or ""),
        _phone_with_country_code(order.phone), str(order.street or ""),
        str(order.city or ""), str(order.postal_code or ""), str(order.note or ""),
        "",  # K Products rich text links are written separately.
        _item_column_values(order, "size"),
        _item_column_values(order, "quantity"),
        _item_column_values(order, "color", translate_color),
        "",  # O Product picture IMAGE() formula is written separately.
        round(float(order.subtotal or 0), 2),
        round(float(order.discount_amount or 0), 2),
        round(float(order.shipping_price or 0), 2),
        round(float(order.total_price or 0), 2),
        _translate_payment_status(order.payment_status),
        "New", "", "",
    ]


def _find_existing_row(service, order_number):
    result = service.spreadsheets().values().get(
        spreadsheetId=_spreadsheet_id(), range=f"{_quoted_tab()}!A2:A10000"
    ).execute()
    for row_number, values in enumerate(result.get("values", []), start=2):
        if values and str(values[0]).strip() == str(order_number):
            return row_number
    return None


def _write_rich_product_links(service, row_number, order):
    text, runs = _product_link_text_and_runs(order)
    cell = {"userEnteredValue": {"stringValue": text}}
    if runs:
        cell["textFormatRuns"] = runs
    service.spreadsheets().batchUpdate(
        spreadsheetId=_spreadsheet_id(),
        body={"requests": [{
            "updateCells": {
                "range": {
                    "sheetId": _sheet_id(service),
                    "startRowIndex": row_number - 1,
                    "endRowIndex": row_number,
                    "startColumnIndex": 10,
                    "endColumnIndex": 11,
                },
                "rows": [{"values": [cell]}],
                "fields": "userEnteredValue,textFormatRuns",
            }
        }]},
    ).execute()


def _write_product_picture(service, row_number, order):
    url = _public_product_image_url(order)
    # Keep the formula locale-neutral and let Sheets fit the image to the cell.
    escaped_url = url.replace('"', '%22')
    formula = f'=IMAGE("{escaped_url}")' if url else ""
    service.spreadsheets().values().update(
        spreadsheetId=_spreadsheet_id(),
        range=f"{_quoted_tab()}!O{row_number}",
        valueInputOption="USER_ENTERED",
        body={"values": [[formula]]},
    ).execute()


def _write_order(service, order):
    tab = _quoted_tab()
    values = _order_values(order)
    existing_row = _find_existing_row(service, order.order_number)
    if existing_row:
        # A:T is shop-owned. U:W is supplier-owned.
        service.spreadsheets().values().update(
            spreadsheetId=_spreadsheet_id(), range=f"{tab}!A{existing_row}:T{existing_row}",
            valueInputOption="RAW", body={"values": [values[:20]]},
        ).execute()
        supplier = service.spreadsheets().values().get(
            spreadsheetId=_spreadsheet_id(), range=f"{tab}!U{existing_row}:W{existing_row}"
        ).execute().get("values", [[]])
        supplier_values = supplier[0] if supplier else []
        if not (len(supplier_values) > 0 and str(supplier_values[0]).strip()):
            service.spreadsheets().values().update(
                spreadsheetId=_spreadsheet_id(), range=f"{tab}!U{existing_row}",
                valueInputOption="RAW", body={"values": [[values[20]]]},
            ).execute()
        _write_rich_product_links(service, existing_row, order)
        _write_product_picture(service, existing_row, order)
        return existing_row

    result = service.spreadsheets().values().append(
        spreadsheetId=_spreadsheet_id(), range=f"{tab}!A:W", valueInputOption="RAW",
        insertDataOption="INSERT_ROWS", body={"values": [values]},
    ).execute()
    updated_range = result.get("updates", {}).get("updatedRange", "")
    try:
        row_number = int(updated_range.rsplit("!", 1)[-1].split(":", 1)[0][1:])
    except (ValueError, IndexError):
        row_number = _find_existing_row(service, order.order_number)
    if row_number:
        _write_rich_product_links(service, row_number, order)
        _write_product_picture(service, row_number, order)
    if not row_number:
        raise RuntimeError(f"Google Sheets did not return a row number for order {order.order_number}.")
    return row_number


def _sheet_id(service):
    metadata = service.spreadsheets().get(
        spreadsheetId=_spreadsheet_id(), fields="sheets.properties"
    ).execute()
    for sheet in metadata.get("sheets", []):
        properties = sheet.get("properties", {})
        if properties.get("title") == _sheet_name():
            return properties["sheetId"]
    raise RuntimeError(f"Google Sheets tab '{_sheet_name()}' was not found.")


def _design_marker_path():
    marker_dir = "/data" if os.path.isdir("/data") and os.access("/data", os.W_OK) else current_app.instance_path
    # v2 forces the new 4x-default row height even if the previous design
    # marker already exists on Render's persistent disk.
    return os.path.join(marker_dir, ".google_sheets_supplier_design_v2")


def _apply_sheet_design(service):
    """Apply supplier formatting once, including 84 px rows (about 4x the default height)."""
    marker = _design_marker_path()
    if os.path.exists(marker):
        return
    sid = _sheet_id(service)
    requests = [
        {"updateSheetProperties": {
            "properties": {"sheetId": sid, "gridProperties": {"frozenRowCount": 1}},
            "fields": "gridProperties.frozenRowCount",
        }},
        {"repeatCell": {
            "range": {"sheetId": sid, "startRowIndex": 0, "endRowIndex": 1, "startColumnIndex": 0, "endColumnIndex": 23},
            "cell": {"userEnteredFormat": {
                "backgroundColor": {"red": 0.10, "green": 0.16, "blue": 0.27},
                "textFormat": {"foregroundColor": {"red": 1, "green": 1, "blue": 1}, "bold": True, "fontSize": 10},
                "horizontalAlignment": "CENTER", "verticalAlignment": "MIDDLE", "wrapStrategy": "WRAP",
            }},
            "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment,verticalAlignment,wrapStrategy)",
        }},
        {"repeatCell": {
            "range": {"sheetId": sid, "startRowIndex": 1, "endRowIndex": 1000, "startColumnIndex": 0, "endColumnIndex": 23},
            "cell": {"userEnteredFormat": {"verticalAlignment": "MIDDLE", "wrapStrategy": "WRAP", "textFormat": {"fontSize": 10}}},
            "fields": "userEnteredFormat(verticalAlignment,wrapStrategy,textFormat.fontSize)",
        }},
        {"repeatCell": {
            "range": {"sheetId": sid, "startRowIndex": 1, "endRowIndex": 1000, "startColumnIndex": 5, "endColumnIndex": 6},
            "cell": {"userEnteredFormat": {"numberFormat": {"type": "TEXT"}}},
            "fields": "userEnteredFormat.numberFormat",
        }},
        {"updateDimensionProperties": {
            "range": {"sheetId": sid, "dimension": "ROWS", "startIndex": 0, "endIndex": 1},
            "properties": {"pixelSize": 42}, "fields": "pixelSize",
        }},
        {"updateDimensionProperties": {
            "range": {"sheetId": sid, "dimension": "ROWS", "startIndex": 1, "endIndex": 1000},
            "properties": {"pixelSize": 84}, "fields": "pixelSize",
        }},
    ]
    widths = {
        0: 125, 1: 145, 2: 145, 3: 170, 4: 210, 5: 135, 6: 175, 7: 145,
        8: 105, 9: 220, 10: 155, 11: 90, 12: 90, 13: 110, 14: 110,
        15: 115, 16: 115, 17: 110, 18: 115, 19: 120, 20: 125, 21: 100, 22: 170,
    }
    for index, width in widths.items():
        requests.append({"updateDimensionProperties": {
            "range": {"sheetId": sid, "dimension": "COLUMNS", "startIndex": index, "endIndex": index + 1},
            "properties": {"pixelSize": width}, "fields": "pixelSize",
        }})
    service.spreadsheets().batchUpdate(
        spreadsheetId=_spreadsheet_id(), body={"requests": requests}
    ).execute()
    with open(marker, "w", encoding="utf-8") as marker_file:
        marker_file.write(datetime.utcnow().isoformat() + "Z")


def _read_sheet_rows(service, end_col):
    return service.spreadsheets().values().get(
        spreadsheetId=_spreadsheet_id(), range=f"{_quoted_tab()}!A2:{end_col}"
    ).execute().get("values", [])


def _supplier_fields_from_old_row(row, old_layout):
    padded = list(row or [])
    if old_layout == "v22":
        padded += [""] * max(0, 22 - len(padded))
        return padded[19], padded[20], padded[21]
    if old_layout == "v21":
        padded += [""] * max(0, 21 - len(padded))
        return padded[19], padded[20], ""
    padded += [""] * max(0, 18 - len(padded))
    return padded[17], "", ""


def _rebuild_rows_for_new_layout(service, old_rows, old_layout):
    tab = _quoted_tab()
    order_numbers = list(dict.fromkeys(
        str(row[0]).strip() for row in old_rows if row and str(row[0]).strip()
    ))
    orders = Order.query.filter(Order.order_number.in_(order_numbers)).all() if order_numbers else []
    orders_by_number = {str(order.order_number): order for order in orders}
    missing = [number for number in order_numbers if number not in orders_by_number]
    if missing:
        raise RuntimeError(
            "Sheet layout migration stopped safely; these orders were not found in the shop database: "
            + ", ".join(missing[:20])
        )

    rows = []
    for row in old_rows:
        number = str(row[0]).strip()
        order = orders_by_number[number]
        status, weight, tracking = _supplier_fields_from_old_row(row, old_layout)
        values = _order_values(order)
        values[20] = _translate_order_status(status) if str(status or "").strip() else _translate_order_status(order.status)
        values[21] = weight
        values[22] = tracking
        rows.append((order, values))

    # Do not clear existing values until every row has been recovered from DB.
    service.spreadsheets().values().clear(
        spreadsheetId=_spreadsheet_id(), range=f"{tab}!A2:W"
    ).execute()
    service.spreadsheets().values().update(
        spreadsheetId=_spreadsheet_id(), range=f"{tab}!A1:W1",
        valueInputOption="RAW", body={"values": [HEADERS]},
    ).execute()
    if rows:
        service.spreadsheets().values().update(
            spreadsheetId=_spreadsheet_id(), range=f"{tab}!A2:W{len(rows)+1}",
            valueInputOption="RAW", body={"values": [values for _, values in rows]},
        ).execute()
        for row_number, (order, _) in enumerate(rows, start=2):
            _write_rich_product_links(service, row_number, order)
            _write_product_picture(service, row_number, order)
    current_app.logger.info("Google Sheets layout migrated to Product picture column: %s rows.", len(rows))


def _ensure_headers(service):
    tab = _quoted_tab()
    existing = service.spreadsheets().values().get(
        spreadsheetId=_spreadsheet_id(), range=f"{tab}!A1:W1"
    ).execute().get("values", [])
    actual = [str(value).strip() for value in existing[0]] if existing else []
    if actual == HEADERS:
        _apply_sheet_design(service)
        return
    if not actual:
        service.spreadsheets().values().update(
            spreadsheetId=_spreadsheet_id(), range=f"{tab}!A1:W1",
            valueInputOption="RAW", body={"values": [HEADERS]},
        ).execute()
        _apply_sheet_design(service)
        return

    if actual == V22_HEADERS:
        old_rows, layout = _read_sheet_rows(service, "V"), "v22"
    elif actual == V21_HEADERS:
        old_rows, layout = _read_sheet_rows(service, "U"), "v21"
    elif actual == LEGACY_HEADERS:
        old_rows, layout = _read_sheet_rows(service, "R"), "legacy"
    else:
        raise RuntimeError(
            "Google Sheets headers do not match supported layouts. Expected current A:W headers: "
            + " | ".join(HEADERS)
        )
    _rebuild_rows_for_new_layout(service, old_rows, layout)
    _apply_sheet_design(service)


def _repair_marker_path():
    marker_dir = "/data" if os.path.isdir("/data") and os.access("/data", os.W_OK) else current_app.instance_path
    return os.path.join(marker_dir, ".google_sheets_layout_repaired_v5")


def _repair_requested():
    enabled = _get_setting("GOOGLE_SHEETS_REPAIR_LAYOUT", "0").lower() in {"1", "true", "yes", "on"}
    return enabled and not os.path.exists(_repair_marker_path())


def _repair_current_sheet_from_database(service):
    """One-shot repair of a manually shifted sheet; preserve supplier fields by order number."""
    old_rows = _read_sheet_rows(service, "W")
    supplier_by_number = {}
    numbers = []
    for row in old_rows:
        padded = list(row or []) + [""] * max(0, 23 - len(row or []))
        number = str(padded[0] or "").strip()
        if number:
            numbers.append(number)
            supplier_by_number[number] = (padded[20], padded[21], padded[22])
    unique = list(dict.fromkeys(numbers))
    orders = Order.query.filter(Order.order_number.in_(unique)).all() if unique else []
    by_number = {str(order.order_number): order for order in orders}
    missing = [number for number in unique if number not in by_number]
    if missing:
        raise RuntimeError("Repair stopped safely; missing local orders: " + ", ".join(missing[:20]))
    rows = []
    for number in unique:
        order = by_number[number]
        values = _order_values(order)
        status, weight, tracking = supplier_by_number[number]
        values[20] = _translate_order_status(status) if str(status or "").strip() else _translate_order_status(order.status)
        values[21], values[22] = weight, tracking
        rows.append((order, values))
    tab = _quoted_tab()
    service.spreadsheets().values().clear(spreadsheetId=_spreadsheet_id(), range=f"{tab}!A2:W").execute()
    service.spreadsheets().values().update(
        spreadsheetId=_spreadsheet_id(), range=f"{tab}!A1:W1", valueInputOption="RAW",
        body={"values": [HEADERS]},
    ).execute()
    if rows:
        service.spreadsheets().values().update(
            spreadsheetId=_spreadsheet_id(), range=f"{tab}!A2:W{len(rows)+1}",
            valueInputOption="RAW", body={"values": [v for _, v in rows]},
        ).execute()
        for row_number, (order, _) in enumerate(rows, start=2):
            _write_rich_product_links(service, row_number, order)
            _write_product_picture(service, row_number, order)
    with open(_repair_marker_path(), "w", encoding="utf-8") as marker:
        marker.write(datetime.utcnow().isoformat() + "Z")
    _apply_sheet_design(service)
    current_app.logger.warning("Google Sheets layout repair completed: %s rows rebuilt.", len(rows))
    return len(rows)


@contextmanager
def _process_lock(wait_seconds=0):
    lock_path = os.path.join(current_app.instance_path, "google_sheets_sync.lock")
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)
    handle = open(lock_path, "a+")
    try:
        try:
            import fcntl
        except ImportError:
            yield False
            return
        acquired = False
        deadline = time.monotonic() + max(0, float(wait_seconds))
        while True:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    break
                time.sleep(0.25)
        if not acquired:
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





def _sort_orders_newest_first(service):
    """Sort complete order rows by Order Date (column C), newest first.

    Header row 1 is excluded. Sorting the full A:W row keeps supplier-entered
    status, weight and tracking number attached to the correct order.
    """
    metadata = service.spreadsheets().get(
        spreadsheetId=_spreadsheet_id(),
        fields="sheets.properties(sheetId,gridProperties.rowCount)",
    ).execute()
    for sheet in metadata.get("sheets", []):
        properties = sheet.get("properties", {})
        if properties.get("title") != _sheet_name():
            continue
        row_count = int(properties.get("gridProperties", {}).get("rowCount", 1000))
        if row_count <= 2:
            return
        service.spreadsheets().batchUpdate(
            spreadsheetId=_spreadsheet_id(),
            body={"requests": [{
                "sortRange": {
                    "range": {
                        "sheetId": properties["sheetId"],
                        "startRowIndex": 1,
                        "endRowIndex": row_count,
                        "startColumnIndex": 0,
                        "endColumnIndex": 23,
                    },
                    "sortSpecs": [{
                        "dimensionIndex": 2,
                        "sortOrder": "DESCENDING",
                    }],
                }
            }]},
        ).execute()
        return
    current_app.logger.warning(
        "Google Sheets sort skipped: tab %r was not found in spreadsheet metadata; "
        "order export will remain successful.", _sheet_name()
    )
    return False

def sync_order_to_google_sheets(order_number):
    """Export one exact paid order immediately, without relying on the batch query."""
    number = str(order_number or "").strip()
    if not number:
        return {"ok": False, "sent": 0, "message": "Missing order number"}

    if _get_setting("GOOGLE_SHEETS_ENABLED", "1").lower() in {"0", "false", "no", "off"}:
        return {"ok": False, "sent": 0, "message": "Google Sheets sync disabled"}

    with _process_lock(wait_seconds=25) as acquired:
        if not acquired:
            return {"ok": False, "sent": 0, "order": number,
                    "message": "Google Sheets sync lock remained busy for 25 seconds; retry required"}

        try:
            order = Order.query.filter_by(order_number=number).first()
            if order is None:
                return {"ok": False, "sent": 0, "message": f"Order {number} not found"}

            paid = (
                str(order.payment_status or "").strip().casefold() in {"paid", "zaplaceno"}
                or str(order.status or "").strip().casefold() in {"paid", "zaplaceno"}
                or order.paid_at is not None
            )
            if not paid:
                return {
                    "ok": False, "sent": 0,
                    "message": f"Order {number} is not marked paid "
                               f"(payment_status={order.payment_status!r}, status={order.status!r})"
                }

            service = _build_service()
            _ensure_headers(service)
            row_number = _write_order(service, order)
            if not row_number:
                raise RuntimeError("Google Sheets did not return a row number")
            try:
                _sort_orders_newest_first(service)
                # Sorting changes physical row positions. Resolve the final row so
                # the database pointer remains accurate.
                row_number = _find_existing_row(service, number) or row_number
            except Exception:
                # Sorting is cosmetic. It must never turn a successful order write
                # into a failed export or leave the order marked unsynced.
                current_app.logger.exception(
                    "Google Sheets order was written but sorting failed; order=%s", number
                )

            order.google_sheets_sync_status = "sent"
            order.google_sheets_synced_at = datetime.utcnow()
            order.google_sheets_sync_message = "Synced to Google Sheets"
            order.google_sheets_row = row_number
            db.session.commit()

            current_app.logger.info(
                "GOOGLE_SHEETS_ORDER_EXPORTED order=%s row=%s", number, row_number
            )
            return {"ok": True, "sent": 1, "row": row_number, "order": number}
        except Exception as exc:
            db.session.rollback()
            current_app.logger.exception("GOOGLE_SHEETS_ORDER_EXPORT_FAILED order=%s", number)
            try:
                failed = Order.query.filter_by(order_number=number).first()
                if failed:
                    failed.google_sheets_sync_status = "error"
                    failed.google_sheets_sync_message = str(exc)[:1000]
                    db.session.commit()
            except Exception:
                db.session.rollback()
            return {"ok": False, "sent": 0, "order": number, "message": str(exc)}

def sync_paid_orders_to_google_sheets(limit=1):
    if _get_setting("GOOGLE_SHEETS_ENABLED", "1").lower() in {"0", "false", "no", "off"}:
        return {"ok": True, "sent": 0, "message": "Google Sheets sync disabled"}
    with _process_lock() as acquired:
        if not acquired:
            return {"ok": True, "sent": 0, "message": "Another sync process is running"}
        try:
            service = _build_service()
            if _repair_requested():
                count = _repair_current_sheet_from_database(service)
                return {"ok": True, "sent": count, "checked": count, "message": f"Layout repaired: {count} rows"}
            _ensure_headers(service)
        except Exception as exc:
            current_app.logger.exception("Google Sheets connection/header check failed")
            return {"ok": False, "sent": 0, "message": str(exc)}

        # Payment providers/admin actions have historically stored different
        # casing and Czech/English values. Normalize them in SQL so a paid order
        # is not silently skipped because it contains "Paid" or "ZAPLACENO".
        paid_filter = or_(
            func.lower(func.trim(Order.payment_status)).in_(("paid", "zaplaceno")),
            func.lower(func.trim(Order.status)).in_(("paid", "zaplaceno")),
            Order.paid_at.isnot(None),
        )
        # Process only one paid order that is not yet marked as exported.
        # This avoids repeatedly loading the newest already-exported orders and
        # keeps each scheduled run deliberately small.
        pending_sync = or_(
            Order.google_sheets_sync_status.is_(None),
            func.lower(func.trim(Order.google_sheets_sync_status)).notin_(("sent", "synced")),
        )
        orders = (
            Order.query.filter(paid_filter, pending_sync)
            .order_by(Order.created_at.asc())
            .limit(max(1, min(int(limit or 1), 1)))
            .all()
        )
        sheet_order_numbers = set()
        sent, skipped, errors = 0, 0, []
        for order in orders:
            try:
                number = str(order.order_number or "").strip()
                already_in_sheet = number in sheet_order_numbers
                sync_state = str(order.google_sheets_sync_status or "").strip().lower()
                if already_in_sheet and sync_state == "sent":
                    # Refresh product links and the image for existing rows too.
                    row_number = _find_existing_row(service, number)
                    if row_number:
                        _write_rich_product_links(service, row_number, order)
                        _write_product_picture(service, row_number, order)
                        order.google_sheets_row = row_number
                        order.google_sheets_synced_at = datetime.utcnow()
                        db.session.commit()
                    skipped += 1
                    continue
                row_number = _write_order(service, order)
                if not row_number:
                    raise RuntimeError("Google Sheets append/update did not return a valid row number")
                order.google_sheets_sync_status = "sent"
                order.google_sheets_synced_at = datetime.utcnow()
                order.google_sheets_sync_message = "Synced to Google Sheets"
                order.google_sheets_row = row_number
                db.session.commit()
                sheet_order_numbers.add(number)
                sent += 1
            except Exception as exc:
                db.session.rollback()
                failed_order = db.session.get(Order, order.id)
                if failed_order:
                    failed_order.google_sheets_sync_status = "error"
                    failed_order.google_sheets_sync_message = str(exc)[:1000]
                    db.session.commit()
                current_app.logger.exception("Google Sheets export failed for order %s", order.order_number)
                errors.append({"order": order.order_number, "error": str(exc)})
        if sent:
            try:
                _sort_orders_newest_first(service)
                # Refresh stored row numbers after the sort.
                for order in orders:
                    if str(order.order_number or "").strip() in sheet_order_numbers:
                        row_number = _find_existing_row(service, order.order_number)
                        if row_number and order.google_sheets_row != row_number:
                            order.google_sheets_row = row_number
                db.session.commit()
            except Exception:
                current_app.logger.exception("Google Sheets rows were exported but sorting failed")
        return {"ok": not errors, "sent": sent, "skipped": skipped, "checked": len(orders), "errors": errors}
