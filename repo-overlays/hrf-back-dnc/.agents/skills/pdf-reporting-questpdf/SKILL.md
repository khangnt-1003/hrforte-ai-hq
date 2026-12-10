---
name: pdf-reporting-questpdf
description: Rules for generating payslips and statutory PDF reports in hrf-back-dnc using QuestPDF (active) vs iTextSharp (legacy), including multilingual fonts, Docker fc-cache, and MongoDB report storage.
metadata:
  source: project
---

# PDF Generation & Reporting Rules (QuestPDF vs iTextSharp)

## 1. Renderer Policy
- **QuestPDF (Active Path):** Use QuestPDF for ALL new payslip layouts and report enhancements, gated by `AppConfiguration:QuestPdfPayslip`.
- **iTextSharp (Legacy — Phasing Out):** Only apply critical bugfixes to existing iTextSharp templates (`wwwroot/fonts/`). Do NOT build new features on iTextSharp.

## 2. Multilingual Fonts & Docker Safety
- HRForte renders payslips in Vietnamese, Thai, Khmer, Chinese, and Latin scripts.
- Verify font fallback uses installed Noto fonts (`fonts-noto` + `fc-cache` in Docker) so CJK/Thai/Khmer/Vietnamese diacritics never render as tofu boxes (`□□□`).
- Test long names, zero-width spaces, multi-page overflow, and RTL/currency symbol formatting.

## 3. Memory & Storage Safety
- Dispose `MemoryStream` / PDF streams deterministically (`using`).
- Respect `AppConfiguration:mongo` when storing/reading generated payroll report snapshots in MongoDB (`MongoDBConnection`).
- Keep PDF generation pure/stateless — do not trigger DB queries inside tight QuestPDF row-rendering callbacks (pre-fetch DTOs first).
