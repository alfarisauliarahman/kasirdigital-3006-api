#!/usr/bin/env python3
"""Build static paginated REST JSON endpoints for KasirDigital 3006 from DuckDB OpenFacts catalog."""

from __future__ import annotations

import argparse
import html
import json
import math
import re
import shutil
from collections import defaultdict
from pathlib import Path
from typing import Any

import duckdb

SNAPSHOT_ID = "openfacts-sea-20261214"
PAGE_SIZE = 20
TARGET_TOTAL = 27500

SHOWCASE_BRAND_KEYWORDS = (
    ("8886008101053", "aqua 600"),
    ("0089686010824", "indomie"),
    ("89960013", "teh pucuk"),
    ("89980090", "ultra milk"),
    ("8992761", "teh botol"),
    ("8992753", "chitato"),
    ("8992760", "pocari"),
    ("8991002", "silverqueen"),
    ("8992775", "good day"),
    ("89960016", "le minerale"),
    ("89960014", "energen"),
    ("8992779", "beng-beng"),
    ("8998866", "mie sedaap"),
    ("8992696", "bear brand"),
    ("8992759", "frisian flag"),
    ("8999999", "bango"),
    ("8993175", "yakult"),
    ("8992741", "kapal api"),
    ("8992745", "milo"),
    ("8997240", "oatside"),
)

CATEGORY_DEFINITIONS = {
    "minuman": "Minuman",
    "kopi-teh": "Kopi & Teh",
    "susu-olahan": "Susu & Olahan",
    "makanan-mie": "Makanan & Mie",
    "snack-biskuit": "Snack & Biskuit",
    "bumbu-sembako": "Bumbu & Sembako",
    "perawatan-kecantikan": "Perawatan & Kecantikan",
    "kebutuhan-rumah": "Kebutuhan Rumah",
    "makanan-hewan": "Makanan Hewan",
    "lainnya": "Lainnya",
}

BLOCKED_NAME_KEYWORDS = (
    "cigarette",
    "rokok",
    "tobacco",
    "nicotine",
    "vape",
    "beer",
    "wine",
    "whisky",
    "whiskey",
    "vodka",
    "gin ",
    "liqueur",
    "alcohol",
    "bir ",
)


def clean_text(raw: Any) -> str:
    if raw is None:
        return ""
    text = re.sub(r"[\t\r\n]+", " ", str(raw))
    text = re.sub(r"\s{2,}", " ", text).strip()
    return text


def format_product_name(name: str, brands: str) -> str:
    cleaned_name = clean_text(name)
    cleaned_brands = clean_text(brands)
    if not cleaned_brands:
        return cleaned_name

    primary_brand = clean_text(cleaned_brands.split(",")[0])
    if len(primary_brand) < 2 or primary_brand.lower() in {"unknown", "none", "n/a"}:
        return cleaned_name

    name_lower = cleaned_name.lower()
    brand_lower = primary_brand.lower()
    if brand_lower in name_lower:
        return cleaned_name

    # Avoid overly long prefixes if name is already descriptive.
    if len(cleaned_name) <= 18 or brand_lower in {
        "indomie",
        "aqua",
        "ultra",
        "chitato",
        "energen",
        "kapal api",
        "frisian flag",
        "sedaap",
        "bango",
        "milo",
        "oreo",
        "yakult",
    }:
        return f"{primary_brand.title() if primary_brand.islower() else primary_brand} {cleaned_name}"
    return cleaned_name


def is_clean_retail_product(name: str, categories: str) -> bool:
    if len(name) < 2:
        return False
    lowered_name = name.lower()
    lowered_cats = categories.lower()
    if lowered_name in {"unknown", "product", "test", "none", "null", "n/a"}:
        return False
    combined = f"{lowered_name} {lowered_cats}"
    return not any(word in combined for word in BLOCKED_NAME_KEYWORDS)


