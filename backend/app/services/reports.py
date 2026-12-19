import calendar
from collections import defaultdict
from datetime import date
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import Bill, BillItem, InventoryMovement, Medicine, StockAlert
from ..serializers import alert_dict, bill_dict
from ..store import low_stock_threshold
from ..util import AppError, local_today

CENT = Decimal("0.01")
MONTH_NAMES = [calendar.month_name[m] for m in range(1, 13)]

TXN_TYPE_LABELS = {
    "opening": "Opening Stock",
    "receipt": "Purchase",
    "bill_issue": "Sale",
    "bill_reversal": "Reversal",
    "write_off": "Adjustment",
    "count_correction": "Adjustment",
    "rate_change": "Rate Change",
}


def _money_str(val: Decimal | int | None) -> str:
    return str(Decimal(val or 0).quantize(CENT))


def _period(period: str, day: date) -> tuple[date, date]:
    if period == "day":
        return day, day
    if period == "month":
        start = day.replace(day=1)
        end = (start.replace(year=start.year + 1, month=1) if start.month == 12 else start.replace(month=start.month + 1))
        return start, date.fromordinal(end.toordinal() - 1)
    if period == "year":
        return date(day.year, 1, 1), date(day.year, 12, 31)
    raise AppError("VALIDATION", "period must be day, month or year")


def _validate_year(year: int) -> None:
    if not (2000 <= year <= 2100):
        raise AppError("VALIDATION", "Year must be between 2000 and 2100.")


def _validate_month(year: int, month: int) -> tuple[date, date, int]:
    _validate_year(year)
    if not (1 <= month <= 12):
        raise AppError("VALIDATION", "Month must be between 1 and 12.")
    days = calendar.monthrange(year, month)[1]
    return date(year, month, 1), date(year, month, days), days


def _med_map(db: Session, ids=None) -> dict[int, Medicine]:
    stmt = select(Medicine)
    if ids is not None:
        id_list = list(ids)
        if not id_list:
            return {}
        stmt = stmt.where(Medicine.id.in_(id_list))
    return {m.id: m for m in db.scalars(stmt)}


def _effective_date(m: InventoryMovement, tz: ZoneInfo) -> date:
    if m.transaction_date is not None:
        return m.transaction_date
    if m.created_at is not None:
        return m.created_at.astimezone(tz).date()
    return date.today()


def dispensing(db: Session, period: str, day: date) -> dict:
    start, end = _period(period, day)
    in_range = (Bill.business_date >= start, Bill.business_date <= end)
    rows = db.execute(
        select(BillItem.medicine_id, BillItem.medicine_name, BillItem.unit,
               func.sum(BillItem.qty), func.sum(BillItem.amount))
        .join(Bill, Bill.id == BillItem.bill_id)
        .where(Bill.status == "confirmed", *in_range)
        .group_by(BillItem.medicine_id, BillItem.medicine_name, BillItem.unit)
        .order_by(func.sum(BillItem.qty).desc())
    ).all()
    stock = {m.id: m.stock for m in db.scalars(select(Medicine).where(Medicine.id.in_([r[0] for r in rows])))}
    confirmed = db.scalar(select(func.count()).select_from(Bill).where(Bill.status == "confirmed", *in_range)) or 0
    reversed_ = db.scalar(select(func.count()).select_from(Bill).where(Bill.status == "reversed", *in_range)) or 0
    total = db.scalar(select(func.coalesce(func.sum(Bill.total), 0)).where(Bill.status == "confirmed", *in_range))
    items = [{"medicine_id": r[0], "medicine_name": r[1], "unit": r[2], "qty": int(r[3] or 0),
              "amount": _money_str(r[4]), "current_stock": stock.get(r[0])} for r in rows]
    return {"period": period, "start": start.isoformat(), "end": end.isoformat(), "bills": confirmed,
            "reversed_bills": reversed_, "distinct_medicines": len(items), "units": sum(i["qty"] for i in items),
            "total": _money_str(total), "items": items}


