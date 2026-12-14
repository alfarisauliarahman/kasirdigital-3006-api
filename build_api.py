#!/usr/bin/env python3
"""Build static paginated REST JSON endpoints for KasirDigital 3006.

Merges the 27,107-product AEON Indonesian retail catalog (retaining original
Rupiah prices, images, and 84 named categories) with genuine EAN-13/UPC
barcodes matched from local Open Food/Beauty/Products/PetFood Facts DuckDB
and the Indonesian 1,000-barcode reference dataset.
"""

from __future__ import annotations

import argparse
import html
import json
import math
import re
import shutil
import time
import zipfile
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import duckdb

SNAPSHOT_ID = "aeon-openfacts-20261214"
PAGE_SIZE = 20
ADULT_CATEGORY_KEYS = frozenset({
    "cigarette-accessories-21-21",
    "alcohol-21",
    "adults-health-product-21",
})

SYNONYMS = {
    "botle": "botol",
    "btl": "botol",
    "bks": "bungkus",
    "klg": "kaleng",
    "sct": "sachet",
    "sach": "sachet",
    "pck": "pack",
    "tp": "kotak",
    "mi": "mie",
    "miinstan": "mie",
    "barbeque": "barbekiu",
    "bbq": "barbekiu",
    "choco": "cokelat",
    "chocolate": "cokelat",
    "coklat": "cokelat",
    "orig": "original",
    "ori": "original",
    "gr": "g",
    "gram": "g",
    "ltr": "l",
    "liter": "l",
    "litre": "l",
    "pcs": "pcs",
    "pc": "pcs",
    "flavour": "rasa",
    "flavor": "rasa",
    "chicken": "ayam",
    "fried": "goreng",
    "onion": "bawang",
    "sweet": "manis",
    "milk": "susu",
    "coffee": "kopi",
    "tea": "teh",
    "water": "air",
    "rtd": "",
    "pet": "botol",
    "can": "kaleng",
    "bottle": "botol",
    "ref": "refill",
    "karton": "dus",
    "biscuit": "biskuit",
    "biscuits": "biskuit",
    "chips": "keripik",
    "instant": "instan",
    "noodles": "mie",
    "noodle": "mie",
    "sugar": "gula",
    "oil": "minyak",
    "soap": "sabun",
    "shampoo": "sampo",
    "cheese": "keju",
    "strawberry": "stroberi",
    "orange": "jeruk",
    "apple": "apel",
    "mango": "mangga",
    "grape": "anggur",
    "greentea": "teh hijau",
    "creamy": "krim",
    "cream": "krim",
    "spicy": "pedas",
    "hot": "pedas",
    "unsweetened": "tawar",
    "honey": "madu",
    "white": "putih",
    "black": "hitam",
    "red": "merah",
    "green": "hijau",
    "blue": "biru",
    "gold": "emas",
    "classic": "klasik",
}

GENERIC_STOP = frozenset({
    "dan", "and", "with", "dengan", "untuk", "for", "rasa", "isi", "pcs",
    "the", "of", "in", "ml", "l", "g", "kg",
})

GENERIC_BRAND_PREFIX = frozenset({
    "bottle", "botol", "cup", "mini", "new", "promo", "bundling", "paket",
    "isi", "susu", "kopi", "teh", "air", "mie", "kecap", "minyak", "gula",
    "sabun", "sampo", "biskuit", "keripik", "cokelat", "wafer", "roti",
})

FLAVOR_VARIANT_TOKENS = frozenset({
    "cokelat", "stroberi", "karamel", "taro", "vanila", "vanilla", "moka",
    "mocca", "keju", "pedas", "tawar", "madu", "sapi", "ayam", "bawang",
    "soto", "rendang", "barbekiu", "matcha", "jeruk", "mangga", "apel",
    "anggur", "melon", "leci", "lemon", "blueberry", "matcha", "pandan",
    "durian", "kelapa", "cappucino", "cappuccino", "latte", "espresso",
    "oolong", "jasmine", "melati", "sambal", "balado", "kari", "curry",
})

FLAGSHIP_KEYWORDS = (
    "aqua botle 600ml",
    "indomie goreng special",
    "indomie goreng",
    "indomie ayam bawang",
    "chitato",
    "teh botol sosro 350",
    "ultra milk coklat",
    "bear brand rtd milk",
    "bango kecap manis",
    "le minerale air mineral 600ml",
    "good day",
    "kapal api",
    "pocky",
    "oreo",
    "silverqueen",
    "milo",
)

