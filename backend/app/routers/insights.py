import uuid
from datetime import date

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..deps import Actor, current_actor, get_db, require
from ..models import AuditLog
from ..permissions import PERMISSIONS, ROLE_PERMS, ROLES, has_perm
from ..schemas import ResolveIn
from ..serializers import audit_dict
from ..services import report_exports, reports, status
from ..services.sync_worker import resolve_conflict, run_cycle
from ..store import display_name
from ..util import AppError, local_today
from .common import forward_to_hospital

router = APIRouter(prefix="/api", tags=["insights"])


@router.get("/health")
def health():
    return {"status": "ok"}


@router.get("/system/status")
def system_status(request: Request, db: Session = Depends(get_db)):
    return status.system_status(request.app, db)


@router.get("/meta/roles")
def roles(_: Actor = Depends(current_actor)):
    return {"roles": list(ROLES), "permissions": PERMISSIONS,
            "matrix": {r: [p for p in PERMISSIONS if has_perm(r, p)] for r in ROLE_PERMS}}


@router.get("/dashboard")
def dashboard(request: Request, _: Actor = Depends(current_actor), db: Session = Depends(get_db)):
    return {**reports.dashboard(db, request.app.state.settings), "source": "cloud_replica" if request.app.state.settings.is_cloud else "hospital"}


@router.get("/reports/dispensing")
def dispensing(request: Request, period: str = "day", day: date | None = None,
               _: Actor = Depends(require("reports.view")), db: Session = Depends(get_db)):
    s = request.app.state.settings
    return {**reports.dispensing(db, period, day or local_today(s.timezone)), "source": "cloud_replica" if s.is_cloud else "hospital"}


@router.get("/reports/sales/yearly")
def sales_yearly(request: Request, year: int | None = None,
                 _: Actor = Depends(require("reports.view")), db: Session = Depends(get_db)):
    s = request.app.state.settings
    y = year or local_today(s.timezone).year
    return {**reports.sales_yearly(db, y), "source": "cloud_replica" if s.is_cloud else "hospital"}


@router.get("/reports/sales/monthly")
def sales_monthly(request: Request, year: int | None = None, month: int | None = None,
                  _: Actor = Depends(require("reports.view")), db: Session = Depends(get_db)):
    s = request.app.state.settings
    today = local_today(s.timezone)
    return {**reports.sales_monthly(db, year or today.year, month or today.month),
            "source": "cloud_replica" if s.is_cloud else "hospital"}


@router.get("/reports/purchases/yearly")
def purchases_yearly(request: Request, year: int | None = None,
                     _: Actor = Depends(require("reports.view")), db: Session = Depends(get_db)):
    s = request.app.state.settings
    y = year or local_today(s.timezone).year
    return {**reports.purchases_yearly(db, s, y), "source": "cloud_replica" if s.is_cloud else "hospital"}


@router.get("/reports/purchases/monthly")
def purchases_monthly(request: Request, year: int | None = None, month: int | None = None,
                      _: Actor = Depends(require("reports.view")), db: Session = Depends(get_db)):
    s = request.app.state.settings
    today = local_today(s.timezone)
    return {**reports.purchases_monthly(db, s, year or today.year, month or today.month),
            "source": "cloud_replica" if s.is_cloud else "hospital"}


@router.get("/reports/stock-ledger")
def stock_ledger(request: Request, start: date | None = None, end: date | None = None,
                 medicine_id: int | None = None,
                 _: Actor = Depends(require("reports.view", "stock.view")), db: Session = Depends(get_db)):
    s = request.app.state.settings
    today = local_today(s.timezone)
    start_d = start or today.replace(day=1)
    end_d = end or today
    return {**reports.stock_ledger(db, s, start_d, end_d, medicine_id),
            "source": "cloud_replica" if s.is_cloud else "hospital"}