def dashboard(db: Session, settings: Settings) -> dict:
    today = local_today(settings.timezone)
    report = dispensing(db, "day", today)
    threshold = low_stock_threshold(db, settings)
    low = db.scalar(select(func.count()).select_from(Medicine).where(Medicine.stock > 0, Medicine.stock <= threshold)) or 0
    out = db.scalar(select(func.count()).select_from(Medicine).where(Medicine.stock <= 0)) or 0
    total_meds = db.scalar(select(func.count()).select_from(Medicine)) or 0
    alerts = list(db.scalars(select(StockAlert).where(StockAlert.acknowledged_at.is_(None))
                             .order_by(StockAlert.updated_at.desc()).limit(6)))
    active_alerts = db.scalar(select(func.count()).select_from(StockAlert).where(StockAlert.acknowledged_at.is_(None))) or 0
    recent = list(db.scalars(select(Bill).where(Bill.business_date == today).order_by(Bill.created_at.desc()).limit(6)))
    return {"date": today.isoformat(), "sales": report["total"], "bills": report["bills"], "units": report["units"],
            "low_stock": low, "out_of_stock": out, "medicines": total_meds, "threshold": threshold,
            "active_alerts": active_alerts, "alerts": [alert_dict(a) for a in alerts],
            "top_medicines": report["items"][:7], "recent_bills": [bill_dict(b) for b in recent]}


# ---------------------------------------------------------------------------
# Hierarchical Sales Reports (Year -> Month -> Date -> Medicine)
# ---------------------------------------------------------------------------

def _sorted_med_totals(bucket: dict[int, dict], stock_map: dict[int, Medicine]) -> list[dict]:
    items = []
    for mid, v in bucket.items():
        m = stock_map.get(mid)
        items.append({
            "medicine_id": mid,
            "medicine_name": v["medicine_name"],
            "unit": v["unit"],
            "qty": int(v["qty"]),
            "amount": _money_str(v["amount"]),
            "current_stock": m.stock if m else None,
        })
    items.sort(key=lambda x: (-x["qty"], x["medicine_name"]))
    return items


def _aggregate_sales(db: Session, start: date, end: date):
    bills = list(db.scalars(
        select(Bill)
        .where(Bill.business_date >= start, Bill.business_date <= end)
        .order_by(Bill.business_date.asc(), Bill.created_at.asc())
    ))
    med_ids = {i.medicine_id for b in bills if b.status == "confirmed" for i in b.items}
    stock_map = _med_map(db, med_ids)

    by_date_stats: dict[date, dict] = defaultdict(lambda: {"bills": 0, "reversed_bills": 0, "units": 0, "total": Decimal("0"), "meds": {}})
    by_month_stats: dict[int, dict] = defaultdict(lambda: {"bills": 0, "reversed_bills": 0, "units": 0, "total": Decimal("0"), "meds": {}})
    year_meds: dict[int, dict] = {}
    total_bills = 0
    total_reversed = 0
    total_units = 0
    total_amount = Decimal("0")

    for b in bills:
        ds = by_date_stats[b.business_date]
        ms = by_month_stats[b.business_date.month]
        if b.status == "reversed":
            ds["reversed_bills"] += 1
            ms["reversed_bills"] += 1
            total_reversed += 1
            continue
        if b.status != "confirmed":
            continue
        ds["bills"] += 1
        ms["bills"] += 1
        total_bills += 1
        ds["total"] += b.total
        ms["total"] += b.total
        total_amount += b.total
        for item in b.items:
            ds["units"] += item.qty
            ms["units"] += item.qty
            total_units += item.qty
            for target in (ds["meds"], ms["meds"], year_meds):
                entry = target.get(item.medicine_id)
                if entry is None:
                    entry = {"medicine_name": item.medicine_name, "unit": item.unit, "qty": 0, "amount": Decimal("0")}
                    target[item.medicine_id] = entry
                entry["qty"] += item.qty
                entry["amount"] += item.amount

    return by_date_stats, by_month_stats, year_meds, stock_map, total_bills, total_reversed, total_units, total_amount


