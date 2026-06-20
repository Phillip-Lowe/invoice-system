#!/usr/bin/env python3
"""
Invoice Parser — Production Version
Handles multiple invoice formats. Add new patterns as we discover them.
See INVOICE-PARSER-CHANGELOG.md for format history.
"""

import json
import sys
import re
from pathlib import Path
from invoice_db import save_invoice, init_db

# Extraction backends
try:
    import pdfplumber
    HAS_PDFPLUMBER = True
except ImportError:
    HAS_PDFPLUMBER = False

try:
    import fitz  # PyMuPDF
    HAS_FITZ = True
except ImportError:
    HAS_FITZ = False

try:
    from PIL import Image
    import pytesseract
    HAS_OCR = True
except ImportError:
    HAS_OCR = False


def extract_text(file_path):
    """Extract text from PDF or plain text file."""
    path = Path(file_path)
    text = None
    
    # Check if it's actually a plain text file (by content, not extension)
    with open(path, 'rb') as f:
        header = f.read(1024)
        if header.startswith(b'%PDF'):
            is_pdf = True
        elif b'\x00' not in header[:100]:
            try:
                header.decode('utf-8')
                is_pdf = False
            except UnicodeDecodeError:
                is_pdf = True
        else:
            is_pdf = True
    
    # If plain text, just read it directly
    if not is_pdf:
        try:
            with open(path, 'r', encoding='utf-8') as f:
                text = f.read().strip()
            if text:
                return text
        except Exception as e:
            print(f"Text read error: {e}", file=sys.stderr)
    
    # Try PDF extraction
    if HAS_PDFPLUMBER:
        try:
            with pdfplumber.open(file_path) as pdf:
                text = "\n".join(page.extract_text() or "" for page in pdf.pages)
            if text.strip():
                return text.strip()
        except Exception as e:
            print(f"pdfplumber error: {e}", file=sys.stderr)
    
    if HAS_FITZ:
        try:
            doc = fitz.open(file_path)
            text = "\n".join(page.get_text() for page in doc)
            doc.close()
            if text.strip():
                return text.strip()
        except Exception as e:
            print(f"PyMuPDF error: {e}", file=sys.stderr)
    
    # OCR fallback for scanned/image PDFs (no text layer)
    if HAS_OCR and HAS_FITZ:
        try:
            print("No text layer found, attempting OCR...", file=sys.stderr)
            doc = fitz.open(file_path)
            ocr_text = ""
            for page_num, page in enumerate(doc):
                page_text = page.get_text()
                if page_text.strip():
                    ocr_text += page_text + "\n"
                else:
                    # No text on this page, use OCR
                    pix = page.get_pixmap(matrix=fitz.Matrix(2, 2))
                    img = Image.frombytes('RGB', [pix.width, pix.height], pix.samples)
                    page_ocr = pytesseract.image_to_string(img)
                    ocr_text += page_ocr + "\n"
            doc.close()
            if ocr_text.strip():
                print("OCR extraction successful", file=sys.stderr)
                return ocr_text.strip()
        except Exception as e:
            print(f"OCR error: {e}", file=sys.stderr)
    
    # Last resort: try reading as text anyway
    if text is None:
        try:
            with open(file_path, 'r', encoding='utf-8', errors='replace') as f:
                text = f.read().strip()
            if text:
                return text
        except Exception:
            pass
    
    return None


def clean_item_name(item_text):
    """Clean item name by removing qty numbers and embedded prices."""
    words = item_text.split()
    while words and words[-1].replace('.', '').isdigit():
        words = words[:-1]
    words = [w for w in words if '$' not in w]
    return ' '.join(words).strip()