# Verified physical GS1 overrides where AEON naming collides or lacks an OpenFacts row.
EXACT_SKU_OVERRIDES = {
    "indomie goreng special 86gr": "0089686010824",
    "indomie ayam bawang 69 gr": "0089686010015",
    "montiss facial tissue 2ply 250s": "8993163502158",
    "caplang minyak kayu putih plus 120ml": "8993176110067",
}

PACK_RE = re.compile(
    r"(\d+)\s*[x\u00d7\*]\s*(\d+(?:[.,]\d+)?)\s*(ml|l|g|kg|pcs|s)?"
    r"|\b(ml|l|g|kg)\s*[x\u00d7\*]\s*(\d+)\b",
    re.I,
)
QTY_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(ml|l|g|kg)\b", re.I)
SPLIT_NUM_UNIT = re.compile(r"(\d+(?:[.,]\d+)?)(ml|gr|gram|kg|l|g|pcs|x)\b", re.I)
NON_ALNUM = re.compile(r"[a-z0-9]+")
BARCODE_RE = re.compile(r"^\d{8,14}$")


def is_valid_gs1_checkdigit(code: str) -> bool:
    if len(code) not in (8, 12, 13, 14) or not code.isdigit():
        return False
    body = code[:-1]
    check = int(code[-1])
    total = 0
    for idx, ch in enumerate(reversed(body)):
        digit = int(ch)
        total += digit * (3 if idx % 2 == 0 else 1)
    expected = (10 - (total % 10)) % 10
    return expected == check


def extract_qty_and_pack(text: str) -> tuple[bool, int, float | None, str | None]:
    t = html.unescape(text or "").lower()
    m = PACK_RE.search(t)
    is_multi = False
    pack_mult = 1
    qty_val: float | None = None
    qty_unit: str | None = None
    if m:
        is_multi = True
        if m.group(1):
            pack_mult = int(m.group(1))
            if m.group(3):
                val = float(m.group(2).replace(",", "."))
                u = m.group(3).lower()
                if u == "l":
                    val *= 1000
                    u = "ml"
                elif u == "kg":
                    val *= 1000
                    u = "g"
                qty_val, qty_unit = val, u
        elif m.group(5):
            pack_mult = int(m.group(5))
    if qty_val is None:
        qm = QTY_RE.search(t)
        if qm:
            val = float(qm.group(1).replace(",", "."))
            u = qm.group(2).lower()
            if u == "l":
                val *= 1000
                u = "ml"
            elif u == "kg":
                val *= 1000
                u = "g"
            qty_val, qty_unit = val, u
    return is_multi, pack_mult, qty_val, qty_unit


def word_tokens(text: str) -> list[str]:
    clean = html.unescape(text or "").lower()
    clean = SPLIT_NUM_UNIT.sub(r" \1 \2 ", clean)
    out: list[str] = []
    for tok in NON_ALNUM.findall(clean):
        mapped = SYNONYMS.get(tok, tok)
        if not mapped:
            continue
        for sub in mapped.split():
            if sub not in GENERIC_STOP and not sub.isdigit() and len(sub) >= 2:
                out.append(sub)
    return out


def load_xlsx_candidates(xlsx_path: Path) -> list[tuple[str, str, str, str, int]]:
    if not xlsx_path.exists():
        return []
    rows: list[tuple[str, str, str, str, int]] = []
    with zipfile.ZipFile(xlsx_path) as z:
        strings: list[str] = []
        if "xl/sharedStrings.xml" in z.namelist():
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
            for si in root.findall("s:si", ns):
                strings.append(
                    "".join(
                        t.text or ""
                        for t in si.iter("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t")
                    )
                )
        sheet = ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
        ns_uri = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
        for row in sheet.findall(f".//{ns_uri}row"):
            vals: list[str] = []
            for c in row.findall(f"{ns_uri}c"):
                t = c.attrib.get("t")
                v = c.find(f"{ns_uri}v")
                if v is None or v.text is None:
                    vals.append("")
                elif t == "s":
                    vals.append(strings[int(v.text)])
                else:
                    vals.append(v.text)
            if len(vals) >= 2 and BARCODE_RE.match(vals[0].strip()) and vals[1].strip():
                rows.append((vals[0].strip(), vals[1].strip(), "", "", 3))
    return rows