def sales_monthly(db: Session, year: int, month: int) -> dict:
    start, end, days_count = _validate_month(year, month)
    by_date, _, month_meds, stock_map, total_bills, total_reversed, total_units, total_amount = _aggregate_sales(db, start, end)
    dates = []
    for d in range(1, days_count + 1):
        cur = date(year, month, d)
        ds = by_date.get(cur)
        if ds:
            items = _sorted_med_totals(ds["meds"], stock_map)
            dates.append({
                "date": cur.isoformat(),
                "bills": ds["bills"],
                "reversed_bills": ds["reversed_bills"],
                "units": ds["units"],
                "total": _money_str(ds["total"]),
                "items": items,
            })
        else:
            dates.append({
                "date": cur.isoformat(),
                "bills": 0,
                "reversed_bills": 0,
                "units": 0,
                "total": "0.00",
                "items": [],
            })
    med_totals = _sorted_med_totals(month_meds, stock_map)
    return {
        "report": "sales_monthly",
        "year": year,
        "month": month,
        "label": f"{MONTH_NAMES[month - 1]} {year}",
        "start": start.isoformat(),
        "end": end.isoformat(),
        "bills": total_bills,
        "reversed_bills": total_reversed,
        "distinct_medicines": len(med_totals),
        "units": total_units,
        "total": _money_str(total_amount),
        "medicine_totals": med_totals,
        "dates": dates,
    }


def sales_yearly(db: Session, year: int) -> dict:
    _validate_year(year)
    start, end = date(year, 1, 1), date(year, 12, 31)
    by_date, by_month, year_meds, stock_map, total_bills, total_reversed, total_units, total_amount = _aggregate_sales(db, start, end)

    dates_by_month: dict[int, list[date]] = defaultdict(list)
    for d in sorted(by_date.keys()):
        dates_by_month[d.month].append(d)

    months = []
    for m in range(1, 13):
        m_start, m_end, _ = _validate_month(year, m)
        ms = by_month.get(m)
        m_dates = []
        for d in dates_by_month.get(m, []):
            ds = by_date[d]
            if ds["bills"] == 0 and ds["reversed_bills"] == 0:
                continue
            m_dates.append({
                "date": d.isoformat(),
                "bills": ds["bills"],
                "reversed_bills": ds["reversed_bills"],
                "units": ds["units"],
                "total": _money_str(ds["total"]),
                "items": _sorted_med_totals(ds["meds"], stock_map),
            })
        months.append({
            "month": m,
            "label": MONTH_NAMES[m - 1],
            "start": m_start.isoformat(),
            "end": m_end.isoformat(),
            "bills": ms["bills"] if ms else 0,
            "reversed_bills": ms["reversed_bills"] if ms else 0,
            "units": ms["units"] if ms else 0,
            "total": _money_str(ms["total"] if ms else 0),
            "medicine_totals": _sorted_med_totals(ms["meds"], stock_map) if ms else [],
            "dates": m_dates,
        })

    med_totals = _sorted_med_totals(year_meds, stock_map)
    return {
        "report": "sales_yearly",
        "year": year,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "bills": total_bills,
        "reversed_bills": total_reversed,
        "distinct_medicines": len(med_totals),
        "units": total_units,
        "total": _money_str(total_amount),
        "medicine_totals": med_totals,
        "months": months,
    }


# ---------------------------------------------------------------------------
# Purchase Reports (ONLY kind == 'receipt')
# ---------------------------------------------------------------------------

def _purchase_med_totals(bucket: dict[int, dict], stock_map: dict[int, Medicine]) -> list[dict]:
    items = []
    for mid, v in bucket.items():
        m = stock_map.get(mid)
        qty = int(v["qty"])
        val_qty = int(v["valued_qty"])
        total_val = v["total_value"]
        avg_rate = _money_str(total_val / val_qty) if val_qty > 0 else None
        items.append({
            "medicine_id": mid,
            "medicine_name": v["medicine_name"],
            "unit": m.unit if m else "",
            "qty": qty,
            "transactions": int(v["transactions"]),
            "avg_rate": avg_rate,
            "total_value": _money_str(total_val) if val_qty > 0 else None,
            "has_unvalued": val_qty < qty,
            "current_stock": m.stock if m else None,
        })
    items.sort(key=lambda x: (-x["qty"], x["medicine_name"]))
    return items


