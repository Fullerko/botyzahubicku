import os
import hmac
import random
import string
import qrcode
import base64
import html
import json
from io import BytesIO
from urllib.request import Request as UrlRequest, urlopen
from urllib.error import HTTPError, URLError

from flask import Blueprint, current_app, abort, flash, redirect, render_template, request, session, url_for, jsonify
from flask_login import current_user, login_required, login_user

from . import db
from .models import AffiliatePartner, BlogPost, Category, Coupon, Order, OrderItem, Product, ProductSize, StoreReservation, StoreStockItem, PublicProductListing, PublicProductReservation, AffiliatePayoutRequest, User
from .utils import get_cart, setting
from .store_stock_utils import sync_product_store_stock, store_product_view
from datetime import datetime, timedelta
from werkzeug.security import generate_password_hash
from .utils import send_email
from .invoice_utils import generate_invoice_pdf
from .emailing_service import capture_cart_lead, upsert_contact_from_order
from app import db

shop_bp = Blueprint('shop', __name__)

AFF_COOKIE = 'bzh_affiliate_code'
AFF_COOKIE_MAX_AGE = 60 * 60 * 24 * 90


SHIPPING_FREE_THRESHOLD = 0
SHIPPING_FLAT_PRICE = 0
SHIPPING_METHOD_LABEL = 'Balíkovna balík do ruky'


def shipping_price_for_subtotal(subtotal):
    # Doprava je zdarma bez minimální hodnoty objednávky.
    return 0


def shipping_label(shipping):
    return 'Zdarma' if float(shipping or 0) <= 0 else f'{int(shipping)} Kč'


def _packeta_api_key():
    return (os.environ.get('PACKETA_API_KEY') or '').strip()


def _validate_packeta_pickup_point(raw_point):
    """Validate a Packeta Widget selection on the server before saving it to an order."""
    api_key = _packeta_api_key()
    if len(api_key) != 16:
        raise ValueError('Výběr výdejního místa Zásilkovny není momentálně dostupný. Zkuste to prosím později.')

    if isinstance(raw_point, str):
        try:
            raw_point = json.loads(raw_point)
        except (TypeError, ValueError):
            raise ValueError('Vybrané výdejní místo není platné. Vyberte ho prosím znovu.')
    if not isinstance(raw_point, dict):
        raise ValueError('Nejdříve vyberte výdejní místo Zásilkovny.')

    point_id = str(raw_point.get('id') or '').strip()
    carrier_id = str(raw_point.get('carrierId') or '').strip()
    carrier_point_id = str(raw_point.get('carrierPickupPointId') or '').strip()
    if point_id:
        point_payload = {'id': point_id}
    elif carrier_id and carrier_point_id:
        point_payload = {'carrierId': carrier_id, 'carrierPickupPointId': carrier_point_id}
    else:
        raise ValueError('Vybrané výdejní místo nemá platný identifikátor. Vyberte ho prosím znovu.')

    # Keep these options in sync with the Packeta Widget configuration in checkout.html.
    payload = {
        'apiKey': api_key,
        'point': point_payload,
        'options': {'country': 'cz'},
    }
    req = UrlRequest(
        'https://widget.packeta.com/v6/pps/api/widget/v1/validate',
        data=json.dumps(payload).encode('utf-8'),
        headers={'Content-Type': 'application/json', 'X-Language': 'cs'},
        method='POST',
    )
    try:
        with urlopen(req, timeout=12) as response:
            result = json.loads(response.read().decode('utf-8'))
    except HTTPError as exc:
        current_app.logger.warning('Packeta validation HTTP error: %s', exc.code)
        raise ValueError('Zásilkovna momentálně nedokáže ověřit výdejní místo. Zkuste to prosím znovu.')
    except (URLError, TimeoutError, ValueError) as exc:
        current_app.logger.warning('Packeta validation connection/error: %s', exc)
        raise ValueError('Nepodařilo se spojit se Zásilkovnou. Zkuste výběr výdejního místa znovu.')

    if not result.get('isValid'):
        errors = result.get('errors') or []
        current_app.logger.info('Packeta rejected selected pickup point: %s', errors)
        raise ValueError('Toto výdejní místo momentálně nelze použít. Vyberte prosím jiné.')

    valid_point = result.get('point') or {}
    address = valid_point.get('address') or {}
    # Use Packeta's validated address/name; only retain widget identifiers where
    # the validation response intentionally does not repeat the point ID.
    return {
        'id': point_id,
        'name': str(valid_point.get('name') or raw_point.get('name') or raw_point.get('place') or '')[:255],
        'street': str(address.get('street') or raw_point.get('street') or '')[:255],
        'city': str(address.get('city') or raw_point.get('city') or '')[:120],
        'zip': str(address.get('zip') or raw_point.get('zip') or '')[:30],
        'country': str(address.get('country') or raw_point.get('country') or 'cz').lower()[:2],
        'group': str(valid_point.get('group') or raw_point.get('group') or '')[:40],
        'type': 'external' if carrier_id else 'internal',
        'carrier_id': str(valid_point.get('carrierId') or carrier_id)[:80],
        'carrier_point_id': carrier_point_id[:120],
    }


def qr_data_uri(payload):
    qr = qrcode.QRCode(box_size=7, border=2)
    qr.add_data(payload)
    qr.make(fit=True)
    image = qr.make_image(fill_color='black', back_color='white')
    buffer = BytesIO()
    image.save(buffer, format='PNG')
    encoded = base64.b64encode(buffer.getvalue()).decode('ascii')
    return f'data:image/png;base64,{encoded}'


def _affiliate_code_for_partner(partner):
    base = ''.join(ch for ch in (partner.name or 'PARTNER').upper() if ch.isalnum())[:12] or 'PARTNER'
    code = base
    counter = 2
    while Coupon.query.filter_by(code=code).first():
        code = f'{base}{counter}'
        counter += 1
    return code


def _affiliate_split_from_form(value):
    if value == '10_0':
        return 10, 0
    if value == '0_10':
        return 0, 10
    return 5, 5


def _ensure_affiliate_coupon(partner, preferred_split='5_5'):
    if partner.codes:
        return

    client_percent, partner_percent = _affiliate_split_from_form(preferred_split)
    db.session.add(Coupon(
        code=_affiliate_code_for_partner(partner),
        label=f'Affiliate {partner.name}',
        description='Automaticky vytvořený affiliate kód partnera',
        discount_percent_client=client_percent,
        commission_percent_partner=partner_percent,
        affiliate_partner_id=partner.id,
        active=True,
        max_uses=0,
    ))


META_CURRENCY = 'CZK'

# Only these real shop categories are allowed in the homepage category block
# and product category filter. SEO landing categories must stay out.
HOME_CATEGORY_SLUGS = [
    'panske',
    'damske',
    'bezecke-boty',
    'tenisky',
    'kotnikove-boty',
    'zimni',
]

CATEGORY_FILTER_ALIASES = {
    'zimni': {
        'slugs': [
            'zimni',
            'zimni-boty',
            'zimni-obuv',
            'snehule',
            'panske-zimni-boty',
            'damske-zimni-boty',
        ],
        'names': [
            'Zimní',
            'Zimní boty',
            'Zímní boty',
            'Zimní obuv',
            'Sněhule',
            'Pánské zimní boty',
            'Dámské zimní boty',
        ],
    },
}


def _visible_shop_categories():
    """Return only real shop categories, never SEO landing pages."""
    q = Category.query.filter(Category.slug.in_(HOME_CATEGORY_SLUGS))

    if hasattr(Category, 'show_in_menu'):
        q = q.filter(db.or_(Category.show_in_menu.is_(True), Category.show_in_menu.is_(None)))

    if hasattr(Category, 'seo_generated'):
        q = q.filter(db.or_(Category.seo_generated.is_(False), Category.seo_generated.is_(None)))

    categories = q.all()
    order = {slug: index for index, slug in enumerate(HOME_CATEGORY_SLUGS)}
    return sorted(categories, key=lambda category: order.get(category.slug, 999))


def _size_sort_key(value):
    text_value = str(value or '').strip()
    try:
        return (0, float(text_value))
    except (TypeError, ValueError):
        return (1, text_value.casefold())


def _money(value):
    """Bezpečně převede cenu pro Meta Pixel payload."""
    try:
        return round(float(value or 0), 2)
    except (TypeError, ValueError):
        return 0.0


def _meta_product_payload(product, quantity=1, value=None):
    """Payload pro Meta Pixel produktové události."""
    quantity = max(1, int(quantity or 1))
    product_id = str(product.id)
    price = _money(product.price)
    return {
        'content_ids': [product_id],
        'contents': [{
            'id': product_id,
            'quantity': quantity,
            'item_price': price,
        }],
        'content_type': 'product',
        'content_name': product.name,
        'content_category': product.category.name if getattr(product, 'category', None) else '',
        'value': _money(value if value is not None else price * quantity),
        'currency': META_CURRENCY,
    }


def _meta_cart_payload(items, total):
    """Payload pro košík / zahájení objednávky."""
    contents = []
    content_ids = []
    num_items = 0

    for item in items:
        product = item.get('product')
        if not product:
            continue
        quantity = max(1, int(item.get('quantity') or 1))
        product_id = str(product.id)
        content_ids.append(product_id)
        contents.append({
            'id': product_id,
            'quantity': quantity,
            'item_price': _money(product.price),
        })
        num_items += quantity

    return {
        'content_ids': content_ids,
        'contents': contents,
        'content_type': 'product',
        'num_items': num_items,
        'value': _money(total),
        'currency': META_CURRENCY,
    }


def _meta_order_payload(order):
    """Payload pro Meta Pixel Purchase po vytvoření objednávky."""
    contents = []
    content_ids = []
    num_items = 0

    for item in order.items:
        product_id = str(item.product_id)
        quantity = max(1, int(item.quantity or 1))
        content_ids.append(product_id)
        contents.append({
            'id': product_id,
            'quantity': quantity,
            'item_price': _money(item.unit_price),
        })
        num_items += quantity

    return {
        'content_ids': content_ids,
        'contents': contents,
        'content_type': 'product',
        'num_items': num_items,
        'value': _money(order.total_price),
        'currency': META_CURRENCY,
        'order_id': order.order_number,
    }


def _clean_brand(value):
    return (value or '').strip()


def _blocked_brand(value):
    return _clean_brand(value).casefold() == 'wc'


def _split_public_options(value):
    """Vrátí čistý unikátní seznam voleb pro velikosti/barvy z textového pole."""
    raw = str(value or '')
    for separator in ['\n', ';', '|']:
        raw = raw.replace(separator, ',')

    options = []
    seen = set()
    for part in raw.split(','):
        option = part.strip()
        key = option.casefold()
        if option and key not in seen:
            options.append(option)
            seen.add(key)
    return options


