import streamlit as st
import pandas as pd
import numpy as np
import io
import plotly.express as px

st.set_page_config(page_title="Sales Claim % Comparison", layout="wide")

# ---------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------

DEFAULT_REASON_MAP = {
    "goods return": "Claim",
    "quality claim": "Claim",
    "discount": "Not Claim",
    "invoice cancelled": "Not Claim",
    "invocie cancelled": "Not Claim",
    "rate difference": "Not Claim",
    "miscellanous": "Not Claim",       # mixed in real data -> flagged for manual review
    "miscellaneous": "Not Claim",
}

def normalize_col(c):
    return str(c).strip().lower()

def find_col(df, *candidates):
    """Find a column in df matching any candidate name (case/space-insensitive)."""
    norm_map = {normalize_col(c): c for c in df.columns}
    for cand in candidates:
        key = normalize_col(cand)
        if key in norm_map:
            return norm_map[key]
    # partial match fallback
    for cand in candidates:
        key = normalize_col(cand)
        for norm, orig in norm_map.items():
            if key in norm:
                return orig
    return None

def load_any(file):
    if file.name.lower().endswith(".csv"):
        return pd.read_csv(file)
    return pd.read_excel(file)

def classify_reason(reason, reason_map):
    if pd.isna(reason):
        return "Review"
    key = str(reason).strip().lower()
    return reason_map.get(key, "Review")


# ---------------------------------------------------------------
# Sidebar — inputs
# ---------------------------------------------------------------

st.title("📊 Sales Claim % Comparison — Automated Report")
st.caption("Upload raw Credit Note (CN) data → get the year-wise Claims / Non-Claims / Claim % summary instantly.")

with st.sidebar:
    st.header("1️⃣ Upload CN Data")
    cn_file = st.file_uploader("CN data (.xlsx or .csv)", type=["xlsx", "xls", "csv"], key="cn")

if cn_file is None:
    st.info("👈 Upload your CN data file to get started. Expected columns: **Period, Payer, Amount In INR, Reason** (and optionally **Claim/Not Claim**).")
    st.stop()

# ---------------------------------------------------------------
# Load & map CN data
# ---------------------------------------------------------------

cn_raw = load_any(cn_file)

col_period = find_col(cn_raw, "Period")
col_payer = find_col(cn_raw, "Payer", "Customer")
col_amount = find_col(cn_raw, "Amount In INR", "Amount in INR", "Amt in loc.cur.")
col_reason = find_col(cn_raw, "Reason")
col_claim = find_col(cn_raw, "Claim/Not Claim", "Claim / Not Claim")

col_amount_dc = find_col(cn_raw, "Amount in DC", "Amount In DC")
col_curr = find_col(cn_raw, "Curr.", "Curr")

missing = [n for n, c in [("Period", col_period), ("Amount In INR", col_amount)] if c is None]
if missing:
    st.error(f"Couldn't find required column(s): {', '.join(missing)}. Please check your file's column headers.")
    st.dataframe(cn_raw.head())
    st.stop()

cn = cn_raw.copy()
cn[col_period] = cn[col_period].astype(str).str.strip()

# Customer filter (raw SAP exports can contain many payers)
if col_payer:
    customers = sorted(cn[col_payer].dropna().astype(str).str.strip().unique())
    st.sidebar.header("3️⃣ Select Customer")
    selected_customers = st.sidebar.multiselect(
        "Customer(s) to include", customers, default=customers[:1] if len(customers) > 0 else []
    )
    if selected_customers:
        cn = cn[cn[col_payer].astype(str).str.strip().isin(selected_customers)]
    customer_label = ", ".join(selected_customers) if selected_customers else "All Customers"
else:
    customer_label = "Bru Textiles"

# Claim / Not Claim classification
st.header("Step 1 — Claim Classification")

reason_map = dict(DEFAULT_REASON_MAP)

if col_claim and cn[col_claim].notna().any():
    st.success("Found an existing **Claim/Not Claim** column — using it directly (normalizing spelling).")
    cn["_ClaimFlag"] = (
        cn[col_claim].astype(str).str.strip().str.lower()
        .map({"claim": "Claim", "not claim": "Not Claim"})
        .fillna("Review")
    )
