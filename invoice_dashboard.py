#!/usr/bin/env python3
"""
Invoice Dashboard — Simple CLI to view AR/AP status
"""

import sqlite3
from pathlib import Path

DB_PATH = Path('/Users/philliplowe/.openclaw/workspaces/sol/invoice_data.db')


def dashboard():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    
    print("=" * 60)
    print("    INVOICE DASHBOARD")
    print("=" * 60)
    
    # Summary
    cursor.execute("SELECT COUNT(*) FROM invoices_normalized")
    total = cursor.fetchone()[0]
    
    cursor.execute("SELECT COUNT(*), SUM(total) FROM invoices_normalized WHERE direction='INBOUND'")
    ar_count, ar_total = cursor.fetchone()
    
    cursor.execute("SELECT COUNT(*), SUM(total) FROM invoices_normalized WHERE direction='OUTBOUND'")
    ap_count, ap_total = cursor.fetchone()
    
    print(f"\n📋 Total Invoices: {total}")
    print(f"\n💰 ACCOUNTS RECEIVABLE (Money Coming In)")
    print(f"   Count: {ar_count}")
    print(f"   Total: ${ar_total:,.2f}")
    
    print(f"\n💸 ACCOUNTS PAYABLE (Money Going Out)")
    print(f"   Count: {ap_count}")
    print(f"   Total: ${ap_total:,.2f}")
    
    # Net position
    net = ar_total - ap_total
    print(f"\n📈 Net Position: ${net:,.2f} {'(Positive = owed to you)' if net > 0 else '(Negative = you owe)'}")
    
    # Payment status
    print(f"\n📊 Payment Status Breakdown")
    
    cursor.execute("""
        SELECT payment_status, COUNT(*), SUM(total) 
        FROM invoices_normalized 
        WHERE direction='INBOUND' 
        GROUP BY payment_status
    """)
    print(f"\n   AR (Receivables):")
    for row in cursor.fetchall():
        print(f"      {row[0]}: {row[1]} invoices (${row[2]:,.2f})")
    
    cursor.execute("""
        SELECT payment_status, COUNT(*), SUM(total) 
        FROM invoices_normalized 
        WHERE direction='OUTBOUND' 
        GROUP BY payment_status
    """)
    print(f"\n   AP (Payables):")
    for row in cursor.fetchall():
        print(f"      {row[0]}: {row[1]} invoices (${row[2]:,.2f})")
    
    # Top 5 AR
    print(f"\n🏆 Top 5 Receivables (UNPAID)")
    cursor.execute("""
        SELECT invoice_id, entity_receiver_name, total 
        FROM invoices_normalized 
        WHERE direction='INBOUND' AND payment_status='UNPAID'
        ORDER BY total DESC LIMIT 5
    """)
    for row in cursor.fetchall():
        print(f"   {row[0]} | {row[1]} | ${row[2]:,.2f}")
    
    # Top 5 AP
    print(f"\n⚠️  Top 5 Payables (UNPAID)")
    cursor.execute("""
        SELECT invoice_id, entity_issuer_name, total 
        FROM invoices_normalized 
        WHERE direction='OUTBOUND' AND payment_status='UNPAID'
        ORDER BY total DESC LIMIT 5
    """)
    for row in cursor.fetchall():
        print(f"   {row[0]} | {row[1]} | ${row[2]:,.2f}")
    
    # Recent invoices
    print(f"\n🕐 Recent Invoices")
    cursor.execute("""
        SELECT invoice_id, direction, entity_issuer_name, entity_receiver_name, total, payment_status
        FROM invoices_normalized
        ORDER BY invoice_date DESC LIMIT 10
    """)
    for row in cursor.fetchall():
        dir_arrow = "→" if row['direction'] == 'INBOUND' else "←"
        print(f"   {row['invoice_id']} {dir_arrow} ${row['total']:,.2f} | {row['payment_status']}")
    
    print("\n" + "=" * 60)
    
    conn.close()


if __name__ == '__main__':
    dashboard()
