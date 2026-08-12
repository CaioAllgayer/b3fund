"""Fundamentals catalog v1 — explicit formulas. Do not change in place; bump version."""

from __future__ import annotations

METHODOLOGY_VERSION = "1"

# CVM industrial chart (DFP/ITR). Codes only — no name matching.
ACCOUNTS = {
    "revenue": ("DRE", "3.01"),
    "cogs": ("DRE", "3.02"),
    "gross_profit": ("DRE", "3.03"),
    "ebit": ("DRE", "3.05"),
    "income_tax": ("DRE", "3.08"),
    "profit_before_tax": ("DRE", "3.07"),
    "net_income": ("DRE", "3.11"),
    "net_income_continued": ("DRE", "3.09"),
    "total_assets": ("BPA", "1"),
    "cash": ("BPA", "1.01.01"),
    "current_assets": ("BPA", "1.01"),
    "total_liab_equity": ("BPP", "2"),
    "current_liab": ("BPP", "2.01"),
    "debt_current": ("BPP", "2.01.04"),
    "debt_noncurrent": ("BPP", "2.02.01"),
    "equity": ("BPP", "2.03"),
}

# Cosif/IFRS bank statements use a different BPP tree; 2.03 is NOT equity.
BANK_ACCOUNT_OVERRIDES = {
    "equity": ("BPP", "2.08"),
}

DEFINITIONS: dict[str, str] = {
    "revenue": "DRE 3.01 last annual period with available_at <= as_of (consolidated, ÚLTIMO).",
    "net_income": "DRE 3.11 (fallback 3.09) last annual period.",
    "equity": "BPP 2.03 (non-financial) or BPP 2.08 (financial issuers). Last available BS with available_at <= as_of.",
    "total_assets": "BPA 1 last available balance sheet.",
    "cash": "BPA 1.01.01 last available balance sheet.",
    "gross_debt": "BPP 2.01.04 + 2.02.01 (loans/financing current + non-current, includes leases when so classified).",
    "net_debt": "gross_debt - cash. Not applied to financial issuers.",
    "roe": "net_income / equity. Null if equity <= 0.",
    "roic": "NOPAT / (equity + gross_debt - cash); NOPAT = ebit * (1 - tax_rate); tax_rate = |income_tax|/|pbt| clipped to [0, 0.5], else 0.34. Not applied to banks.",
    "gross_margin": "gross_profit / revenue.",
    "ebit_margin": "ebit / revenue.",
    "net_margin": "net_income / revenue.",
    "market_cap": "sum over mapped listings (price_close * CVM outstanding * scale). scale in {1,1000,1e6} is the unique factor that matches official B3 listed-companies numberCommon/Preferred/TotalShares (codeCVM join, ±6%). If unmatched, null.",
    "dps": "Sum of official B3 cashDividends/JCP rates (per share) with approved_on<=as_of and ex_date in (as_of-365d, as_of], for the requested listing ISIN.",
    "dividend_yield": "dps / last close <= as_of of the requested ticker.",
    "payout": "Sum over classes (rate * outstanding * scale) for events in the same window / annual net_income.",
    "pe_ratio": "market_cap / net_income. Null if NI <= 0 or market_cap null.",
    "pb_ratio": "market_cap / equity. Null if equity <= 0 or market_cap null.",
    "ev": "market_cap + net_debt. Not applied to banks.",
    "revenue_yoy": "(revenue_t / revenue_t-1) - 1 using two annual periods.",
    "net_income_yoy": "(net_income_t / net_income_t-1) - 1.",
    "ebitda": "Not published in v1 (D&A is not a stable CVM DRE line).",
}

BANK_BLOCKED = {
    "roic",
    "gross_debt",
    "net_debt",
    "ev",
    "gross_margin",
    "ebit_margin",
    "ebitda",
    "net_debt_ebitda",
    "ev_ebitda",
}
