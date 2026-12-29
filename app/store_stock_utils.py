"""Helpers for the independent inventory used by the public /sklad page."""

from . import db
from .models import StoreStockItem


def _safe_nonnegative_int(value, default=1):
    try:
        return max(0, int(str(value).strip()))
    except (TypeError, ValueError):
        return max(0, int(default or 0))


def sync_product_store_stock(product, default_stock=1, form=None):
    """Ensure one StoreStockItem exists for every catalog size of a product.

    This inventory is intentionally separate from ProductSize.stock. New sizes
    start with one piece; existing quantities are preserved unless the product
    edit form explicitly submits a quantity for that size.
    """
    sizes = [str(row.size).strip() for row in (product.sizes or []) if str(row.size or '').strip()]
    existing_rows = (
        StoreStockItem.query.filter_by(product_id=product.id)
        .order_by(StoreStockItem.id.asc())
        .all()
    )

    by_size = {}
    for row in existing_rows:
        key = str(row.size or '').strip()
        if key and key not in by_size:
            by_size[key] = row
        elif key:
            # Older versions could create rows with a renamed product label.
            # Keep one row per size and deactivate duplicates to avoid double
            # displaying / selling the same physical size.
            row.active = False

    result = {}
    for size in sizes:
        item = by_size.get(size)
        if item is None:
            item = StoreStockItem(
                product_id=product.id,
                name=product.name,
                brand=product.brand or '',
                size=size,
                price=product.price or 0,
                image=product.image or '',
                stock=_safe_nonnegative_int(default_stock, 1),
                active=True,
            )
            db.session.add(item)
        else:
            item.name = product.name
            item.brand = product.brand or ''
            item.price = product.price or 0
            item.image = product.image or ''
            # A listed product's size must remain visible even after sell-out.
            item.active = True

        if form is not None:
            field_name = f'store_stock_{size}'
            if field_name in form:
                item.stock = _safe_nonnegative_int(form.get(field_name), item.stock)

        result[size] = item

    # A size removed from the product's actual size range should not be offered.
    # Its row remains in the database for history and can be reactivated if the
    # size is added back later.
    for old_size, item in by_size.items():
        if old_size not in sizes:
            item.active = False

    return result


def product_store_stock_map(product):
    """Return current /sklad quantities keyed by the exact size string."""
    return {
        str(item.size): int(item.stock or 0)
        for item in StoreStockItem.query.filter_by(product_id=product.id).all()
        if item.active
    }