def parse_invoice(text):
    """Parse invoice text — auto-detects format and routes appropriately."""
    lines = text.split('\n')
    upper_text = text.upper()
    
    # Detect format — order matters! Most specific patterns first
    
    # 1. Contractor: VERY specific — "work completed" or dotted items (......$XX)
    text_compressed = text.replace(' ', '').upper()
    has_work_completed = 'work completed' in text.lower()
    has_dotted_items = bool(re.search(r'\.{5,}\s*\$', text))  # "....... $450"
    has_bill_to = 'BILL TO:' in upper_text
    
    if has_bill_to and (has_work_completed or has_dotted_items):
        return parse_contractor_format(text, lines)
    
    # 2. FROM:/BILL TO: with ITEMS: section (NovaTech/Green Systems style — numbered items)
    has_from_bill = 'FROM:' in upper_text and 'BILL TO:' in upper_text
    has_table_header = bool(re.search(r'(item|description).*(qty|quantity).*(unit|price).*(amount|total)', text, re.IGNORECASE))
    
    # Only route to from_bill if NOT contractor and NOT table format
    if has_from_bill and not has_table_header and not has_work_completed and not has_dotted_items:
        # Check for ITEMS: section with numbered items
        has_items_section = 'ITEMS:' in upper_text or bool(re.search(r'^\d+\.\s+Description:', text, re.MULTILINE))
        if has_items_section:
            return parse_from_bill_format(text, lines)
    
    if 'SUPPLIER:' in upper_text and ('TAX INVOICE' in upper_text or 'VAT' in upper_text):
        return parse_international_format(text, lines)
    
    # Utility/Phone bill: AT&T, Verizon, etc. — has "Account Number", "Issue Date", "Total due"
    if 'ACCOUNT NUMBER:' in upper_text and ('TOTAL DUE' in upper_text or 'TOTAL SERVICES' in upper_text or 'AT&T' in upper_text):
        return parse_utility_bill_format(text, lines)
    
    if '----------------------------------------' in text and 'ITEMS' in upper_text:
        return parse_pos_receipt_format(text, lines)
    
    if '•' in text and 'Date Issued:' in text:
        return parse_professional_services_format(text, lines)
    
    if 'Billing Period:' in text or 'Next Billing Date:' in text:
        return parse_subscription_format(text, lines)
    
    return parse_standard_format(text, lines)


def parse_from_bill_format(text, lines):
    """Parse invoice with FROM:/BILL TO: format (NovaTech, Green Systems, etc.)."""
    result = {
        "vendor": None,
        "date": None,
        "invoice_number": None,
        "items": [],
        "subtotal": None,
        "tax": None,
        "total": None,
        "raw_text": text
    }
    
    in_items = False
    current_item = {}
    
    for i, line in enumerate(lines):
        line = line.strip()
        if not line:
            continue
        
        # Vendor from FROM: section
        if line.upper().startswith('FROM:'):
            for j in range(i+1, min(i+5, len(lines))):
                next_line = lines[j].strip()
                if next_line and not any(skip in next_line.lower() for skip in ['---', 'attn:', 'phone:', 'email:', 'tax id:']):
                    if len(next_line) > 2 and not next_line[0].isdigit():
                        result["vendor"] = next_line
                        break
            continue
        
        # Date
        if line.startswith('Invoice Date:'):
            result["date"] = line.split(':', 1)[1].strip()
            continue
        
        # Invoice number
        if line.startswith('Invoice Number:'):
            result["invoice_number"] = line.split(':', 1)[1].strip()
            continue
        
        # Items section
        if line == 'ITEMS:':
            in_items = True
            continue
        
        # End of items
        if in_items and (line.startswith('SUBTOTAL:') or line.startswith('---')):
            if 'SUBTOTAL' in line or (i+1 < len(lines) and 'SUBTOTAL' in lines[i+1]):
                in_items = False
                if current_item and 'item' in current_item and 'price' in current_item:
                    result["items"].append(current_item)
                current_item = {}
        
        if in_items and line[0].isdigit() and '. ' in line[:4]:
            # Save previous item
            if current_item and 'item' in current_item and 'price' in current_item:
                result["items"].append(current_item)
            
            item_num_text = line.split('.', 1)[1].strip()
            current_item = {}
            if 'Description:' in item_num_text:
                current_item['item'] = item_num_text.split('Description:', 1)[1].strip()
            continue
        
        if in_items and current_item is not None:
            if line.startswith('Description:'):
                current_item['item'] = line.split(':', 1)[1].strip()
            elif 'Amount:' in line:
                amount_str = line.split(':', 1)[1].strip().replace('$', '').replace(',', '')
                try:
                    current_item['price'] = float(amount_str)
                except ValueError:
                    pass
        
        # Totals
        if line.startswith('SUBTOTAL:') or line.startswith('Subtotal:'):
            match = re.search(r'\$?([0-9,]+\.\d{2})', line)
            if match:
                result["subtotal"] = float(match.group(1).replace(',', ''))
            continue
        
        if 'TAX' in line.upper() and ':' in line:
            # Find all dollar amounts, skip percentages
            matches = re.findall(r'\$([0-9,]+\.\d{2})', line)
            if matches:
                result["tax"] = float(matches[-1].replace(',', ''))
            continue
        
        if line.startswith('TOTAL:') or line.startswith('AMOUNT DUE:'):
            match = re.search(r'\$?([0-9,]+\.\d{2})', line)
            if match:
                result["total"] = float(match.group(1).replace(',', ''))
            continue
    
    # Save last item
    if current_item and 'item' in current_item and 'price' in current_item:
        result["items"].append(current_item)
    
    return result


