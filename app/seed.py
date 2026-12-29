from sqlalchemy import inspect, text
from werkzeug.security import generate_password_hash
from . import db
from .models import AffiliatePartner, Category, Coupon, Product, ProductSize, ProductVariant, PublicProductListing, SiteSetting, User
from .utils import unique_slug


PRODUCT_IMAGES = [
    'https://images.unsplash.com/photo-1542291026-7eec264c27ff?auto=format&fit=crop&w=1400&q=80',
    'https://images.unsplash.com/photo-1543508282-6319a3e2621f?auto=format&fit=crop&w=1400&q=80',
    'https://images.unsplash.com/photo-1549298916-b41d501d3772?auto=format&fit=crop&w=1400&q=80',
    'https://images.unsplash.com/photo-1600185365926-3a2ce3cdb9eb?auto=format&fit=crop&w=1400&q=80',
    'https://images.unsplash.com/photo-1608231387042-66d1773070a5?auto=format&fit=crop&w=1400&q=80',
    'https://images.unsplash.com/photo-1595950653106-6c9ebd614d3a?auto=format&fit=crop&w=1400&q=80',
    'https://images.unsplash.com/photo-1584735175315-9d5df23860e6?auto=format&fit=crop&w=1400&q=80',
    'https://images.unsplash.com/photo-1575537302964-96cd47c06b1b?auto=format&fit=crop&w=1400&q=80',
]


