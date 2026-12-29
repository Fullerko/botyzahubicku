"""Helpers for the independent inventory and presentation used by /sklad."""

import re

from . import db
from .models import Category, StoreStockItem


def _safe_nonnegative_int(value, default=1):
    try:
        return max(0, int(str(value).strip()))
    except (TypeError, ValueError):
        return max(0, int(default or 0))


def parse_store_sizes(value):
    """Parse comma/semicolon/newline separated store sizes, retaining order."""
    if isinstance(value, (list, tuple)):
        raw_values = value
    else:
        raw_values = re.split(r"[,;\n\r]+", str(value or ""))
    result = []
    seen = set()
    for raw in raw_values:
        size = str(raw or "").strip()
        if not size:
            continue
        # Support simple ranges such as 38-42, just like the normal product form.
        match = re.fullmatch(r"(\d{1,2})\s*[-–]\s*(\d{1,2})", size)
        candidates = [str(n) for n in range(int(match.group(1)), int(match.group(2)) + 1)] if match and int(match.group(1)) <= int(match.group(2)) else [size]
        for candidate in candidates:
            if candidate not in seen:
                seen.add(candidate)
                result.append(candidate)
    return result


def sync_product_store_stock(product, default_stock=1, form=None):
    """Ensure independent StoreStockItem rows exist for the sizes selected for /sklad.

    On first inclusion, sizes are copied from the existing store rows (if any),
    otherwise from the normal catalog sizes. Subsequent changes to normal product
    sizes do not change the independent /sklad sizes.
    """
    existing_rows = (
        StoreStockItem.query.filter_by(product_id=product.id)
        .order_by(StoreStockItem.id.asc())
        .all()
    )

    sizes = parse_store_sizes(getattr(product, 'store_sizes', '') or '')
    if not sizes:
        existing_sizes = [row.size for row in existing_rows if row.active and row.size]
        if existing_sizes:
            sizes = parse_store_sizes(existing_sizes)
        else:
            sizes = parse_store_sizes([row.size for row in (product.sizes or []) if row.size])
        product.store_sizes = ','.join(sizes)

    by_size = {}
    for row in existing_rows:
        key = str(row.size or '').strip()
        if key and key not in by_size:
            by_size[key] = row
        elif key:
            row.active = False

    display_name = (getattr(product, 'store_name', '') or '').strip() or product.name
    display_brand = (getattr(product, 'store_brand', '') or '').strip() or product.brand or ''
    display_price = getattr(product, 'store_price', None)
    if display_price is None:
        display_price = product.price or 0
    display_image = (getattr(product, 'store_image', '') or '').strip() or product.image or ''
    display_note = (getattr(product, 'store_short_description', '') or '').strip()

    result = {}
    for size in sizes:
        item = by_size.get(size)
        if item is None:
            item = StoreStockItem(
                product_id=product.id,
                name=display_name,
                brand=display_brand,
                size=size,
                price=display_price,
                image=display_image,
                note=display_note,
                stock=_safe_nonnegative_int(default_stock, 1),
                active=True,
            )
            db.session.add(item)
        else:
            item.name = display_name
            item.brand = display_brand
            item.price = display_price
            item.image = display_image
            item.note = display_note
            # A size remains visible after sell-out; only an explicit size removal
            # in the /sklad-only editor deactivates it.
            item.active = True

        if form is not None:
            field_name = f'store_stock_{size}'
            if field_name in form:
                item.stock = _safe_nonnegative_int(form.get(field_name), item.stock)

        result[size] = item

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


def _replace_delivery_text(value):
    """Normalize old 8–12 day delivery copy when it is displayed on /sklad."""
    if value is None:
        return ''
    text = str(value)
    pattern = re.compile(r"8\s*(?:[-–—]|až)\s*12\s*(?:pracovn[ií]ch\s+)?dn(?:ů|í|y|i|u)?", re.IGNORECASE)
    return pattern.sub('2–3 pracovní dny', text)


class StoreProductView:
    """Read-only product proxy with /sklad-specific values and catalog fallbacks."""
    def __init__(self, product):
        self._product = product
        for name in ('id', 'slug', 'active', 'show_stock', 'show_ordered', 'created_at', 'sizes', 'variants', 'supplier_sku'):
            setattr(self, name, getattr(product, name, None))

        mapping = {
            'name': ('store_name', 'name'),
            'brand': ('store_brand', 'brand'),
            'gender': ('store_gender', 'gender'),
            'short_description': ('store_short_description', 'short_description'),
            'description': ('store_description', 'description'),
            'seo_title': ('store_seo_title', 'seo_title'),
            'meta_description': ('store_meta_description', 'meta_description'),
            'seo_keywords': ('store_seo_keywords', 'seo_keywords'),
            'image_alt': ('store_image_alt', 'image_alt'),
            'image': ('store_image', 'image'),
            'gallery': ('store_gallery', 'gallery'),
            'specifications': ('store_specifications', 'specifications'),
            'colors': ('store_colors', 'colors'),
        }
        for target, (store_field, normal_field) in mapping.items():
            value = getattr(product, store_field, None)
            if value is None or value == '':
                value = getattr(product, normal_field, None)
            setattr(self, target, _replace_delivery_text(value) if target in {
                'short_description', 'description', 'meta_description', 'seo_keywords', 'specifications'
            } else value)

        self.price = product.store_price if product.store_price is not None else product.price
        self.original_price = product.store_original_price if product.store_original_price is not None else product.original_price
        self.category = (Category.query.get(product.store_category_id) if product.store_category_id else None) or product.category
        self.gallery_list = [entry.strip() for entry in (self.gallery or '').split(',') if entry.strip()]
        if self.original_price and self.price and self.original_price > self.price:
            self.discount_percent = int(round((1 - self.price / self.original_price) * 100))
        else:
            self.discount_percent = 0
        self.store_active = bool(getattr(product, 'store_active', True))
        self.featured = bool(getattr(product, 'store_featured', False))

    def __getattr__(self, name):
        return getattr(self._product, name)


def store_product_view(product):
    return StoreProductView(product)