def parse_pos_receipt_format(text, lines):
    """Parse retail POS/receipt style invoices (The Utopia Deli, etc.)."""
    result = {
        "vendor": None,
        "date": None,
        "invoice_number": None,
        "items": [],
        "subtotal": None,
        "tax": None,
        "total": None,
        "raw_text": text
    }
    
    in_items = False
    
    for i, line in enumerate(lines):
        line = line.strip()
        if not line or line.startswith('---') or line.startswith('=='):
            continue
        
        # Vendor from header
        if i < 5 and not result["vendor"] and len(line) > 3 and not any(skip in line.lower() for skip in ['invoice', 'date', 'time', 'location']):
            if not line.startswith('Invoice') and not line.startswith('Date') and not line[0].isdigit():
                result["vendor"] = line
                continue
        
        # Date
        if line.startswith('Date:'):
            result["date"] = line.split(':', 1)[1].strip()
            continue
        
        # Invoice ID
        if line.startswith('Invoice ID:'):
            result["invoice_number"] = line.split(':', 1)[1].strip()
            continue
        
        # Items section
        if line == 'ITEMS' or line.endswith('ITEMS'):
            in_items = True
            continue
        
        # End of items
        if in_items and (line.startswith('Subtotal:') or line.startswith('Sub Total') or line.startswith('TOTAL')):
            in_items = False
        
        # Parse items: "Nx Item Name $X.XX" or "Item Name $X.XX"
        if in_items:
            # Match patterns like "1x Item $9.50" or "Add-on: Item $1.00"
            item_match = re.match(r'^(\d+x\s+|Add-on:\s+)?(.+?)\s+\$([0-9,]+\.\d{2})$', line)
            if item_match:
                qty_prefix = item_match.group(1) or ''
                item_name = item_match.group(2).strip()
                price = float(item_match.group(3).replace(',', ''))
                if qty_prefix:
                    item_name = qty_prefix + item_name
                result["items"].append({"item": item_name, "price": price})
            elif '$' in line:
                # Fallback: split on last space before $
                parts = line.rsplit('$', 1)
                if len(parts) == 2:
                    item_name = parts[0].strip()
                    try:
                        price = float(parts[1].strip().replace(',', ''))
                        result["items"].append({"item": item_name, "price": price})
                    except ValueError:
                        pass
        
        # Totals
        if line.startswith('Subtotal:') or line.startswith('Sub Total:'):
            match = re.search(r'\$?([0-9,]+\.\d{2})', line)
            if match:
                result["subtotal"] = float(match.group(1).replace(',', ''))
            continue
        
        if 'Tax' in line and ':' in line:
            match = re.search(r'\$?([0-9,]+\.\d{2})', line)
            if match:
                result["tax"] = float(match.group(1).replace(',', ''))
            continue
        
        if line.startswith('TOTAL:') or line.startswith('Total:'):
            match = re.search(r'\$?([0-9,]+\.\d{2})', line)
            if match:
                result["total"] = float(match.group(1).replace(',', ''))
            continue
    
    return result


