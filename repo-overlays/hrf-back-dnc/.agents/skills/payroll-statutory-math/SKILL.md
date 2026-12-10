---
name: payroll-statutory-math
description: Strict precision, rounding, tax bracket, feature flag, and xUnit characterization testing rules for HRForte country payroll runners (VN, PH, MY, SG, HK, TH, KH) and OctoPro in hrf-back-dnc.
metadata:
  source: project
---

# Country Payroll & Statutory Math Safety

Payroll and tax calculation defects create immediate financial and legal incidents across 7 countries (`VN`, `PH`, `MY`, `SG`, `HK`, `TH`, `KH`).

## Non-Negotiable Calculation Rules
1. **Exact Decimal Arithmetic:** Always use `decimal` (never `double` or `float`) for currency, rates, tax brackets, pro-rata ratios, and statutory contributions.
2. **Explicit Rounding:** Never rely on implicit truncation or ambiguous `Math.Round` defaults. Specify `MidpointRounding` explicitly (e.g., `MidpointRounding.AwayFromZero` or statutory country rule) and confirm rounding order (per-line vs total).
3. **Boundary & Edge Cases to Check Every Time:**
   - Exact tax bracket boundaries (e.g., income == lower bound, upper bound, +0.01)
   - Zero income, negative adjustments, unpaid leave / 0 working days (guard divide-by-zero!)
   - Mid-month joiners / leavers (pro-rata), special runs, bonuses, and `NewYearEndTax` / `Overtime2` flags
   - Statutory ceiling/cap limits (e.g., social insurance caps, dependent deductions)
4. **Mandatory xUnit Characterization Test First:**
   - Reference existing in-memory stub test patterns in `HRForte.Service.Philippines.Tests` (`WhTaxService`) and `HRForte.Service.Thailand.Tests` (`THSpecialRunProjection`).
   - Before editing ANY untested country runner (`VN`, `MY`, `SG`, `HK`, `KH`, `Generic`), write an xUnit test pinning current behavior + the bug reproduction case, then fix and prove both pass.
5. **Status Lock Guard:** Respect `Constants.cs` lifecycle (`STATUS_DRAFT=0` through `STATUS_LOCK=9`) — never mutate locked payroll records.
