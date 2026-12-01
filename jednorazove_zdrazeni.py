#!/usr/bin/env python3
"""
Jednorazové zvýšení cen produktů o 300 Kč a aktualizace textů dopravy/brandingu.
Spusťte z kořenové složky projektu:
    py jednorazove_zdrazeni.py
nebo s cestou k SQLite databázi:
    py jednorazove_zdrazeni.py "instance/eshop.db"

Skript si před změnou vytvoří zálohu databáze. Opakované spuštění je bezpečné:
po prvním úspěšném běhu sa marker uloží do tabulky site_setting a ceny se znovu
nezvýší.
"""
import os
import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

MIGRATION_KEY = "bzh_price_increase_300_done_20261201"
DEFAULT_DB = os.environ.get("BZH_DB_PATH", "/data/eshop.db")
INCREASE = 300.0

SETTING_UPDATES = {
    "site_name": "BotyZaHubičku",
    "hero_title": "BotyZaHubičku – česká značka obuvi",
    "hero_subtitle": "Vybíráme obuv pro každodenní pohodlí a styl. Dopravu máte zdarma u každé objednávky.",
    "hero_badge": "Česká značka • Doprava zdarma",
    "promo_bar": "Česká značka BotyZaHubičku • Doprava zdarma ke každé objednávce",
    "delivery_text": "Doprava zdarma ke každé objednávce bez minimální hodnoty nákupu. Doručení 8–12 dní.",
    "hero_feature_1": "Pečlivý výběr modelů",
    "hero_feature_2": "Kontrola při příjmu",
    "hero_feature_3": "Doprava vždy zdarma",
    "hero_stat_1_title": "Doprava zdarma",
    "hero_stat_1_text": "u každé objednávky",
    "meta_description": "BotyZaHubičku – česká značka a e-shop s dostupnou obuví. Pečlivý výběr modelů, kontrola při příjmu a doprava zdarma ke každé objednávce.",
}

def main():
    db_path = Path(sys.argv[1] if len(sys.argv) > 1 else DEFAULT_DB).expanduser()
    if not db_path.is_file():
        raise SystemExit(
            f"Databázi jsem nenašel: {db_path}\n"
            "Na Renderu použijte výchozí cestu /data/eshop.db, "
            "nebo spusťte skript s přesnou cestou k souboru SQLite."
        )

    con = sqlite3.connect(str(db_path))
    try:
        tables = {row[0] for row in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )}
        if "product" not in tables:
            raise SystemExit("V databázi chybí tabulka product. Nebudu nic měnit.")

        columns = {row[1] for row in con.execute("PRAGMA table_info(product)")}
        if not {"id", "price"}.issubset(columns):
            raise SystemExit("Tabulka product nemá očekávané sloupce id a price.")

        if "site_setting" not in tables:
            con.execute(
                'CREATE TABLE site_setting (id INTEGER PRIMARY KEY, "key" VARCHAR(80) UNIQUE NOT NULL, value TEXT NOT NULL)'
            )
            con.commit()

        done = con.execute(
            'SELECT value FROM site_setting WHERE "key"=?', (MIGRATION_KEY,)
        ).fetchone()
        if done:
            print("Ceny už byly jednou zvýšeny o 300 Kč. Nic jsem neměnil.")
            return

        backup = db_path.with_name(
            db_path.name + ".before_price_increase_300_" +
            datetime.now().strftime("%Y%m%d_%H%M%S") + ".bak"
        )
        con.commit()
        con.close()
        shutil.copy2(db_path, backup)
        con = sqlite3.connect(str(db_path))

        con.execute("BEGIN IMMEDIATE")
        product_count = con.execute("SELECT COUNT(*) FROM product").fetchone()[0]
        con.execute("UPDATE product SET price = ROUND(COALESCE(price, 0) + ?, 2)", (INCREASE,))

        # Pokud projekt používá samostatné veřejné nabídky, upravíme i jejich ceny.
        listing_count = 0
        if "public_product_listing" in tables:
            listing_columns = {row[1] for row in con.execute("PRAGMA table_info(public_product_listing)")}
            if "price" in listing_columns:
                listing_count = con.execute(
                    "SELECT COUNT(*) FROM public_product_listing"
                ).fetchone()[0]
                con.execute(
                    "UPDATE public_product_listing SET price = ROUND(COALESCE(price, 0) + ?, 2)",
                    (INCREASE,)
                )

        for key, value in SETTING_UPDATES.items():
            con.execute(
                'INSERT INTO site_setting ("key", value) VALUES (?, ?) '
                'ON CONFLICT("key") DO UPDATE SET value=excluded.value',
                (key, value)
            )

        con.execute(
            'INSERT INTO site_setting ("key", value) VALUES (?, ?)',
            (MIGRATION_KEY, f"done; increase={INCREASE:.2f}; products={product_count}")
        )
        con.commit()

        print("Hotovo.")
        print(f"Zvýšeno o 300 Kč: {product_count} produktů.")
        if listing_count:
            print(f"Zvýšeny i veřejné nabídky: {listing_count}.")
        print(f"Záloha databáze: {backup}")
        print("Další spuštění ceny znovu nezvýší.")
    except Exception:
        try:
            con.rollback()
        except Exception:
            pass
        raise
    finally:
        try:
            con.close()
        except Exception:
            pass

if __name__ == "__main__":
    main()
