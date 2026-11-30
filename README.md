# KasirDigital 3006 Catalog API

Static paginated REST JSON API serving **27,107** Indonesian retail products for the **KasirDigital** POS mobile application, hosted via GitHub Pages from `docs/`.

Live base URL: `https://alfarisauliarahman.github.io/kasirdigital-3006-api/`

## Endpoints

| Endpoint | Description |
| --- | --- |
| `GET /health.json` | Health check, snapshot ID (`aeon-20261126`), total products (`27107`), `page_size` (`20`), `total_pages` (`1356`). |
| `GET /pages/{page}.json` | Paginated product slice (`page=1..1356`, 20 items/page, last page has 7 items and `next_page: null`). |
| `GET /categories.json` | 84 named retail categories with `product_count > 0`, sorted A–Z with `21+` categories placed at the end. |
| `GET /by-category/{key}.json` | All products in category `{key}` (generated for every category key in `categories.json` and `products.json`). |
| `GET /products.json` | Minified full catalog (`27,107` products) for bulk offline sync. |

## `[21+]` Ordering Fix

In the raw capture, products prefixed with `[21+]` sorted before `0–9`/`A–Z` because ASCII `[` (`0x5B`) or bracketed sorting placed adult/tobacco/alcohol items at page 1. `build_api.py` fixes this without dropping any products:

- Products with `name.startswith("[21+]")` or `category_key` in `{"cigarette-accessories-21-21", "alcohol-21", "adults-health-product-21"}` are grouped as `21+`.
- Non-`21+` products (26,527 items) are sorted first by `name.casefold()` (starting with `100 Plus...`, `2 Tang...`), followed by `21+` products (580 items) sorted by `name.casefold()`.
- Total catalog size remains **27,107** products.

## Product Schema (10 Fields)

```json
{
  "id": "aeon-198798",
  "sku": "9530966",
  "name": "100 Plus Active Isotonic Drink Pet 350Ml",
  "price": 6800,
  "original_price": null,
  "currency": "IDR",
  "category_key": "energy-isotonic-drinks",
  "category": "Energy & Isotonic Drinks",
  "quantity_text": ["350Ml"],
  "image_url": "https://..."
}
```

## Snapshot Attribution

- Snapshot ID: `aeon-20261126`
- Source dataset: `../scraping-lab/output-aeon-full/products.json` and `categories.json` (retail catalog snapshot captured 2026-11-26).

## Regenerating `docs/`

```bash
python3 build_api.py
```
