# Invoice Parser Format History

## 2026-06-07 — Format 3: FROM:/BILL TO: Format (NovaTech/Green Systems)

**Discovered by:** User testing with sample invoice
**File:** `INVOICE (Sample for Invoice Extractor).pdf` (actually plain text)

### Format Characteristics
```
INVOICE

Invoice Number: INV-2026-00458
Invoice Date: June 5, 2026
Due Date: June 20, 2026
Purchase Order: PO-98214

---

BILL TO:
Green Systems LLC
Attn: Phillip Lowe
123 Business Ave
Little Rock, AR 72201

---

FROM:
NovaTech Solutions Inc.
456 Innovation Drive
Austin, TX 78701

---

ITEMS:

1. Description: Web Application Development
   Quantity: 40 hours
   Unit Price: $85.00
   Amount: $3,400.00

2. Description: API Integration (Stripe, Square)
   Quantity: 15 hours
   Unit Price: $95.00
   Amount: $1,425.00

---

SUBTOTAL: $5,195.00
DISCOUNT (10%): -$519.50
TAX (Sales Tax 8.625%): $403.22

---

TOTAL: $5,078.72
AMOUNT DUE: $5,078.72
```

### Parser Handling
- **Format detection:** `FROM:` + `BILL TO:` in uppercase
- **Vendor:** Extracted from line after `FROM:`
- **Date:** `Invoice Date:` field
- **Invoice #:** `Invoice Number:` field
- **Items:** Numbered items with `Description:` and `Amount:` fields
- **Subtotal:** `SUBTOTAL:` field
- **Tax:** `TAX:` field (with % filtering to avoid capturing percentage)
- **Total:** `TOTAL:` or `AMOUNT DUE:` field

### Code Changes
- Added `parse_from_bill_format()` function
- Updated `extract_text()` to handle plain text files (not just PDFs)
- Added tax percentage filtering (skip values with `%` sign)
- Updated frontend error handling for undefined `items`

---

## 2026-06-07 — Format 2: "TOTAL DUE:" + Company Name at Top (ACME Supplies)

**Discovered by:** Test with `sample-invoice-acme.pdf`

### Format Characteristics
- Vendor at top without prefix: "ACME SUPPLIES INC."
- Total uses "TOTAL DUE:" instead of "Total:"
- Items with Description, Qty, Unit Price, Subtotal columns

### Parser Handling
- Added `TOTAL DUE:` to TOTAL_PREFIXES
- Added vendor heuristic: detect company suffixes (INC, LLC, etc.) in first 10 lines
- Removed `BILL TO:` from VENDOR_PREFIXES (was overwriting vendor with empty string)

---

## 2026-06-04 — Format 1: Standard with Prefixes

**Initial format support**

### Supported Prefixes
- Vendor: `Vendor:`, `From:`, `Sold By:`, `Supplier:`, `Billed By:`
- Date: `Date:`, `Invoice Date:`, `Order Date:`, `Issue Date:`
- Invoice #: `Invoice #`, `Invoice Number:`, `Order #`, `Ref:`, `Purchase Order:`
- Subtotal: `Subtotal:`, `Sub-total:`, `Net:`, `Net Amount:`
- Total: `Total:`, `Total Due:`, `Amount Due:`, `Grand Total:`, `Balance Due:`, `Amount Payable:`, `TOTAL DUE:`

### Item Format
- Lines with digits and `$` sign
- Rightmost `$` split: item name | price