elif col_reason:
    st.warning("No Claim/Not Claim column found — auto-classifying from **Reason**. Review flagged rows below.")
    cn["_ClaimFlag"] = cn[col_reason].apply(lambda r: classify_reason(r, reason_map))

    review_reasons = sorted(
        cn.loc[cn["_ClaimFlag"] == "Review", col_reason].dropna().astype(str).str.strip().unique()
    )
    if review_reasons:
        st.write("These Reason values aren't in the default mapping — set them manually:")
        cols = st.columns(min(3, len(review_reasons)) or 1)
        manual_choices = {}
        for i, reason in enumerate(review_reasons):
            with cols[i % len(cols)]:
                manual_choices[reason] = st.selectbox(
                    f"'{reason}'", ["Claim", "Not Claim"], key=f"manual_{reason}"
                )
        cn.loc[cn["_ClaimFlag"] == "Review", "_ClaimFlag"] = cn.loc[
            cn["_ClaimFlag"] == "Review", col_reason
        ].astype(str).str.strip().map(manual_choices)
else:
    st.error("No 'Claim/Not Claim' column and no 'Reason' column found — can't classify claims. Please add one.")
    st.stop()

with st.expander("Edit auto-classification rules (Reason → Claim/Not Claim)"):
    edit_df = pd.DataFrame(
        [{"Reason": k, "Classification": v} for k, v in reason_map.items()]
    )
    st.caption("These rules only apply when your file has no Claim/Not Claim column.")
    st.dataframe(edit_df, use_container_width=True, hide_index=True)

# ---------------------------------------------------------------
# Aggregate CN data -> Claims / Non Claims / Total CNs by Period
# ---------------------------------------------------------------

agg = (
    cn.groupby([col_period, "_ClaimFlag"])[col_amount]
    .sum()
    .unstack(fill_value=0)
    .reindex(columns=["Claim", "Not Claim"], fill_value=0)
    .reset_index()
    .rename(columns={col_period: "Year", "Claim": "Claims", "Not Claim": "Non Claims"})
)
agg["Total CNs"] = agg["Claims"] + agg["Non Claims"]
agg = agg.sort_values("Year")

# ---------------------------------------------------------------
# Derive INR-per-USD and INR-per-EUR exchange rates from the CN data
# (weighted avg of Amount In INR / Amount in DC, per period, per currency)
# ---------------------------------------------------------------

rates = {"USD": {}, "EUR": {}}
overall_rate = {"USD": None, "EUR": None}

if col_amount_dc and col_curr:
    fx = cn.copy()
    fx[col_curr] = fx[col_curr].astype(str).str.strip().str.upper()
    for ccy in ["USD", "EUR"]:
        sub = fx[fx[col_curr] == ccy]
        if len(sub) > 0 and sub[col_amount_dc].sum() != 0:
            overall_rate[ccy] = sub[col_amount].sum() / sub[col_amount_dc].sum()
        per_period = sub.groupby(col_period).apply(
            lambda g: g[col_amount].sum() / g[col_amount_dc].sum() if g[col_amount_dc].sum() != 0 else np.nan
        )
        rates[ccy] = per_period.to_dict()

def get_rate(year, ccy):
    r = rates[ccy].get(year)
    if r is None or (isinstance(r, float) and np.isnan(r)):
        r = overall_rate[ccy]
    return r

# ---------------------------------------------------------------
# Sales Value
# ---------------------------------------------------------------

# ---------------------------------------------------------------
# Sales Value — fixed constants (edit here if they ever change)
# ---------------------------------------------------------------

SALES_VALUE_INR = {
    "2019-20": 1008202650.21,
    "2020-21": 1031080565.18,
    "2021-22": 1474256764.00,
    "2022-23": 1275001361.00,
    "2023-24": 1287961817.00,
    "2024-25": 1529114938.00,
}

st.header("Step 2 — Sales Value by Year")
st.caption("Sales Value is kept constant per year (not recalculated from another file). Edit directly below if a figure changes.")
agg["Sales Value (INR)"] = agg["Year"].map(lambda y: SALES_VALUE_INR.get(y, 0.0))
edited = st.data_editor(
    agg[["Year", "Claims", "Non Claims", "Total CNs", "Sales Value (INR)"]],
    use_container_width=True,
    hide_index=True,
    disabled=["Year", "Claims", "Non Claims", "Total CNs"],
    key="sales_editor",
)

# ---------------------------------------------------------------
# Final Sheet3-style summary — INR (base) + % ratios
# ---------------------------------------------------------------

st.header("Step 3 — Final Summary (Sheet3)")

base = edited.copy()
base["Claim % of Sales"] = np.where(
    base["Sales Value (INR)"] > 0, base["Claims"] / base["Sales Value (INR)"], 0
)
base["Non Claim % of Sales"] = np.where(
    base["Sales Value (INR)"] > 0, base["Non Claims"] / base["Sales Value (INR)"], 0
)
base["Total % of Sales"] = np.where(
    base["Sales Value (INR)"] > 0, base["Total CNs"] / base["Sales Value (INR)"], 0
)
# % ratios are currency-invariant (same rate applied to numerator & denominator) —
# computed once here and reused for the USD/EUR tables below.

