import sqlite3
import json
from datetime import datetime
from pathlib import Path

DB_PATH = Path(__file__).parent / "invoice_data.db"

def init_db():
    """Create tables if they don't exist."""
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS invoices (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            file_name TEXT,
            vendor TEXT,
            invoice_date TEXT,
            invoice_number TEXT,
            subtotal REAL,
            tax REAL,
            total REAL,
            raw_text TEXT,
            parsed_json TEXT,
            processed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            source TEXT DEFAULT 'email'
        )
    """)
    
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS invoice_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            invoice_id INTEGER,
            item_name TEXT,
            price REAL,
            FOREIGN KEY (invoice_id) REFERENCES invoices(id)
        )
    """)
    
    # NEW: Normalized invoices with direction
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS invoices_normalized (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            invoice_id TEXT UNIQUE,
            direction TEXT,
            invoice_number TEXT,
            invoice_date TEXT,
            due_date TEXT,
            entity_issuer_name TEXT,
            entity_receiver_name TEXT,
            subtotal REAL,
            tax REAL,
            discount REAL,
            total REAL,
            currency TEXT DEFAULT 'USD',
            payment_status TEXT,
            payment_method TEXT,
            payment_terms TEXT,
            confidence_score REAL,
            raw_invoice_id INTEGER,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    
    # NEW: Accounts Receivable
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS accounts_receivable (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            invoice_id TEXT,
            customer_name TEXT,
            amount_due REAL,
            amount_paid REAL DEFAULT 0,
            status TEXT DEFAULT 'UNPAID',
            due_date TEXT,
            ledger_debit TEXT,
            ledger_credit TEXT,
            journal_entry TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    
    # NEW: Accounts Payable
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS accounts_payable (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            invoice_id TEXT,
            vendor_name TEXT,
            amount_due REAL,
            amount_paid REAL DEFAULT 0,
            status TEXT DEFAULT 'UNPAID',
            due_date TEXT,
            ledger_debit TEXT,
            ledger_credit TEXT,
            journal_entry TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    
    # NEW: Review Queue
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS review_queue (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            invoice_id TEXT,
            reason TEXT,
            raw_data TEXT,
            assigned_to TEXT,
            status TEXT DEFAULT 'PENDING',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    
    conn.commit()
    conn.close()
    print("✅ Database initialized with AR/AP tables")


def save_invoice(parsed_data, file_name="unknown.pdf", source="email"):
    """Save parsed invoice data to database."""
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    
    cursor.execute("""
        INSERT INTO invoices (file_name, vendor, invoice_date, invoice_number, subtotal, tax, total, raw_text, parsed_json, source)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        file_name,
        parsed_data.get("vendor"),
        parsed_data.get("date"),
        parsed_data.get("invoice_number"),
        parsed_data.get("subtotal"),
        parsed_data.get("tax"),
        parsed_data.get("total"),
        parsed_data.get("raw_text", "")[:5000],  # Limit raw text
        json.dumps(parsed_data),
        source
    ))
    
    invoice_id = cursor.lastrowid
    
    # Save line items
    for item in parsed_data.get("items", []):
        cursor.execute("""
            INSERT INTO invoice_items (invoice_id, item_name, price)
            VALUES (?, ?, ?)
        """, (invoice_id, item.get("item"), item.get("price")))
    
    conn.commit()
    conn.close()
    
    return invoice_id


def get_recent_invoices(limit=10):
    """Get recent invoices for display/admin."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    
    cursor.execute("""
        SELECT * FROM invoices ORDER BY processed_at DESC LIMIT ?
    """, (limit,))
    
    rows = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return rows


if __name__ == "__main__":
    init_db()
    print("Database ready at:", DB_PATH)
