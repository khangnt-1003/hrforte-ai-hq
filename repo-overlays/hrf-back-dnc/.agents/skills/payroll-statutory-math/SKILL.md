---
name: payroll-statutory-math
description: Precision, rounding, tax-bracket, feature-flag and characterization-test rules for the country payroll runners and statutory calculators in hrf-back-dnc (BR, KH, CR, EC, HK, ID, MY, PH, SG, TW, TH, VN, Generic) and OctoPro. Use when changing any payroll, tax, social insurance, OT pay or payslip amount logic.
metadata:
  source: project
---

# Country Payroll & Statutory Math Safety

Payroll and tax defects create immediate financial and legal incidents in every country HRForte runs payroll for (12 countries + `Generic`).

## Non-Negotiable Calculation Rules
1. **Exact Decimal Arithmetic:** Always use `decimal` (never `double` or `float`) for currency, rates, tax brackets, pro-rata ratios, and statutory contributions.
2. **Explicit Rounding:** Never rely on implicit truncation or ambiguous `Math.Round` defaults. Specify `MidpointRounding` explicitly (e.g., `MidpointRounding.AwayFromZero` or statutory country rule) and confirm rounding order (per-line vs total).
3. **Boundary & Edge Cases to Check Every Time:**
   - Exact tax bracket boundaries (e.g., income == lower bound, upper bound, +0.01)
   - Zero income, negative adjustments, unpaid leave / 0 working days (guard divide-by-zero!)
   - Mid-month joiners / leavers (pro-rata), special runs, bonuses, and `NewYearEndTax` / `Overtime2` flags
   - Statutory ceiling/cap limits (e.g., social insurance caps, dependent deductions)
4. **Mandatory xUnit Characterization Test First:**
   - Reuse the in-memory stub patterns of `HRForte.Service.Philippines.Tests` (`WhTaxService`), `HRForte.Service.Thailand.Tests` (`THSpecialRunProjection`) and `HRForte.Service.Taiwan.Tests` (`TWInsuranceService` golden scenarios).
   - Test projects exist for BR, CR, EC, HK, ID, MY, PH, TW, TH (+ `HRForte.Service2.Tests`, `HRForte.Tests`), but coverage inside them is partial: check that the code you touch is really exercised.
   - **No test project** for VN, KH and Generic (SG has `HRForte.Service.Singapore.Tests`): pin current behaviour + the bug case before editing; adding a new test project changes the solution, so ask the user first.
   - Edit the active runner (`PayrollRunner{CC}2.cs` where it exists), never the legacy copy under `_Excluded/`.
5. **Status Lock Guard:** Respect `Constants.cs` lifecycle (`STATUS_DRAFT=0` through `STATUS_LOCK=9`) — never mutate locked payroll records.