def ensure_schema_columns():
    try:
        db.session.execute(db.text("ALTER TABLE product ADD COLUMN gender VARCHAR(20) DEFAULT 'unisex'"))
        db.session.commit()
    except Exception:
        db.session.rollback()
        
    engine = db.engine
    inspector = inspect(engine)
    desired = {
        'category': {
            'image_url': "ALTER TABLE category ADD COLUMN image_url VARCHAR(500) DEFAULT ''",
            'description': "ALTER TABLE category ADD COLUMN description TEXT DEFAULT ''",
            'meta_description': "ALTER TABLE category ADD COLUMN meta_description VARCHAR(320) DEFAULT ''",
            'seo_title': "ALTER TABLE category ADD COLUMN seo_title VARCHAR(200) DEFAULT ''",
            'seo_target_keyword': "ALTER TABLE category ADD COLUMN seo_target_keyword VARCHAR(160) DEFAULT ''",
            'seo_product_rules': "ALTER TABLE category ADD COLUMN seo_product_rules TEXT DEFAULT '{}'",
            'seo_quality_score': "ALTER TABLE category ADD COLUMN seo_quality_score INTEGER DEFAULT 0",
            'seo_last_generated_at': "ALTER TABLE category ADD COLUMN seo_last_generated_at DATETIME",
            'show_in_menu': "ALTER TABLE category ADD COLUMN show_in_menu BOOLEAN DEFAULT 1",
            'seo_generated': "ALTER TABLE category ADD COLUMN seo_generated BOOLEAN DEFAULT 0",
            'seo_published': "ALTER TABLE category ADD COLUMN seo_published BOOLEAN DEFAULT 1",
        },
        'product': {
            'seo_title': "ALTER TABLE product ADD COLUMN seo_title VARCHAR(180) DEFAULT ''",
            'meta_description': "ALTER TABLE product ADD COLUMN meta_description VARCHAR(320) DEFAULT ''",
            'seo_keywords': "ALTER TABLE product ADD COLUMN seo_keywords TEXT DEFAULT ''",
            'image_alt': "ALTER TABLE product ADD COLUMN image_alt VARCHAR(255) DEFAULT ''",
            'supplier_sku': "ALTER TABLE product ADD COLUMN supplier_sku VARCHAR(120) DEFAULT ''",
            'woocommerce_product_id': "ALTER TABLE product ADD COLUMN woocommerce_product_id VARCHAR(50) DEFAULT ''",
            'woocommerce_sync_status': "ALTER TABLE product ADD COLUMN woocommerce_sync_status VARCHAR(30) DEFAULT ''",
            'woocommerce_sync_message': "ALTER TABLE product ADD COLUMN woocommerce_sync_message TEXT DEFAULT ''",
            'woocommerce_synced_at': "ALTER TABLE product ADD COLUMN woocommerce_synced_at DATETIME",
            'show_ordered': "ALTER TABLE product ADD COLUMN show_ordered BOOLEAN DEFAULT 0",
            'show_stock': "ALTER TABLE product ADD COLUMN show_stock BOOLEAN DEFAULT 0",
            'store_name': "ALTER TABLE product ADD COLUMN store_name VARCHAR(150) DEFAULT ''",
            'store_brand': "ALTER TABLE product ADD COLUMN store_brand VARCHAR(80) DEFAULT ''",
            'store_gender': "ALTER TABLE product ADD COLUMN store_gender VARCHAR(20) DEFAULT ''",
            'store_category_id': "ALTER TABLE product ADD COLUMN store_category_id INTEGER",
            'store_short_description': "ALTER TABLE product ADD COLUMN store_short_description VARCHAR(255) DEFAULT ''",
            'store_description': "ALTER TABLE product ADD COLUMN store_description TEXT DEFAULT ''",
            'store_seo_title': "ALTER TABLE product ADD COLUMN store_seo_title VARCHAR(180) DEFAULT ''",
            'store_meta_description': "ALTER TABLE product ADD COLUMN store_meta_description VARCHAR(320) DEFAULT ''",
            'store_seo_keywords': "ALTER TABLE product ADD COLUMN store_seo_keywords TEXT DEFAULT ''",
            'store_image_alt': "ALTER TABLE product ADD COLUMN store_image_alt VARCHAR(255) DEFAULT ''",
            'store_price': "ALTER TABLE product ADD COLUMN store_price FLOAT",
            'store_original_price': "ALTER TABLE product ADD COLUMN store_original_price FLOAT",
            'store_image': "ALTER TABLE product ADD COLUMN store_image VARCHAR(500) DEFAULT ''",
            'store_gallery': "ALTER TABLE product ADD COLUMN store_gallery TEXT DEFAULT ''",
            'store_specifications': "ALTER TABLE product ADD COLUMN store_specifications TEXT DEFAULT ''",
            'store_colors': "ALTER TABLE product ADD COLUMN store_colors TEXT DEFAULT ''",
            'store_sizes': "ALTER TABLE product ADD COLUMN store_sizes TEXT DEFAULT ''",
            'store_active': "ALTER TABLE product ADD COLUMN store_active BOOLEAN DEFAULT TRUE",
            'store_featured': "ALTER TABLE product ADD COLUMN store_featured BOOLEAN DEFAULT FALSE",
        },
        'product_variant': {
            'supplier_sku': "ALTER TABLE product_variant ADD COLUMN supplier_sku VARCHAR(120) DEFAULT ''",
            'supplier_color': "ALTER TABLE product_variant ADD COLUMN supplier_color VARCHAR(80) DEFAULT ''",
            'supplier_product_code': "ALTER TABLE product_variant ADD COLUMN supplier_product_code VARCHAR(120) DEFAULT ''",
            'supplier_ean': "ALTER TABLE product_variant ADD COLUMN supplier_ean VARCHAR(80) DEFAULT ''",
            'supplier_sync_status': "ALTER TABLE product_variant ADD COLUMN supplier_sync_status VARCHAR(30) DEFAULT ''",
            'supplier_sync_message': "ALTER TABLE product_variant ADD COLUMN supplier_sync_message TEXT DEFAULT ''",
            'supplier_synced_at': "ALTER TABLE product_variant ADD COLUMN supplier_synced_at DATETIME",
        },
        'coupon': None,
        'affiliate_partner': None,
        'password_reset_token': None,
        'email_campaign': {
            'recipient_mode': "ALTER TABLE email_campaign ADD COLUMN recipient_mode VARCHAR(20) DEFAULT 'all'",
        },
        'blog_post': {
            'seo_title': "ALTER TABLE blog_post ADD COLUMN seo_title VARCHAR(220) DEFAULT ''",
            'target_keyword': "ALTER TABLE blog_post ADD COLUMN target_keyword VARCHAR(160) DEFAULT ''",
            'related_product_ids': "ALTER TABLE blog_post ADD COLUMN related_product_ids TEXT DEFAULT '[]'",
            'quality_score': "ALTER TABLE blog_post ADD COLUMN quality_score INTEGER DEFAULT 0",
        },
        'order': {
            'discount_amount': "ALTER TABLE 'order' ADD COLUMN discount_amount FLOAT DEFAULT 0",
            'coupon_code': "ALTER TABLE 'order' ADD COLUMN coupon_code VARCHAR(40) DEFAULT ''",
            'coupon_id': "ALTER TABLE 'order' ADD COLUMN coupon_id INTEGER",
            'affiliate_partner_name': "ALTER TABLE 'order' ADD COLUMN affiliate_partner_name VARCHAR(120) DEFAULT ''",
            'affiliate_commission_amount': "ALTER TABLE 'order' ADD COLUMN affiliate_commission_amount FLOAT DEFAULT 0",
            'qr_payload': "ALTER TABLE 'order' ADD COLUMN qr_payload TEXT DEFAULT ''",
            'qr_image': "ALTER TABLE 'order' ADD COLUMN qr_image VARCHAR(255) DEFAULT ''",
            'sumool_status': "ALTER TABLE 'order' ADD COLUMN sumool_status VARCHAR(30) DEFAULT ''",
            'sumool_message': "ALTER TABLE 'order' ADD COLUMN sumool_message TEXT DEFAULT ''",
            'sumool_response': "ALTER TABLE 'order' ADD COLUMN sumool_response TEXT DEFAULT ''",
            'sumool_submitted_at': "ALTER TABLE 'order' ADD COLUMN sumool_submitted_at DATETIME",
            'woocommerce_status': "ALTER TABLE 'order' ADD COLUMN woocommerce_status VARCHAR(30) DEFAULT ''",
            'woocommerce_message': "ALTER TABLE 'order' ADD COLUMN woocommerce_message TEXT DEFAULT ''",
            'woocommerce_response': "ALTER TABLE 'order' ADD COLUMN woocommerce_response TEXT DEFAULT ''",
            'woocommerce_order_id': "ALTER TABLE 'order' ADD COLUMN woocommerce_order_id VARCHAR(50) DEFAULT ''",
            'woocommerce_submitted_at': "ALTER TABLE 'order' ADD COLUMN woocommerce_submitted_at DATETIME",
            'supplier_report_sent_at': "ALTER TABLE 'order' ADD COLUMN supplier_report_sent_at DATETIME",
            'supplier_report_batch_id': "ALTER TABLE 'order' ADD COLUMN supplier_report_batch_id VARCHAR(80) DEFAULT ''",
            'supplier_report_status': "ALTER TABLE 'order' ADD COLUMN supplier_report_status VARCHAR(30) DEFAULT ''",
            'supplier_report_message': "ALTER TABLE 'order' ADD COLUMN supplier_report_message TEXT DEFAULT ''",
            'google_sheets_sync_status': "ALTER TABLE 'order' ADD COLUMN google_sheets_sync_status VARCHAR(20) DEFAULT 'pending'",
            'google_sheets_synced_at': "ALTER TABLE 'order' ADD COLUMN google_sheets_synced_at DATETIME",
            'google_sheets_sync_message': "ALTER TABLE 'order' ADD COLUMN google_sheets_sync_message TEXT DEFAULT ''",
            'google_sheets_row': "ALTER TABLE 'order' ADD COLUMN google_sheets_row INTEGER",
            'stripe_checkout_session_id': "ALTER TABLE 'order' ADD COLUMN stripe_checkout_session_id VARCHAR(255)",
            'stripe_payment_intent_id': "ALTER TABLE 'order' ADD COLUMN stripe_payment_intent_id VARCHAR(255)",
            'pickup_point_id': "ALTER TABLE 'order' ADD COLUMN pickup_point_id VARCHAR(100) DEFAULT ''",
            'pickup_point_name': "ALTER TABLE 'order' ADD COLUMN pickup_point_name VARCHAR(255) DEFAULT ''",
            'pickup_point_street': "ALTER TABLE 'order' ADD COLUMN pickup_point_street VARCHAR(255) DEFAULT ''",
            'pickup_point_city': "ALTER TABLE 'order' ADD COLUMN pickup_point_city VARCHAR(120) DEFAULT ''",
            'pickup_point_zip': "ALTER TABLE 'order' ADD COLUMN pickup_point_zip VARCHAR(30) DEFAULT ''",
            'pickup_point_country': "ALTER TABLE 'order' ADD COLUMN pickup_point_country VARCHAR(2) DEFAULT ''",
            'pickup_point_group': "ALTER TABLE 'order' ADD COLUMN pickup_point_group VARCHAR(40) DEFAULT ''",
            'pickup_point_type': "ALTER TABLE 'order' ADD COLUMN pickup_point_type VARCHAR(20) DEFAULT ''",
            'pickup_point_carrier_id': "ALTER TABLE 'order' ADD COLUMN pickup_point_carrier_id VARCHAR(80) DEFAULT ''",
            'pickup_point_carrier_point_id': "ALTER TABLE 'order' ADD COLUMN pickup_point_carrier_point_id VARCHAR(120) DEFAULT ''",
        },
    }
    with engine.begin() as conn:
        existing_tables = inspector.get_table_names()
        for table, columns in desired.items():
            if columns is None:
                continue
            if table in existing_tables:
                existing = {col['name'] for col in inspector.get_columns(table)}
                for name, statement in columns.items():
                    if name not in existing:
                        conn.execute(text(statement))


