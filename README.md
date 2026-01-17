# AIRE Link→Grade PRO (Streamlit)

**Paste link(s) → resolve address → pull records → grade instantly.**

This build adds:
- **Batch Screener** (paste 50 links/addresses, rank deals)
- **Templates** (LTR / BRRRR / Flip / STR + save your own)
- **Alerts** (watchlist + scan hits + history)

## Deploy (Streamlit Community Cloud)
- Main file: `app.py`
- Add secrets:

```toml
RENTCAST_APIKEY = "YOUR_RENTCAST_KEY"   # recommended
ESTATED_TOKEN = ""                      # optional
ATTOM_APIKEY = ""                       # optional
OPENAI_API_KEY = ""                     # optional AI memo
```

## Notes
- We do **no HTML scraping**. For listing sites, we only parse the URL path to guess the address.
- Best results: paste a one-line address when possible.