def _product_reservation_options(product):
    sizes = []
    colors = []

    for variant in getattr(product, 'variants', []) or []:
        if getattr(variant, 'size', ''):
            sizes.append(str(variant.size).strip())
        if getattr(variant, 'color', ''):
            colors.append(str(variant.color).strip())

    if not sizes:
        for size_row in getattr(product, 'sizes', []) or []:
            if getattr(size_row, 'size', ''):
                sizes.append(str(size_row.size).strip())

    colors.extend(_split_public_options(getattr(product, 'colors', '') or ''))
    return {
        'sizes': _split_public_options(','.join(sizes)) or ['Dle dostupnosti'],
        'colors': _split_public_options(','.join(colors)) or ['Dle dostupnosti'],
    }


def _manual_reservation_options(item):
    return {
        'sizes': _split_public_options(getattr(item, 'size', '') or '') or ['Dle dostupnosti'],
        'colors': ['Dle dostupnosti'],
    }


def _store_item_reservation_options(item):
    colors = []
    if getattr(item, 'product', None):
        colors = _product_reservation_options(item.product).get('colors', [])
    return {
        'sizes': [str(item.size).strip()] if getattr(item, 'size', '') else ['Dle dostupnosti'],
        'colors': colors or ['Dle dostupnosti'],
    }


def _public_collection_redirect(listing_type):
    endpoint = 'shop.store_stock' if listing_type == 'stock' else 'shop.ordered_products'
    return redirect(request.referrer or url_for(endpoint))


def _valid_public_reservation_email(email):
    return '@' in email and '.' in email.split('@')[-1]


def _send_public_reservation_email(listing_type, product_name, brand, size, color, email, phone, customer_name='', source_label=''):
    admin_email = setting('contact_email', '')
    if not admin_email:
        return

    def esc(value):
        return html.escape(str(value or '—'))

    page_label = '/sklad' if listing_type == 'stock' else '/objednano'
    subject = f'Nová rezervace {page_label}: {product_name} vel. {size}'
    html_body = (
        f'<h2>Nová rezervace {esc(page_label)}</h2>'
        f'<p><strong>Produkt:</strong> {esc(product_name)}<br>'
        f'<strong>Značka:</strong> {esc(brand)}<br>'
        f'<strong>Velikost:</strong> {esc(size)}<br>'
        f'<strong>Barva:</strong> {esc(color)}<br>'
        f'<strong>Jméno:</strong> {esc(customer_name)}<br>'
        f'<strong>E-mail:</strong> {esc(email)}<br>'
        f'<strong>Telefon:</strong> {esc(phone)}<br>'
        f'<strong>Zdroj:</strong> {esc(source_label or page_label)}</p>'
    )
    send_email(subject=subject, to_email=admin_email, html_body=html_body)


def _product_filter_brands():
    """Vrati znacky pro filtr.

    Znacky se netvori v samostatne tabulce - berou se automaticky
    z Product.brand. Proto tady zaroven cistime mezery, schovavame WC/wc
    a deduplikujeme rozdilne velikosti pismen.
    """
    rows = (
        db.session.query(Product.brand)
        .filter(Product.active.is_(True))
        .filter(Product.brand.isnot(None))
        .filter(db.func.trim(Product.brand) != '')
        .filter(db.func.lower(db.func.trim(Product.brand)) != 'wc')
        .order_by(db.func.lower(db.func.trim(Product.brand)).asc())
        .all()
    )

    brands = []
    seen = set()
    for value, in rows:
        clean = _clean_brand(value)
        key = clean.casefold()
        if not key or key == 'wc' or key in seen:
            continue
        brands.append(clean)
        seen.add(key)
    return brands


def _coupon_by_code(code):
    code = (code or '').strip()
    if not code:
        return None
    return Coupon.query.filter(db.func.lower(Coupon.code) == code.lower()).first()


def _affiliate_from_cookie():
    cookie_code = (request.cookies.get(AFF_COOKIE) or '').strip()
    coupon = _coupon_by_code(cookie_code)
    if coupon and coupon.active and coupon.affiliate_partner:
        return coupon
    return None


def _resolve_affiliate_for_order(coupon_info):
    manual_coupon = _coupon_by_code(coupon_info.get('code')) if coupon_info.get('code') else None
    if manual_coupon and manual_coupon.active and manual_coupon.affiliate_partner:
        return manual_coupon, manual_coupon.code

    cookie_coupon = _affiliate_from_cookie()
    if cookie_coupon:
        return cookie_coupon, ''

    return None, coupon_info.get('code', '')


@shop_bp.route('/a/<code>')
def affiliate_click(code):
    coupon = _coupon_by_code(code)
    target = (request.args.get('to') or url_for('shop.index')).strip()
    if not target.startswith('/') or target.startswith('//'):
        target = url_for('shop.index')

    response = redirect(target)
    if coupon and coupon.active and coupon.affiliate_partner:
        response.set_cookie(AFF_COOKIE, coupon.code, max_age=AFF_COOKIE_MAX_AGE, httponly=True, samesite='Lax')
    return response


def _payment_sync_secret():
    """Return the shared secret required for payment sync callbacks.

    Render environment variables are intentionally preferred over the admin DB
    setting. This prevents an old value saved in /admin/settings from silently
    overriding the production secret configured in Render.
    """
    return (
        os.environ.get('PAYMENT_SYNC_SECRET', '')
        or os.environ.get('SYNC_SECRET', '')
        or current_app.config.get('PAYMENT_SYNC_SECRET', '')
        or setting('payment_sync_secret', '')
        or ''
    ).strip()


def _mark_paid_authorized():
    configured_secret = _payment_sync_secret()
    if not configured_secret:
        current_app.logger.error('Payment sync secret is not configured; refusing /api/mark-paid request.')
        return False, 'payment sync secret is not configured', 503

    incoming_secret = (
        request.headers.get('x-sync-secret')
        or request.headers.get('X-Sync-Secret')
        or request.headers.get('authorization', '').removeprefix('Bearer ')
        or ''
    ).strip()

    if not incoming_secret or not hmac.compare_digest(incoming_secret, configured_secret):
        return False, 'unauthorized', 401

    return True, '', 200


def _queue_paid_order_for_google_sheets(order):
    """Mark a paid order for the background Sheets worker without API calls."""
    try:
        state = str(getattr(order, "google_sheets_sync_status", "") or "").strip().lower()
        if state not in {"sent", "synced"}:
            order.google_sheets_sync_status = "pending"
            order.google_sheets_sync_message = "Waiting for background Google Sheets sync"
            db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception(
            "Could not queue Google Sheets export for order %s", order.order_number
        )


def _stripe_checkout_configured():
    """Stripe is available only when live/test API, publishable and webhook keys exist."""
    return bool(
        (os.environ.get('STRIPE_SECRET_KEY') or '').strip()
        and (os.environ.get('STRIPE_PUBLISHABLE_KEY') or '').strip()
        and (os.environ.get('STRIPE_WEBHOOK_SECRET') or '').strip()
    )


def _create_stripe_payment_intent(order, retry_token=None):
    """Create a card-only PaymentIntent for an order; card details stay in Stripe.js."""
    import stripe

    secret_key = (os.environ.get('STRIPE_SECRET_KEY') or '').strip()
    if not secret_key:
        raise RuntimeError('Stripe secret key is not configured')

    stripe.api_key = secret_key
    amount_minor = int(round(float(order.total_price or 0) * 100))
    if amount_minor <= 0:
        raise ValueError('Order total must be greater than zero for Stripe Payment Element')

    metadata = {
        'order_id': str(order.id),
        'order_number': order.order_number,
    }
    # The current Stripe API version supports allowed_payment_method_types on
    # PaymentIntents. This limits the embedded Payment Element to card payments.
    idempotency_key = f'bzh-order-{order.id}-payment-intent'
    if retry_token:
        idempotency_key += f'-{retry_token}'

    intent = stripe.PaymentIntent.create(
        amount=amount_minor,
        currency='czk',
        allowed_payment_method_types=['card'],
        description=f'Objednávka {order.order_number} – BotyZaHubičku',
        receipt_email=order.email or None,
        metadata=metadata,
        idempotency_key=idempotency_key,
    )
    order.stripe_payment_intent_id = intent.id
    db.session.flush()
    return intent


def _get_or_create_stripe_payment_intent(order):
    """Reuse a pending PaymentIntent; create a replacement only if it was canceled."""
    import stripe

    secret_key = (os.environ.get('STRIPE_SECRET_KEY') or '').strip()
    if not secret_key:
        raise RuntimeError('Stripe secret key is not configured')
    stripe.api_key = secret_key

    expected_amount = int(round(float(order.total_price or 0) * 100))
    if order.stripe_payment_intent_id:
        try:
            intent = stripe.PaymentIntent.retrieve(order.stripe_payment_intent_id)
            if int(getattr(intent, 'amount', 0) or 0) != expected_amount:
                raise RuntimeError('Stored Stripe PaymentIntent amount does not match the order total')
            if getattr(intent, 'status', '') != 'canceled':
                return intent
        except Exception as exc:
            if exc.__class__.__name__ not in {'InvalidRequestError', 'StripeInvalidRequestError'}:
                raise
            current_app.logger.warning(
                'Stored Stripe PaymentIntent %s could not be retrieved for order %s; creating a replacement',
                order.stripe_payment_intent_id, order.order_number
            )

    retry_token = None
    if order.stripe_payment_intent_id:
        retry_token = ''.join(random.choices(string.ascii_lowercase + string.digits, k=10))
    return _create_stripe_payment_intent(order, retry_token=retry_token)


def _finalize_paid_order(order):
    """Finalize a paid order exactly once, regardless of payment provider."""
    if order.payment_status == 'paid' or order.status == 'Zaplaceno' or order.paid_at:
        _queue_paid_order_for_google_sheets(order)
        return False

    order.payment_status = 'paid'
    order.status = 'Zaplaceno'
    order.paid_at = datetime.now()

    if order.affiliate_partner_name and order.affiliate_commission_amount:
        partner = AffiliatePartner.query.filter_by(name=order.affiliate_partner_name).first()
        if partner:
            partner.commission_balance = (partner.commission_balance or 0) + (order.affiliate_commission_amount or 0)

    db.session.commit()
    _queue_paid_order_for_google_sheets(order)

    try:
        invoice_pdf = generate_invoice_pdf(order)
        send_email(
            subject=f"Objednávka {order.order_number}",
            to_email=order.email,
            html_body=f"""
    <div style="font-family: Arial, sans-serif; max-width: 600px; margin: auto; padding: 20px;">
      <h2 style="margin-bottom: 10px;">Děkujeme za objednávku</h2>
      <p>Objednávka <strong>{order.order_number}</strong> byla úspěšně zaplacena.</p>
      <hr style="margin: 20px 0;">
      <h3>Detail objednávky</h3>
      <table style="width: 100%; border-collapse: collapse; margin-top: 10px;">
        <thead><tr><th align="left">Produkt</th><th align="center">Ks</th><th align="right">Cena</th></tr></thead>
        <tbody>
          {''.join([f'<tr><td style="padding: 8px 0;">{item.product_name}</td><td align="center">{item.quantity}</td><td align="right">{int(item.unit_price)} Kč</td></tr>' for item in order.items])}
          {f'<tr><td style="padding: 8px 0; color: #e53935;"><strong>SLEVA</strong></td><td></td><td align="right" style="color: #e53935;">-{int(order.discount_amount or 0)} Kč</td></tr>' if (order.discount_amount and order.discount_amount > 0) else ''}
        </tbody>
      </table>
      <hr style="margin: 20px 0;">
      <div style="text-align: right;"><strong>Celkem: {int(order.total_price)} Kč</strong></div>
      <p style="margin-top: 30px;">Fakturu naleznete v příloze tohoto emailu.</p>
      <p style="margin-top: 20px;">S pozdravem<br><strong>Botyzahubicku.cz</strong></p>
    </div>
    """,
            text_body=f"Děkujeme za objednávku {order.order_number}. Celkem: {order.total_price} Kč",
            attachments=[{
                'filename': f'faktura_{order.order_number}.pdf',
                'content': invoice_pdf.read(),
                'maintype': 'application',
                'subtype': 'pdf',
            }],
        )
    except Exception:
        current_app.logger.exception('Could not send paid-order email for %s', order.order_number)
    return True