def match_aeon_barcodes(
    aeon: list[dict[str, Any]],
    duckdb_path: Path,
    xlsx_path: Path,
) -> dict[int, tuple[str, float, str, int]]:
    t0 = time.time()
    aeon_info = []
    df: Counter[str] = Counter()
    brand_to_aeon: dict[str, list[int]] = defaultdict(list)

    for idx, p in enumerate(aeon):
        name = html.unescape(p.get("name") or "")
        toks = word_tokens(name)
        is_multi, pack_mult, qty_val, qty_unit = extract_qty_and_pack(
            name + " " + " ".join(str(x) for x in (p.get("quantity_text") or []))
        )
        brand_token = None
        for t in toks:
            if t not in GENERIC_BRAND_PREFIX:
                brand_token = t
                break
        if brand_token is None and toks:
            brand_token = toks[0]

        tok_set = set(toks)
        if qty_val and qty_unit:
            tok_set.add(f"{int(round(qty_val))}{qty_unit}")
        aeon_flavors = tok_set & FLAVOR_VARIANT_TOKENS

        aeon_info.append((
            idx, name, toks, brand_token, tok_set, aeon_flavors,
            is_multi, pack_mult, qty_val, qty_unit,
        ))
        for t in tok_set:
            df[t] += 1
        if brand_token:
            brand_to_aeon[brand_token].append(idx)

    brand_keys = set(brand_to_aeon.keys())
    top_cands_per_aeon: dict[int, dict[str, tuple[float, int, str, str]]] = defaultdict(dict)

    def eval_batch(rows: list[tuple[str, str, str, str, int]]) -> None:
        for code, pname, brands, qty, prio in rows:
            full_text = f"{brands} {pname}".strip() if brands else pname
            c_toks = word_tokens(full_text)
            if not c_toks:
                continue
            c_word_set = set(c_toks)
            matched_brands = [t for t in c_word_set if t in brand_keys]
            if not matched_brands:
                continue
            c_multi, c_pack, c_qval, c_qunit = extract_qty_and_pack(f"{pname} {qty}")
            c_set = set(c_word_set)
            if c_qval and c_qunit:
                c_set.add(f"{int(round(c_qval))}{c_qunit}")
            c_flavors = c_word_set & FLAVOR_VARIANT_TOKENS

            seen_a: set[int] = set()
            for brand in matched_brands:
                for a_idx in brand_to_aeon[brand]:
                    if a_idx in seen_a:
                        continue
                    seen_a.add(a_idx)
                    (
                        _, a_name, a_toks, a_brand, a_set, a_flavors,
                        a_multi, a_pack, a_qval, a_qunit,
                    ) = aeon_info[a_idx]

                    if a_brand not in c_word_set:
                        continue
                    shared_set = a_set & c_set
                    if len(shared_set) < 2:
                        continue
                    if a_multi != c_multi:
                        continue
                    if a_multi and c_multi and a_pack != c_pack:
                        continue

                    if a_flavors and c_flavors:
                        # Reject incompatible flavor variants (e.g. Choco vs Karamel).
                        if not (a_flavors & c_flavors) or (c_flavors - a_flavors and a_flavors - c_flavors):
                            continue

                    q_bonus = 0.0
                    if a_qval and c_qval:
                        diff = abs(a_qval - c_qval) / max(a_qval, c_qval)
                        if a_qunit != c_qunit or diff > 0.04:
                            continue
                        q_bonus = 0.45 if diff <= 0.01 else 0.25

                    shared_w = sum(1.0 / (1.0 + (df[t] ** 0.5) * 0.15) for t in shared_set)
                    aeon_w = sum(1.0 / (1.0 + (df[t] ** 0.5) * 0.15) for t in a_set)
                    cand_w = sum(1.0 / (1.0 + (df[t] ** 0.5) * 0.15) for t in c_set)
                    recall = shared_w / max(aeon_w, 1e-6)
                    precision = shared_w / max(cand_w, 1e-6)
                    f1 = (2 * recall * precision) / max(recall + precision, 1e-6)

                    min_f1 = 0.62 if prio == 0 else 0.52
                    if f1 < min_f1 and not (recall >= 0.72 and q_bonus > 0 and precision >= 0.40):
                        continue

                    gs1_valid = is_valid_gs1_checkdigit(code)
                    gs1_id_bonus = 0.18 if (code.startswith("899") or code.startswith("0089686") or code.startswith("089686")) else 0.0
                    check_bonus = 0.20 if gs1_valid else -0.15
                    first_bonus = 0.10 if (a_toks and c_toks and a_toks[0] == c_toks[0]) else 0.0
                    score = f1 + q_bonus + prio * 0.12 + gs1_id_bonus + check_bonus + first_bonus

                    bucket = top_cands_per_aeon[a_idx]
                    prev = bucket.get(code)
                    if prev is None or score > prev[0]:
                        if len(bucket) < 8 or score > min(v[0] for v in bucket.values()):
                            bucket[code] = (score, prio, full_text, qty)
                            if len(bucket) > 8:
                                worst = min(bucket, key=lambda k: bucket[k][0])
                                del bucket[worst]

    xlsx_rows = load_xlsx_candidates(xlsx_path)
    eval_batch(xlsx_rows)
    print(f"Matched after Indonesian xlsx ({len(xlsx_rows)} rows): {len(top_cands_per_aeon)} candidates")

    if duckdb_path.exists():
        con = duckdb.connect(str(duckdb_path), read_only=True)
        cur = con.execute("""
            SELECT code, product_name, coalesce(brands, ''), coalesce(quantity, ''),
                   CASE
                     WHEN code LIKE '899%' OR code LIKE '0089686%' OR code LIKE '089686%' OR lower(coalesce(countries_tags,'')) LIKE '%indonesia%' THEN 2
                     WHEN code LIKE '888%' OR code LIKE '885%' OR code LIKE '955%' OR lower(coalesce(countries_tags,'')) LIKE '%singapore%' OR lower(coalesce(countries_tags,'')) LIKE '%malaysia%' OR lower(coalesce(countries_tags,'')) LIKE '%thailand%' THEN 1
                     ELSE 0
                   END AS prio
            FROM catalog
            WHERE code IS NOT NULL AND product_name IS NOT NULL AND trim(product_name) != ''
              AND regexp_matches(code, '^[0-9]{8,14}$')
        """)
        while True:
            chunk = cur.fetchmany(200000)
            if not chunk:
                break
            eval_batch(chunk)
        con.close()

    edges: list[tuple[float, int, int, str, str]] = []
    for a_idx, bucket in top_cands_per_aeon.items():
        for code, (score, prio, cname, qty) in bucket.items():
            edges.append((score, prio, a_idx, code, f"{cname} ({qty})" if qty else cname))
    edges.sort(reverse=True)

    assigned: dict[int, tuple[str, float, str, int]] = {}
    used_codes: set[str] = set()
    for score, prio, a_idx, code, label in edges:
        if a_idx in assigned or code in used_codes:
            continue
        assigned[a_idx] = (code, score, label, prio)
        used_codes.add(code)

    print(f"Final 1-to-1 barcode assignments: {len(assigned)} / {len(aeon)} in {time.time() - t0:.1f}s")
    return assigned


