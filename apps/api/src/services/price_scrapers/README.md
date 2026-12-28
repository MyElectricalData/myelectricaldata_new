# Energy Provider Price Scrapers

Read the public price documents of five providers: EDF, TotalEnergies, Mint Énergie, Alterna and ALPIQ. Sources, offers
and reading rules of each one: `docs/server-mode/offers/`.

| File | Role |
|------|------|
| `base.py` | `BasePriceScraper`: download, read, validate, name what is missing |
| `safe_download.py` | The only download point: public IP required at every hop |
| `pdf_lines.py` | PDF to lines of text, from the position of the characters |
| `grid_rows.py` | Dates, price rows, merged cells |
| `*_scraper.py` | One provider: `DEFAULT_URLS` and `parse_document()` |

## Rules

- **No hardcoded price**: a price is returned only if it was read in a document.
- **Refuse when in doubt**: raise `GrilleInattendueError` for a missing date or an unexpected price row. It refuses that
  document only, the others are still read, and its message is shown to the admin (in French). Any other exception stops
  the whole provider.
- **Check the column headings** (`require_headings()`): a price is read by its rank in the row.
- **Name what is missing**: `unread` lists unavailable, refused or repeated documents and unread powers
  (`_report_missing()`). `unread_powers` gives the latter to the plan: an offer is « absente » only if its grid was read
  without it, everything else is « non suivie » and cannot be closed.
- **Use the catalogue's names**: an offer read under another name would be proposed as a new one.
- **Recognize a document by its content**, never by the position of its URL.
- `read_document()` runs in another process, `parse_document()` in the server's: a state set in the former is lost.
- Never import an HTTP client in a scraper: use `safe_download`.
- `scrape()` returns `[]` on failure and keeps the cause in `failure_reason`. Only exceptions defined in this package are
  quoted; the text of any other exception stays in the server log.

## Usage

```python
scraper = EDFPriceScraper()  # Or scraper_urls=[...], as stored in energy_providers.scraper_urls
offers = await scraper.scrape()
print(len(offers), scraper.unread, scraper.failure_reason)
```

The admin screen goes through `PriceUpdateService` (`preview_provider_update`, then `update_provider`).

## Tests

`tests/fixtures/grilles_2026/` holds the position of every character of the real documents, and `attendus.json` their
values transcribed by hand. The providers' PDFs are not published: `tests/grilles_pdf.py` draws the characters back into a
PDF, so the reading still goes through pdfminer. Each test applies to every document: exact prices, removal of each row and
number, changed unit, missing or rewritten date.

```bash
uv run python -m pytest tests/services/test_price_scrapers
```
