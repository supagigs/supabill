# Changelog

## Unreleased — EDF aligned with the reference EDF tool (30 Nov 2026)
- **EDF layout** follows the RBI Annex as the reference tool prints it: Form No / Consignee / Country of destination ("As per Part 2B" for several), 2B with grouped *Details of Invoice* columns and totals per currency, ₹ value @ rate in Remarks, Section 3 with the AD stamp box, page break before Section 3, footnotes.
- **We / I** declaration wording from Settings → Exporter type (Company / firm / LLP or Individual / proprietor).
- **Month fields**: mode of realisation (Others, L/C, BG — the AD name/code is printed for L/C and BG), payment expected by (latest invoice date + realisation period, or your own date), declaration date (today if empty), page-1 description of services (from the invoices, or your own text).
- **Checks** before filing: PAN, IEC, GSTIN (with check digit), AD code (7 or 14 digits), SAC codes (6 digits starting 99), net realisable value above the invoice, missing exchange rate.
- **Submit to bank**: cover letter (PDF), email text to copy, due-date and monthly reminders (.ics). Settings: AD account number (cover letter only).

## Unreleased — 30 Nov 2026
- **Fix problems in the import review**: under each blocked row, boxes to type what is missing (client address, CBIC rate, invoice/due date, amount, currency, tax treatment, payment status, received/bank charges). The row is re-checked on the server as soon as you leave the box; an address typed for a new client also fills that client's other rows. No need to edit and re-upload the CSV.
- **Fix: bulk invoice import (CSV) finished with HTTP 200 but no invoices.** Values such as "$1,972.42" reached Frappe Data Import, which stopped the run before importing (status back to Pending with warnings) while SupaBill kept waiting. Now: every value is normalised before Data Import (plain numbers, ISO dates); a run stopped by Data Import is reported with its reasons; problems are shown in full under each row in the review; missing client addresses and missing CBIC rates are caught in the review (they used to fail only at import); unknown SAC codes are flagged as warnings.
- **Invoice import template cleaned up**: 24 columns (required, invoice details, client details, payment fields). Removed: If Invoice Exists and Create Client If Missing (chosen in the review), Total As Printed, HSN Code, Upwork Invoice, Upwork Account Holder, Invoice Status, IRM Number, EDPMS Status. Files using the old template still work; unused columns are listed as ignored.
- **Delete a cancelled invoice** (managers): removes its PDF/DOCX files and its Excel row. If it was the latest number issued, the next invoice reuses that number; otherwise the counter stays. Not allowed while the invoice is in a filed EDF. Frappe keeps a copy under Deleted Document.
- **Delete a draft EDF** (managers). Filed EDFs must be reopened first. Opening the month again builds a fresh draft.

## 1.0.0 — 30 Nov 2026
- Version set to **1.0.0**. Includes everything in the release candidates below (1.0.0rc1 to 1.3.0rc1): invoices, sales register, Excel sync, CBIC rates, EDF filing and realisation tracker, wallet import, invoice import.
- `pyproject.toml`: added `[tool.bench.frappe-dependencies]` (`frappe >=16.0.0,<17.0.0`) so bench checks the Frappe version before installing.

## 1.3.0rc1 — 10 Nov 2026
- **Import invoices** (managers) on the Sales register, same approach and rules as Import wallet:
  - **From PDF / Word files** — several files at once, one invoice per file. Values are found by the words printed next to them (Invoice No, Invoice Date, Due Date, Bill To, Total Due, Sub Total, Currency, Purpose Code, SAC, LUT/IGST/CGST, bank details). No OCR or AI; scanned files are reported as not read.
  - **From CSV** — template with one row per invoice.
  - Review per row: number (editable), Create / Skip / Update register fields / import with a new number, client (existing or create new), wallet (matched by the printed account number).
  - Runs through Frappe Data Import (staging DocType SB Invoice Import). Imported invoices keep their number (the next-number counter is unchanged), are submitted and locked, are marked *Imported*, keep the original file (downloads return it), and are pushed to Excel when sync is on.

## 1.2.0rc1 — 10 Nov 2026
- **Import wallet** (managers) on Wallets & banks:
  - **From invoice PDF** — reads the bank lines from a text PDF into the wallet form (one wallet per PDF); nothing is saved until Save.
  - **From CSV** — template with one row per wallet; review screen to choose Update / Skip / new name for each name that already exists; runs through Frappe Data Import (staging DocType SB Wallet Import).
  - On update, filled values replace the wallet's lines; blank cells keep the current values.

## 1.1.0rc1 — 10 Nov 2026
- **EDF filing**: one consolidated Export Declaration Form per invoice month in the RBI Annex layout, built from the month's export (LUT) invoices. Due-date banner (30 days after month-end), editable net realisable value / contract / remarks, PDF and CSV, mark as filed (managers) with bank/EDPMS reference, reopen.
- **Realisation tracker**: every export invoice with its realise-by date (9 months by default, set in Settings), IRM number and EDPMS open/closed status.
- New invoice fields: realise by, IRM no., EDPMS status, realised on, EDF link. New DocTypes: SB EDF, SB EDF Line. Settings: place and realisation period.

## 1.0.0rc1 — 10 Nov 2026
First release candidate: invoice creation with PDF/DOCX in the Supagigs layout, clients, wallets, settings, codes, sales register, Excel sync (Microsoft Graph) and CBIC rates (AllRatesToday). Standalone Frappe v16 app.