def classify_category(source: str, categories: str, name: str) -> str:
    if source == "petfood":
        return "makanan-hewan"
    if source == "beauty":
        return "perawatan-kecantikan"

    hay = f"{categories} {name}".lower()
    if source == "products":
        if any(
            k in hay
            for k in (
                "shampoo",
                "soap",
                "sabun",
                "lotion",
                "cosmetic",
                "toothpaste",
                "pasta gigi",
                "deodorant",
                "facial",
                "skin",
            )
        ):
            return "perawatan-kecantikan"
        return "kebutuhan-rumah"

    if any(
        k in hay
        for k in (
            "noodle",
            "mie",
            "indomie",
            "mi goreng",
            "sedaap",
            "pasta",
            "rice",
            "beras",
            "cereal",
            "sereal",
            "oats",
            "bread",
            "roti",
            "porridge",
            "bubur",
        )
    ):
        return "makanan-mie"
    if any(k in hay for k in ("coffee", "kopi", "tea", "teh", "matcha", "latte", "kapal api", "good day")):
        return "kopi-teh"
    if any(
        k in hay
        for k in (
            "milk",
            "susu",
            "dairy",
            "yogurt",
            "yakult",
            "cheese",
            "keju",
            "oatside",
            "ultra milk",
            "bear brand",
            "frisian",
            "energen",
            "milo",
        )
    ):
        return "susu-olahan"
    if any(
        k in hay
        for k in (
            "mineral water",
            "air mineral",
            "aqua",
            "le minerale",
            "beverage",
            "isotonic",
            "pocari",
            "100 plus",
            "minuman",
            "juice",
            "soda",
            "sirup",
            "syrup",
            "soft drink",
        )
    ):
        return "minuman"
    if any(
        k in hay
        for k in (
            "snack",
            "biscuit",
            "biskuit",
            "cookie",
            "wafer",
            "chip",
            "keripik",
            "cracker",
            "chocolate",
            "coklat",
            "candy",
            "permen",
            "chitato",
            "oreo",
            "beng",
            "pocky",
            "silverqueen",
            "sweet",
        )
    ):
        return "snack-biskuit"
    if any(
        k in hay
        for k in (
            "sauce",
            "kecap",
            "sambal",
            "saos",
            "oil",
            "minyak",
            "sugar",
            "gula",
            "salt",
            "garam",
            "flour",
            "tepung",
            "seasoning",
            "bumbu",
            "spice",
            "bango",
            "royco",
            "bimoli",
            "condiment",
        )
    ):
        return "bumbu-sembako"
    return "lainnya"


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))


def build_index_html(total_products: int, total_pages: int, category_count: int) -> str:
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>KasirDigital 3006 Catalog API</title>
  <style>
    :root {{ color-scheme: light dark; }}
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      max-width: 820px;
      margin: 2.5rem auto;
      padding: 0 1.25rem;
      line-height: 1.6;
    }}
    code, pre {{
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      background: rgba(127, 127, 127, 0.14);
      border-radius: 6px;
    }}
    code {{ padding: 0.15rem 0.35rem; font-size: 0.92em; }}
    pre {{ padding: 0.9rem 1rem; overflow-x: auto; }}
    table {{ border-collapse: collapse; width: 100%; margin: 1rem 0; }}
    th, td {{ text-align: left; padding: 0.55rem 0.7rem; border-bottom: 1px solid rgba(127,127,127,0.25); }}
    .meta {{ opacity: 0.8; font-size: 0.95rem; }}
  </style>