def parse_subscription_format(text, lines):
    """Parse SaaS/subscription invoices (NovaCloud, etc.)."""
    result = {
        "vendor": None,
        "date": None,
        "invoice_number": None,
        "items": [],
        "subtotal": None,
        "tax": None,
        "total": None,
        "raw_text": text
    }
    
    in_items = False
    
    for i, line in enumerate(lines):
        line = line.strip()
        if not line:
            continue
        
        # Vendor from header (first non-empty, non-separator line)
        if i < 5 and not result["vendor"] and len(line) > 3:
            if not any(skip in line for skip in ['Invoice', 'Billing', 'Customer', '---']):
                result["vendor"] = line
                continue
        
        # Invoice ID
        if line.startswith('Invoice ID:'):
            result["invoice_number"] = line.split(':', 1)[1].strip()
            continue
        
        # Date
        if line.startswith('Invoice Date:'):
            result["date"] = line.split(':', 1)[1].strip()
            continue
        
        # Items section
        if 'Usage Summary' in line or 'Services' in line or line == '----------------------------------------':
            in_items = True
            continue
        
        # End of items
        if in_items and (line.startswith('Subtotal:') or line.startswith('---')):
            in_items = False
        
        # Parse items: "Service Name $XXX.XX"
        if in_items and '$' in line:
            # Split on last space before $
            match = re.match(r'^(.+?)\s+\$([0-9,]+\.\d{2})$', line)
            if match:
                item_name = match.group(1).strip()
                price = float(match.group(2).replace(',', ''))
                result["items"].append({"item": item_name, "price": price})
        
        # Totals
        if line.startswith('Subtotal:') or line.startswith('Sub Total:'):
            match = re.search(r'\$?([0-9,]+\.\d{2})', line)
            if match:
                result["subtotal"] = float(match.group(1).replace(',', ''))
            continue
        
        if 'Tax' in line and ':' in line:
            matches = re.findall(r'\$([0-9,]+\.\d{2})', line)
            if matches:
                result["tax"] = float(matches[-1].replace(',', ''))
            continue
        
        if line.startswith('Total Charged:') or line.startswith('Total:') or line.startswith('Amount Due:'):
            match = re.search(r'\$?([0-9,]+\.\d{2})', line)
            if match:
                result["total"] = float(match.group(1).replace(',', ''))
            continue
    
    return result


def parse_professional_services_format(text, lines):
    """Parse professional services invoices (Carter & Bloom, etc.)."""
    result = {
        "vendor": None,
        "date": None,
        "invoice_number": None,
        "items": [],
        "subtotal": None,
        "tax": None,
        "total": None,
        "raw_text": text
    }
    
    for i, line in enumerate(lines):
        line = line.strip()
        if not line:
            continue
        
        # Vendor from "From:" section
        if line.startswith('From:'):
            for j in range(i+1, min(i+5, len(lines))):
                next_line = lines[j].strip()
                if next_line and not any(skip in next_line.lower() for skip in ['---', 'phone:', 'email:', 'to:']):
                    if len(next_line) > 2 and not next_line[0].isdigit():
                        result["vendor"] = next_line
                        break
            continue
        
        # Date
        if line.startswith('Date Issued:'):
            result["date"] = line.split(':', 1)[1].strip()
            continue
        
        # Invoice number
        if line.startswith('Invoice #:'):
            result["invoice_number"] = line.split(':', 1)[1].strip()
            continue
        
        # Items with bullet points
        if line.startswith('•') and '$' in line:
            parts = line.rsplit('$', 1)
            if len(parts) == 2:
                item_name = parts[0].replace('•', '').strip()
                try:
                    price = float(parts[1].strip().replace(',', ''))
                    result["items"].append({"item": item_name, "price": price})
                except ValueError:
                    pass
            continue
        
        # Totals
        if line.startswith('Subtotal:'):
            match = re.search(r'\$?([0-9,]+\.\d{2})', line)
            if match:
                result["subtotal"] = float(match.group(1).replace(',', ''))
            continue
        
        if 'TOTAL DUE:' in line or line.startswith('TOTAL:'):
            match = re.search(r'\$?([0-9,]+\.\d{2})', line)
            if match:
                result["total"] = float(match.group(1).replace(',', ''))
            continue
    
    return result


