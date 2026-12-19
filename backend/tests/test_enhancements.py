"""Comprehensive tests for Saran Ashram DispenserDesk enhancements:
1. Stock Update Date (manual date picker, mandatory validation, audit trail, idempotency)
2. Purchase of medicine with positive stock (receipt classification & unit cost)
3. Billing when stock is positive
4. Billing when stock is exactly zero
5. Billing when stock is already negative
6. Purchase after stock has become negative (-10 + 30 = 20)
7. Chronological Stock Ledger & running balance (continuous across daily/monthly/yearly + backdated)
8. Yearly Sales Report (Year -> Month -> Date -> Medicine, all 12 months, reversed excluded)
9. Monthly Sales Report (all calendar dates of month)
10. Purchase Report (Monthly & Yearly, excludes count_correction & write_off & opening)
11. Downloadable CSV (UTF-8 BOM) & PDF exports for all 5 reports
12. Billing quantity validation (rejects 0 and negative quantities)
13. Alembic migration upgrade from 0002 -> 0003 preserving existing data
"""
import subprocess
import sys
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

from sqlalchemy import create_engine, select, text

from app.models import AuditLog, Bill, BillItem, InventoryMovement, Medicine

from .conftest import new_bill

PARACETAMOL = 103  # stock 5793, rate 0.67
NIMESULIDE = 94    # stock 5913
AQUASOL_A = 15     # stock 0, rate > 0


def _clear_and_seed_med(env, med_id: int, stock: int, rate: str = "10.00", cost: str = "7.50"):
    with env.hdb() as db:
        m = db.get(Medicine, med_id)
        m.stock = stock
        m.rate = Decimal(rate)
        m.cost = Decimal(cost)
        for mv in db.scalars(select(InventoryMovement).where(InventoryMovement.medicine_id == med_id)):
            db.delete(mv)
        db.commit()


def _add_movement(env, med_id: int, kind: str, qty_change: int, bal_after: int, txn_date: date,
                  ref: str, unit_cost: str | None = None, created_at: datetime | None = None):
    with env.hdb() as db:
        m = db.get(Medicine, med_id)
        uc = Decimal(unit_cost) if unit_cost is not None else None
        tv = (uc * abs(qty_change)).quantize(Decimal("0.01")) if uc is not None else None
        mv = InventoryMovement(
            id=uuid.uuid4(),
            medicine_id=m.id,
            medicine_name=m.name,
            kind=kind,
            qty_change=qty_change,
            previous_balance=bal_after - qty_change,
            balance_after=bal_after,
            unit_cost=uc,
            total_value=tv,
            transaction_date=txn_date,
            reference=ref,
            user_name="Test",
            terminal="PC-1",
            created_at=created_at or datetime(txn_date.year, txn_date.month, txn_date.day, 10, 0, tzinfo=timezone.utc),
        )
        db.add(mv)
        db.commit()


def _add_bill(env, business_date: date, items: list[tuple[int, int, str]], status: str = "confirmed"):
    with env.hdb() as db:
        bill = Bill(
            id=uuid.uuid4(),
            bill_no=f"TEST-{uuid.uuid4().hex[:8].upper()}",
            request_id=uuid.uuid4(),
            status=status,
            business_date=business_date,
            customer_name="Patient",
            patient_ref="",
            payment_mode="Cash",
            total=Decimal("0.00"),
            operator_name="Biller",
            terminal="PC-1",
            channel="lan",
            created_offline=False,
            created_at=datetime(business_date.year, business_date.month, business_date.day, 11, 0, tzinfo=timezone.utc),
        )
        total = Decimal("0.00")
        for idx, (med_id, qty, rate_str) in enumerate(items, start=1):
            m = db.get(Medicine, med_id)
            r = Decimal(rate_str)
            amt = (r * qty).quantize(Decimal("0.01"))
            total += amt
            bill.items.append(BillItem(
                line_no=idx, medicine_id=m.id, medicine_name=m.name, unit=m.unit,
                qty=qty, rate=r, amount=amt,
            ))
        bill.total = total
        db.add(bill)
        db.commit()
        return bill.bill_no