</head>
<body>
  <h1>KasirDigital 3006 Catalog API</h1>
  <p class="meta">
    Static REST JSON API serving <strong>{total_products:,}</strong> real-barcode Southeast Asian &amp; Indonesian retail products (Open Food/Beauty/Products/PetFood Facts)
    across <strong>{total_pages:,}</strong> paginated pages and <strong>{category_count}</strong> categories.
    Snapshot: <code>{html.escape(SNAPSHOT_ID)}</code>.
  </p>

  <h2>Endpoints</h2>
  <table>
    <thead>
      <tr><th>Endpoint</th><th>Description</th></tr>
    </thead>
    <tbody>
      <tr>
        <td><a href="health.json"><code>GET /health.json</code></a></td>
        <td>API health, snapshot version, total products, page size, total pages</td>
      </tr>
      <tr>
        <td><a href="pages/1.json"><code>GET /pages/{{page}}.json</code></a></td>
        <td>Paginated product slice (20 items/page, <code>1..{total_pages}</code>)</td>
      </tr>
      <tr>
        <td><a href="categories.json"><code>GET /categories.json</code></a></td>
        <td>Named retail categories sorted A&ndash;Z</td>
      </tr>
      <tr>
        <td><a href="by-category/minuman.json"><code>GET /by-category/{{key}}.json</code></a></td>
        <td>All products belonging to category <code>{{key}}</code> (e.g. <code>minuman.json</code>)</td>
      </tr>
      <tr>
        <td><a href="products.json"><code>GET /products.json</code></a></td>
        <td>Full minified catalog ({total_products:,} products) for barcode lookup &amp; search</td>
      </tr>
    </tbody>
  </table>

  <h2>Product Schema (10 fields)</h2>
  <pre><code>{{
  "id": "off-8886008101053",
  "sku": "8886008101053",
  "name": "Aqua Botol 600 ml",
  "price": 0,
  "original_price": null,
  "currency": "IDR",
  "category_key": "minuman",
  "category": "Minuman",
  "quantity_text": ["600 ml"],
  "image_url": "https://images.openfoodfacts.org/..."
}}</code></pre>
</body>
</html>
"""


def select_products_from_duckdb(duckdb_path: Path, target_total: int) -> list[dict[str, Any]]:
    con = duckdb.connect(str(duckdb_path), read_only=True)
    sql = """
    WITH cleaned AS (
      SELECT
        source,
        trim(code) AS code,
        trim(product_name) AS product_name,
        trim(brands) AS brands,
        trim(categories) AS categories,
        trim(countries_tags) AS countries_tags,
        trim(image_url) AS image_url,
        trim(quantity) AS quantity,
        CASE
          WHEN code IN ('8886008101053', '0089686010824', '8996001382229', '8998009010202', '8992761139018')
            THEN 0
          WHEN source = 'food'
            AND (countries_tags LIKE '%indonesia%' OR code LIKE '899%' OR code LIKE '0089686%' OR code LIKE '089686%')
            AND image_url LIKE 'https://%'
            AND lower(product_name || ' ' || brands) NOT LIKE '%bioaqua%'
            AND lower(product_name || ' ' || brands) NOT LIKE '%water treatment%'
            AND regexp_matches(lower(product_name || ' ' || brands), '(aqua|indomie|teh botol|teh pucuk|ultra milk|milo|energen|chitato|oreo|pocari|yakult|silverqueen|good day|kapal api|le minerale|beng|pocky|bear brand|frisian flag|sedaap|bango|royco|bimoli|lifebuoy|pepsodent|oatside)')
            THEN 1
          WHEN (countries_tags LIKE '%indonesia%' OR code LIKE '899%' OR code LIKE '0089686%' OR code LIKE '089686%')
            AND image_url LIKE 'https://%'
            THEN 2
          WHEN (countries_tags LIKE '%indonesia%' OR code LIKE '899%' OR code LIKE '0089686%' OR code LIKE '089686%')
            THEN 3
          WHEN (code LIKE '888%' OR code LIKE '955%' OR code LIKE '885%')
            AND image_url LIKE 'https://%'
            AND length(trim(brands)) > 0
            THEN 4
          ELSE 5
        END AS priority
      FROM catalog
      WHERE regexp_matches(trim(code), '^[0-9]{8,14}$')
        AND length(trim(product_name)) >= 2
        AND (
          countries_tags LIKE '%indonesia%'
          OR code LIKE '899%'
          OR code LIKE '0089686%'
          OR code LIKE '089686%'
          OR code LIKE '888%'
          OR code LIKE '955%'
          OR code LIKE '885%'
        )
    )
    SELECT
      source, code, product_name, brands, categories, countries_tags, image_url, quantity, priority
    FROM cleaned
    ORDER BY priority ASC, (CASE WHEN length(image_url) > 0 THEN 0 ELSE 1 END) ASC, (CASE WHEN length(brands) > 0 THEN 0 ELSE 1 END) ASC, code ASC
    LIMIT ?
    """
    raw_rows = con.execute(sql, [target_total + 12000]).fetchall()
    con.close()

    dedup_keys: set[str] = set()
    selected_tier0: list[dict[str, Any]] = []
    selected_rest: list[dict[str, Any]] = []

    for source, code, raw_name, brands, categories, _countries, image_url, quantity, priority in raw_rows:
        norm_key = code.lstrip("0") or code
        if norm_key in dedup_keys:
            continue

        display_name = format_product_name(raw_name, brands)
        if not is_clean_retail_product(display_name, categories):
            continue

        dedup_keys.add(norm_key)
        cat_key = classify_category(source, categories, display_name)
        qty_clean = clean_text(quantity)
        img_clean = clean_text(image_url)
        item = {
            "id": f"off-{code}",
            "sku": code,
            "name": display_name,
            "price": 0,
            "original_price": None,
            "currency": "IDR",
            "category_key": cat_key,
            "category": CATEGORY_DEFINITIONS[cat_key],
            "quantity_text": [qty_clean] if qty_clean else [],
            "image_url": img_clean if img_clean.startswith("http") else None,
            "_priority": priority,
            "_brand_key": clean_text(brands).split(",")[0].strip().lower(),
        }
        if priority <= 1:
            selected_tier0.append(item)
        else:
            selected_rest.append(item)

        if len(selected_tier0) + len(selected_rest) >= target_total:
            break

    # Curate top 20 showcase diversity for Page 1 so distinct brands lead page 1.
    page1_showcase: list[dict[str, Any]] = []
    seen_brands: set[str] = set()
    leftover_tier0: list[dict[str, Any]] = []

    for item in selected_tier0:
        if item["_priority"] == 0:
            page1_showcase.append(item)
            if item["_brand_key"]:
                seen_brands.add(item["_brand_key"])
            seen_brands.add(item["name"].split()[0].lower())

    for item in selected_tier0:
        if item in page1_showcase:
            continue
        bkey = item["_brand_key"] or item["name"].split()[0].lower()
        first_word = item["name"].split()[0].lower()
        if (
            len(page1_showcase) < PAGE_SIZE
            and bkey not in seen_brands
            and first_word not in seen_brands
            and item["category_key"] != "perawatan-kecantikan"
        ):
            page1_showcase.append(item)
            seen_brands.add(bkey)
            seen_brands.add(first_word)
        else:
            leftover_tier0.append(item)

    remaining_pool = leftover_tier0 + selected_rest
    remaining_pool.sort(key=lambda p: (p["name"].casefold(), p["sku"]))
    combined = (page1_showcase + remaining_pool)[:target_total]

    for item in combined:
        item.pop("_priority", None)
        item.pop("_brand_key", None)

    return combined


def build_api(duckdb_path: Path, docs_dir: Path, target_total: int) -> None:
    lean_products = select_products_from_duckdb(duckdb_path, target_total)
    total_products = len(lean_products)
    total_pages = math.ceil(total_products / PAGE_SIZE)

    if docs_dir.exists():
        shutil.rmtree(docs_dir)
    docs_dir.mkdir(parents=True, exist_ok=True)

    (docs_dir / ".nojekyll").write_text("", encoding="utf-8")

    write_json(
        docs_dir / "health.json",
        {
            "status": "ok",
            "snapshot": SNAPSHOT_ID,
            "products": total_products,
            "page_size": PAGE_SIZE,
            "total_pages": total_pages,
        },
    )

    products_by_cat: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in lean_products:
        products_by_cat[item["category_key"]].append(item)

    named_categories = [
        {
            "key": key,
            "name": CATEGORY_DEFINITIONS[key],
            "product_count": len(products_by_cat[key]),
        }
        for key in CATEGORY_DEFINITIONS
        if len(products_by_cat[key]) > 0
    ]
    named_categories.sort(key=lambda c: c["name"].casefold())
    write_json(docs_dir / "categories.json", {"categories": named_categories})

    for page in range(1, total_pages + 1):
        start = (page - 1) * PAGE_SIZE
        end = start + PAGE_SIZE
        write_json(
            docs_dir / "pages" / f"{page}.json",
            {
                "page": page,
                "limit": PAGE_SIZE,
                "total": total_products,
                "total_pages": total_pages,
                "next_page": page + 1 if page < total_pages else None,
                "products": lean_products[start:end],
            },
        )

    for key, items in products_by_cat.items():
        write_json(
            docs_dir / "by-category" / f"{key}.json",
            {
                "category_key": key,
                "category": CATEGORY_DEFINITIONS[key],
                "total": len(items),
                "products": items,
            },
        )

    write_json(
        docs_dir / "products.json",
        {
            "total": total_products,
            "snapshot": SNAPSHOT_ID,
            "products": lean_products,
        },
    )

    (docs_dir / "index.html").write_text(
        build_index_html(total_products, total_pages, len(named_categories)),
        encoding="utf-8",
    )

    print(
        f"Built static API in {docs_dir}: "
        f"{total_products} products, {total_pages} pages, "
        f"{len(named_categories)} categories."
    )


def main() -> None:
    repo_root = Path(__file__).resolve().parent
    default_duckdb = repo_root.parent / "dataset-lab" / "output" / "catalog.duckdb"
    default_docs = repo_root / "docs"

    parser = argparse.ArgumentParser(description="Build static KasirDigital 3006 REST API with real EAN-13 barcodes.")
    parser.add_argument("--duckdb", type=Path, default=default_duckdb)
    parser.add_argument("--docs-dir", type=Path, default=default_docs)
    parser.add_argument("--total", type=int, default=TARGET_TOTAL)
    args = parser.parse_args()

    build_api(args.duckdb, args.docs_dir, args.total)


if __name__ == "__main__":
    main()
