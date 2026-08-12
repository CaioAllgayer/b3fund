# Fundamentals catalog v1

Point-in-time: every metric uses `available_at <= as_of` and the latest
eligible version. `latest` is `as_of = today`.

Formulas: `src/b3fund/fundamentals/catalog_v1.py` (`DEFINITIONS`).

## Published

Book / income (annual DRE December when required; last BS otherwise):
revenue, net_income, equity, total_assets, cash, gross_debt, net_debt,
roe, roic, gross_margin, ebit_margin, net_margin, revenue_yoy, net_income_yoy.

Price (only if share-count scale is plausible):
market_cap, pe_ratio, pb_ratio, ev.

## Honest nulls

| reason | meaning |
|--------|---------|
| `metric_not_applicable_to_bank` | industrial formula on a financial issuer |
| `share_count_scale_implausible` | CVM `composicao_capital` has no scale; implied P/B ∉ [0.05, 40] |
| `source_unavailable` | proventos (dividend yield, payout) |
| `da_not_in_dre` | EBITDA / EV/EBITDA / dívida/EBITDA |
| `account_not_found` | CVM line missing after PIT filter |

## Banks

Equity is **BPP 2.08**, never 2.03 (2.03 is amortized financial liabilities).
ROIC, net debt, EV, industrial margins: not published.

## PIT quality

Filing-level PIT is always applied. Line-level values follow whatever the
CVM yearly package retained (often only the latest version of accounts).
See `pit` on `/v1/companies/{id}/financials`.