@shop_bp.route("/api/mark-paid", methods=["POST"])
def mark_paid_api():
    authorized, reason, status_code = _mark_paid_authorized()
    if not authorized:
        return jsonify({"ok": False, "reason": reason}), status_code

    data = request.get_json(silent=True) or {}
    vs = str(data.get("variableSymbol") or data.get("variable_symbol") or "").strip()

    if not vs:
        return jsonify({"ok": False, "reason": "missing variableSymbol"}), 400

    order = (
        Order.query.filter_by(variable_symbol=vs).first()
        or Order.query.filter_by(variable_symbol=f"BZH{vs}").first()
        or Order.query.filter_by(order_number=vs).first()
        or Order.query.filter_by(order_number=f"BZH{vs}").first()
    )

    if not order:
        return jsonify({
            "ok": False,
            "reason": "not found",
            "variableSymbol": vs
        }), 404

    was_newly_paid = _finalize_paid_order(order)
    return jsonify({
        "ok": True,
        "reason": "marked paid" if was_newly_paid else "already paid; Google Sheets export queued",
        "order_id": order.id,
        "order_number": order.order_number
    }), 200


@shop_bp.route('/api/order-status/<order_number>')
def order_status(order_number):
    order = Order.query.filter_by(order_number=order_number).first_or_404()

    is_paid = (
        order.payment_status == 'paid'
        or order.status == 'Zaplaceno'
        or bool(order.paid_at)
    )

    return {
        "paid": is_paid,
        "order_number": order.order_number,
        "value": float(order.total_price or 0),
        "currency": "CZK"
    }

@shop_bp.route('/blog')
def blog():
    generated_posts = BlogPost.query.filter_by(status='published').order_by(BlogPost.published_at.desc(), BlogPost.created_at.desc()).all()
    return render_template('blog.html', generated_posts=generated_posts)

    
@shop_bp.route('/blog/jak-vybrat-tenisky')
def blog_jak_vybrat():
    return render_template('blog/jak-vybrat-tenisky.html')


@shop_bp.route('/blog/nejlepsi-tenisky-kazdodenni')
def blog1():
    return render_template('blog/nejlepsi-tenisky-kazdodenni.html')


@shop_bp.route('/blog/jak-vybrat-panske-tenisky')
def blog2():
    return render_template('blog/jak-vybrat-panske-tenisky.html')


@shop_bp.route('/blog/jak-vybrat-damske-tenisky')
def blog3():
    return render_template('blog/jak-vybrat-damske-tenisky.html')


@shop_bp.route('/blog/bile-tenisky-jak-nosit')
def blog4():
    return render_template('blog/bile-tenisky-jak-nosit.html')


@shop_bp.route('/blog/levne-tenisky-do-500')
def blog5():
    return render_template('blog/levne-tenisky-do-500.html')


@shop_bp.route('/blog/trendy-tenisky-2026')
def blog6():
    return render_template('blog/trendy-tenisky-2026.html')


@shop_bp.route('/blog/sportovni-vs-volnocasove')
def blog7():
    return render_template('blog/sportovni-vs-volnocasove.html')


@shop_bp.route('/blog/jak-se-starat-o-tenisky')
def blog8():
    return render_template('blog/jak-se-starat-o-tenisky.html')


@shop_bp.route('/blog/nejlepsi-tenisky-leto')
def blog9():
    return render_template('blog/nejlepsi-tenisky-leto.html')


@shop_bp.route('/blog/jak-vybrat-velikost-tenisek')
def blog10():
    return render_template('blog/jak-vybrat-velikost-tenisek.html')
    
@shop_bp.route('/blog/<slug>')
def blog_dynamic(slug):
    post = BlogPost.query.filter_by(slug=slug, status='published').first_or_404()
    from .seo_generator import products_for_blog_post, visible_related_categories
    related_products = products_for_blog_post(post, limit=8)
    related_categories = visible_related_categories(limit=8)
    return render_template('blog_detail.html', post=post, related_products=related_products, related_categories=related_categories)



@shop_bp.route('/obchodni-podminky')
def terms():
    return render_template('legal/terms.html')


@shop_bp.route('/ochrana-udaju')
def privacy():
    return render_template('legal/privacy.html')


@shop_bp.route('/reklamace')
def complaints():
    return render_template('legal/complaints.html')


@shop_bp.route('/cookies')
def cookies():
    return render_template('legal/cookies.html')


def _public_product_collection(listing_type):
    is_stock = listing_type == 'stock'
    search = (request.args.get('q') or request.args.get('search') or '').strip()
    size = (request.args.get('size') or '').strip()
    brand = _clean_brand(request.args.get('brand', ''))
    sort = request.args.get('sort', 'newest')
    category_slug = (request.args.get('category') or '').strip()
    gender = (request.args.get('gender') or '').strip()

    if is_stock:
        product_query = Product.query.filter(
            Product.show_stock.is_(True),
            Product.store_active.is_(True),
        )
        listed_for_stock = product_query.all()
        for listed_product in listed_for_stock:
            sync_product_store_stock(listed_product, default_stock=1)
        if listed_for_stock:
            db.session.commit()
    else:
        product_query = Product.query.filter(
            Product.active.is_(True),
            Product.show_ordered.is_(True),
        )

    if search:
        search_terms = [
            Product.name.ilike(f'%{search}%'),
            Product.brand.ilike(f'%{search}%'),
            Product.short_description.ilike(f'%{search}%'),
            Product.description.ilike(f'%{search}%'),
            Product.seo_keywords.ilike(f'%{search}%'),
        ]
        if is_stock:
            search_terms.extend([
                Product.store_name.ilike(f'%{search}%'),
                Product.store_brand.ilike(f'%{search}%'),
                Product.store_short_description.ilike(f'%{search}%'),
                Product.store_description.ilike(f'%{search}%'),
                Product.store_seo_keywords.ilike(f'%{search}%'),
            ])
        product_query = product_query.filter(db.or_(*search_terms))

    if brand and not _blocked_brand(brand):
        if is_stock:
            effective_brand = db.func.coalesce(db.func.nullif(Product.store_brand, ''), Product.brand)
            product_query = product_query.filter(db.func.lower(db.func.trim(effective_brand)) == brand.casefold())
        else:
            product_query = product_query.filter(db.func.lower(db.func.trim(Product.brand)) == brand.casefold())

    if category_slug:
        category = Category.query.filter_by(slug=category_slug).first()
        if category:
            if is_stock:
                product_query = product_query.filter(db.or_(
                    Product.store_category_id == category.id,
                    db.and_(Product.store_category_id.is_(None), db.or_(Product.category_id == category.id, Product.categories.any(Category.id == category.id)))
                ))
            else:
                product_query = product_query.filter(db.or_(Product.category_id == category.id, Product.categories.any(Category.id == category.id)))
    if gender:
        if is_stock:
            effective_gender = db.func.coalesce(db.func.nullif(Product.store_gender, ''), Product.gender)
            product_query = product_query.filter(effective_gender.like(f'%{gender}%'))
        else:
            product_query = product_query.filter(Product.gender.like(f'%{gender}%'))
    if size:
        if is_stock:
            product_query = product_query.filter(Product.store_stock_items.any(db.and_(StoreStockItem.active.is_(True), StoreStockItem.size == size)))
        else:
            product_query = product_query.join(ProductSize).filter(ProductSize.size == size)

    if sort == 'price_asc':
        effective_price = db.func.coalesce(Product.store_price, Product.price) if is_stock else Product.price
        product_query = product_query.order_by(effective_price.asc())
    elif sort == 'price_desc':
        effective_price = db.func.coalesce(Product.store_price, Product.price) if is_stock else Product.price
        product_query = product_query.order_by(effective_price.desc())
    elif is_stock:
        product_query = product_query.order_by(Product.store_featured.desc(), Product.created_at.desc())
    else:
        product_query = product_query.order_by(Product.created_at.desc())

    products = product_query.all()
    if is_stock:
        products = [store_product_view(product) for product in products]

    manual_query = PublicProductListing.query.filter_by(active=True, listing_type=listing_type)
    if search:
        manual_query = manual_query.filter(
            db.or_(
                PublicProductListing.name.ilike(f'%{search}%'),
                PublicProductListing.brand.ilike(f'%{search}%'),
                PublicProductListing.note.ilike(f'%{search}%'),
            )
        )
    if brand and not _blocked_brand(brand):
        manual_query = manual_query.filter(db.func.lower(db.func.trim(PublicProductListing.brand)) == brand.casefold())
    if size:
        manual_query = manual_query.filter(PublicProductListing.size.ilike(f'%{size}%'))
    manual_items = manual_query.order_by(PublicProductListing.created_at.desc(), PublicProductListing.name.asc()).all()

    store_items = []
    if is_stock:
        store_query = StoreStockItem.query.filter_by(active=True, product_id=None)
        if search:
            store_query = store_query.filter(
                db.or_(
                    StoreStockItem.name.ilike(f'%{search}%'),
                    StoreStockItem.brand.ilike(f'%{search}%'),
                    StoreStockItem.note.ilike(f'%{search}%'),
                )
            )
        if brand and not _blocked_brand(brand):
            store_query = store_query.filter(db.func.lower(db.func.trim(StoreStockItem.brand)) == brand.casefold())
        if size:
            store_query = store_query.filter(StoreStockItem.size == size)
        store_items = [item for item in store_query.order_by(StoreStockItem.created_at.desc(), StoreStockItem.name.asc()).all() if item.available_quantity > 0]

    brand_values = set()
    size_values = set()
    if is_stock:
        base_products = Product.query.filter(Product.show_stock.is_(True), Product.store_active.is_(True)).all()
    else:
        base_products = Product.query.filter(Product.active.is_(True), Product.show_ordered.is_(True)).all()
    for product in base_products:
        clean_brand = _clean_brand((product.store_brand or product.brand) if is_stock else product.brand)
        if clean_brand and not _blocked_brand(clean_brand):
            brand_values.add(clean_brand)
        if is_stock:
            for row in StoreStockItem.query.filter_by(product_id=product.id, active=True).all():
                if row.size:
                    size_values.add(str(row.size))
        else:
            for row in getattr(product, 'sizes', []) or []:
                if row.size:
                    size_values.add(str(row.size))

    for item in PublicProductListing.query.filter_by(active=True, listing_type=listing_type).all():
        clean_brand = _clean_brand(item.brand)
        if clean_brand and not _blocked_brand(clean_brand):
            brand_values.add(clean_brand)
        for value in str(item.size or '').replace(';', ',').split(','):
            value = value.strip()
            if value:
                size_values.add(value)

    if is_stock:
        for item in StoreStockItem.query.filter_by(active=True).all():
            clean_brand = _clean_brand(item.display_brand)
            if clean_brand and not _blocked_brand(clean_brand):
                brand_values.add(clean_brand)
            if item.size:
                size_values.add(str(item.size))

    categories = _visible_shop_categories()
    title = 'Sklad' if is_stock else 'Objednáno'
    subtitle = (
        'Prohlédněte si produkty, které máme aktuálně skladem. Velikost a dostupný počet kusů vyberete v detailu produktu.'
        if is_stock
        else 'Produkty, které jsou objednané a brzy dorazí do skladu, zarezervujte si je ještě dnes'
    )
    endpoint = 'shop.store_stock' if is_stock else 'shop.ordered_products'
    public_url = url_for(endpoint, _external=True)
    reservation_data = {
        'product': {str(product.id): _product_reservation_options(product) for product in products},
        'manual': {str(item.id): _manual_reservation_options(item) for item in manual_items},
        'store': {str(item.id): _store_item_reservation_options(item) for item in store_items},
    }
    store_groups = []
    product_stock_items = {}
    if is_stock:
        for listed_product in products:
            rows = StoreStockItem.query.filter_by(product_id=listed_product.id, active=True).all()
            rows.sort(key=lambda row: (row.available_quantity <= 0, _size_sort_key(row.size)))
            product_stock_items[str(listed_product.id)] = rows

    return render_template(
        'shop/public_product_collection.html',
        listing_type=listing_type,
        page_title=title,
        page_subtitle=subtitle,
        products=products,
        manual_items=manual_items,
        store_items=store_items,
        brands=sorted(brand_values, key=lambda value: value.casefold()),
        sizes=sorted(size_values, key=lambda value: (len(str(value)), str(value))),
        search=search,
        selected_brand=brand,
        selected_size=size,
        selected_sort=sort,
        endpoint=endpoint,
        public_url=public_url,
        reservation_data=reservation_data,
        store_groups=store_groups,
        product_stock_items=product_stock_items,
        categories=categories,
        selected_category=category_slug,
        selected_gender=gender,
    )