def _aggregate_purchases(db: Session, settings: Settings, start: date, end: date):
    tz = ZoneInfo(settings.timezone)
    # Fetch all receipt movements; filter accurately by effective date in Python too for legacy NULLs.
    rows = list(db.scalars(
        select(InventoryMovement)
        .where(InventoryMovement.kind == "receipt")
        .order_by(InventoryMovement.transaction_date.asc(), InventoryMovement.created_at.asc(), InventoryMovement.id.asc())
    ))
    selected = []
    for mv in rows:
        d = _effective_date(mv, tz)
        if start <= d <= end:
            selected.append((d, mv))

    stock_map = _med_map(db, {mv.medicine_id for _, mv in selected})
    by_date: dict[date, dict] = defaultdict(lambda: {"transactions": 0, "units": 0, "total": Decimal("0"), "valued_count": 0, "items": [], "meds": {}})
    by_month: dict[int, dict] = defaultdict(lambda: {"transactions": 0, "units": 0, "total": Decimal("0"), "valued_count": 0, "meds": {}})
    year_meds: dict[int, dict] = {}
    total_txns = 0
    total_units = 0
    total_value = Decimal("0")
    total_valued_count = 0

    for d, mv in selected:
        qty = int(mv.qty_change)
        unit_cost = mv.unit_cost
        val = mv.total_value
        if val is None and unit_cost is not None:
            val = (unit_cost * abs(qty)).quantize(CENT)
        m = stock_map.get(mv.medicine_id)
        item_dict = {
            "id": str(mv.id),
            "medicine_id": mv.medicine_id,
            "medicine_name": mv.medicine_name,
            "unit": m.unit if m else "",
            "qty": qty,
            "unit_cost": _money_str(unit_cost) if unit_cost is not None else None,
            "total_value": _money_str(val) if val is not None else None,
            "reference": mv.reference,
            "source_id": mv.source_id,
            "user_name": mv.user_name,
            "note": mv.note,
            "transaction_date": d.isoformat(),
        }
        ds = by_date[d]
        ms = by_month[d.month]
        ds["items"].append(item_dict)
        ds["transactions"] += 1
        ms["transactions"] += 1
        total_txns += 1
        ds["units"] += qty
        ms["units"] += qty
        total_units += qty
        if val is not None:
            ds["total"] += val
            ms["total"] += val
            total_value += val
            ds["valued_count"] += 1
            ms["valued_count"] += 1
            total_valued_count += 1
        for target in (ds["meds"], ms["meds"], year_meds):
            entry = target.get(mv.medicine_id)
            if entry is None:
                entry = {"medicine_name": mv.medicine_name, "qty": 0, "transactions": 0, "valued_qty": 0, "total_value": Decimal("0")}
                target[mv.medicine_id] = entry
            entry["qty"] += qty
            entry["transactions"] += 1
            if val is not None:
                entry["valued_qty"] += abs(qty)
                entry["total_value"] += val

    return by_date, by_month, year_meds, stock_map, total_txns, total_units, total_value, total_valued_count


def purchases_monthly(db: Session, settings: Settings, year: int, month: int) -> dict:
    start, end, days_count = _validate_month(year, month)
    by_date, _, month_meds, stock_map, total_txns, total_units, total_value, total_valued = _aggregate_purchases(db, settings, start, end)
    dates = []
    for d in range(1, days_count + 1):
        cur = date(year, month, d)
        ds = by_date.get(cur)
        if ds:
            dates.append({
                "date": cur.isoformat(),
                "transactions": ds["transactions"],
                "units": ds["units"],
                "total": _money_str(ds["total"]),
                "has_unvalued": ds["valued_count"] < ds["transactions"],
                "medicine_totals": _purchase_med_totals(ds["meds"], stock_map),
                "items": ds["items"],
            })
        else:
            dates.append({
                "date": cur.isoformat(),
                "transactions": 0,
                "units": 0,
                "total": "0.00",
                "has_unvalued": False,
                "medicine_totals": [],
                "items": [],
            })
    med_totals = _purchase_med_totals(month_meds, stock_map)
    return {
        "report": "purchases_monthly",
        "year": year,
        "month": month,
        "label": f"{MONTH_NAMES[month - 1]} {year}",
        "start": start.isoformat(),
        "end": end.isoformat(),
        "transactions": total_txns,
        "distinct_medicines": len(med_totals),
        "units": total_units,
        "total": _money_str(total_value),
        "has_unvalued": total_valued < total_txns,
        "medicine_totals": med_totals,
        "dates": dates,
    }


