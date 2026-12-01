#!/usr/bin/env python3
"""Jednorazova aktualizace katalogu BotyZaHubičku.

- Zvysi aktualni cenu vsech produktu presne o 300 Kc.
- Stejne posune i puvodni/preskrtnutou cenu, pokud je vyplnena, aby zustala zachovana sleva.
- Aktualizuje samostatne ceny skladovych a rucne vlozenych verejnych polozek.
- Sjednoti znacku ve vsech produktovych tabulkach na BotyZaHubičku.
- Vytvori zalohu DB a zaznam o provedeni; dalsi spusteni nic nepricte.

Spusteni z korenove slozky projektu:
    py jednorazove_zdrazeni.py "instance/eshop.db"
Na Renderu pouzijte skutecnou cestu k persistentni SQLite DB, obvykle /data/eshop.db.
"""
import os, shutil, sqlite3, sys
from datetime import datetime
from pathlib import Path

MIGRATION_KEY = 'bzh_catalog_update_300_brand_v12_20261201'
LEGACY_KEY = 'bzh_price_increase_300_done_20261201'
DEFAULT_DB = os.environ.get('BZH_DB_PATH', '/data/eshop.db')
INCREASE = 300.0
BRAND = 'BotyZaHubičku'

SETTING_UPDATES = {
    'site_name': BRAND,
    'hero_title': 'BotyZaHubičku – česká značka obuvi',
    'hero_subtitle': 'Vybíráme obuv pro každodenní pohodlí a styl. Dopravu máte zdarma u každé objednávky.',
    'hero_badge': 'Česká značka • Doprava zdarma',
    'promo_bar': 'Česká značka BotyZaHubičku • Doprava zdarma ke každé objednávce',
    'delivery_text': 'Doprava zdarma ke každé objednávce bez minimální hodnoty nákupu. Doručení 8–12 dní.',
    'hero_feature_1': 'Pečlivý výběr modelů',
    'hero_feature_2': 'Kontrola při příjmu',
    'hero_feature_3': 'Doprava vždy zdarma',
    'hero_stat_1_title': 'Doprava zdarma',
    'hero_stat_1_text': 'u každé objednávky',
    'meta_description': 'BotyZaHubičku – česká obchodní značka a e-shop s dostupnou obuví. Pečlivý výběr modelů, kontrola při příjmu a doprava zdarma ke každé objednávce.',
}

def cols(con, table):
    return {r[1] for r in con.execute(f'PRAGMA table_info("{table}")')}

def main():
    db_path = Path(sys.argv[1] if len(sys.argv) > 1 else DEFAULT_DB).expanduser()
    if not db_path.is_file():
        raise SystemExit(f'Databazi jsem nenasel: {db_path}. Zadejte presnou cestu k persistentni DB.')
    con = sqlite3.connect(str(db_path), timeout=30)
    try:
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if 'product' not in tables or not {'id','price','brand'}.issubset(cols(con,'product')):
            raise SystemExit('Tabulka product nema ocekavane sloupce id, price a brand. Nic nebylo zmeneno.')
        if 'site_setting' not in tables:
            con.execute('CREATE TABLE site_setting (id INTEGER PRIMARY KEY, "key" VARCHAR(80) UNIQUE NOT NULL, value TEXT NOT NULL)')
            tables.add('site_setting')
        done = con.execute('SELECT value FROM site_setting WHERE "key"=?',(MIGRATION_KEY,)).fetchone()
        if done:
            print('Tato aktualizace uz byla provedena. Ceny znovu nezvysuji.')
            return
        legacy = con.execute('SELECT value FROM site_setting WHERE "key"=?',(LEGACY_KEY,)).fetchone()
        if legacy:
            raise SystemExit('V databazi je zaznam po starsim skriptu pro +300 Kc. Pro jistotu jsem nic nemenil, aby nedoslo k dvojitemu zdrazeni. Poslete mi prosim vypis tohoto skriptu a overime ceny.')

        backup = db_path.with_name(db_path.name + '.before_bzh_v12_' + datetime.now().strftime('%Y%m%d_%H%M%S') + '.bak')
        con.commit(); con.close(); shutil.copy2(db_path, backup)
        con = sqlite3.connect(str(db_path), timeout=30)
        con.execute('BEGIN IMMEDIATE')
        product_count = con.execute('SELECT COUNT(*) FROM product').fetchone()[0]
        con.execute('UPDATE product SET price=ROUND(COALESCE(price,0)+?,2)',(INCREASE,))
        if 'original_price' in cols(con,'product'):
            con.execute('UPDATE product SET original_price=ROUND(original_price+?,2) WHERE COALESCE(original_price,0)>0',(INCREASE,))

        price_counts = {'product': product_count}
        brand_counts = {'product': con.execute('UPDATE product SET brand=? WHERE COALESCE(brand,\'\')<>?',(BRAND,BRAND)).rowcount}
        for table in ('store_stock_item','public_product_listing'):
            if table not in tables: continue
            c = cols(con,table)
            if 'price' in c:
                count = con.execute(f'SELECT COUNT(*) FROM "{table}" WHERE COALESCE(price,0)>0').fetchone()[0]
                con.execute(f'UPDATE "{table}" SET price=ROUND(price+?,2) WHERE COALESCE(price,0)>0',(INCREASE,))
                price_counts[table] = count
            if 'brand' in c:
                brand_counts[table] = con.execute(f'UPDATE "{table}" SET brand=? WHERE COALESCE(brand,\'\')<>?',(BRAND,BRAND)).rowcount
        if 'public_product_reservation' in tables and 'brand' in cols(con,'public_product_reservation'):
            brand_counts['public_product_reservation'] = con.execute("UPDATE public_product_reservation SET brand=? WHERE COALESCE(brand,'')<>?",(BRAND,BRAND)).rowcount

        for key,value in SETTING_UPDATES.items():
            con.execute('INSERT INTO site_setting ("key",value) VALUES (?,?) ON CONFLICT("key") DO UPDATE SET value=excluded.value',(key,value))
        summary = 'done; increase=300; prices=' + repr(price_counts) + '; brands=' + repr(brand_counts)
        con.execute('INSERT INTO site_setting ("key",value) VALUES (?,?)',(MIGRATION_KEY,summary))
        con.commit()
        print('Hotovo. Aktualizace byla provedena jednou.')
        print('Zdrazeni o 300 Kc:', price_counts)
        print('Sjednoceni znacek:', brand_counts)
        print('Zaloha databaze:', backup)
        print('Pri dalsim spusteni se ceny znovu nezvysi.')
    except Exception:
        try: con.rollback()
        except Exception: pass
        raise
    finally:
        try: con.close()
        except Exception: pass

if __name__ == '__main__': main()