def test_1_stock_update_requires_manual_date_and_audits(env):
    admin = env.login_hospital("admin")
    # Missing stock_update_date must be rejected for stock-changing adjustments
    missing = admin.post("/api/adjustments", json={
        "medicine_id": PARACETAMOL, "kind": "add", "quantity": 25, "reason": "Invoice 99"
    })
    assert missing.status_code == 400 and missing.json()["error"]["code"] == "VALIDATION"

    # With manual past date
    req_id = str(uuid.uuid4())
    ok = admin.post("/api/adjustments", json={
        "medicine_id": PARACETAMOL, "kind": "add", "quantity": 25, "unit_cost": "0.50",
        "stock_update_date": "2026-03-15", "request_id": req_id, "reason": "Invoice 99"
    })
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["stock_update_date"] == "2026-03-15"
    assert body["status"] == "approved"
    assert body["duplicate"] is False

    # Retry with same request_id must be idempotent (no duplicate movement or double stock add)
    dup = admin.post("/api/adjustments", json={
        "medicine_id": PARACETAMOL, "kind": "add", "quantity": 25, "unit_cost": "0.50",
        "stock_update_date": "2026-03-15", "request_id": req_id, "reason": "Invoice 99"
    })
    assert dup.status_code == 200 and dup.json()["duplicate"] is True

    with env.hdb() as db:
        assert db.get(Medicine, PARACETAMOL).stock == 5793 + 25
        mvs = list(db.scalars(select(InventoryMovement).where(
            InventoryMovement.medicine_id == PARACETAMOL, InventoryMovement.reference == body["request_no"]
        )))
        assert len(mvs) == 1
        mv = mvs[0]
        assert mv.transaction_date == date(2026, 3, 15)
        assert mv.previous_balance == 5793
        assert mv.balance_after == 5818
        assert mv.qty_change == 25
        assert mv.unit_cost == Decimal("0.50")
        assert mv.total_value == Decimal("12.50")
        assert mv.kind == "receipt"
        logs = list(db.scalars(select(AuditLog).where(AuditLog.detail.contains("2026-03-15"))))
        assert len(logs) >= 1


def test_2_to_6_billing_positive_zero_negative_and_purchase_recovery(env):
    _clear_and_seed_med(env, AQUASOL_A, stock=0, rate="12.00", cost="8.00")
    _clear_and_seed_med(env, PARACETAMOL, stock=20, rate="2.00", cost="1.00")

    admin = env.login_hospital("admin")
    biller = env.login_hospital("biller")

    # 2. Purchase with positive stock (20 + 15 = 35)
    p1 = admin.post("/api/adjustments", json={
        "medicine_id": PARACETAMOL, "kind": "add", "quantity": 15, "unit_cost": "1.20",
        "stock_update_date": "2026-01-02", "reason": "PO-101"
    })
    assert p1.status_code == 200
    with env.hdb() as db:
        assert db.get(Medicine, PARACETAMOL).stock == 35

    # 3. Billing when stock is positive (35 - 10 = 25)
    b1 = biller.post("/api/bills", json=new_bill([(PARACETAMOL, 10)]))
    assert b1.status_code == 200
    assert b1.json()["bill"]["total"] == "20.00"
    with env.hdb() as db:
        assert db.get(Medicine, PARACETAMOL).stock == 25

    # 4. Billing when stock is exactly zero (0 - 10 = -10)
    b2 = biller.post("/api/bills", json=new_bill([(AQUASOL_A, 10)]))
    assert b2.status_code == 200, b2.text
    with env.hdb() as db:
        assert db.get(Medicine, AQUASOL_A).stock == -10

    # 5. Billing when stock is already negative (-10 - 5 = -15)
    b3 = biller.post("/api/bills", json=new_bill([(AQUASOL_A, 5)]))
    assert b3.status_code == 200, b3.text
    with env.hdb() as db:
        assert db.get(Medicine, AQUASOL_A).stock == -15

    # 6. Purchase after stock has become negative (-15 + 35 = 20)
    p2 = admin.post("/api/adjustments", json={
        "medicine_id": AQUASOL_A, "kind": "add", "quantity": 35, "unit_cost": "8.00",
        "stock_update_date": "2026-01-05", "reason": "PO-102 recovery"
    })
    assert p2.status_code == 200
    with env.hdb() as db:
        assert db.get(Medicine, AQUASOL_A).stock == 20
        mv = db.scalar(select(InventoryMovement).where(InventoryMovement.reference == p2.json()["request_no"]))
        assert mv.previous_balance == -15 and mv.balance_after == 20 and mv.qty_change == 35