@shop_bp.route('/objednano')
def ordered_products():
    return _public_product_collection('ordered')


@shop_bp.route('/sklad')
def store_stock():
    return _public_product_collection('stock')


@shop_bp.route('/sklad/koupit-produkt/<int:product_id>', methods=['POST'])
def store_stock_product_add_to_cart(product_id):
    product = Product.query.filter_by(id=product_id, show_stock=True, store_active=True).first_or_404()
    size = (request.form.get('size') or '').strip()
    try:
        quantity = max(1, min(20, int(request.form.get('quantity', 1) or 1)))
    except (TypeError, ValueError):
        quantity = 1
    stock_item = StoreStockItem.query.filter_by(product_id=product.id, size=size, active=True).first()
    if not stock_item or stock_item.available_quantity < quantity:
        flash('Vybraná velikost není skladem v požadovaném množství.', 'warning')
        return redirect(url_for('shop.store_stock'))
    cart = get_cart()
    key = f'storestock:{stock_item.id}'
    already = int((cart.get(key) or {}).get('quantity', 0) or 0)
    if stock_item.available_quantity < already + quantity:
        flash(f'Ve velikosti {size} už není požadovaný počet kusů skladem.', 'warning')
        return redirect(url_for('shop.store_stock'))
    if key in cart:
        cart[key]['quantity'] = already + quantity
    else:
        cart[key] = {
            'product_id': product.id,
            'size': size,
            'color': '',
            'quantity': quantity,
            'store_stock_item_id': stock_item.id,
        }
    session['meta_add_to_cart'] = _meta_product_payload(store_product_view(product), quantity=quantity)
    session['cart'] = cart
    session.modified = True
    flash(f'{stock_item.name}, vel. {size}, bylo přidáno do košíku.', 'success')
    return redirect(url_for('shop.cart'))


@shop_bp.route('/sklad/koupit/<int:item_id>', methods=['POST'])
def store_stock_add_to_cart(item_id):
    """Přidá konkrétní velikost ze skladu prodejny do běžného košíku."""
    stock_item = StoreStockItem.query.filter_by(id=item_id, active=True).first_or_404()
    if not stock_item.product or not stock_item.product.active:
        flash('Tuto skladovou položku nelze objednat přes e-shop. Kontaktujte nás prosím.', 'warning')
        return redirect(url_for('shop.store_stock'))

    try:
        quantity = int(request.form.get('quantity', 1) or 1)
    except (TypeError, ValueError):
        quantity = 1
    quantity = max(1, min(20, quantity))

    cart = get_cart()
    key = f'storestock:{stock_item.id}'
    already_in_cart = int((cart.get(key) or {}).get('quantity', 0) or 0)
    if stock_item.available_quantity < already_in_cart + quantity:
        flash(f'Ve velikosti {stock_item.size} už není požadovaný počet kusů skladem.', 'warning')
        return redirect(url_for('shop.store_stock'))

    if key in cart:
        cart[key]['quantity'] = already_in_cart + quantity
    else:
        cart[key] = {
            'product_id': stock_item.product_id,
            'size': stock_item.size,
            'color': '',
            'quantity': quantity,
            'store_stock_item_id': stock_item.id,
        }
    session['cart'] = cart
    session.modified = True
    flash(f'{stock_item.display_name}, vel. {stock_item.size}, bylo přidáno do košíku.', 'success')
    return redirect(url_for('shop.cart'))


@shop_bp.route('/rezervace/<listing_type>/<item_type>/<int:item_id>', methods=['POST'])
def public_reserve(listing_type, item_type, item_id):
    if listing_type not in {'ordered', 'stock'}:
        abort(404)

    size = (request.form.get('size') or '').strip() or 'Dle dostupnosti'
    color = (request.form.get('color') or '').strip() or 'Dle dostupnosti'
    email = (request.form.get('email') or '').strip()
    phone = (request.form.get('phone') or '').strip()
    customer_name = (request.form.get('customer_name') or '').strip()

    if not _valid_public_reservation_email(email):
        flash('Zadejte platný e-mail pro potvrzení rezervace.', 'warning')
        return _public_collection_redirect(listing_type)

    if len(phone) < 6:
        flash('Zadejte platný telefon, abychom vás mohli kontaktovat.', 'warning')
        return _public_collection_redirect(listing_type)

    if item_type == 'store':
        if listing_type != 'stock':
            abort(404)
        item = StoreStockItem.query.filter_by(id=item_id, active=True).first_or_404()
        if item.available_quantity < 1:
            flash('Tato velikost už není na prodejně volná k rezervaci.', 'warning')
            return _public_collection_redirect(listing_type)

        reservation = StoreReservation(
            store_item_id=item.id,
            customer_name=customer_name,
            email=email,
            phone=phone,
            quantity=1,
            status='aktivní',
            note=f'Barva: {color}',
            reserved_until=datetime.utcnow() + timedelta(days=3),
        )
        db.session.add(reservation)
        db.session.commit()

        try:
            _send_public_reservation_email(
                listing_type='stock',
                product_name=item.display_name,
                brand=item.display_brand or 'BotyZaHubičku',
                size=item.size,
                color=color,
                email=email,
                phone=phone,
                customer_name=customer_name,
                source_label='/sklad — sklad prodejny',
            )
        except Exception as exc:
            current_app.logger.warning('Nepodařilo se odeslat e-mail o rezervaci: %s', exc)

        flash('Rezervace byla vytvořena. Produkt držíme 3 dny a kontaktujeme vás přes telefon nebo e-mail.', 'success')
        return _public_collection_redirect(listing_type)

    if item_type == 'product':
        product_query = Product.query.filter_by(id=item_id, active=True)
        product_query = product_query.filter(Product.show_stock.is_(True) if listing_type == 'stock' else Product.show_ordered.is_(True))
        product = product_query.first_or_404()
        product_name = product.name
        brand = product.brand or 'BotyZaHubičku'
    elif item_type == 'manual':
        item = PublicProductListing.query.filter_by(id=item_id, active=True, listing_type=listing_type).first_or_404()
        product_name = item.display_name
        brand = item.display_brand
    else:
        abort(404)

    reservation = PublicProductReservation(
        listing_type=listing_type,
        item_type=item_type,
        item_id=item_id,
        product_name=product_name,
        brand=brand,
        size=size,
        color=color,
        email=email,
        phone=phone,
        customer_name=customer_name,
        status='nová',
    )
    db.session.add(reservation)
    db.session.commit()

    try:
        _send_public_reservation_email(
            listing_type=listing_type,
            product_name=product_name,
            brand=brand,
            size=size,
            color=color,
            email=email,
            phone=phone,
            customer_name=customer_name,
            source_label=f'/{"sklad" if listing_type == "stock" else "objednano"} — {item_type}',
        )
    except Exception as exc:
        current_app.logger.warning('Nepodařilo se odeslat e-mail o rezervaci: %s', exc)

    flash('Rezervace byla vytvořena. Ozveme se vám přes telefon nebo e-mail.', 'success')
    return _public_collection_redirect(listing_type)