def parse_contractor_format(text, lines):
    """Parse contractor/loose format invoices (Mike's Electrical, etc.)."""
    result = {
        "vendor": None,
        "date": None,
        "invoice_number": None,
        "items": [],
        "subtotal": None,
        "tax": None,
        "total": None,
        "raw_text": text
    }
    
    in_items = False
    
    for i, line in enumerate(lines):
        line = line.strip()
        if not line:
            continue
        
        # Vendor from "From:" or first few lines
        if line.startswith('From:'):
            result["vendor"] = line.split(':', 1)[1].strip()
            continue
        
        if not result["vendor"] and i < 5:
            # Look for company name patterns
            if any(word in line for word in ["Repairs", "Services", "Contracting", "Construction"]):
                result["vendor"] = line
                continue
        
        # Invoice number (various formats)
        if line.lower().startswith('inv no') or line.lower().startswith('invoice no'):
            parts = line.split()
            if len(parts) >= 3:
                result["invoice_number"] = parts[-1]
            continue
        
        # Date
        if line.lower().startswith('date '):
            parts = line.split()
            if len(parts) >= 2:
                result["date"] = ' '.join(parts[1:])
            continue
        
        # Items section
        if 'work completed' in line.lower() or 'services' in line.lower():
            in_items = True
            continue
        
        # End of items
        if in_items and ('sub total' in line.lower() or 'subtotal' in line.lower() or 'total due' in line.lower()):
            in_items = False
        
        # Parse items: "- description ........... $XXX"
        if in_items and line.startswith('-') and '$' in line:
            parts = line.rsplit('$', 1)
            if len(parts) == 2:
                item_name = parts[0].replace('-', '').replace('.', '').strip()
                try:
                    price = float(parts[1].strip().replace(',', ''))
                    result["items"].append({"item": item_name, "price": price})
                except ValueError:
                    pass
        
        # Totals — handle various formats like "sub total 765", "subtotal", "$765.00"
        if 'sub total' in line.lower() or 'subtotal' in line.lower():
            # Try $XX.XX format first, then plain number
            match = re.search(r'\$?([0-9,]+\.?\d{0,2})', line)
            if match:
                result["subtotal"] = float(match.group(1).replace(',', ''))
            continue
        
        if 'tax' in line.lower() and ('=' in line or ':' in line):
            # Tax may have % sign — extract number after = or :
            match = re.search(r'([0-9,]+\.?\d{0,2})', line.split('=')[-1] if '=' in line else line.split(':')[-1])
            if match:
                result["tax"] = float(match.group(1).replace(',', ''))
            continue
        
        if 'total due' in line.lower() or line.lower().startswith('total'):
            match = re.search(r'\$?([0-9,]+\.?\d{0,2})', line)
            if match:
                result["total"] = float(match.group(1).replace(',', ''))
            continue
    
    return result


def parse_international_format(text, lines):
    """Parse international/VAT invoices (Shenzhen Apex, etc.)."""
    result = {
        "vendor": None,
        "date": None,
        "invoice_number": None,
        "items": [],
        "subtotal": None,
        "tax": None,
        "total": None,
        "raw_text": text
    }
    
    in_items = False
    
    for i, line in enumerate(lines):
        line = line.strip()
        if not line or line.startswith('---') or line.startswith('=='):
            continue
        
        # Vendor from "Supplier:" section
        if line.startswith('Supplier:'):
            for j in range(i+1, min(i+5, len(lines))):
                next_line = lines[j].strip()
                if next_line and not any(skip in next_line.lower() for skip in ['---', 'no.', 'rd', 'st', 'ave', 'district']):
                    if len(next_line) > 2 and not next_line[0].isdigit():
                        result["vendor"] = next_line
                        break
            continue
        
        # Date
        if line.startswith('Invoice Date:'):
            result["date"] = line.split(':', 1)[1].strip()
            continue
        
        # Invoice number
        if line.startswith('Invoice No:'):
            result["invoice_number"] = line.split(':', 1)[1].strip()
            continue
        
        # Items section (table format)
        if 'Description' in line and 'Qty' in line and 'Total' in line:
            in_items = True
            continue
        
        # End of items
        if in_items and (line.startswith('Subtotal') or line.startswith('---')):
            in_items = False
        
        # Parse table rows: "Item Name Qty $Unit $Total"
        if in_items:
            parts = line.split()
            if len(parts) >= 3 and '$' in line:
                # Last $ amount is the total
                amounts = re.findall(r'\$([0-9,]+\.\d{2})', line)
                if amounts:
                    price = float(amounts[-1].replace(',', ''))
                    # Item name is everything before the first quantity/price
                    item_match = re.match(r'^(.+?)\s+\d+', line)
                    if item_match:
                        item_name = item_match.group(1).strip()
                        result["items"].append({"item": item_name, "price": price})
        
        # Totals
        if line.startswith('Subtotal') or line.startswith('Sub Total'):
            match = re.search(r'\$?([0-9,]+\.\d{2})', line)
            if match:
                result["subtotal"] = float(match.group(1).replace(',', ''))
            continue
        
        if 'VAT' in line and ':' in line:
            match = re.search(r'\$?([0-9,]+\.\d{2})', line)
            if match:
                result["tax"] = float(match.group(1).replace(',', ''))
            continue
        
        if 'Grand Total' in line or 'Total' in line and 'USD' in line:
            match = re.search(r'\$?([0-9,]+\.\d{2})', line)
            if match:
                result["total"] = float(match.group(1).replace(',', ''))
            continue
    
    return result