def test_billing_rejects_zero_and_negative_qty(env):
    biller = env.login_hospital("biller")
    assert biller.post("/api/bills", json=new_bill([(PARACETAMOL, 0)])).status_code == 422
    assert biller.post("/api/bills", json=new_bill([(PARACETAMOL, -5)])).status_code == 422


def test_7_stock_ledger_running_balance_and_backdated_continuity(env):
    _clear_and_seed_med(env, PARACETAMOL, stock=20, rate="1.00", cost="1.00")
    # Exact sequence from specification:
    # 01 Jan Opening: 100
    # 02 Jan Purchase: +50 -> 150
    # 03 Jan Sale: -20 -> 130
    # 04 Jan Sale: -140 -> -10
    # 05 Jan Purchase: +30 -> 20
    # Plus add a later adjustment out-of-order on 02 Jan (entered after 05 Jan) to verify chronological continuity!
    _add_movement(env, PARACETAMOL, "opening", 100, 100, date(2026, 1, 1), "OPENING")
    _add_movement(env, PARACETAMOL, "receipt", 50, 150, date(2026, 1, 2), "PO-1", unit_cost="1.00")
    _add_movement(env, PARACETAMOL, "bill_issue", -20, 130, date(2026, 1, 3), "BILL-1", unit_cost="2.00")
    _add_movement(env, PARACETAMOL, "bill_issue", -140, -10, date(2026, 1, 4), "BILL-2", unit_cost="2.00")
    _add_movement(env, PARACETAMOL, "receipt", 30, 20, date(2026, 1, 5), "PO-2", unit_cost="1.50")

    admin = env.login_hospital("admin")
    # Full January ledger
    r = admin.get("/api/reports/stock-ledger", params={"start": "2026-01-01", "end": "2026-01-31", "medicine_id": PARACETAMOL})
    assert r.status_code == 200, r.text
    lg = r.json()
    assert lg["opening_stock"] == 0
    assert lg["purchases"] == 80
    assert lg["sales"] == 160
    assert lg["opening_added"] == 100
    assert lg["closing_stock"] == 20
    assert lg["closing_stock"] == lg["opening_stock"] + lg["purchases"] - lg["sales"] + lg["net_adjustments"]
    balances = [e["running_balance"] for e in lg["entries"]]
    assert balances == [100, 150, 130, -10, 20]

    # Partial window (03 Jan to 05 Jan) carries forward exact opening balance of 150!
    r2 = admin.get("/api/reports/stock-ledger", params={"start": "2026-01-03", "end": "2026-01-05", "medicine_id": PARACETAMOL})
    lg2 = r2.json()
    assert lg2["opening_stock"] == 150
    assert [e["running_balance"] for e in lg2["entries"]] == [130, -10, 20]
    assert lg2["closing_stock"] == 20

    # February window carries forward closing balance 20 as opening balance!
    r3 = admin.get("/api/reports/stock-ledger", params={"start": "2026-02-01", "end": "2026-02-28", "medicine_id": PARACETAMOL})
    lg3 = r3.json()
    assert lg3["opening_stock"] == 20 and lg3["closing_stock"] == 20 and lg3["entries"] == []

    # Backdated entry on 02 Jan (+10) shifts every subsequent balance by +10 chronologically!
    _add_movement(env, PARACETAMOL, "receipt", 10, 30, date(2026, 1, 2), "PO-BACKDATED",
                  unit_cost="1.00", created_at=datetime(2026, 1, 10, 9, 0, tzinfo=timezone.utc))
    r4 = admin.get("/api/reports/stock-ledger", params={"start": "2026-01-01", "end": "2026-01-31", "medicine_id": PARACETAMOL})
    lg4 = r4.json()
    assert [e["running_balance"] for e in lg4["entries"]] == [100, 150, 160, 140, 0, 30]
    assert lg4["closing_stock"] == 30