def make_currency_table(base_df, ccy):
    """ccy = 'INR' (no conversion) or 'USD'/'EUR' (converted using derived CN exchange rates)."""
    t = base_df.copy()
    if ccy != "INR":
        rate = t["Year"].map(lambda y: get_rate(y, ccy))
        t["_rate"] = rate
        for col in ["Claims", "Non Claims", "Total CNs", "Sales Value (INR)"]:
            t[col] = np.where(t["_rate"].notna() & (t["_rate"] != 0), t[col] / t["_rate"], np.nan)
        t = t.drop(columns="_rate")

    value_col = f"Sales Value ({ccy})"
    t = t.rename(columns={"Sales Value (INR)": value_col})
    t = t[["Year", "Claims", "Non Claims", "Total CNs", value_col,
           "Claim % of Sales", "Non Claim % of Sales", "Total % of Sales"]]

    # Grand total row
    gt = {
        "Year": "Grand Total",
        "Claims": t["Claims"].sum(),
        "Non Claims": t["Non Claims"].sum(),
        "Total CNs": t["Total CNs"].sum(),
        value_col: t[value_col].sum(),
        "Claim % of Sales": np.nan,
        "Non Claim % of Sales": np.nan,
        "Total % of Sales": np.nan,
    }
    t = pd.concat([t, pd.DataFrame([gt])], ignore_index=True)
    t.insert(0, "Customer", [customer_label] + [""] * (len(t) - 1))
    return t

sym = {"INR": "₹", "USD": "$", "EUR": "€"}
tables = {}
tab_inr, tab_usd, tab_eur = st.tabs(["🇮🇳 INR", "🇺🇸 USD", "🇪🇺 EUR"])

for ccy, tab in [("INR", tab_inr), ("USD", tab_usd), ("EUR", tab_eur)]:
    tbl = make_currency_table(base, ccy)
    tables[ccy] = tbl
    with tab:
        if ccy != "INR" and (not col_amount_dc or not col_curr):
            st.warning(f"No 'Amount in DC' / 'Curr.' columns found in your CN file — can't derive a {ccy} exchange rate.")
        disp = tbl.copy()
        value_col = f"Sales Value ({ccy})"
        for c in ["Claims", "Non Claims", "Total CNs", value_col]:
            disp[c] = disp[c].map(lambda x: f"{sym[ccy]}{x:,.0f}" if pd.notna(x) else "—")
        for c in ["Claim % of Sales", "Non Claim % of Sales", "Total % of Sales"]:
            disp[c] = tbl[c].map(lambda x: f"{x:.2%}" if pd.notna(x) else "")
        st.dataframe(disp, use_container_width=True, hide_index=True)
        if ccy != "INR":
            st.caption(
                f"Converted using the weighted-average {ccy}→INR rate implied by your CN data's "
                f"'Amount in DC' vs 'Amount In INR' for {ccy} rows each year (falls back to the overall "
                f"average rate for years with no {ccy} transactions)."
            )

# ---------------------------------------------------------------
# Chart
# ---------------------------------------------------------------

st.header("Step 4 — Trend Chart")
chart_df = base.melt(
    id_vars="Year",
    value_vars=["Claim % of Sales", "Non Claim % of Sales"],
    var_name="Type",
    value_name="Percent",
)
fig = px.bar(
    chart_df, x="Year", y="Percent", color="Type", barmode="group",
    title=f"Claim % vs Non-Claim % of Sales — {customer_label}",
)
fig.update_yaxes(tickformat=".1%")
st.plotly_chart(fig, use_container_width=True)
st.caption("Note: Claim %/Non-Claim % are the same across INR, USD and EUR — currency conversion cancels out in a ratio.")

# ---------------------------------------------------------------
# Download
# ---------------------------------------------------------------

st.header("Step 5 — Download")

output = io.BytesIO()
with pd.ExcelWriter(output, engine="openpyxl") as writer:
    for ccy in ["INR", "USD", "EUR"]:
        tables[ccy].to_excel(writer, sheet_name=f"Sheet3_{ccy}", index=False)
st.download_button(
    "⬇️ Download Sheet3 (INR + USD + EUR) as Excel",
    data=output.getvalue(),
    file_name="Sheet3_Sales_Claim_Summary.xlsx",
    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
)