@shop_bp.route('/sklad/rezervace/<int:item_id>', methods=['POST'])
def store_reserve(item_id):
    item = StoreStockItem.query.filter_by(id=item_id, active=True).first_or_404()
    customer_name = (request.form.get('customer_name') or '').strip()
    email = (request.form.get('email') or '').strip()
    phone = (request.form.get('phone') or '').strip()
    note = (request.form.get('note') or '').strip()
    quantity = 1

    if '@' not in email or '.' not in email.split('@')[-1]:
        flash('Zadejte platný e-mail pro potvrzení rezervace.', 'warning')
        return redirect(url_for('shop.store_stock'))

    if len(phone) < 6:
        flash('Zadejte platný telefon, abychom vás mohli kontaktovat.', 'warning')
        return redirect(url_for('shop.store_stock'))

    if item.available_quantity < quantity:
        flash('Tato velikost už není na prodejně volná k rezervaci.', 'warning')
        return redirect(url_for('shop.store_stock'))

    reservation = StoreReservation(
        store_item_id=item.id,
        customer_name=customer_name,
        email=email,
        phone=phone,
        quantity=quantity,
        status='aktivní',
        note=note,
        reserved_until=datetime.utcnow() + timedelta(days=3),
    )
    db.session.add(reservation)
    db.session.commit()

    admin_email = setting('contact_email', '')
    if admin_email:
        try:
            send_email(
                subject=f'Nová rezervace na prodejně: {item.display_name} vel. {item.size}',
                to_email=admin_email,
                html_body=(
                    f'<h2>Nová rezervace /sklad</h2>'
                    f'<p><strong>Produkt:</strong> {item.display_name}<br>'
                    f'<strong>Velikost:</strong> {item.size}<br>'
                    f'<strong>Jméno:</strong> {customer_name or "—"}<br>'
                    f'<strong>E-mail:</strong> {email}<br>'
                    f'<strong>Telefon:</strong> {phone}<br>'
                    f'<strong>Platnost:</strong> 3 dny</p>'
                    f'<p>{note}</p>'
                ),
            )
        except Exception as exc:
            current_app.logger.warning('Nepodařilo se odeslat e-mail o rezervaci: %s', exc)

    flash('Rezervace byla vytvořena. Zboží držíme 3 dny a kontaktujeme vás přes telefon nebo e-mail.', 'success')
    return redirect(url_for('shop.store_stock'))

def cart_detail():
    items = []
    subtotal = 0
    cart = get_cart()
    for key, item in cart.items():
        product = Product.query.get(item['product_id'])
        if not product:
            continue
        stock_item = StoreStockItem.query.get(item.get('store_stock_item_id')) if item.get('store_stock_item_id') else None
        unit_price = float(stock_item.display_price if stock_item else product.price or 0)
        line_total = unit_price * item['quantity']
        subtotal += line_total
        display_product = store_product_view(product) if stock_item else product
        items.append({'key': key, 'product': display_product, 'size': item['size'], 'quantity': item['quantity'], 'unit_price': unit_price, 'line_total': line_total, 'store_stock_item_id': stock_item.id if stock_item else None})
    shipping = shipping_price_for_subtotal(subtotal)
    coupon_info = session.get('coupon', {})
    discount_amount = 0

    if coupon_info.get('code'):

        # 🔥 TVŮJ SECRET KÓD (CHCITOZA)
        if coupon_info.get('type') == 'fixed_final_price':
            target_price = int(coupon_info.get('target_price', subtotal))
            discount_amount = max(0, subtotal - target_price)
            total = max(0, min(subtotal, target_price) + shipping)

        # 🧾 klasický % kód
        else:
            discount_amount = round(subtotal * (float(coupon_info.get('discount_percent_client', 0)) / 100), 2)
            total = max(0, subtotal - discount_amount + shipping)

    else:
        total = subtotal + shipping
    return items, subtotal, shipping, discount_amount, total


def create_qr_for_order(order):
    account = setting('bank_account', '2301234567/2010')
    payload = (
        f'SPD*1.0*ACC:{account}*AM:{order.total_price:.2f}*CC:CZK*X-VS:{order.order_number[-8:]}*'
        f'MSG:Objednavka {order.order_number}*RN:{setting("site_name", "BotyZaHubičku")}'
    )
    qr = qrcode.QRCode(box_size=10, border=2)
    qr.add_data(payload)
    qr.make(fit=True)
    image = qr.make_image(fill_color='black', back_color='white')
    filename = f'qr_{order.order_number}.png'
    filepath = os.path.join(current_app.config['QR_FOLDER'], filename)
    image.save(filepath)
    order.qr_payload = payload
    order.qr_image = 'qr/' + filename


@shop_bp.route('/')
def index():
    featured = Product.query.filter_by(active=True, featured=True).limit(8).all()
    newest = Product.query.filter_by(active=True).order_by(Product.created_at.desc()).limit(12).all()
    categories = _visible_shop_categories()
    coupons = Coupon.query.filter_by(active=True).order_by(Coupon.created_at.desc()).limit(3).all()
    return render_template('shop/index.html', featured=featured, newest=newest, categories=categories, coupons=coupons)


@shop_bp.route('/produkty')
def products():
    q = Product.query.filter_by(active=True)

    category_slug = request.args.get('category', '')
    brand = _clean_brand(request.args.get('brand', ''))
    if _blocked_brand(brand):
        brand = ''
    size = request.args.get('size', '')
    sort = request.args.get('sort', 'newest')
    search = request.args.get('search', '').strip()
    gender = request.args.get('gender', '')

    page_title = 'Všechny boty'

    if category_slug:
        category = Category.query.filter_by(slug=category_slug).first()
        alias_data = CATEGORY_FILTER_ALIASES.get(category_slug, {})
        alias_slugs = set(alias_data.get('slugs', [])) | {category_slug}
        alias_names = set(alias_data.get('names', []))

        category_matches = Category.query.filter(
            db.or_(
                Category.slug.in_(alias_slugs),
                Category.name.in_(alias_names),
            )
        ).all()

        if category:
            page_title = category.name
        elif category_matches:
            page_title = category_matches[0].name

        category_ids = [cat.id for cat in category_matches]
        if category and category.id not in category_ids:
            category_ids.append(category.id)

        if category_ids:
            q = q.filter(
                db.or_(
                    Product.category_id.in_(category_ids),
                    Product.categories.any(Category.id.in_(category_ids)),
                )
            )

    if gender:
        q = q.filter(Product.gender.like(f'%{gender}%'))

    if brand:
        q = q.filter(db.func.lower(db.func.trim(Product.brand)) == brand.casefold())

    if search:
        q = q.filter(
            db.or_(
                Product.name.ilike(f'%{search}%'),
                Product.short_description.ilike(f'%{search}%'),
                Product.description.ilike(f'%{search}%'),
                Product.seo_keywords.ilike(f'%{search}%'),
            )
        )

    if size:
        q = q.join(ProductSize).filter(ProductSize.size == size, ProductSize.stock > 0)

    if sort == 'price_asc':
        q = q.order_by(Product.price.asc())
    elif sort == 'price_desc':
        q = q.order_by(Product.price.desc())
    else:
        q = q.order_by(Product.created_at.desc())

    # Strankovani: sablona shop/products.html pouziva promenou `pagination`.
    # Omezime pocet nactenych produktu a zaroven predame metadata pro navigaci.
    page = request.args.get('page', 1, type=int) or 1
    page = max(page, 1)
    pagination = q.paginate(page=page, per_page=12, error_out=False)
    products = pagination.items
    brands = _product_filter_brands()
    sizes = ['36', '37', '38', '39', '40', '41', '42', '43', '44', '45', '46', '47']
    categories = _visible_shop_categories()

    return render_template(
        'shop/products.html',
        products=products,
        pagination=pagination,
        brands=brands,
        sizes=sizes,
        categories=categories,
        page_title=page_title,
        active_category=category_slug,
        meta_search={
            'search_string': search,
            'content_category': page_title,
            'currency': META_CURRENCY,
        } if search else None
    )


@shop_bp.route('/sklad/<slug>', methods=['GET', 'POST'], endpoint='store_product_detail')
@shop_bp.route('/produkt/<slug>', methods=['GET', 'POST'])
def product_detail(slug):
    # The /sklad detail is a distinct public URL but reuses the shared detail
    # template and cart flow with the independent StoreStockItem inventory.
    requested_from_stock = request.path.startswith('/sklad/') or request.args.get('from') == 'sklad'
    if requested_from_stock:
        product = Product.query.filter_by(slug=slug, show_stock=True, store_active=True).first_or_404()
    else:
        product = Product.query.filter_by(slug=slug, active=True).first_or_404()
    from_stock = requested_from_stock and bool(product.show_stock and product.store_active)
    store_stock_items = []
    if from_stock:
        sync_product_store_stock(product, default_stock=1)
        db.session.commit()
        store_stock_items = StoreStockItem.query.filter_by(product_id=product.id, active=True).all()
        store_stock_items.sort(key=lambda row: (row.available_quantity <= 0, _size_sort_key(row.size)))

    if from_stock:
        related_query = Product.query.filter(
            Product.id != product.id,
            Product.show_stock.is_(True),
            Product.store_active.is_(True),
        )
        if product.store_category_id:
            related_query = related_query.filter(db.or_(
                Product.store_category_id == product.store_category_id,
                db.and_(Product.store_category_id.is_(None), Product.category_id == product.store_category_id),
            ))
        else:
            related_query = related_query.filter(Product.category_id == product.category_id)
        related = related_query.order_by(Product.store_featured.desc(), Product.created_at.desc()).limit(4).all()
    else:
        related = Product.query.filter(
            Product.category_id == product.category_id,
            Product.id != product.id,
            Product.active.is_(True),
            Product.show_ordered.is_(True),
        ).order_by(Product.created_at.desc()).limit(4).all()
    if request.method == 'POST':
        size = (request.form.get('size') or '').strip()
        color = request.form.get('color', '').strip()
        try:
            quantity = max(1, min(20, int(request.form.get('quantity', 1) or 1)))
        except (TypeError, ValueError):
            quantity = 1

        cart = get_cart()
        if from_stock:
            stock_item = StoreStockItem.query.filter_by(product_id=product.id, size=size, active=True).first()
            key = f'storestock:{stock_item.id}' if stock_item else ''
            already = int((cart.get(key) or {}).get('quantity', 0) or 0) if key else 0
            if not stock_item or stock_item.available_quantity < already + quantity:
                flash('Vybraná velikost není skladem v požadovaném množství.', 'warning')
                return redirect(url_for('shop.store_product_detail', slug=slug))
            if key in cart:
                cart[key]['quantity'] = already + quantity
            else:
                cart[key] = {
                    'product_id': product.id,
                    'size': size,
                    'color': color,
                    'quantity': quantity,
                    'store_stock_item_id': stock_item.id,
                }
        else:
            size_row = ProductSize.query.filter_by(product_id=product.id, size=size).first()
            if not size_row or size_row.stock < quantity:
                flash('Vybraná velikost není skladem v požadovaném množství.', 'warning')
                return redirect(url_for('shop.product_detail', slug=slug))
            key = f'{product.id}:{size}:{color}'
            if key in cart:
                cart[key]['quantity'] += quantity
            else:
                cart[key] = {
                    'product_id': product.id,
                    'size': size,
                    'color': color,
                    'quantity': quantity
                }

        session['meta_add_to_cart'] = _meta_product_payload(store_product_view(product) if from_stock else product, quantity=quantity)
        session.modified = True
        flash('Produkt byl přidán do košíku.', 'success')
        return redirect(url_for('shop.cart'))
    return render_template(
        'shop/product_detail.html',
        product=store_product_view(product) if from_stock else product,
        related=[store_product_view(row) for row in related] if from_stock else related,
        from_stock=from_stock,
        store_stock_items=store_stock_items,
    )