def test_8_and_9_yearly_and_monthly_sales_reports(env):
    _add_bill(env, date(2026, 1, 1), [(PARACETAMOL, 10, "2.00"), (NIMESULIDE, 5, "3.00")])
    _add_bill(env, date(2026, 1, 2), [(PARACETAMOL, 4, "2.00")])
    _add_bill(env, date(2026, 1, 2), [(PARACETAMOL, 99, "2.00")], status="reversed")  # excluded from totals
    _add_bill(env, date(2026, 2, 14), [(NIMESULIDE, 8, "3.00")])

    biller = env.login_hospital("biller")
    # Yearly report
    yr = biller.get("/api/reports/sales/yearly", params={"year": 2026}).json()
    assert len(yr["months"]) == 12
    assert yr["bills"] == 3
    assert yr["reversed_bills"] == 1
    assert yr["units"] == 27  # 10 + 5 + 4 + 8
    assert yr["total"] == "67.00"  # 20 + 15 + 8 + 24

    jan = yr["months"][0]
    assert jan["label"] == "January" and jan["bills"] == 2 and jan["reversed_bills"] == 1
    assert jan["units"] == 19 and jan["total"] == "43.00"
    assert len(jan["dates"]) == 2
    assert jan["dates"][0]["date"] == "2026-01-01" and jan["dates"][0]["units"] == 15
    assert jan["dates"][1]["date"] == "2026-01-02" and jan["dates"][1]["units"] == 4

    feb = yr["months"][1]
    assert feb["label"] == "February" and feb["units"] == 8 and feb["total"] == "24.00"
    assert all(yr["months"][i]["units"] == 0 and yr["months"][i]["total"] == "0.00" for i in range(2, 12))

    # Monthly report includes ALL 31 calendar dates of January
    mo = biller.get("/api/reports/sales/monthly", params={"year": 2026, "month": 1}).json()
    assert len(mo["dates"]) == 31
    assert mo["dates"][0]["date"] == "2026-01-01" and mo["dates"][0]["units"] == 15
    assert mo["dates"][1]["date"] == "2026-01-02" and mo["dates"][1]["units"] == 4
    assert mo["dates"][2]["date"] == "2026-01-03" and mo["dates"][2]["units"] == 0
    assert mo["total"] == "43.00"


def test_10_purchase_report_excludes_non_receipt_adjustments(env):
    _clear_and_seed_med(env, PARACETAMOL, stock=100, rate="2.00", cost="1.50")
    admin = env.login_hospital("admin")

    # 1. Purchase / receipt (+40 @ Rs 1.50 = Rs 60.00) -> INCLUDED
    assert admin.post("/api/adjustments", json={
        "medicine_id": PARACETAMOL, "kind": "add", "quantity": 40, "unit_cost": "1.50",
        "stock_update_date": "2026-04-10", "reason": "Invoice P-401"
    }).status_code == 200
    # 2. Physical count correction raising stock (140 -> 200, delta +60) -> EXCLUDED from Purchase Report!
    assert admin.post("/api/adjustments", json={
        "medicine_id": PARACETAMOL, "kind": "set_count", "quantity": 200,
        "stock_update_date": "2026-04-11", "reason": "Audit surplus"
    }).status_code == 200
    # 3. Write-off (-10) -> EXCLUDED from Purchase Report!
    assert admin.post("/api/adjustments", json={
        "medicine_id": PARACETAMOL, "kind": "remove", "quantity": 10,
        "stock_update_date": "2026-04-12", "reason": "Expired strip"
    }).status_code == 200

    mo = admin.get("/api/reports/purchases/monthly", params={"year": 2026, "month": 4}).json()
    assert len(mo["dates"]) == 30  # April has 30 days
    assert mo["transactions"] == 1
    assert mo["units"] == 40
    assert mo["total"] == "60.00"

    yr = admin.get("/api/reports/purchases/yearly", params={"year": 2026}).json()
    assert len(yr["months"]) == 12
    assert yr["transactions"] == 1
    assert yr["units"] == 40
    assert yr["total"] == "60.00"