def _cleanup_product_brands():
    """Sjednoti značku hromadným SQL UPDATE bez načítání všech produktů do RAM."""
    changed = Product.query.filter(Product.brand != 'BotyZaHubičku').update(
        {Product.brand: 'BotyZaHubičku'}, synchronize_session=False
    )
    if changed:
        db.session.commit()


def seed_data():
    _cleanup_product_brands()

    if not User.query.filter_by(email='admin@eshop2.local').first():
        admin = User(
            email='admin@eshop2.local',
            full_name='Admin BotyZaHubičku',
            password_hash=generate_password_hash('admin1234'),
            is_admin=True,
        )
        db.session.add(admin)

    if Category.query.count() == 0:
        categories = [
            Category(name='Tenisky', slug='tenisky', image_url=PRODUCT_IMAGES[0], description='Streetwear a daily tenisky.'),
            Category(name='Běžecké boty', slug='bezecke-boty', image_url=PRODUCT_IMAGES[1], description='Lehké modely pro běh i chůzi.'),
            Category(name='Kotníkové boty', slug='kotnikove-boty', image_url=PRODUCT_IMAGES[2], description='Vyšší střih a výrazný look.'),
            Category(name='Sandály', slug='sandaly', image_url=PRODUCT_IMAGES[3], description='Vzdušné modely na léto.'),
            Category(name='Dámské', slug='damske', image_url=PRODUCT_IMAGES[4], description='Vybrané trendy dámské modely.'),
            Category(name='Pánské', slug='panske', image_url=PRODUCT_IMAGES[5], description='Pánské modely do města i na cestu.'),
        ]
        db.session.add_all(categories)
        db.session.flush()

        demo_products = [
            ('Nike City Pulse', 'BotyZaHubičku', 1890, 2390, categories[0].id, PRODUCT_IMAGES[0], True),
            ('Urban Sprint X', 'BotyZaHubičku', 2190, 2690, categories[1].id, PRODUCT_IMAGES[1], True),
            ('Street Flex Mid', 'BotyZaHubičku', 2490, 2990, categories[2].id, PRODUCT_IMAGES[2], True),
            ('Coast Walk Air', 'BotyZaHubičku', 1490, 0, categories[3].id, PRODUCT_IMAGES[3], False),
            ('Glow Step Women', 'BotyZaHubičku', 1990, 2490, categories[4].id, PRODUCT_IMAGES[4], True),
            ('Core Runner Men', 'BotyZaHubičku', 2290, 2890, categories[5].id, PRODUCT_IMAGES[5], True),
            ('Cloud Motion', 'BotyZaHubičku', 2590, 3190, categories[0].id, PRODUCT_IMAGES[6], True),
            ('Velvet Pace', 'BotyZaHubičku', 2090, 2590, categories[4].id, PRODUCT_IMAGES[7], False),
        ]
        for idx, (name, brand, price, original, category_id, image, featured) in enumerate(demo_products):
            product = Product(
                name=name,
                slug=unique_slug(Product, name),
                brand=brand,
                short_description='Moderní pohodlné boty na každý den s měkkým došlapem a čistým retail vzhledem.',
                description='Prémiově působící model se zaměřením na pohodlí, styl a univerzální použití. Vhodný do města, na cesty i na každodenní nošení.',
                price=price,
                original_price=original,
                image=image,
                gallery=image,
                stock=18 + idx,
                featured=featured,
                active=True,
                category_id=category_id,
            )
            db.session.add(product)
            db.session.flush()
            for size in ['36', '37', '38', '39', '40', '41', '42', '43', '44', '45']:
                db.session.add(ProductSize(product_id=product.id, size=size, stock=3 + idx % 4))

    defaults = {
        'site_name': 'BotyZaHubičku',
        'meta_description': 'BotyZaHubičku – česká značka a e-shop s dostupnou obuví. Doprava zdarma ke každé objednávce.',
        'logo_url': 'logo-bzh.svg',
        'promo_bar': 'Česká značka BotyZaHubičku • Doprava zdarma ke každé objednávce',
        'search_placeholder': 'Hledat',
        'menu_items': 'Všechny boty,Běžecké,Dámské,Pánské,Sandály',
        'hero_badge': 'Česká značka • Doprava zdarma',
        'hero_title': 'BotyZaHubičku – česká značka obuvi',
        'hero_subtitle': 'Vybíráme obuv pro každodenní pohodlí a styl. Dopravu máte zdarma u každé objednávky.',
        'hero_primary_text': 'Nakupovat boty',
        'hero_secondary_text': 'Produkty',
        'hero_feature_1': 'Pečlivý výběr modelů',
        'hero_feature_2': 'Kontrola při příjmu',
        'hero_feature_3': 'Doprava vždy zdarma',
        'hero_image_url': 'https://images.unsplash.com/photo-1542291026-7eec264c27ff?auto=format&fit=crop&w=1600&q=80',
        'hero_stat_1_title': 'Doprava zdarma',
        'hero_stat_1_text': 'u každé objednávky',
        'hero_stat_2_title': 'Nové modely',
        'hero_stat_2_text': 'pravidelně skladem',
        'categories_title': 'Nakupujte podle kategorií',
        'categories_subtitle': 'Každá kategorie má vlastní fotku a vlastní styl.',
        'featured_title': 'Top produkty',
        'featured_subtitle': 'Výběr hlavních modelů pro homepage.',
        'newest_title': 'Novinky',
        'newest_subtitle': 'Nově přidané modely a čerstvé kusy.',
        'contact_email': 'info@botyzahubicku.cz',
        'domain_name': 'botyzahubicku.cz',
        'site_url': 'https://botyzahubicku.cz',
        'footer_affiliate_label': 'Affiliate',
        'footer_affiliate_url': '/affiliate',
        'bank_account': '2301234567/2010',
        'bank_iban': 'CZ6508000000192000145399',
        'payment_sync_secret': '',
        'delivery_text': 'Doprava zdarma ke každé objednávce bez minimální hodnoty nákupu. Doručení 8–12 dní.',
        'smtp_host': '',
        'smtp_port': '587',
        'smtp_username': '',
        'smtp_password': '',
        'smtp_sender': 'info@botyzahubicku.cz',
        'smtp_use_tls': '1',
        'sumool_enabled': '0',
        'sumool_base_url': '',
        'sumool_tokenkeys': '',
        'sumool_tokens': '',
        'sumool_user_id': '',
        'sumool_currency': 'CZK',
        'sumool_default_country': 'CZ',
        'sumool_store_no': '',
        'sumool_logistic_name': '',
        'sumool_logistic_mode_code': '',
        'woocommerce_enabled': '0',
        'woocommerce_base_url': '',
        'woocommerce_consumer_key': '',
        'woocommerce_consumer_secret': '',
        'woocommerce_order_status': 'processing',
        'woocommerce_auto_sync_products': '1',
        'woocommerce_sku_prefix': 'BZH',
        'woocommerce_currency': 'CZK',
        'woocommerce_default_country': 'CZ',
        'supplier_report_enabled': '1',
        'supplier_report_email': 'fullerko@seznam.cz',
        'supplier_report_hour': '0',
        'supplier_report_minute': '0',
        'supplier_report_timezone': 'Europe/Prague',
        'supplier_report_only_paid': '1',
        'emailing_sender_name': 'BotyZaHubičku',
        'emailing_reply_to': '',
        'emailing_batch_size': '50',
        'emailing_delay_seconds': '0',
        'emailing_max_attachment_mb': '10',
        'seo_generator_enabled': '0',
        'seo_generator_hour': '6',
        'seo_generator_minute': '0',
        'seo_generator_timezone': 'Europe/Prague',
        'seo_generate_blogs_per_day': '10',
        'seo_generate_categories_per_day': '10',
        'seo_auto_publish': '0',
        'seo_min_quality_to_publish': '80',
        'seo_min_products_per_landing': '3',
    }
    for key, value in defaults.items():
        if not SiteSetting.query.filter_by(key=key).first():
            db.session.add(SiteSetting(key=key, value=value))


    shipping_setting_updates = {
        'promo_bar': ('Doprava zdarma od 1199 Kč', 'Česká značka BotyZaHubičku • Doprava zdarma ke každé objednávce'),
        'hero_badge': ('Doprava zdarma od 1199 Kč', 'Česká značka • Doprava zdarma'),
        'hero_stat_1_title': ('Doprava zdarma od 1199 Kč', 'Doprava zdarma'),
        'hero_stat_1_text': ('při nákupu nad limit', 'u každé objednávky'),
        'hero_feature_1': ('Balíkovna balík do ruky', 'Pečlivý výběr modelů'),
        'delivery_text': ('Doručení 8–12 dní. Balíkovna balík do ruky za 99 Kč, od 1199 Kč zdarma.', 'Doprava zdarma ke každé objednávce bez minimální hodnoty nákupu. Doručení 8–12 dní.'),
        'meta_description': ('BotyZaHubičku – stylový e-shop s botami, dopravou zdarma a přehledným adminem.', 'BotyZaHubičku – česká značka a e-shop s dostupnou obuví. Doprava zdarma ke každé objednávce.'),
    }
    for key, (old_value, new_value) in shipping_setting_updates.items():
        row = SiteSetting.query.filter_by(key=key).first()
        if row and row.value == old_value:
            row.value = new_value

    if AffiliatePartner.query.count() == 0:
        pepa = AffiliatePartner(name='Pepa', email='pepa@affiliate.local', instagram='@pepa', note='Ukázkový partner')
        ondra = AffiliatePartner(name='Ondra', email='ondra@affiliate.local', instagram='@ondra', note='Ukázkový partner')
        db.session.add_all([pepa, ondra])
        db.session.flush()
        db.session.add_all([
            Coupon(code='PEPA5', label='Pepa 5+5', description='5 % sleva klient + 5 % partner', discount_percent_client=5, commission_percent_partner=5, affiliate_partner_id=pepa.id),
            Coupon(code='ONDRA10', label='Ondra 10/0', description='10 % klient + 0 % partner', discount_percent_client=10, commission_percent_partner=0, affiliate_partner_id=ondra.id),
            Coupon(code='ONDRA5', label='Ondra 0/10', description='0 % klient + 10 % partner', discount_percent_client=0, commission_percent_partner=10, affiliate_partner_id=ondra.id),
            Coupon(code='VIP10', label='VIP 10/0', description='10 % klient bez partnera', discount_percent_client=10, commission_percent_partner=0, affiliate_partner_id=None),
        ])

    if Coupon.query.count() == 0:
        db.session.add(Coupon(code='WELCOME5', label='Welcome', description='5 % klient bez partnera', discount_percent_client=5, commission_percent_partner=0, affiliate_partner_id=None))

    db.session.commit()

    try:
        from .emailing_service import sync_existing_contacts
        sync_existing_contacts()
    except Exception:
        db.session.rollback()
