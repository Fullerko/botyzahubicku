from datetime import datetime, timedelta
import uuid
from flask_login import UserMixin
from sqlalchemy.orm import validates
from . import db

product_categories = db.Table(
    'product_categories',
    db.Column('product_id', db.Integer, db.ForeignKey('product.id'), primary_key=True),
    db.Column('category_id', db.Integer, db.ForeignKey('category.id'), primary_key=True)
)


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    full_name = db.Column(db.String(120), nullable=False)
    address = db.Column(db.String(255), default='')
    city = db.Column(db.String(80), default='')
    postal_code = db.Column(db.String(20), default='')
    is_admin = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    orders = db.relationship('Order', backref='user', lazy=True)


class Category(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), unique=True, nullable=False)
    slug = db.Column(db.String(80), unique=True, nullable=False)
    image_url = db.Column(db.String(500), default='')
    description = db.Column(db.Text, default='')
    meta_description = db.Column(db.String(320), default='')
    seo_title = db.Column(db.String(200), default='')
    seo_target_keyword = db.Column(db.String(160), default='')
    seo_product_rules = db.Column(db.Text, default='{}')
    seo_quality_score = db.Column(db.Integer, default=0)
    seo_last_generated_at = db.Column(db.DateTime, nullable=True)
    products = db.relationship('Product', backref='category', lazy=True)
    show_in_menu = db.Column(db.Boolean, default=True)
    seo_generated = db.Column(db.Boolean, default=False)
    seo_published = db.Column(db.Boolean, default=True)

class Settings(db.Model):
    id = db.Column(db.Integer, primary_key=True)

    site_name = db.Column(db.String(120), default="BotyZaHubičku")
    hero_title = db.Column(db.String(200), default="Běžecké, sportovní i elegantní boty")
    hero_subtitle = db.Column(db.String(300), default="Lehké, stylové a pohodlné boty pro každý den")

    promo_bar = db.Column(db.String(200), default="Doprava zdarma ke každé objednávce")

    contact_email = db.Column(db.String(120))
    delivery_text = db.Column(db.String(200), default="Doprava zdarma ke každé objednávce. Doručení 8–12 dní.")
    menu_items = db.Column(db.Text, default="Všechny boty,Běžecké boty,Dámské,Kotníkové boty,Pánské,Sandály")