def test_11_csv_and_pdf_exports_for_all_five_reports(env):
    _add_bill(env, date(2026, 5, 10), [(PARACETAMOL, 5, "2.00")])
    admin = env.login_hospital("admin")
    admin.post("/api/adjustments", json={
        "medicine_id": PARACETAMOL, "kind": "add", "quantity": 20, "unit_cost": "1.25",
        "stock_update_date": "2026-05-05", "reason": "PO-555"
    })

    cases = [
        {"report": "sales_yearly", "year": 2026},
        {"report": "sales_monthly", "year": 2026, "month": 5},
        {"report": "purchases_yearly", "year": 2026},
        {"report": "purchases_monthly", "year": 2026, "month": 5},
        {"report": "stock_ledger", "start": "2026-05-01", "end": "2026-05-31", "medicine_id": PARACETAMOL},
    ]
    for params in cases:
        rc = admin.get("/api/reports/export", params={**params, "format": "csv"})
        assert rc.status_code == 200, f"CSV failed for {params}: {rc.text}"
        assert "text/csv" in rc.headers["content-type"]
        assert rc.content.startswith(b"\xef\xbb\xbf")  # Excel-compatible UTF-8 BOM
        assert b"Hospital Dispensary" in rc.content

        rp = admin.get("/api/reports/export", params={**params, "format": "pdf"})
        assert rp.status_code == 200, f"PDF failed for {params}: {rp.text}"
        assert rp.headers["content-type"] == "application/pdf"
        assert rp.content.startswith(b"%PDF")
        assert len(rp.content) > 1000


def test_csv_import_requires_date_and_separates_opening_from_purchase(env):
    admin = env.login_hospital("admin")
    biller = env.login_hospital("biller")
    csv_body = "code,name,unit,stock,rate,cost,mrp,company\n999,TEST MED NEW,TAB.,50,5.00,3.00,6.00,TESTCO\n"

    # Biller cannot import CSV
    assert biller.post("/api/medicines/import-csv", json={
        "csv_content": csv_body, "mode": "set_count", "stock_update_date": "2026-06-01"
    }).status_code == 403
    # Missing date rejected
    assert admin.post("/api/medicines/import-csv", json={
        "csv_content": csv_body, "mode": "set_count"
    }).status_code == 422
    # set_count creates opening (NOT receipt / purchase)
    ok = admin.post("/api/medicines/import-csv", json={
        "csv_content": csv_body, "mode": "set_count", "stock_update_date": "2026-06-01", "reason": "Initial load"
    })
    assert ok.status_code == 200, ok.text
    with env.hdb() as db:
        mv = db.scalar(select(InventoryMovement).where(InventoryMovement.medicine_id == 999))
        assert mv.kind == "opening" and mv.transaction_date == date(2026, 6, 1) and mv.previous_balance == 0


def test_migration_0002_to_0003_preserves_data_and_backfills(tmp_path):
    backend = Path(__file__).resolve().parents[1]
    url = f"sqlite:///{tmp_path / 'upgrade.db'}"
    env_vars = {**__import__("os").environ, "DATABASE_URL": url}

    r1 = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "0002"], cwd=backend, env=env_vars, capture_output=True, text=True)
    assert r1.returncode == 0, r1.stderr

    eng = create_engine(url)
    with eng.begin() as conn:
        conn.execute(text("""
            INSERT INTO inventory_movements (id, medicine_id, medicine_name, kind, qty_change, balance_after, reference, user_name, terminal, created_at)
            VALUES ('11111111-1111-1111-1111-111111111111', 103, 'PARACETAMOL', 'receipt', 50, 150, 'PO-OLD', 'Admin', 'PC-1', '2026-02-10 08:00:00')
        """))

    r2 = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=backend, env=env_vars, capture_output=True, text=True)
    assert r2.returncode == 0, r2.stderr

    with eng.connect() as conn:
        row = conn.execute(text("SELECT previous_balance, balance_after, transaction_date FROM inventory_movements WHERE medicine_id = 103")).one()
        assert row[0] == 100 and row[1] == 150 and str(row[2]) == "2026-02-10"