def purchases_yearly(db: Session, settings: Settings, year: int) -> dict:
    _validate_year(year)
    start, end = date(year, 1, 1), date(year, 12, 31)
    by_date, by_month, year_meds, stock_map, total_txns, total_units, total_value, total_valued = _aggregate_purchases(db, settings, start, end)

    dates_by_month: dict[int, list[date]] = defaultdict(list)
    for d in sorted(by_date.keys()):
        dates_by_month[d.month].append(d)

    months = []
    for m in range(1, 13):
        m_start, m_end, _ = _validate_month(year, m)
        ms = by_month.get(m)
        m_dates = []
        for d in dates_by_month.get(m, []):
            ds = by_date[d]
            m_dates.append({
                "date": d.isoformat(),
                "transactions": ds["transactions"],
                "units": ds["units"],
                "total": _money_str(ds["total"]),
                "has_unvalued": ds["valued_count"] < ds["transactions"],
                "medicine_totals": _purchase_med_totals(ds["meds"], stock_map),
                "items": ds["items"],
            })
        months.append({
            "month": m,
            "label": MONTH_NAMES[m - 1],
            "start": m_start.isoformat(),
            "end": m_end.isoformat(),
            "transactions": ms["transactions"] if ms else 0,
            "units": ms["units"] if ms else 0,
            "total": _money_str(ms["total"] if ms else 0),
            "has_unvalued": (ms["valued_count"] < ms["transactions"]) if ms else False,
            "medicine_totals": _purchase_med_totals(ms["meds"], stock_map) if ms else [],
            "dates": m_dates,
        })

    med_totals = _purchase_med_totals(year_meds, stock_map)
    return {
        "report": "purchases_yearly",
        "year": year,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "transactions": total_txns,
        "distinct_medicines": len(med_totals),
        "units": total_units,
        "total": _money_str(total_value),
        "has_unvalued": total_valued < total_txns,
        "medicine_totals": med_totals,
        "months": months,
    }


# ---------------------------------------------------------------------------
# Stock Ledger & Chronological Running Balance
# ---------------------------------------------------------------------------