@router.get("/reports/export")
def export_report(
    request: Request,
    report: str = Query(..., description="sales_yearly | sales_monthly | purchases_yearly | purchases_monthly | stock_ledger"),
    format: str = Query("csv", description="csv | pdf"),
    year: int | None = None,
    month: int | None = None,
    start: date | None = None,
    end: date | None = None,
    medicine_id: int | None = None,
    _: Actor = Depends(require("reports.view")),
    db: Session = Depends(get_db),
):
    s = request.app.state.settings
    hosp = display_name(db, s)
    today = local_today(s.timezone)
    fmt = format.lower()
    if fmt not in ("csv", "pdf"):
        raise AppError("VALIDATION", "format must be csv or pdf.")

    if report == "sales_yearly":
        y = year or today.year
        data = reports.sales_yearly(db, y)
        content = report_exports.export_sales_yearly_csv(data, hosp, s.timezone) if fmt == "csv" \
            else report_exports.export_sales_yearly_pdf(data, hosp, s.timezone)
        filename = f"yearly-sales-report-{y}.{fmt}"
    elif report == "sales_monthly":
        y, m = year or today.year, month or today.month
        data = reports.sales_monthly(db, y, m)
        content = report_exports.export_sales_monthly_csv(data, hosp, s.timezone) if fmt == "csv" \
            else report_exports.export_sales_monthly_pdf(data, hosp, s.timezone)
        filename = f"monthly-sales-report-{y}-{m:02d}.{fmt}"
    elif report == "purchases_yearly":
        y = year or today.year
        data = reports.purchases_yearly(db, s, y)
        content = report_exports.export_purchases_yearly_csv(data, hosp, s.timezone) if fmt == "csv" \
            else report_exports.export_purchases_yearly_pdf(data, hosp, s.timezone)
        filename = f"yearly-purchase-report-{y}.{fmt}"
    elif report == "purchases_monthly":
        y, m = year or today.year, month or today.month
        data = reports.purchases_monthly(db, s, y, m)
        content = report_exports.export_purchases_monthly_csv(data, hosp, s.timezone) if fmt == "csv" \
            else report_exports.export_purchases_monthly_pdf(data, hosp, s.timezone)
        filename = f"monthly-purchase-report-{y}-{m:02d}.{fmt}"
    elif report == "stock_ledger":
        start_d = start or today.replace(day=1)
        end_d = end or today
        data = reports.stock_ledger(db, s, start_d, end_d, medicine_id)
        content = report_exports.export_stock_ledger_csv(data, hosp, s.timezone) if fmt == "csv" \
            else report_exports.export_stock_ledger_pdf(data, hosp, s.timezone)
        med_suffix = f"-med-{medicine_id}" if medicine_id is not None else ""
        filename = f"stock-ledger{med_suffix}-{start_d.isoformat()}-to-{end_d.isoformat()}.{fmt}"
    else:
        raise AppError("VALIDATION", "Unknown report type.")

    media_type = "text/csv; charset=utf-8" if fmt == "csv" else "application/pdf"
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/audit")
def audit_log(q: str = "", limit: int = Query(300, le=1000), _: Actor = Depends(require("audit.view")),
              db: Session = Depends(get_db)):
    stmt = select(AuditLog).order_by(AuditLog.at.desc())
    if q:
        like = f"%{q}%"
        stmt = stmt.where(or_(AuditLog.action.ilike(like), AuditLog.detail.ilike(like), AuditLog.username.ilike(like),
                              AuditLog.terminal.ilike(like)))
    return {"items": [audit_dict(a) for a in db.scalars(stmt.limit(limit))]}


@router.get("/sync/status")
def sync_status(request: Request, _: Actor = Depends(require("sync.view")), db: Session = Depends(get_db)):
    return status.sync_detail(request.app, db)


@router.post("/sync/run")
def sync_run(request: Request, actor: Actor = Depends(require("sync.manage")), db: Session = Depends(get_db)):
    app = request.app
    if app.state.settings.is_cloud:
        return forward_to_hospital(request, db, actor, "/sync/run")
    if app.state.settings.is_standalone:
        return {"status": "ok", "applied": 0, "duplicates": 0}
    return run_cycle(app.state.settings, app.state.sessionmaker, app.state.peer, force=True)


@router.post("/sync/conflicts/{event_id}/resolve")
def sync_resolve(event_id: uuid.UUID, body: ResolveIn, request: Request, actor: Actor = Depends(require("sync.manage")),
                 db: Session = Depends(get_db)):
    app = request.app
    if app.state.settings.is_cloud:
        return forward_to_hospital(request, db, actor, f"/sync/conflicts/{event_id}/resolve", body.model_dump())
    result = resolve_conflict(db, app.state.settings, app.state.peer, actor, event_id, body.note)
    if getattr(app.state, "runner", None):
        app.state.runner.wake()
    return result