@shop_bp.route('/cart')
def cart():
    items, subtotal, shipping, discount_amount, total = cart_detail()
    meta_add_to_cart = session.pop('meta_add_to_cart', None)
    return render_template(
        'shop/cart.html',
        items=items,
        subtotal=subtotal,
        shipping=shipping,
        discount_amount=discount_amount,
        total=total,
        meta_add_to_cart=meta_add_to_cart,
        shipping_threshold=SHIPPING_FREE_THRESHOLD,
        shipping_label=shipping_label(shipping),
    )



@shop_bp.route('/api/cart-lead', methods=['POST'])
def cart_lead_api():
    data = request.get_json(silent=True) or request.form
    email = (data.get('email') or '').strip()
    name = (data.get('name') or data.get('customer_name') or '').strip()
    phone = (data.get('phone') or '').strip()
    lead = capture_cart_lead(email=email, name=name, phone=phone, session_id=request.cookies.get(current_app.config.get('SESSION_COOKIE_NAME', 'session'), ''))
    if not lead:
        return jsonify({'ok': False, 'reason': 'missing_email_or_empty_cart'}), 400
    db.session.commit()
    return jsonify({'ok': True, 'email': lead.email, 'items': lead.item_count})


@shop_bp.route('/cart/update', methods=['POST'])
def cart_update():
    key = request.form.get('key')
    try:
        quantity = max(1, min(20, int(request.form.get('quantity', 1) or 1)))
    except (TypeError, ValueError):
        quantity = 1
    cart = get_cart()
    if key in cart:
        item = cart[key]
        stock_item_id = item.get('store_stock_item_id')
        if stock_item_id:
            stock_item = StoreStockItem.query.filter_by(id=stock_item_id, active=True).first()
            if not stock_item or stock_item.available_quantity < quantity:
                flash('Požadovaný počet kusů už není skladem.', 'warning')
                return redirect(url_for('shop.cart'))
        else:
            size_row = ProductSize.query.filter_by(product_id=item.get('product_id'), size=item.get('size')).first()
            if not size_row or size_row.stock < quantity:
                flash('Požadovaný počet kusů už není skladem.', 'warning')
                return redirect(url_for('shop.cart'))
        cart[key]['quantity'] = quantity
        session.modified = True
        flash('Košík byl aktualizován.', 'success')
    return redirect(url_for('shop.cart'))


@shop_bp.route('/cart/remove/<key>')
def cart_remove(key):
    cart = get_cart()
    if key in cart:
        del cart[key]
        session.modified = True
        flash('Položka byla odebrána.', 'info')
    return redirect(url_for('shop.cart'))


@shop_bp.route('/cart/coupon', methods=['POST'])
def apply_coupon():
    code = request.form.get('coupon_code', '').strip().upper()

    if code.startswith('CHCITOZA'):
        target_price_text = code.replace('CHCITOZA', '').strip()

        if not target_price_text.isdigit():
            flash('Neplatný slevový kód.', 'danger')
            return redirect(url_for('shop.cart'))

        target_price = int(target_price_text)

        if target_price < 1:
            flash('Neplatná částka.', 'danger')
            return redirect(url_for('shop.cart'))

        session['coupon'] = {
            'code': code,
            'type': 'fixed_final_price',
            'target_price': target_price,
            'discount_percent_client': 0,
            'commission_percent_partner': 0,
            'affiliate_partner_id': '',
            'affiliate_partner_name': '',
            'split_text': f'SLEVA na cenu {target_price} Kč',
        }

        session.modified = True
        flash(f'Kód {code} byl použit.', 'success')
        return redirect(url_for('shop.cart'))

    coupon = Coupon.query.filter_by(code=code, active=True).first()

    if not coupon:
        flash('Slevový nebo affiliate kód nebyl nalezen.', 'danger')
        return redirect(url_for('shop.cart'))

    if coupon.max_uses and coupon.uses_count >= coupon.max_uses:
        flash('Tento kód už není aktivní.', 'warning')
        return redirect(url_for('shop.cart'))

    session['coupon'] = {
        'code': coupon.code,
        'type': 'percent',
        'discount_percent_client': coupon.discount_percent_client,
        'commission_percent_partner': coupon.commission_percent_partner,
        'affiliate_partner_id': coupon.affiliate_partner_id or '',
        'affiliate_partner_name': coupon.affiliate_partner.name if coupon.affiliate_partner else '',
        'split_text': coupon.display_split,
    }

    session.modified = True
    flash(f'Kód {coupon.code} byl použit.', 'success')
    return redirect(url_for('shop.cart'))


@shop_bp.route('/cart/coupon/remove')
def remove_coupon():
    session.pop('coupon', None)
    flash('Kód byl odebrán.', 'info')
    return redirect(url_for('shop.cart'))


@shop_bp.route('/checkout', methods=['GET', 'POST'])
def checkout():
    # Payment mode is rendered on this same checkout page. The Payment Element
    # appears in a compact modal; the customer never visits a separate Stripe page.
    payment_order_number = (request.args.get('payment') or '').strip()
    if request.method == 'GET' and payment_order_number:
        order = Order.query.filter_by(order_number=payment_order_number).first_or_404()
        if not str(order.payment_method or '').lower().startswith('stripe'):
            abort(404)
        if order.payment_status == 'paid' or order.status == 'Zaplaceno':
            return redirect(url_for('shop.order_success', order_number=order.order_number))
        if not _stripe_checkout_configured():
            flash('Online platba kartou momentálně není dostupná. Kontaktujte nás prosím.', 'warning')
            return redirect(url_for('shop.order_success', order_number=order.order_number))

        try:
            payment_intent = _get_or_create_stripe_payment_intent(order)
            if getattr(payment_intent, 'status', '') == 'succeeded':
                return redirect(url_for('shop.order_success', order_number=order.order_number))
            if not getattr(payment_intent, 'client_secret', None):
                raise RuntimeError('Stripe did not return a PaymentIntent client secret')
            db.session.commit()
        except Exception:
            db.session.rollback()
            current_app.logger.exception(
                'Could not load Stripe Payment Element for order %s', order.order_number
            )
            flash('Platební formulář se nepodařilo načíst. Zkuste to prosím znovu.', 'danger')
            return redirect(url_for('shop.order_success', order_number=order.order_number))

        return render_template(
            'shop/checkout.html',
            items=[],
            subtotal=order.subtotal,
            shipping=order.shipping_price,
            discount_amount=order.discount_amount or 0,
            total=order.total_price,
            coupon_info={},
            bank_account=setting('bank_account', ''),
            bank_iban=setting('bank_iban', ''),
            meta_checkout=None,
            shipping_threshold=SHIPPING_FREE_THRESHOLD,
            shipping_label=shipping_label(order.shipping_price),
            shipping_method_label=order.shipping_method,
            store_stock_order=bool(order.pickup_point_id or order.pickup_point_carrier_point_id or 'Zásilkovna' in (order.shipping_method or '')),
            stripe_enabled=True,
            checkout_order=order,
            stripe_payment_client_secret=payment_intent.client_secret,
            stripe_publishable_key=(os.environ.get('STRIPE_PUBLISHABLE_KEY') or '').strip(),
            stripe_success_url=url_for('shop.order_success', order_number=order.order_number, _external=True),
            packeta_api_key=_packeta_api_key(),
        )

    items, subtotal, shipping, discount_amount, total = cart_detail()
    if not items:
        flash('Košík je prázdný.', 'warning')
        return redirect(url_for('shop.products'))

    coupon_info = session.get('coupon', {})
    has_store_stock_items = any(item.get('store_stock_item_id') for item in items)
    has_ordered_items = any(not item.get('store_stock_item_id') for item in items)

    # One order record currently stores a single delivery destination. Do not
    # silently mix an address shipment with a Packeta pickup-point shipment.
    if has_store_stock_items and has_ordered_items:
        flash('Produkty ze sekcí Skladem a Na objednávku je potřeba objednat odděleně. Dokončete prosím jednu objednávku a poté druhou.', 'warning')
        return redirect(url_for('shop.cart'))

    store_stock_order = has_store_stock_items

    if request.method == 'POST':
        payment_choice = (request.form.get('payment_method') or 'qr').strip().lower()
        if payment_choice not in {'qr', 'stripe'}:
            flash('Vyberte prosím platnou platební metodu.', 'warning')
            return redirect(url_for('shop.checkout'))
        if payment_choice == 'stripe' and not _stripe_checkout_configured():
            flash('Online platba kartou momentálně není dostupná. Zvolte prosím QR platbu.', 'warning')
            return redirect(url_for('shop.checkout'))

        # Delivery is intentionally split by the catalogue the customer bought
        # from: /objednano keeps the original address delivery, while /sklad
        # requires a Packeta pickup point selected before payment.
        packeta_point = None
        if store_stock_order:
            api_key = _packeta_api_key()
            if len(api_key) != 16:
                flash('Výběr Z-BOXu momentálně není dostupný. Zkuste to prosím později nebo nás kontaktujte.', 'danger')
                return redirect(url_for('shop.checkout'))
            shipping_choice = 'packeta'
            try:
                packeta_point = _validate_packeta_pickup_point(request.form.get('packeta_point_json', ''))
            except ValueError as exc:
                flash(str(exc), 'warning')
                return redirect(url_for('shop.checkout'))
        else:
            # Ignore a forged/old Packeta field for ordinary ordered products.
            shipping_choice = 'address'

        affiliate_coupon, stored_coupon_code = _resolve_affiliate_for_order(coupon_info)
        affiliate_partner_name = affiliate_coupon.affiliate_partner.name if affiliate_coupon and affiliate_coupon.affiliate_partner else ''
        affiliate_commission_percent = float(affiliate_coupon.commission_percent_partner or 0) if affiliate_coupon else 0
        order_number = 'BZH' + ''.join(random.choices(string.digits, k=8))
        order = Order(
            order_number=order_number,
            variable_symbol=order_number[-8:],
            customer_name=request.form.get('customer_name', '').strip(),
            email=request.form.get('email', '').strip(),
            phone=request.form.get('phone', '').strip(),
            street=(packeta_point['street'] if packeta_point else request.form.get('street', '').strip()),
            city=(packeta_point['city'] if packeta_point else request.form.get('city', '').strip()),
            postal_code=(packeta_point['zip'] if packeta_point else request.form.get('postal_code', '').strip()),
            shipping_method=(
                'Zásilkovna – výdejní místo / Z-BOX' if store_stock_order else SHIPPING_METHOD_LABEL
            ),
            payment_method=('Stripe – platební karta' if payment_choice == 'stripe' else 'QR kód / bankovní převod'),
            pickup_point_id=(packeta_point['id'] if packeta_point else ''),
            pickup_point_name=(packeta_point['name'] if packeta_point else ''),
            pickup_point_street=(packeta_point['street'] if packeta_point else ''),
            pickup_point_city=(packeta_point['city'] if packeta_point else ''),
            pickup_point_zip=(packeta_point['zip'] if packeta_point else ''),
            pickup_point_country=(packeta_point['country'] if packeta_point else ''),
            pickup_point_group=(packeta_point['group'] if packeta_point else ''),
            pickup_point_type=(packeta_point['type'] if packeta_point else ''),
            pickup_point_carrier_id=(packeta_point['carrier_id'] if packeta_point else ''),
            pickup_point_carrier_point_id=(packeta_point['carrier_point_id'] if packeta_point else ''),
            shipping_price=shipping,
            subtotal=subtotal,
            discount_amount=discount_amount,
            total_price=total,
            note=request.form.get('note', '').strip(),
            user_id=current_user.id if current_user.is_authenticated else None,
            coupon_code=stored_coupon_code,
            affiliate_partner_name=affiliate_partner_name,
            affiliate_commission_amount=round(total * (affiliate_commission_percent / 100), 2),
        )
        if coupon_info.get('code'):
            coupon = Coupon.query.filter_by(code=coupon_info['code']).first()
            if coupon:
                order.coupon_id = coupon.id
                coupon.uses_count += 1
        db.session.add(order)
        db.session.flush()
        if payment_choice == 'qr':
            create_qr_for_order(order)
        cart = get_cart()
        for key, item in cart.items():
            product = Product.query.get(item['product_id'])
            stock_item_id = item.get('store_stock_item_id')
            if stock_item_id:
                stock_item = StoreStockItem.query.filter_by(id=stock_item_id, active=True).with_for_update().first()
                if not stock_item or stock_item.available_quantity < item['quantity']:
                    db.session.rollback()
                    flash(f'Produkt {product.name}, vel. {item["size"]}, už není v požadovaném množství skladem.', 'danger')
                    return redirect(url_for('shop.cart'))
                stock_item.stock = max(0, int(stock_item.stock or 0) - int(item['quantity']))
                # Keep the size active at zero stock so /sklad can show VYPRODÁNO.
                stock_item.active = True
            else:
                size_row = ProductSize.query.filter_by(product_id=product.id, size=item['size']).first()
                if not size_row or size_row.stock < item['quantity']:
                    db.session.rollback()
                    flash(f'Produkt {product.name} už není v požadovaném množství skladem.', 'danger')
                    return redirect(url_for('shop.cart'))
                size_row.stock -= item['quantity']
                product.stock = max(0, product.stock - item['quantity'])
            db.session.add(OrderItem(
                order_id=order.id,
                product_id=product.id,
                product_name=(stock_item.name if stock_item_id and stock_item else product.name),
                size=item['size'],
                quantity=item['quantity'],
                unit_price=(stock_item.display_price if stock_item_id else product.price),
                color=item.get('color', ''),
            ))

        stripe_payment_intent = None
        if payment_choice == 'stripe':
            try:
                stripe_payment_intent = _create_stripe_payment_intent(order)
            except Exception:
                db.session.rollback()
                current_app.logger.exception('Could not create Stripe PaymentIntent for a new order')
                flash('Platební bránu se nepodařilo otevřít. Zkuste to prosím znovu, případně zvolte QR platbu.', 'danger')
                return redirect(url_for('shop.checkout'))

        capture_cart_lead(order.email, name=order.customer_name, phone=order.phone, session_id=request.cookies.get(current_app.config.get('SESSION_COOKIE_NAME', 'session'), ''))
        upsert_contact_from_order(order)
        db.session.commit()
        session['meta_purchase_order_number'] = order.order_number
        session['cart'] = {}
        session.pop('coupon', None)
        if stripe_payment_intent is not None:
            session['stripe_pending_order'] = order.order_number
            return redirect(url_for('shop.checkout', payment=order.order_number))
        flash(f'Objednávka {order.order_number} byla úspěšně vytvořena.', 'success')
        return redirect(url_for('shop.order_success', order_number=order.order_number))

    return render_template(
        'shop/checkout.html',
        items=items,
        subtotal=subtotal,
        shipping=shipping,
        discount_amount=discount_amount,
        total=total,
        coupon_info=coupon_info,
        bank_account=setting('bank_account', ''),
        bank_iban=setting('bank_iban', ''),
        meta_checkout=_meta_cart_payload(items, total),
        shipping_threshold=SHIPPING_FREE_THRESHOLD,
        shipping_label=shipping_label(shipping),
        shipping_method_label=('Zásilkovna – výdejní místo / Z-BOX' if store_stock_order else SHIPPING_METHOD_LABEL),
        store_stock_order=store_stock_order,
        stripe_enabled=_stripe_checkout_configured(),
        checkout_order=None,
        stripe_payment_client_secret=None,
        stripe_publishable_key=(os.environ.get('STRIPE_PUBLISHABLE_KEY') or '').strip(),
        stripe_success_url=None,
        packeta_api_key=_packeta_api_key(),
    )