def stock_ledger(db: Session, settings: Settings, start: date, end: date, medicine_id: int | None = None) -> dict:
    if start > end:
        raise AppError("VALIDATION", "Start date cannot be after end date.")
    tz = ZoneInfo(settings.timezone)

    med_info = None
    if medicine_id is not None:
        m = db.get(Medicine, medicine_id)
        if not m:
            raise AppError("NOT_FOUND", "Medicine not found.", 404)
        med_info = {"id": m.id, "code": m.id, "name": m.name, "unit": m.unit, "stock": m.stock}

    stmt = select(InventoryMovement).where(InventoryMovement.kind != "rate_change")
    if medicine_id is not None:
        stmt = stmt.where(InventoryMovement.medicine_id == medicine_id)
    all_movements = list(db.scalars(stmt))

    # Chronological order: effective transaction date, then created_at timestamp, then id.
    enriched = [(_effective_date(mv, tz), mv) for mv in all_movements]
    enriched.sort(key=lambda pair: (pair[0], pair[1].created_at, str(pair[1].id)))

    stock_map = _med_map(db, {mv.medicine_id for _, mv in enriched} | ({medicine_id} if medicine_id is not None else set()))

    opening_by_med: dict[int, int] = defaultdict(int)
    in_range: list[tuple[date, InventoryMovement]] = []
    for d, mv in enriched:
        if d < start:
            opening_by_med[mv.medicine_id] += mv.qty_change
        elif d <= end:
            in_range.append((d, mv))

    running_by_med: dict[int, int] = dict(opening_by_med)
    stats_by_med: dict[int, dict] = {}

    def ensure_med_stat(mid: int, name: str | None = None) -> dict:
        st = stats_by_med.get(mid)
        if st is None:
            m = stock_map.get(mid)
            opening = opening_by_med.get(mid, 0)
            st = {
                "medicine_id": mid,
                "medicine_name": m.name if m else (name or f"Medicine #{mid}"),
                "unit": m.unit if m else "",
                "opening_stock": opening,
                "purchases": 0,
                "sales": 0,
                "reversals": 0,
                "adjustments": 0,
                "opening_added": 0,
                "transactions": 0,
                "closing_stock": opening,
                "current_stock": m.stock if m else opening,
            }
            stats_by_med[mid] = st
        return st

    if medicine_id is not None:
        ensure_med_stat(medicine_id, med_info["name"] if med_info else None)
    else:
        for mid in stock_map:
            ensure_med_stat(mid)

    entries = []
    for d, mv in in_range:
        mid = mv.medicine_id
        st = ensure_med_stat(mid, mv.medicine_name)
        prev_bal = running_by_med.get(mid, 0)
        new_bal = prev_bal + mv.qty_change
        running_by_med[mid] = new_bal

        st["transactions"] += 1
        st["closing_stock"] = new_bal
        if mv.kind == "receipt":
            st["purchases"] += mv.qty_change
        elif mv.kind == "bill_issue":
            st["sales"] += abs(mv.qty_change)
        elif mv.kind == "bill_reversal":
            st["reversals"] += mv.qty_change
        elif mv.kind == "opening":
            st["opening_added"] += mv.qty_change
        else:
            st["adjustments"] += mv.qty_change

        m = stock_map.get(mid)
        entries.append({
            "id": str(mv.id),
            "transaction_date": d.isoformat(),
            "created_at": mv.created_at.isoformat() if mv.created_at else None,
            "medicine_id": mid,
            "medicine_name": mv.medicine_name,
            "unit": m.unit if m else "",
            "kind": mv.kind,
            "transaction_type": TXN_TYPE_LABELS.get(mv.kind, mv.kind),
            "qty_change": mv.qty_change,
            "previous_balance": prev_bal,
            "running_balance": new_bal,
            "recorded_previous_balance": mv.previous_balance,
            "recorded_balance_after": mv.balance_after,
            "unit_cost": _money_str(mv.unit_cost) if mv.unit_cost is not None else None,
            "total_value": _money_str(mv.total_value) if mv.total_value is not None else None,
            "reference": mv.reference,
            "source_id": mv.source_id,
            "user_name": mv.user_name,
            "terminal": mv.terminal,
            "note": mv.note,
        })

    summaries = []
    for st in stats_by_med.values():
        net_adj = st["reversals"] + st["adjustments"] + st["opening_added"]
        st["net_adjustments"] = net_adj
        # Keep only rows that have activity or non-zero opening/closing when showing all medicines
        if medicine_id is not None or st["transactions"] > 0 or st["opening_stock"] != 0 or st["closing_stock"] != 0:
            summaries.append(st)
    summaries.sort(key=lambda s: s["medicine_name"])

    total_opening = sum(s["opening_stock"] for s in summaries)
    total_purchases = sum(s["purchases"] for s in summaries)
    total_sales = sum(s["sales"] for s in summaries)
    total_reversals = sum(s["reversals"] for s in summaries)
    total_adjustments = sum(s["adjustments"] for s in summaries)
    total_opening_added = sum(s["opening_added"] for s in summaries)
    total_net_adj = total_reversals + total_adjustments + total_opening_added
    total_closing = total_opening + total_purchases - total_sales + total_net_adj

    return {
        "report": "stock_ledger",
        "start": start.isoformat(),
        "end": end.isoformat(),
        "medicine_id": medicine_id,
        "medicine": med_info,
        "opening_stock": total_opening,
        "purchases": total_purchases,
        "sales": total_sales,
        "reversals": total_reversals,
        "adjustments": total_adjustments,
        "opening_added": total_opening_added,
        "net_adjustments": total_net_adj,
        "closing_stock": total_closing,
        "summaries": summaries,
        "entries": entries,
    }
