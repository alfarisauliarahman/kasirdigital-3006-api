#!/usr/bin/env python3
"""Build static paginated REST JSON endpoints for KasirDigital 3006."""

from __future__ import annotations

import argparse
import html
import json
import math
import shutil
from collections import defaultdict
from pathlib import Path
from typing import Any

SNAPSHOT_ID = "aeon-20261126"
PAGE_SIZE = 20
ADULT_CATEGORY_KEYS = frozenset({
    "cigarette-accessories-21-21",
    "alcohol-21",
    "adults-health-product-21",
})

LEAN_FIELDS = (
    "id",
    "sku",
    "name",
    "price",
    "original_price",
    "currency",
    "category_key",
    "category",
    "quantity_text",
    "image_url",
)


def is_21_plus_product(product: dict[str, Any]) -> bool:
    name = product.get("name") or ""
    category_key = product.get("category_key") or ""
    return name.startswith("[21+]") or category_key in ADULT_CATEGORY_KEYS


def is_21_plus_category(category: dict[str, Any]) -> bool:
    key = category.get("key") or ""
    name = category.get("name") or ""
    return key in ADULT_CATEGORY_KEYS or "(21+)" in name


def to_lean_product(product: dict[str, Any]) -> dict[str, Any]:
    raw_qty = product.get("quantity_text") or []
    qty_list = [str(item) for item in raw_qty] if isinstance(raw_qty, list) else [str(raw_qty)]
    return {
        "id": product.get("id"),
        "sku": product.get("sku"),
        "name": product.get("name"),
        "price": product.get("price"),
        "original_price": product.get("original_price"),
        "currency": product.get("currency"),
        "category_key": product.get("category_key"),
        "category": product.get("category"),
        "quantity_text": qty_list,
        "image_url": product.get("image_url"),
    }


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
    Static REST JSON API serving <strong>{total_products:,}</strong> Indonesian retail products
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
        <td>Paginated product slice (20 items/page, <code>1..{total_pages}</code>, non-21+ sorted A&ndash;Z first)</td>
      </tr>
      <tr>
        <td><a href="categories.json"><code>GET /categories.json</code></a></td>
        <td>Named retail categories sorted A&ndash;Z with 21+ categories at the end</td>
      </tr>
      <tr>
        <td><a href="by-category/tea.json"><code>GET /by-category/{{key}}.json</code></a></td>
        <td>All products belonging to category <code>{{key}}</code> (e.g. <code>tea.json</code>)</td>
      </tr>
      <tr>
        <td><a href="products.json"><code>GET /products.json</code></a></td>
        <td>Full minified catalog ({total_products:,} products) for bulk sync</td>
      </tr>
    </tbody>
  </table>

  <h2>Product Schema (10 fields)</h2>
  <pre><code>{{
  "id": "aeon-198798",
  "sku": "9530966",
  "name": "100 Plus Active Isotonic Drink Pet 350Ml",
  "price": 6800,
  "original_price": null,
  "currency": "IDR",
  "category_key": "energy-isotonic-drinks",
  "category": "Energy &amp; Isotonic Drinks",
  "quantity_text": ["350Ml"],
  "image_url": "https://..."
}}</code></pre>
</body>
</html>
"""


def build_api(source_dir: Path, docs_dir: Path) -> None:
    products_path = source_dir / "products.json"
    categories_path = source_dir / "categories.json"

    with products_path.open("r", encoding="utf-8") as f:
        raw_products_doc = json.load(f)
    raw_products: list[dict[str, Any]] = (
        raw_products_doc["products"]
        if isinstance(raw_products_doc, dict)
        else raw_products_doc
    )

    with categories_path.open("r", encoding="utf-8") as f:
        raw_categories_doc = json.load(f)
    raw_categories: list[dict[str, Any]] = (
        raw_categories_doc["categories"]
        if isinstance(raw_categories_doc, dict)
        else raw_categories_doc
    )

    # Fix [21+] ordering bug: non-21+ products sorted A-Z first, then 21+ sorted A-Z.
    sorted_raw = sorted(
        raw_products,
        key=lambda p: (
            1 if is_21_plus_product(p) else 0,
            (p.get("name") or "").casefold(),
            str(p.get("id") or ""),
        ),
    )

    lean_products = [to_lean_product(p) for p in sorted_raw]
    total_products = len(lean_products)
    total_pages = math.ceil(total_products / PAGE_SIZE)

    # Clean output directory so stale pages/categories never linger.
    if docs_dir.exists():
        shutil.rmtree(docs_dir)
    docs_dir.mkdir(parents=True, exist_ok=True)

    # 1. .nojekyll
    (docs_dir / ".nojekyll").write_text("", encoding="utf-8")

    # 2. health.json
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

    # 3. categories.json (non-null, non-empty name and product_count > 0; 21+ at the end)
    cat_label_by_key: dict[str, str | None] = {}
    for c in raw_categories:
        key = c.get("key")
        if key:
            cat_label_by_key[key] = c.get("name")

    named_categories = [
        {
            "key": c["key"],
            "name": c["name"],
            "product_count": int(c["product_count"]),
        }
        for c in raw_categories
        if c.get("key")
        and isinstance(c.get("name"), str)
        and c["name"].strip() != ""
        and int(c.get("product_count") or 0) > 0
    ]
    named_categories.sort(
        key=lambda c: (1 if is_21_plus_category(c) else 0, c["name"].casefold())
    )
    write_json(docs_dir / "categories.json", {"categories": named_categories})

    # 4. pages/{page}.json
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

    # 5. by-category/{key}.json for every category key across products & categories.json
    products_by_cat: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for raw_p, lean_p in zip(sorted_raw, lean_products):
        keys: set[str] = set()
        if raw_p.get("category_key"):
            keys.add(raw_p["category_key"])
        for c in raw_p.get("categories") or []:
            ck = c.get("key")
            if ck:
                keys.add(ck)
                if ck not in cat_label_by_key or cat_label_by_key[ck] is None:
                    cat_label_by_key[ck] = c.get("name")
        for ck in keys:
            products_by_cat[ck].append(lean_p)

    all_category_keys = sorted(set(cat_label_by_key.keys()) | set(products_by_cat.keys()))
    for key in all_category_keys:
        items = products_by_cat.get(key, [])
        label = cat_label_by_key.get(key)
        write_json(
            docs_dir / "by-category" / f"{key}.json",
            {
                "category_key": key,
                "category": label,
                "total": len(items),
                "products": items,
            },
        )

    # 6. products.json (full minified catalog)
    write_json(
        docs_dir / "products.json",
        {
            "total": total_products,
            "snapshot": SNAPSHOT_ID,
            "products": lean_products,
        },
    )

    # 7. index.html
    (docs_dir / "index.html").write_text(
        build_index_html(total_products, total_pages, len(named_categories)),
        encoding="utf-8",
    )

    print(
        f"Built static API in {docs_dir}: "
        f"{total_products} products, {total_pages} pages, "
        f"{len(named_categories)} listed categories, {len(all_category_keys)} by-category files."
    )


def main() -> None:
    repo_root = Path(__file__).resolve().parent
    default_source = repo_root.parent / "scraping-lab" / "output-aeon-full"
    default_docs = repo_root / "docs"

    parser = argparse.ArgumentParser(description="Build static KasirDigital 3006 REST API.")
    parser.add_argument("--source-dir", type=Path, default=default_source)
    parser.add_argument("--docs-dir", type=Path, default=default_docs)
    args = parser.parse_args()

    build_api(args.source_dir, args.docs_dir)


if __name__ == "__main__":
    main()