@shop_bp.route('/stripe/webhook', methods=['POST'])
def stripe_webhook():
    """Verify Stripe signatures and finalize Checkout Session or PaymentIntent payments."""
    import stripe

    endpoint_secret = (os.environ.get('STRIPE_WEBHOOK_SECRET') or '').strip()
    if not endpoint_secret:
        current_app.logger.error('Stripe webhook secret is not configured')
        return jsonify({'ok': False, 'error': 'webhook not configured'}), 503

    payload = request.get_data(cache=True)
    signature = request.headers.get('Stripe-Signature', '')
    try:
        event = stripe.Webhook.construct_event(payload, signature, endpoint_secret)
    except ValueError:
        return jsonify({'ok': False, 'error': 'invalid payload'}), 400
    except Exception as exc:
        if exc.__class__.__name__ == 'SignatureVerificationError':
            return jsonify({'ok': False, 'error': 'invalid signature'}), 400
        current_app.logger.exception('Unexpected Stripe webhook verification error')
        return jsonify({'ok': False, 'error': 'webhook verification failed'}), 400

    event_type = event.get('type')
    stripe_object = event['data']['object']

    # New inline card form: Payment Element confirms a PaymentIntent.
    if event_type == 'payment_intent.succeeded':
        metadata = stripe_object.get('metadata') or {}
        order_id = metadata.get('order_id')
        try:
            order_id = int(order_id)
        except (TypeError, ValueError):
            current_app.logger.error('Stripe PaymentIntent missing valid order_id: %s', stripe_object.get('id'))
            return jsonify({'ok': False, 'error': 'order metadata missing'}), 400

        order = Order.query.filter_by(id=order_id).first()
        if not order:
            current_app.logger.error('Stripe webhook could not find order id=%s', order_id)
            return jsonify({'ok': False, 'error': 'order not found'}), 404
        if not str(order.payment_method or '').lower().startswith('stripe'):
            current_app.logger.error('Stripe PaymentIntent sent for non-Stripe order %s', order.order_number)
            return jsonify({'ok': False, 'error': 'wrong payment method'}), 400
        if order.stripe_payment_intent_id and stripe_object.get('id') != order.stripe_payment_intent_id:
            current_app.logger.warning('Ignoring outdated Stripe PaymentIntent for order %s', order.order_number)
            return jsonify({'ok': True, 'ignored': 'outdated payment intent'}), 200

        expected_amount = int(round(float(order.total_price or 0) * 100))
        actual_amount = int(stripe_object.get('amount_received') or stripe_object.get('amount') or 0)
        actual_currency = (stripe_object.get('currency') or '').lower()
        if stripe_object.get('status') != 'succeeded' or actual_amount != expected_amount or actual_currency != 'czk':
            current_app.logger.error(
                'Stripe PaymentIntent amount/status mismatch for %s: status=%s amount=%s %s expected=%s czk',
                order.order_number, stripe_object.get('status'), actual_amount, actual_currency, expected_amount
            )
            return jsonify({'ok': False, 'error': 'amount/status mismatch'}), 400

        order.stripe_payment_intent_id = stripe_object.get('id') or order.stripe_payment_intent_id
        db.session.commit()
        _finalize_paid_order(order)
        return jsonify({'ok': True, 'order_number': order.order_number}), 200

    if event_type == 'payment_intent.payment_failed':
        metadata = stripe_object.get('metadata') or {}
        current_app.logger.info(
            'Stripe card payment failed for order %s (PaymentIntent %s)',
            metadata.get('order_number') or metadata.get('order_id'), stripe_object.get('id')
        )
        return jsonify({'ok': True, 'payment_failed': True}), 200

    # Keep support for older Checkout Session payments already created before migration.
    if event_type not in {'checkout.session.completed', 'checkout.session.async_payment_succeeded'}:
        return jsonify({'ok': True, 'ignored': event_type}), 200

    checkout = stripe_object
    if checkout.get('payment_status') != 'paid':
        return jsonify({'ok': True, 'payment_not_complete': True}), 200

    metadata = checkout.get('metadata') or {}
    order_id = metadata.get('order_id') or checkout.get('client_reference_id')
    try:
        order_id = int(order_id)
    except (TypeError, ValueError):
        current_app.logger.error('Stripe session missing valid order_id: %s', checkout.get('id'))
        return jsonify({'ok': False, 'error': 'order metadata missing'}), 400

    order = Order.query.filter_by(id=order_id).first()
    if not order:
        current_app.logger.error('Stripe webhook could not find order id=%s', order_id)
        return jsonify({'ok': False, 'error': 'order not found'}), 404
    if not str(order.payment_method or '').lower().startswith('stripe'):
        current_app.logger.error('Stripe session sent for non-Stripe order %s', order.order_number)
        return jsonify({'ok': False, 'error': 'wrong payment method'}), 400
    if order.stripe_checkout_session_id and checkout.get('id') != order.stripe_checkout_session_id:
        current_app.logger.warning('Ignoring outdated Stripe session for order %s', order.order_number)
        return jsonify({'ok': True, 'ignored': 'outdated session'}), 200

    expected_amount = int(round(float(order.total_price or 0) * 100))
    actual_amount = int(checkout.get('amount_total') or 0)
    actual_currency = (checkout.get('currency') or '').lower()
    if actual_amount != expected_amount or actual_currency != 'czk':
        current_app.logger.error(
            'Stripe amount/currency mismatch for %s: got %s %s, expected %s czk',
            order.order_number, actual_amount, actual_currency, expected_amount
        )
        return jsonify({'ok': False, 'error': 'amount mismatch'}), 400

    payment_intent = checkout.get('payment_intent')
    if isinstance(payment_intent, dict):
        payment_intent = payment_intent.get('id')
    order.stripe_payment_intent_id = str(payment_intent or '')
    db.session.commit()
    _finalize_paid_order(order)
    return jsonify({'ok': True, 'order_number': order.order_number}), 200