def is_21_plus_product(product: dict[str, Any]) -> bool:
    name = product.get("name") or ""
    category_key = product.get("category_key") or ""
    return name.startswith("[21+]") or category_key in ADULT_CATEGORY_KEYS


def is_21_plus_category(category: dict[str, Any]) -> bool:
    key = category.get("key") or ""
    name = category.get("name") or ""
    return key in ADULT_CATEGORY_KEYS or "(21+)" in name


def has_real_image(product: dict[str, Any]) -> bool:
    url = (product.get("image_url") or "").lower()
    return bool(url) and "no-image-available" not in url


def flagship_rank(name: str) -> int:
    lower = name.lower()
    for idx, kw in enumerate(FLAGSHIP_KEYWORDS):
        if kw in lower:
            return idx
    return len(FLAGSHIP_KEYWORDS)


def to_lean_product(product: dict[str, Any], matched_sku: str | None = None) -> dict[str, Any]:
    raw_qty = product.get("quantity_text") or []
    qty_list = [str(item) for item in raw_qty] if isinstance(raw_qty, list) else [str(raw_qty)]
    clean_name = html.unescape(str(product.get("name") or ""))
    return {
        "id": product.get("id"),
        "sku": matched_sku if matched_sku else product.get("sku"),
        "name": clean_name,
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


def build_index_html(
    total_products: int,
    barcode_matched: int,
    total_pages: int,
    category_count: int,
) -> str:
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
    (with Rupiah pricing and <strong>{barcode_matched:,}</strong> products enriched with real EAN-13/UPC barcodes)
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
        <td>API health, snapshot version, total products, barcode matched count, total pages</td>
      </tr>
      <tr>
        <td><a href="pages/1.json"><code>GET /pages/{{page}}.json</code></a></td>
        <td>Paginated product slice (20 items/page, <code>1..{total_pages}</code>)</td>
      </tr>
      <tr>
        <td><a href="categories.json"><code>GET /categories.json</code></a></td>
        <td>Named retail categories sorted A-Z with 21+ categories at the end</td>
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
  "id": "aeon-1028348",
  "sku": "8886008101053",
  "name": "Aqua Botle 600Ml",
  "price": 3200,
  "original_price": null,
  "currency": "IDR",
  "category_key": "mineral-water",
  "category": "Mineral Water",
  "quantity_text": ["600Ml"],
  "image_url": "https://..."
}}</code></pre>
</body>
</html>
"""


def build_api(
    source_dir: Path,
    docs_dir: Path,
    duckdb_path: Path,
    xlsx_path: Path,
) -> None:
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

    matched = match_aeon_barcodes(raw_products, duckdb_path, xlsx_path)
    barcode_matched_count = len(matched)

    for idx, p in enumerate(raw_products):
        p["_orig_idx"] = idx
        override = EXACT_SKU_OVERRIDES.get(html.unescape(p.get("name") or "").strip().lower())
        p["_matched_sku"] = override or (matched[idx][0] if idx in matched else None)
        p["_matched_prio"] = 4 if override else (matched[idx][3] if idx in matched else -1)
        p["_match_label"] = "verified-gs1" if override else (matched[idx][2] if idx in matched else "")

    # Sort non-21+ items with matched real barcode + photo + flagship first,
    # keeping remaining non-21+ A-Z and 21+ at the end.
    sorted_raw = sorted(
        raw_products,
        key=lambda p: (
            1 if is_21_plus_product(p) else 0,
            0 if (p["_matched_sku"] and has_real_image(p)) else (1 if p["_matched_sku"] else 2),
            flagship_rank(p.get("name") or ""),
            (p.get("name") or "").casefold(),
            str(p.get("id") or ""),
        ),
    )

    lean_products = [to_lean_product(p, p["_matched_sku"]) for p in sorted_raw]
    total_products = len(lean_products)
    total_pages = math.ceil(total_products / PAGE_SIZE)

    print("Page 1 preview:")
    for item in lean_products[:20]:
        print(f"  {item['sku']:14s} | Rp{item['price']:>7} | {item['name']}")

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
            "barcode_matched": barcode_matched_count,
            "page_size": PAGE_SIZE,
            "total_pages": total_pages,
        },
    )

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

    write_json(
        docs_dir / "products.json",
        {
            "total": total_products,
            "snapshot": SNAPSHOT_ID,
            "products": lean_products,
        },
    )

    (docs_dir / "index.html").write_text(
        build_index_html(total_products, barcode_matched_count, total_pages, len(named_categories)),
        encoding="utf-8",
    )

    print(
        f"Built static API in {docs_dir}: "
        f"{total_products} products ({barcode_matched_count} real barcodes, "
        f"{sum(1 for p in lean_products if (p.get('price') or 0) > 0)} priced), "
        f"{total_pages} pages, {len(named_categories)} listed categories."
    )


def main() -> None:
    repo_root = Path(__file__).resolve().parent
    default_source = repo_root.parent / "scraping-lab" / "output-aeon-full"
    default_docs = repo_root / "docs"
    default_duckdb = repo_root.parent / "dataset-lab" / "output" / "catalog.duckdb"
    default_xlsx = repo_root.parent / "dataset-lab" / "output" / "id-barcode-1000.xlsx"

    parser = argparse.ArgumentParser(description="Build static KasirDigital 3006 REST API.")
    parser.add_argument("--source-dir", type=Path, default=default_source)
    parser.add_argument("--docs-dir", type=Path, default=default_docs)
    parser.add_argument("--duckdb-path", type=Path, default=default_duckdb)
    parser.add_argument("--xlsx-path", type=Path, default=default_xlsx)
    args = parser.parse_args()

    build_api(args.source_dir, args.docs_dir, args.duckdb_path, args.xlsx_path)


if __name__ == "__main__":
    main()