def parse_utility_bill_format(text, lines):
    """Parse utility/phone bills (AT&T, etc.) — multi-page with line items."""
    result = {
        "vendor": None,
        "date": None,
        "invoice_number": None,
        "items": [],
        "subtotal": None,
        "tax": None,
        "total": None,
        "raw_text": text
    }
    
    # Extract vendor from known patterns
    if 'AT&T' in text.upper():
        result["vendor"] = "AT&T Mobility"
    elif 'VERIZON' in text.upper():
        result["vendor"] = "Verizon Wireless"
    elif 'T-MOBILE' in text.upper():
        result["vendor"] = "T-Mobile"
    
    for i, line in enumerate(lines):
        line = line.strip()
        if not line:
            continue
        
        # Date: "Issue Date: Aug 18, 2025"
        if line.startswith('Issue Date:'):
            result["date"] = line.split(':', 1)[1].strip()
            continue
        
        # Invoice/Account Number
        if 'Account Number:' in line:
            result["invoice_number"] = line.split(':', 1)[1].strip()
            continue
        
        # Total due
        if 'Total due' in line or 'Total services' in line:
            match = re.search(r'\$?([0-9,]+\.\d{2})', line)
            if match:
                result["total"] = float(match.group(1).replace(',', ''))
            continue
        
        # Line items: numbered list with prices
        # Pattern: "1. Description $XX.XX" or "X. Description $XX.XX"
        item_match = re.match(r'^\d+\.\s+(.+?)\s+\$?([0-9,]+\.\d{2})$', line)
        if item_match:
            item_name = item_match.group(1).strip()
            price = float(item_match.group(2).replace(',', ''))
            # Skip totals and subtotals
            if not any(skip in item_name.lower() for skip in ['total', 'subtotal', 'balance']):
                result["items"].append({"item": item_name, "price": price})
    
    return result


