# Sales Claim % Comparison — Automated Report

Turns raw Credit Note (CN) data into the year-wise Claims / Non-Claims / Claim % of Sales
summary (your "Sheet3") automatically — no manual pivoting or formulas.

## Files
- `app.py` — the Streamlit app
- `requirements.txt` — dependencies
- `sample_CN_data.xlsx` — your real CN sheet, for testing/demo

## Run locally
```
pip install -r requirements.txt
streamlit run app.py
```

## Deploy on Streamlit Community Cloud (free)
1. Create a GitHub repo and push these files (`app.py`, `requirements.txt`).
2. Go to https://share.streamlit.io → "New app".
3. Connect your GitHub repo, select `app.py` as the entry point → Deploy.
4. You'll get a public URL you can open live in your presentation.

## How to use it
1. Upload your CN data file (works with either the cleaned `CN` sheet format, or a raw
   multi-customer SAP export — the app auto-detects columns and lets you pick a customer).
2. If your file has no `Claim/Not Claim` column, the app auto-classifies each row from the
   `Reason` column, and flags anything ambiguous ("Miscellanous") for you to tag manually.
3. Sales Value per year is a fixed constant baked into the app (matches your original Sheet3
   figures) — edit the table on-screen if a figure needs updating, or edit `SALES_VALUE_INR` in
   `app.py` directly.
4. Get the final summary table (INR / USD / EUR tabs) + Claim % trend chart + a one-click Excel
   download.

## Currency conversion
USD and EUR tables are derived from your CN data's `Amount in DC` / `Curr.` columns — a
weighted-average exchange rate is computed per year and applied to convert Claims, Non Claims,
and Sales Value. The % columns are identical across all three currencies (conversion cancels out
in a ratio).