@shop_bp.route('/platba/stripe/<order_number>')
def stripe_pay_order(order_number):
    """Retry a pending card payment on the original checkout page."""
    order = Order.query.filter_by(order_number=order_number).first_or_404()
    if order.payment_status == 'paid' or order.status == 'Zaplaceno':
        return redirect(url_for('shop.order_success', order_number=order.order_number))
    if not str(order.payment_method or '').lower().startswith('stripe'):
        abort(404)
    return redirect(url_for('shop.checkout', payment=order.order_number))


@shop_bp.route('/objednavka/<order_number>')
def order_success(order_number):
    order = Order.query.filter_by(order_number=order_number).first_or_404()

    return render_template(
        'shop/order_success.html',
        order=order,
        bank_account=setting('bank_account', ''),
        bank_iban=setting('bank_iban', ''),
        track_purchase=(order.payment_status == 'paid'),
        stripe_cancelled=(request.args.get('stripe') == 'cancelled'),
        meta_purchase=_meta_order_payload(order) if (order.payment_status == 'paid' and session.pop('meta_purchase_order_number', None) == order.order_number) else None,
    )


@shop_bp.route('/platba/<order_number>')
def order_payment(order_number):
    # Kratší odkaz do e-mailů. Zobrazí stejnou stránku s QR kódem a bankovními údaji.
    return order_success(order_number)


@shop_bp.route('/affiliate', methods=['GET', 'POST'])
@shop_bp.route('/affiliate/register', methods=['GET', 'POST'])
def affiliate():
    codes = Coupon.query.filter_by(active=True).order_by(Coupon.code.asc()).all()
    partners = AffiliatePartner.query.order_by(AffiliatePartner.created_at.desc()).all()

    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        email = request.form.get('email', '').strip().lower()
        instagram = request.form.get('instagram', '').strip()
        note = request.form.get('note', '').strip()
        preferred_split = request.form.get('preferred_split', '5_5')

        if current_user.is_authenticated:
            user = current_user
            if not name:
                name = user.full_name
            email = user.email
        else:
            password = request.form.get('password', '')
            password2 = request.form.get('password2', '')

            if not name or not email:
                flash('Vyplň jméno a e-mail.', 'warning')
                return redirect(url_for('shop.affiliate'))
            if len(password) < 6:
                flash('Heslo musí mít alespoň 6 znaků.', 'warning')
                return redirect(url_for('shop.affiliate'))
            if password != password2:
                flash('Hesla se neshodují.', 'warning')
                return redirect(url_for('shop.affiliate'))

            existing_user = User.query.filter_by(email=email).first()
            if existing_user:
                flash('Tento e-mail už má účet. Přihlas se a potom otevři Affiliate.', 'warning')
                return redirect(url_for('auth.login', next=url_for('shop.affiliate')))

            user = User(
                email=email,
                full_name=name,
                password_hash=generate_password_hash(password),
                is_admin=False,
            )
            db.session.add(user)

        partner = AffiliatePartner.query.filter_by(email=user.email).first()
        if partner:
            partner.name = name or partner.name
            partner.instagram = instagram or partner.instagram
            if note:
                partner.note = note
            partner.status = 'Aktivní'
        else:
            partner = AffiliatePartner(
                name=name or user.full_name,
                email=user.email,
                instagram=instagram,
                note=(note + f"\nPreferovaný split: {preferred_split}").strip(),
                status='Aktivní',
            )
            db.session.add(partner)

        db.session.flush()
        _ensure_affiliate_coupon(partner, preferred_split)
        db.session.commit()

        if not current_user.is_authenticated:
            login_user(user)

        flash('Affiliate účet byl vytvořen a je hned aktivní.', 'success')
        return redirect(url_for('shop.affiliate_portal'))

    return render_template('shop/affiliate.html', codes=codes, partners=partners)


@shop_bp.route('/affiliate/portal', methods=['GET', 'POST'])
@login_required
def affiliate_portal():
    partner = AffiliatePartner.query.filter_by(email=current_user.email).first()

    if not partner or partner.status != 'Aktivní':
        flash('Affiliate portál je dostupný jen pro aktivní affiliate partnery.', 'warning')
        return redirect(url_for('shop.affiliate'))

    if request.method == 'POST':
        action = request.form.get('action')

        if action == 'payout_request':
            amount = float(request.form.get('amount', 0) or 0)
            note = request.form.get('note', '').strip()

            paid_orders = [
                o for o in Order.query.filter_by(affiliate_partner_name=partner.name).all()
                if o.payment_status == 'paid'
            ]

            available = sum(o.affiliate_commission_amount or 0 for o in paid_orders) - (partner.paid_total or 0)

            if amount <= 0 or amount > available:
                flash('Neplatná částka k výběru.', 'danger')
                return redirect(url_for('shop.affiliate_portal'))

            payout_request = AffiliatePayoutRequest(
                affiliate_partner_id=partner.id,
                amount=amount,
                note=note,
                status='Čeká'
            )

            db.session.add(payout_request)
            db.session.commit()

            flash('Žádost o výběr byla odeslána.', 'success')
            return redirect(url_for('shop.affiliate_portal'))

        if action == 'create_code':
            code_value = request.form.get('code', '').strip().upper()
            discount = float(request.form.get('discount_percent_client', 0))
            commission = float(request.form.get('commission_percent_partner', 0))

            if discount + commission != 10:
                flash('Součet musí být přesně 10 %.', 'danger')
                return redirect(url_for('shop.affiliate_portal'))

            if not code_value:
                flash('Zadej název kódu.', 'danger')
                return redirect(url_for('shop.affiliate_portal'))

            existing = Coupon.query.filter_by(code=code_value).first()
            if existing:
                flash('Tento kód už existuje.', 'danger')
                return redirect(url_for('shop.affiliate_portal'))

            new_code = Coupon(
                code=code_value,
                label=code_value,
                description='Affiliate kód',
                discount_percent_client=discount,
                commission_percent_partner=commission,
                affiliate_partner_id=partner.id,
                active=True,
                max_uses=0
            )

            db.session.add(new_code)
            db.session.commit()

            flash('Kód vytvořen.', 'success')
            return redirect(url_for('shop.affiliate_portal'))

    if not partner.codes:
        code = ''.join(ch for ch in (partner.name or 'PARTNER').upper() if ch.isalnum())[:12] or 'PARTNER'
        original = code
        counter = 2
        while Coupon.query.filter_by(code=code).first():
            code = f'{original}{counter}'
            counter += 1

        db.session.add(Coupon(
            code=code,
            label=f'Affiliate {partner.name}',
            description='Affiliate kód partnera',
            discount_percent_client=5,
            commission_percent_partner=5,
            affiliate_partner_id=partner.id,
            active=True,
            max_uses=0,
        ))
        db.session.commit()

    if request.method == 'POST':
        coupon = Coupon.query.filter_by(id=int(request.form.get('coupon_id', 0) or 0), affiliate_partner_id=partner.id).first_or_404()
        client_percent = int(request.form.get('discount_percent_client', 0) or 0)
        partner_percent = int(request.form.get('commission_percent_partner', 0) or 0)
        if client_percent < 0 or partner_percent < 0 or client_percent > 10 or partner_percent > 10 or client_percent + partner_percent != 10:
            flash('Rozdělení musí dát dohromady přesně 10 % a každá hodnota musí být 0–10 %.', 'danger')
            return redirect(url_for('shop.affiliate_portal'))
        coupon.discount_percent_client = client_percent
        coupon.commission_percent_partner = partner_percent
        db.session.commit()
        flash('Rozdělení kódu bylo uloženo.', 'success')
        return redirect(url_for('shop.affiliate_portal'))

    coupons = Coupon.query.filter_by(affiliate_partner_id=partner.id).order_by(Coupon.created_at.desc()).all()
    orders = Order.query.filter_by(affiliate_partner_name=partner.name).order_by(Order.created_at.desc()).all()
    paid_orders = [o for o in orders if o.payment_status == 'paid']
    stats = {
        'orders_count': len(orders),
        'paid_orders_count': len(paid_orders),
        'revenue': sum(o.total_price or 0 for o in paid_orders),
        'commission_earned': sum(o.affiliate_commission_amount or 0 for o in paid_orders),
        'commission_balance': partner.commission_balance or 0,
        'paid_total': partner.paid_total or 0,
    }
    return render_template('shop/affiliate_portal.html', partner=partner, coupons=coupons, orders=orders, stats=stats)

@shop_bp.route('/k/<slug>')
def category_landing(slug):
    """Dynamická SEO landing page.

    Produkty, počty, ceny a související kategorie se počítají vždy z aktuální DB.
    Žádná čísla ani výpis produktů nejsou natvrdo uložené v textu kategorie.
    """
    category = Category.query.filter_by(slug=slug).first_or_404()

    if hasattr(category, "seo_published") and not category.seo_published:
        abort(404)

    from .seo_generator import (
        build_product_stats,
        infer_product_rules_for_category,
        products_for_landing_category,
        visible_related_categories,
    )

    products = products_for_landing_category(category, limit=None)
    product_sort = request.args.get('sort', 'newest')

    def _landing_price(product):
        try:
            return float(product.price or 0)
        except Exception:
            return 0.0

    def _landing_created_at(product):
        return product.created_at or datetime.min

    if product_sort == 'price_asc':
        products = sorted(products, key=lambda p: (_landing_price(p), -int(p.stock or 0), _landing_created_at(p)))
    elif product_sort == 'price_desc':
        products = sorted(products, key=lambda p: (_landing_price(p), int(p.stock or 0), _landing_created_at(p)), reverse=True)
    else:
        product_sort = 'newest'
        products = sorted(products, key=lambda p: (_landing_created_at(p), int(p.stock or 0)), reverse=True)

    product_stats = build_product_stats(products)
    rules = infer_product_rules_for_category(category)
    related_categories = visible_related_categories(current_id=category.id, limit=10)

    stats = {
        "count": product_stats.get("count", len(products)),
        "stock_count": product_stats.get("in_stock", 0),
        "in_stock": product_stats.get("in_stock", 0),
        "price_min": product_stats.get("min_price"),
        "price_max": product_stats.get("max_price"),
        "min_price": product_stats.get("min_price"),
        "max_price": product_stats.get("max_price"),
        "avg_price": product_stats.get("avg_price"),
        "average_price": product_stats.get("avg_price"),
        "brands": product_stats.get("brands", []),
        "cheapest_product": product_stats.get("cheapest_product"),
        "cheapest_name": product_stats.get("cheapest_name", ""),
        "cheapest_price": product_stats.get("cheapest_price"),
    }

    return render_template(
        "category_landing.html",
        category=category,
        products=products,
        stats=stats,
        rules=rules,
        intent=rules,
        related_categories=related_categories,
        product_sort=product_sort,
    )