def parse_standard_format(text, lines):
    """Parse standard invoice format with simple line items."""
    result = {
        "vendor": None,
        "date": None,
        "invoice_number": None,
        "items": [],
        "subtotal": None,
        "tax": None,
        "total": None,
        "raw_text": text
    }
    
    VENDOR_PREFIXES = ["Vendor:", "From:", "Sold By:", "Supplier:", "Billed By:"]
    DATE_PREFIXES = ["Date:", "Invoice Date:", "Order Date:", "Issue Date:"]
    INVOICE_PREFIXES = ["Invoice #", "Invoice Number:", "Order #", "Ref:", "Purchase Order:", "Invoice Number:"]
    SUBTOTAL_PREFIXES = ["Subtotal:", "Sub-total:", "Net:", "Net Amount:"]
    TOTAL_PREFIXES = ["Total:", "Total Due:", "Amount Due:", "Grand Total:", "Balance Due:", "Amount Payable:", "TOTAL DUE:"]
    
    for i, line in enumerate(lines):
        line = line.strip()
        if not line or len(line) < 2:
            continue
        
        # Vendor detection — with prefix (value on same line)
        if any(line.startswith(p) for p in VENDOR_PREFIXES):
            val = line.split(":", 1)[1].strip()
            if val:
                result["vendor"] = val
                continue
            # Value empty — try next line (e.g., "From:\nABC Supply Co.")
            for j in range(i+1, min(i+5, len(lines))):
                next_line = lines[j].strip()
                if next_line and not any(skip in next_line.lower() for skip in ['---', 'attn:', 'phone:', 'email:', 'bill to:', 'po:', 'invoice date']):
                    if len(next_line) > 2 and not next_line[0].isdigit():
                        result["vendor"] = next_line
                        break
            continue
        
        # Vendor heuristic
        if result["vendor"] is None and i < 10:
            upper_line = line.upper()
            if any(suffix in upper_line for suffix in ['INC', 'LLC', 'LTD', 'CO.', 'CORP', 'CORPORATION']) and len(line.strip()) > 3:
                if not any(addr in upper_line for addr in ['STREET', 'AVE', 'BLVD', 'ROAD', 'PHONE', 'EMAIL']):
                    result["vendor"] = line.strip()
                    continue
        
        # Date
        if any(line.startswith(p) for p in DATE_PREFIXES):
            result["date"] = line.split(":", 1)[1].strip()
            continue
        
        # Invoice number
        if any(p in line for p in INVOICE_PREFIXES):
            if ':' in line:
                result["invoice_number"] = line.split(":", 1)[1].strip()
            continue
        
        # Skip headers
        if line.lower().startswith('item') and 'description' in line.lower():
            continue
        if line.lower().startswith('qty') and 'price' in line.lower():
            continue
        
        # Totals
        if any(line.startswith(p) for p in SUBTOTAL_PREFIXES):
            match = re.search(r'\$?([0-9,]+\.\d{2})', line)
            if match:
                result["subtotal"] = float(match.group(1).replace(',', ''))
            continue
        
        if line.startswith("Tax") or line.startswith("GST") or line.startswith("HST"):
            match = re.search(r'\$?([0-9,]+\.\d{2})', line)
            if match:
                result["tax"] = float(match.group(1).replace(',', ''))
            continue
        
        if any(line.startswith(p) for p in TOTAL_PREFIXES):
            match = re.search(r'\$?([0-9,]+\.\d{2})', line)
            if match:
                result["total"] = float(match.group(1).replace(',', ''))
            continue
        
        # Items
        if any(c.isdigit() for c in line) and '$' in line:
            parts = line.rsplit('$', 1)
            if len(parts) == 2:
                item_part = parts[0].strip()
                price_part = parts[1].strip()
                item_clean = clean_item_name(item_part)
                try:
                    price = float(price_part.replace(',', ''))
                    if item_clean and price > 0 and len(item_clean) > 2:
                        if not any(item_clean.lower().startswith(w) for w in ['subtotal', 'tax', 'total', 'grand']):
                            result["items"].append({"item": item_clean, "price": price})
                except ValueError:
                    pass
    
    return result


def process_pdf(pdf_path, save_to_db=True, source="email"):
    """Main entry point: process a PDF/file and return structured data."""
    path = Path(pdf_path)
    if not path.exists():
        return {"error": f"File not found: {pdf_path}", "success": False}
    
    text = extract_text(pdf_path)
    if not text:
        return {"error": "Could not extract text from file", "success": False}
    
    parsed = parse_invoice(text)
    
    # Validate — lenient: items + 2 other fields = success
    checks = {
        "vendor": parsed["vendor"] is not None and parsed["vendor"] != "",
        "date": parsed["date"] is not None,
        "invoice_number": parsed["invoice_number"] is not None,
        "items": len(parsed["items"]) > 0,
        "total": parsed["total"] is not None
    }
    
    parsed["validation"] = checks
    required_met = sum([checks["items"], checks["vendor"], checks["date"], checks["invoice_number"], checks["total"]])
    parsed["success"] = required_met >= 3
    
    if save_to_db:
        try:
            invoice_id = save_invoice(parsed, file_name=path.name, source=source)
            parsed["db_id"] = invoice_id
        except Exception as e:
            parsed["db_error"] = str(e)
    
    return parsed


def main():
    if len(sys.argv) < 2:
        print("Usage: python3 invoice_parser_production.py <file>")
        sys.exit(1)
    
    init_db()
    
    file_path = sys.argv[1]
    result = process_pdf(file_path, save_to_db=True, source="cli")
    
    print(json.dumps(result, indent=2))
    
    if result.get("success"):
        print("\n✅ Invoice processed successfully")
        if "db_id" in result:
            print(f"💾 Saved to database with ID: {result['db_id']}")
    else:
        print("\n⚠️  Some fields could not be parsed. Check validation above.")
    
    return 0 if result.get("success") else 1


if __name__ == "__main__":
    sys.exit(main())