class BlogPost(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    slug = db.Column(db.String(160), unique=True, nullable=False)
    title = db.Column(db.String(200), nullable=False)
    meta_description = db.Column(db.String(320), default='')
    seo_title = db.Column(db.String(220), default='')
    target_keyword = db.Column(db.String(160), default='')
    related_product_ids = db.Column(db.Text, default='[]')
    quality_score = db.Column(db.Integer, default=0)
    content = db.Column(db.Text, default='')
    status = db.Column(db.String(20), default='draft')  # draft / published
    seo_generated = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    published_at = db.Column(db.DateTime, nullable=True)

    @property
    def is_published(self):
        return self.status == 'published'

class Product(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(150), nullable=False)
    slug = db.Column(db.String(160), unique=True, nullable=False)
    brand = db.Column(db.String(80), nullable=False)
    gender = db.Column(db.String(20), default='unisex')
    short_description = db.Column(db.String(255), default='')
    description = db.Column(db.Text, default='')
    seo_title = db.Column(db.String(180), default='')
    meta_description = db.Column(db.String(320), default='')
    seo_keywords = db.Column(db.Text, default='')
    image_alt = db.Column(db.String(255), default='')
    price = db.Column(db.Float, nullable=False)
    original_price = db.Column(db.Float, default=0)
    image = db.Column(db.String(500), default='default-product.svg')
    gallery = db.Column(db.Text, default='')
    stock = db.Column(db.Integer, default=0)
    featured = db.Column(db.Boolean, default=False)
    active = db.Column(db.Boolean, default=True)
    show_ordered = db.Column(db.Boolean, default=False, index=True)
    show_stock = db.Column(db.Boolean, default=False, index=True)

    # Samostatná prezentace produktu na veřejné stránce /sklad. Prázdné hodnoty
    # dědí původní katalogová pole; vyplněné hodnoty se mění pouze pro /sklad.
    store_name = db.Column(db.String(150), default='')
    store_brand = db.Column(db.String(80), default='')
    store_gender = db.Column(db.String(20), default='')
    store_category_id = db.Column(db.Integer, nullable=True)
    store_short_description = db.Column(db.String(255), default='')
    store_description = db.Column(db.Text, default='')
    store_seo_title = db.Column(db.String(180), default='')
    store_meta_description = db.Column(db.String(320), default='')
    store_seo_keywords = db.Column(db.Text, default='')
    store_image_alt = db.Column(db.String(255), default='')
    store_price = db.Column(db.Float, nullable=True)
    store_original_price = db.Column(db.Float, nullable=True)
    store_image = db.Column(db.String(500), default='')
    store_gallery = db.Column(db.Text, default='')
    store_specifications = db.Column(db.Text, default='')
    store_colors = db.Column(db.Text, default='')
    store_sizes = db.Column(db.Text, default='')
    store_active = db.Column(db.Boolean, default=True)
    store_featured = db.Column(db.Boolean, default=False)

    category_id = db.Column(db.Integer, db.ForeignKey('category.id'), nullable=False)

    categories = db.relationship(
        'Category',
        secondary=product_categories,
        backref=db.backref('products_multi', lazy='dynamic')
    )

    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    sizes = db.relationship('ProductSize', backref='product', lazy=True, cascade='all, delete-orphan')
    order_items = db.relationship('OrderItem', backref='product', lazy=True)
    source_url = db.Column(db.String(500))
    specifications = db.Column(db.Text)
    colors = db.Column(db.Text)
    supplier_sku = db.Column(db.String(120), default='')
    woocommerce_product_id = db.Column(db.String(50), default='')
    woocommerce_sync_status = db.Column(db.String(30), default='')
    woocommerce_sync_message = db.Column(db.Text, default='')
    woocommerce_synced_at = db.Column(db.DateTime, nullable=True)

    @property
    def discount_percent(self):
        if self.original_price and self.original_price > self.price:
            return int(round((1 - self.price / self.original_price) * 100))
        return 0

    @property
    def gallery_list(self):
        return [g for g in (self.gallery or '').split(',') if g]


class ProductVariant(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey('product.id'), nullable=False)
    size = db.Column(db.String(20), nullable=False)
    color = db.Column(db.String(80), default='')
    sku = db.Column(db.String(120), nullable=False, unique=True)
    # Interní SKU necháváme v poli sku. Dodavatelské údaje se doplní později importem CSV/XLSX.
    supplier_sku = db.Column(db.String(120), default='')
    supplier_color = db.Column(db.String(80), default='')
    supplier_product_code = db.Column(db.String(120), default='')
    supplier_ean = db.Column(db.String(80), default='')
    supplier_sync_status = db.Column(db.String(30), default='')
    supplier_sync_message = db.Column(db.Text, default='')
    supplier_synced_at = db.Column(db.DateTime, nullable=True)
    stock = db.Column(db.Integer, default=0)
    woocommerce_variation_id = db.Column(db.String(50), default='')
    woocommerce_sync_status = db.Column(db.String(30), default='')
    woocommerce_sync_message = db.Column(db.Text, default='')
    woocommerce_synced_at = db.Column(db.DateTime, nullable=True)

    product = db.relationship('Product', backref=db.backref('variants', lazy=True, cascade='all, delete-orphan'))

    __table_args__ = (db.UniqueConstraint('product_id', 'size', 'color', name='uq_product_variant_size_color'),)


class ProductSize(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey('product.id'), nullable=False)
    size = db.Column(db.String(10), nullable=False)
    stock = db.Column(db.Integer, default=0)

    __table_args__ = (db.UniqueConstraint('product_id', 'size', name='uq_product_size'),)


class AffiliatePartner(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(120), nullable=False)
    instagram = db.Column(db.String(120), default='')
    note = db.Column(db.Text, default='')
    status = db.Column(db.String(30), default='Aktivní')
    commission_balance = db.Column(db.Float, default=0)
    paid_total = db.Column(db.Float, default=0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    codes = db.relationship('Coupon', backref='affiliate_partner', lazy=True, foreign_keys='Coupon.affiliate_partner_id')


class Coupon(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(40), unique=True, nullable=False)
    label = db.Column(db.String(120), default='')
    description = db.Column(db.String(255), default='')
    discount_percent_client = db.Column(db.Float, default=0)
    commission_percent_partner = db.Column(db.Float, default=0)
    affiliate_partner_id = db.Column(db.Integer, db.ForeignKey('affiliate_partner.id'), nullable=True)
    active = db.Column(db.Boolean, default=True)
    max_uses = db.Column(db.Integer, default=0)
    uses_count = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    orders = db.relationship('Order', backref='coupon', lazy=True)

    @property
    def display_split(self):
        return f'{self.discount_percent_client:.0f}% klient / {self.commission_percent_partner:.0f}% partner'


class Order(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    order_number = db.Column(db.String(30), unique=True, nullable=False)
    customer_name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(120), nullable=False)
    phone = db.Column(db.String(30), nullable=False)
    street = db.Column(db.String(255), nullable=False)
    city = db.Column(db.String(80), nullable=False)
    postal_code = db.Column(db.String(20), nullable=False)
    shipping_method = db.Column(db.String(50), nullable=False)
    payment_method = db.Column(db.String(50), nullable=False)
    shipping_price = db.Column(db.Float, nullable=False)
    subtotal = db.Column(db.Float, nullable=False)
    discount_amount = db.Column(db.Float, default=0)
    total_price = db.Column(db.Float, nullable=False)
    note = db.Column(db.Text, default='')
    status = db.Column(db.String(30), default='Nová')

    payment_status = db.Column(db.String(20), nullable=False, default='pending')
    variable_symbol = db.Column(db.String(30), unique=True, nullable=True, index=True)
    paid_at = db.Column(db.DateTime, nullable=True)
    fio_transaction_id = db.Column(db.String(100), unique=True, nullable=True)
    stripe_checkout_session_id = db.Column(db.String(255), nullable=True, index=True)
    stripe_payment_intent_id = db.Column(db.String(255), nullable=True)

    # Packeta pickup-point data selected by the customer during checkout.
    pickup_point_id = db.Column(db.String(100), default='')
    pickup_point_name = db.Column(db.String(255), default='')
    pickup_point_street = db.Column(db.String(255), default='')
    pickup_point_city = db.Column(db.String(120), default='')
    pickup_point_zip = db.Column(db.String(30), default='')
    pickup_point_country = db.Column(db.String(2), default='')
    pickup_point_group = db.Column(db.String(40), default='')
    pickup_point_type = db.Column(db.String(20), default='')
    pickup_point_carrier_id = db.Column(db.String(80), default='')
    pickup_point_carrier_point_id = db.Column(db.String(120), default='')

    coupon_code = db.Column(db.String(40), default='')
    coupon_id = db.Column(db.Integer, db.ForeignKey('coupon.id'), nullable=True)
    affiliate_partner_name = db.Column(db.String(120), default='')
    affiliate_commission_amount = db.Column(db.Float, default=0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    qr_payload = db.Column(db.Text, default='')
    qr_image = db.Column(db.String(255), default='')
    sumool_status = db.Column(db.String(30), default='')
    sumool_message = db.Column(db.Text, default='')
    sumool_response = db.Column(db.Text, default='')
    sumool_submitted_at = db.Column(db.DateTime, nullable=True)
    woocommerce_status = db.Column(db.String(30), default='')
    woocommerce_message = db.Column(db.Text, default='')
    woocommerce_response = db.Column(db.Text, default='')
    woocommerce_order_id = db.Column(db.String(50), default='')
    woocommerce_submitted_at = db.Column(db.DateTime, nullable=True)

    supplier_report_sent_at = db.Column(db.DateTime, nullable=True)
    supplier_report_batch_id = db.Column(db.String(80), default='')
    supplier_report_status = db.Column(db.String(30), default='')
    supplier_report_message = db.Column(db.Text, default='')

    # Google Sheets supplier export state. The local database remains authoritative.
    google_sheets_sync_status = db.Column(db.String(20), default='pending', index=True)
    google_sheets_synced_at = db.Column(db.DateTime, nullable=True)
    google_sheets_sync_message = db.Column(db.Text, default='')
    google_sheets_row = db.Column(db.Integer, nullable=True)

    items = db.relationship('OrderItem', backref='order', lazy=True, cascade='all, delete-orphan')


class OrderItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey('order.id'), nullable=False)
    product_id = db.Column(db.Integer, db.ForeignKey('product.id'), nullable=False)
    product_name = db.Column(db.String(150), nullable=False)
    size = db.Column(db.String(10), nullable=False)
    quantity = db.Column(db.Integer, nullable=False)
    unit_price = db.Column(db.Float, nullable=False)
    color = db.Column(db.String(80))
    

class PasswordResetToken(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    token = db.Column(db.String(120), unique=True, nullable=False)
    expires_at = db.Column(db.DateTime, nullable=False)
    used = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    user = db.relationship('User')

class AffiliatePayoutRequest(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    affiliate_partner_id = db.Column(db.Integer, db.ForeignKey('affiliate_partner.id'), nullable=False)
    amount = db.Column(db.Float, nullable=False)
    note = db.Column(db.Text, default='')
    status = db.Column(db.String(30), default='Čeká')
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    partner = db.relationship('AffiliatePartner', backref='payout_requests')

class StoreStockItem(db.Model):
    """Sklad prodejny zobrazovaný na veřejné stránce /sklad.

    Je oddělený od běžného e-shopového skladu produktu. Jeden řádek odpovídá
    jednomu produktu v jedné velikosti na prodejně.
    """
    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey('product.id'), nullable=True, index=True)
    name = db.Column(db.String(180), nullable=False)
    brand = db.Column(db.String(80), default='')
    size = db.Column(db.String(20), nullable=False, index=True)
    price = db.Column(db.Float, default=0)
    image = db.Column(db.String(500), default='')
    note = db.Column(db.Text, default='')
    stock = db.Column(db.Integer, default=0)
    active = db.Column(db.Boolean, default=True, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    product = db.relationship('Product', backref=db.backref('store_stock_items', lazy=True))
    reservations = db.relationship('StoreReservation', backref='store_item', lazy=True, cascade='all, delete-orphan')

    __table_args__ = (db.UniqueConstraint('product_id', 'name', 'size', name='uq_store_stock_product_name_size'),)

    @property
    def display_name(self):
        return self.name or (self.product.name if self.product else '')

    @property
    def display_brand(self):
        return 'BotyZaHubičku'

    @property
    def display_price(self):
        if self.price and self.price > 0:
            return self.price
        if self.product:
            return self.product.price or 0
        return 0

    @property
    def display_image(self):
        return self.image or (self.product.image if self.product else '') or 'default-product.svg'

    @property
    def active_reserved_quantity(self):
        now = datetime.utcnow()
        return sum(
            max(0, int(reservation.quantity or 0))
            for reservation in self.reservations
            if reservation.status == 'aktivní' and reservation.reserved_until and reservation.reserved_until >= now
        )

    @property
    def available_quantity(self):
        return max(0, int(self.stock or 0) - self.active_reserved_quantity)


class PublicProductListing(db.Model):
    """Ruční položky pro veřejné stránky /objednano a /sklad.

    Běžné produkty se na stránky párují přes příznaky Product.show_ordered
    a Product.show_stock. Tato tabulka je jen pro položky, které chce admin
    zobrazit ručně bez založení plnohodnotného produktu v e-shopu.
    """
    id = db.Column(db.Integer, primary_key=True)
    listing_type = db.Column(db.String(20), nullable=False, index=True)  # ordered / stock
    name = db.Column(db.String(180), nullable=False)
    brand = db.Column(db.String(80), default='')
    size = db.Column(db.String(80), default='')
    price = db.Column(db.Float, default=0)
    image = db.Column(db.String(500), default='default-product.svg')
    note = db.Column(db.Text, default='')
    active = db.Column(db.Boolean, default=True, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    @property
    def display_name(self):
        return self.name or ''

    @property
    def display_brand(self):
        return 'BotyZaHubičku'

    @property
    def display_price(self):
        return self.price or 0

    @property
    def display_image(self):
        return self.image or 'default-product.svg'

    @property
    def size_label(self):
        return self.size or 'Dle dostupnosti'


class PublicProductReservation(db.Model):
    """Rezervace z veřejných stránek /objednano a /sklad.

    Používá se pro běžné produkty i ručně přidané položky. Položky ze
    StoreStockItem dál využívají StoreReservation, aby se správně blokoval
    fyzický sklad prodejny.
    """
    id = db.Column(db.Integer, primary_key=True)
    listing_type = db.Column(db.String(20), nullable=False, index=True)  # ordered / stock
    item_type = db.Column(db.String(20), nullable=False, index=True)  # product / manual
    item_id = db.Column(db.Integer, nullable=False, index=True)
    product_name = db.Column(db.String(180), nullable=False)
    brand = db.Column(db.String(80), default='')
    size = db.Column(db.String(40), nullable=False)
    color = db.Column(db.String(80), nullable=False)
    email = db.Column(db.String(160), nullable=False, index=True)
    phone = db.Column(db.String(40), nullable=False)
    customer_name = db.Column(db.String(140), default='')
    status = db.Column(db.String(30), default='nová', index=True)
    note = db.Column(db.Text, default='')
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class StoreReservation(db.Model):
    """Bezplatná rezervace obuvi na prodejně na 3 dny."""
    id = db.Column(db.Integer, primary_key=True)
    store_item_id = db.Column(db.Integer, db.ForeignKey('store_stock_item.id'), nullable=False, index=True)
    customer_name = db.Column(db.String(140), default='')
    email = db.Column(db.String(160), nullable=False, index=True)
    phone = db.Column(db.String(40), nullable=False)
    quantity = db.Column(db.Integer, default=1)
    status = db.Column(db.String(30), default='aktivní', index=True)
    note = db.Column(db.Text, default='')
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    reserved_until = db.Column(db.DateTime, default=lambda: datetime.utcnow() + timedelta(days=3), index=True)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    @property
    def is_active(self):
        return self.status == 'aktivní' and self.reserved_until and self.reserved_until >= datetime.utcnow()

    @property
    def is_expired(self):
        return self.status == 'aktivní' and self.reserved_until and self.reserved_until < datetime.utcnow()


class SiteSetting(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    key = db.Column(db.String(80), unique=True, nullable=False)
    value = db.Column(db.Text, nullable=False)

    @validates('key')
    def validate_key(self, key, value):
        return value.strip()



class EmailContact(db.Model):
    """Jeden marketingový kontakt dostupný pro admin emailing."""
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(160), unique=True, nullable=False, index=True)
    name = db.Column(db.String(160), default='')
    phone = db.Column(db.String(40), default='')
    source = db.Column(db.String(40), default='manual')
    has_order = db.Column(db.Boolean, default=False, index=True)
    has_paid_order = db.Column(db.Boolean, default=False, index=True)
    has_cart = db.Column(db.Boolean, default=False, index=True)
    is_affiliate = db.Column(db.Boolean, default=False, index=True)
    orders_count = db.Column(db.Integer, default=0)
    total_spent = db.Column(db.Float, default=0)
    last_order_at = db.Column(db.DateTime, nullable=True)
    last_cart_at = db.Column(db.DateTime, nullable=True)
    cart_json = db.Column(db.Text, default='')
    note = db.Column(db.Text, default='')
    marketing_enabled = db.Column(db.Boolean, default=True, index=True)
    unsubscribed_at = db.Column(db.DateTime, nullable=True)
    deleted_at = db.Column(db.DateTime, nullable=True, index=True)
    unsubscribe_token = db.Column(db.String(80), unique=True, nullable=False, default=lambda: uuid.uuid4().hex)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    recipients = db.relationship('EmailCampaignRecipient', backref='contact', lazy=True)

    @property
    def display_name(self):
        return self.name or self.email

    @property
    def can_receive_email(self):
        return bool(self.email and self.marketing_enabled and not self.unsubscribed_at and not self.deleted_at)


class CartLead(db.Model):
    """E-mail zachycený z košíku nebo checkoutu před vytvořením objednávky."""
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(160), unique=True, nullable=False, index=True)
    name = db.Column(db.String(160), default='')
    phone = db.Column(db.String(40), default='')
    session_id = db.Column(db.String(120), default='')
    cart_json = db.Column(db.Text, default='')
    subtotal = db.Column(db.Float, default=0)
    item_count = db.Column(db.Integer, default=0)
    converted_order_id = db.Column(db.Integer, db.ForeignKey('order.id'), nullable=True)
    converted_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class EmailSuppression(db.Model):
    """Trvalé vyřazení e-mailu z rozesílek kvůli odhlášení/blacklistu."""
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(160), unique=True, nullable=False, index=True)
    reason = db.Column(db.String(120), default='manual')
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class EmailCampaign(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(180), nullable=False)
    subject = db.Column(db.String(220), nullable=False)
    html_body = db.Column(db.Text, default='')
    text_body = db.Column(db.Text, default='')
    status = db.Column(db.String(30), default='draft', index=True)  # draft, queued, sending, paused, done, cancelled
    segment_type = db.Column(db.String(40), default='all')
    filters_json = db.Column(db.Text, default='{}')
    recipient_mode = db.Column(db.String(20), default='all')
    selected_contact_ids = db.Column(db.Text, default='[]')
    excluded_contact_ids = db.Column(db.Text, default='[]')
    batch_size = db.Column(db.Integer, default=50)
    delay_seconds = db.Column(db.Integer, default=0)
    total_recipients = db.Column(db.Integer, default=0)
    sent_count = db.Column(db.Integer, default=0)
    failed_count = db.Column(db.Integer, default=0)
    skipped_count = db.Column(db.Integer, default=0)
    queued_at = db.Column(db.DateTime, nullable=True)
    started_at = db.Column(db.DateTime, nullable=True)
    completed_at = db.Column(db.DateTime, nullable=True)
    last_error = db.Column(db.Text, default='')
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    

    recipients = db.relationship('EmailCampaignRecipient', backref='campaign', lazy=True, cascade='all, delete-orphan')
    attachments = db.relationship('EmailAttachment', backref='campaign', lazy=True, cascade='all, delete-orphan')

    @property
    def pending_count(self):
        return max(0, (self.total_recipients or 0) - (self.sent_count or 0) - (self.failed_count or 0) - (self.skipped_count or 0))


class EmailCampaignRecipient(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    campaign_id = db.Column(db.Integer, db.ForeignKey('email_campaign.id'), nullable=False, index=True)
    contact_id = db.Column(db.Integer, db.ForeignKey('email_contact.id'), nullable=True, index=True)
    email = db.Column(db.String(160), nullable=False, index=True)
    name = db.Column(db.String(160), default='')
    status = db.Column(db.String(30), default='pending', index=True)  # pending, sent, failed, skipped
    attempts = db.Column(db.Integer, default=0)
    error_message = db.Column(db.Text, default='')
    sent_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    __table_args__ = (db.UniqueConstraint('campaign_id', 'email', name='uq_campaign_recipient_email'),)


class EmailAttachment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    campaign_id = db.Column(db.Integer, db.ForeignKey('email_campaign.id'), nullable=False, index=True)
    filename = db.Column(db.String(255), nullable=False)
    stored_filename = db.Column(db.String(255), nullable=False)
    file_path = db.Column(db.String(600), nullable=False)
    mime_type = db.Column(db.String(120), default='application/octet-stream')
    size_bytes = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
