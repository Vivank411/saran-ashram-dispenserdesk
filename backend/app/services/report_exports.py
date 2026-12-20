"""Professional Excel-compatible CSV (UTF-8 BOM) and formatted PDF exports for hospital reports."""
import csv
import io
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

CENT = Decimal("0.01")


def _pdf_palette():
    from reportlab.lib import colors
    return {
        "teal": colors.HexColor("#0f766e"),
        "teal_light": colors.HexColor("#f0fdfa"),
        "navy": colors.HexColor("#0f172a"),
        "slate_line": colors.HexColor("#cbd5e1"),
        "slate_alt": colors.HexColor("#f8fafc"),
        "text_muted": colors.HexColor("#475569"),
        "white": colors.white,
    }


def _rs(value: str | int | float | Decimal | None) -> str:
    """Format currency using 'Rs.' so ReportLab's built-in Helvetica renders cleanly without missing glyph boxes."""
    if value is None or value == "":
        return "-"
    try:
        d = Decimal(str(value)).quantize(CENT)
        return f"Rs. {d:,.2f}"
    except Exception:
        return str(value)


def _qty_signed(value: int) -> str:
    return f"+{value}" if value > 0 else str(value)


def _csv_bytes(rows: list[list]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    for r in rows:
        writer.writerow(["" if v is None else v for v in r])
    # UTF-8 BOM makes Excel auto-detect encoding cleanly.
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def _generated_stamp(tz_name: str) -> str:
    return datetime.now(ZoneInfo(tz_name)).strftime("%d %b %Y, %H:%M %Z")


def _build_pdf(hospital_name: str, title: str, period_label: str, tz_name: str,
               elements_builder, is_landscape: bool = False) -> bytes:
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

    pal = _pdf_palette()
    buf = io.BytesIO()
    pagesize = landscape(A4) if is_landscape else A4
    doc = SimpleDocTemplate(
        buf, pagesize=pagesize,
        leftMargin=12 * mm, rightMargin=12 * mm, topMargin=14 * mm, bottomMargin=14 * mm,
        title=f"{hospital_name} - {title}",
        author=hospital_name,
    )
    styles = getSampleStyleSheet()
    s_hosp = ParagraphStyle("Hosp", parent=styles["Title"], fontName="Helvetica-Bold", fontSize=15, textColor=pal["navy"], spaceAfter=1, leading=18)
    s_title = ParagraphStyle("RepTitle", parent=styles["Heading2"], fontName="Helvetica-Bold", fontSize=11.5, textColor=pal["teal"], spaceAfter=2, leading=14)
    s_meta = ParagraphStyle("Meta", parent=styles["Normal"], fontName="Helvetica", fontSize=8.5, textColor=pal["text_muted"], spaceAfter=8)
    s_sec = ParagraphStyle("Sec", parent=styles["Heading3"], fontName="Helvetica-Bold", fontSize=9.5, textColor=pal["navy"], spaceBefore=9, spaceAfter=3, leading=12)
    s_sub = ParagraphStyle("Sub", parent=styles["Heading4"], fontName="Helvetica-Bold", fontSize=8.5, textColor=pal["teal"], spaceBefore=5, spaceAfter=2, leading=10)
    s_note = ParagraphStyle("Note", parent=styles["Normal"], fontName="Helvetica-Oblique", fontSize=7.5, textColor=pal["text_muted"], spaceBefore=4, spaceAfter=4)

    story = [
        Paragraph(hospital_name.upper(), s_hosp),
        Paragraph(title, s_title),
        Paragraph(f"Reporting Period: <b>{period_label}</b> &nbsp;&nbsp;|&nbsp;&nbsp; Generated: {_generated_stamp(tz_name)}", s_meta),
    ]
    elements_builder(story, doc.width, s_sec, s_sub, s_note, Paragraph, Spacer, pal)

    def _footer(canvas, doc_obj):
        canvas.saveState()
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(pal["text_muted"])
        canvas.drawString(12 * mm, 8 * mm, f"{hospital_name} · Official Dispensary Record")
        canvas.drawRightString(pagesize[0] - 12 * mm, 8 * mm, f"Page {doc_obj.page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return buf.getvalue()


def _styled_table(data: list[list], col_widths, right_cols: set[int], header_bg=None,
                  subtotal_rows: set[int] | None = None, font_size: float = 7.8):
    from reportlab.platypus import Table, TableStyle

    pal = _pdf_palette()
    hdr_bg = header_bg if header_bg is not None else pal["teal"]
    tbl = Table(data, colWidths=col_widths, repeatRows=1)
    cmds = [
        ("BACKGROUND", (0, 0), (-1, 0), hdr_bg),
        ("TEXTCOLOR", (0, 0), (-1, 0), pal["white"]),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, 0), font_size),
        ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
        ("FONTSIZE", (0, 1), (-1, -1), font_size),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("GRID", (0, 0), (-1, -1), 0.35, pal["slate_line"]),
        ("TOPPADDING", (0, 0), (-1, -1), 3.5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
    ]
    for c in right_cols:
        cmds.append(("ALIGN", (c, 0), (c, -1), "RIGHT"))
    for r in range(1, len(data)):
        if r % 2 == 0:
            cmds.append(("BACKGROUND", (0, r), (-1, r), pal["slate_alt"]))
    for r in (subtotal_rows or set()):
        cmds.append(("BACKGROUND", (0, r), (-1, r), pal["teal_light"]))
        cmds.append(("FONTNAME", (0, r), (-1, r), "Helvetica-Bold"))
        cmds.append(("TEXTCOLOR", (0, r), (-1, r), pal["navy"]))
    tbl.setStyle(TableStyle(cmds))
    return tbl


# ---------------------------------------------------------------------------
# 1. Yearly Sales Report (Year -> Month -> Date -> Medicine)
# ---------------------------------------------------------------------------

def export_sales_yearly_csv(data: dict, hospital_name: str, tz_name: str) -> bytes:
    rows = [
        [hospital_name],
        ["Report", "Yearly Sales Report"],
        ["Reporting Period", f"Year {data['year']} ({data['start']} to {data['end']})"],
        ["Generated", _generated_stamp(tz_name)],
        [],
        ["ANNUAL SUMMARY"],
        ["Confirmed Bills", "Reversed Bills (Excluded)", "Distinct Medicines", "Total Units Sold", "Total Sales Value (Rs.)"],
        [data["bills"], data["reversed_bills"], data["distinct_medicines"], data["units"], data["total"]],
        [],
        ["MONTH-WISE SUMMARY (ALL 12 MONTHS)"],
        ["Month", "Bills", "Reversed", "Units Sold", "Sales Value (Rs.)"],
    ]
    for m in data["months"]:
        rows.append([f"{m['label']} {data['year']}", m["bills"], m["reversed_bills"], m["units"], m["total"]])
    rows.append(["YEAR TOTAL", data["bills"], data["reversed_bills"], data["units"], data["total"]])

    rows.append([])
    rows.append(["DETAILED HIERARCHY: YEAR -> MONTH -> DATE -> MEDICINE"])
    rows.append(["Year", "Month", "Date", "Record Type", "Medicine", "Unit", "Bills", "Quantity Sold", "Sales Value (Rs.)"])
    for m in data["months"]:
        if not m["dates"]:
            rows.append([data["year"], m["label"], "", "Month Summary (No Sales)", "", "", 0, 0, "0.00"])
            continue
        for d in m["dates"]:
            for item in d["items"]:
                rows.append([data["year"], m["label"], d["date"], "Daily Sale", item["medicine_name"], item["unit"], "", item["qty"], item["amount"]])
            rows.append([data["year"], m["label"], d["date"], "Date Subtotal", "", "", d["bills"], d["units"], d["total"]])
        for mt in m["medicine_totals"]:
            rows.append([data["year"], m["label"], "", "Monthly Medicine Total", mt["medicine_name"], mt["unit"], "", mt["qty"], mt["amount"]])
        rows.append([data["year"], m["label"], "", "MONTH SUBTOTAL", "", "", m["bills"], m["units"], m["total"]])

    rows.append([])
    rows.append(["ANNUAL MEDICINE-WISE TOTALS"])
    rows.append(["Medicine", "Unit", "Total Quantity Sold", "Current Stock", "Total Sales Value (Rs.)"])
    for mt in data["medicine_totals"]:
        rows.append([mt["medicine_name"], mt["unit"], mt["qty"], mt["current_stock"], mt["amount"]])
    rows.append(["GRAND TOTAL", "", data["units"], "", data["total"]])
    return _csv_bytes(rows)


def export_sales_yearly_pdf(data: dict, hospital_name: str, tz_name: str) -> bytes:
    def build(story, w, s_sec, s_sub, s_note, Paragraph, Spacer, pal):
        story.append(Paragraph("Annual Summary (Confirmed Bills Only)", s_sec))
        summary = [
            ["Confirmed Bills", "Reversed (Excl.)", "Distinct Medicines", "Total Units Sold", "Total Sales Value"],
            [str(data["bills"]), str(data["reversed_bills"]), str(data["distinct_medicines"]), str(data["units"]), _rs(data["total"])],
        ]
        story.append(_styled_table(summary, [w * 0.2] * 5, {0, 1, 2, 3, 4}, header_bg=pal["navy"], subtotal_rows={1}))

        story.append(Paragraph("Month-wise Summary (All 12 Months)", s_sec))
        m_rows = [["Month", "Bills", "Reversed", "Units Sold", "Sales Value"]]
        for m in data["months"]:
            m_rows.append([f"{m['label']} {data['year']}", str(m["bills"]), str(m["reversed_bills"]), str(m["units"]), _rs(m["total"])])
        m_rows.append(["YEAR TOTAL", str(data["bills"]), str(data["reversed_bills"]), str(data["units"]), _rs(data["total"])])
        story.append(_styled_table(m_rows, [w * 0.34, w * 0.14, w * 0.14, w * 0.16, w * 0.22], {1, 2, 3, 4}, subtotal_rows={len(m_rows) - 1}))

        story.append(Paragraph("Annual Medicine-wise Totals", s_sec))
        if data["medicine_totals"]:
            med_rows = [["Medicine", "Unit", "Quantity Sold", "Current Stock", "Sales Value"]]
            for mt in data["medicine_totals"]:
                med_rows.append([mt["medicine_name"], mt["unit"], str(mt["qty"]), str(mt["current_stock"] if mt["current_stock"] is not None else "-"), _rs(mt["amount"])])
            med_rows.append(["YEAR GRAND TOTAL", "", str(data["units"]), "", _rs(data["total"])])
            story.append(_styled_table(med_rows, [w * 0.42, w * 0.11, w * 0.15, w * 0.13, w * 0.19], {2, 3, 4}, subtotal_rows={len(med_rows) - 1}))
        else:
            story.append(Paragraph("No confirmed sales recorded for this year.", s_note))

        story.append(Paragraph("Detailed Monthly Drill-down (Month -> Date -> Medicine)", s_sec))
        for m in data["months"]:
            if not m["dates"]:
                continue
            story.append(Paragraph(f"{m['label']} {data['year']}  —  {m['bills']} bill(s), {m['units']} units, {_rs(m['total'])}", s_sub))
            rows = [["Date", "Medicine", "Unit", "Qty", "Amount"]]
            subtotals = set()
            for d in m["dates"]:
                for item in d["items"]:
                    rows.append([d["date"], item["medicine_name"], item["unit"], str(item["qty"]), _rs(item["amount"])])
                subtotals.add(len(rows))
                rows.append([d["date"], f"Date Subtotal ({d['bills']} bill(s))", "", str(d["units"]), _rs(d["total"])])
            subtotals.add(len(rows))
            rows.append(["", f"{m['label']} Total", "", str(m["units"]), _rs(m["total"])])
            story.append(_styled_table(rows, [w * 0.16, w * 0.42, w * 0.10, w * 0.12, w * 0.20], {3, 4}, subtotal_rows=subtotals, font_size=7.3))
            story.append(Spacer(1, 3))

        story.append(Paragraph("Note: Calculated strictly from confirmed bill transactions. Reversed bills are excluded from totals.", s_note))

    return _build_pdf(hospital_name, f"Yearly Sales Report — {data['year']}", f"{data['start']} to {data['end']}", tz_name, build)


# ---------------------------------------------------------------------------
# 2. Monthly Sales Report (Date -> Medicine)
# ---------------------------------------------------------------------------

def export_sales_monthly_csv(data: dict, hospital_name: str, tz_name: str) -> bytes:
    rows = [
        [hospital_name],
        ["Report", "Monthly Sales Report"],
        ["Reporting Period", f"{data['label']} ({data['start']} to {data['end']})"],
        ["Generated", _generated_stamp(tz_name)],
        [],
        ["MONTHLY SUMMARY"],
        ["Confirmed Bills", "Reversed Bills (Excluded)", "Distinct Medicines", "Total Units Sold", "Total Sales Value (Rs.)"],
        [data["bills"], data["reversed_bills"], data["distinct_medicines"], data["units"], data["total"]],
        [],
        ["DATE-WISE SALES (ALL DATES OF MONTH)"],
        ["Date", "Record Type", "Medicine", "Unit", "Bills", "Quantity Sold", "Sales Value (Rs.)"],
    ]
    for d in data["dates"]:
        if not d["items"]:
            rows.append([d["date"], "No Sales", "", "", d["bills"], 0, "0.00"])
            continue
        for item in d["items"]:
            rows.append([d["date"], "Sale", item["medicine_name"], item["unit"], "", item["qty"], item["amount"]])
        rows.append([d["date"], "Date Subtotal", "", "", d["bills"], d["units"], d["total"]])
    rows.append(["", "MONTH TOTAL", "", "", data["bills"], data["units"], data["total"]])

    rows.append([])
    rows.append(["MONTHLY MEDICINE-WISE TOTALS"])
    rows.append(["Medicine", "Unit", "Total Quantity Sold", "Current Stock", "Total Sales Value (Rs.)"])
    for mt in data["medicine_totals"]:
        rows.append([mt["medicine_name"], mt["unit"], mt["qty"], mt["current_stock"], mt["amount"]])
    rows.append(["MONTH GRAND TOTAL", "", data["units"], "", data["total"]])
    return _csv_bytes(rows)


def export_sales_monthly_pdf(data: dict, hospital_name: str, tz_name: str) -> bytes:
    def build(story, w, s_sec, s_sub, s_note, Paragraph, Spacer, pal):
        story.append(Paragraph("Monthly Summary (Confirmed Bills Only)", s_sec))
        summary = [
            ["Confirmed Bills", "Reversed (Excl.)", "Distinct Medicines", "Total Units Sold", "Total Sales Value"],
            [str(data["bills"]), str(data["reversed_bills"]), str(data["distinct_medicines"]), str(data["units"]), _rs(data["total"])],
        ]
        story.append(_styled_table(summary, [w * 0.2] * 5, {0, 1, 2, 3, 4}, header_bg=pal["navy"], subtotal_rows={1}))

        story.append(Paragraph("Date-wise Sales (All Dates of Month)", s_sec))
        d_rows = [["Date", "Bills", "Medicine", "Unit", "Qty", "Amount"]]
        subtotals = set()
        for d in data["dates"]:
            if not d["items"]:
                d_rows.append([d["date"], "0", "— No sales —", "", "0", _rs("0")])
            else:
                for item in d["items"]:
                    d_rows.append([d["date"], "", item["medicine_name"], item["unit"], str(item["qty"]), _rs(item["amount"])])
                subtotals.add(len(d_rows))
                d_rows.append([d["date"], str(d["bills"]), "Date Subtotal", "", str(d["units"]), _rs(d["total"])])
        subtotals.add(len(d_rows))
        d_rows.append(["TOTAL", str(data["bills"]), f"{data['label']} Grand Total", "", str(data["units"]), _rs(data["total"])])
        story.append(_styled_table(d_rows, [w * 0.14, w * 0.08, w * 0.40, w * 0.09, w * 0.10, w * 0.19], {1, 4, 5}, subtotal_rows=subtotals, font_size=7.3))

        story.append(Paragraph("Monthly Medicine-wise Totals", s_sec))
        if data["medicine_totals"]:
            med_rows = [["Medicine", "Unit", "Quantity Sold", "Current Stock", "Sales Value"]]
            for mt in data["medicine_totals"]:
                med_rows.append([mt["medicine_name"], mt["unit"], str(mt["qty"]), str(mt["current_stock"] if mt["current_stock"] is not None else "-"), _rs(mt["amount"])])
            med_rows.append(["MONTH GRAND TOTAL", "", str(data["units"]), "", _rs(data["total"])])
            story.append(_styled_table(med_rows, [w * 0.42, w * 0.11, w * 0.15, w * 0.13, w * 0.19], {2, 3, 4}, subtotal_rows={len(med_rows) - 1}))
        else:
            story.append(Paragraph("No confirmed sales recorded for this month.", s_note))

        story.append(Paragraph("Note: Calculated strictly from confirmed bill transactions. Reversed bills are excluded.", s_note))

    return _build_pdf(hospital_name, f"Monthly Sales Report — {data['label']}", f"{data['start']} to {data['end']}", tz_name, build)


# ---------------------------------------------------------------------------
# 3. Yearly Purchase Report (ONLY Purchase / Receipt)
# ---------------------------------------------------------------------------

def export_purchases_yearly_csv(data: dict, hospital_name: str, tz_name: str) -> bytes:
    rows = [
        [hospital_name],
        ["Report", "Yearly Purchase Report (Receipts Only)"],
        ["Reporting Period", f"Year {data['year']} ({data['start']} to {data['end']})"],
        ["Generated", _generated_stamp(tz_name)],
        [],
        ["ANNUAL PURCHASE SUMMARY"],
        ["Purchase Transactions", "Distinct Medicines", "Total Quantity Purchased", "Total Purchase Value (Rs.)"],
        [data["transactions"], data["distinct_medicines"], data["units"], data["total"]],
        [],
        ["MONTH-WISE PURCHASE SUMMARY (ALL 12 MONTHS)"],
        ["Month", "Transactions", "Units Purchased", "Purchase Value (Rs.)"],
    ]
    for m in data["months"]:
        rows.append([f"{m['label']} {data['year']}", m["transactions"], m["units"], m["total"]])
    rows.append(["YEAR TOTAL", data["transactions"], data["units"], data["total"]])

    rows.append([])
    rows.append(["DATE-WISE PURCHASE DETAILS"])
    rows.append(["Year", "Month", "Date", "Record Type", "Medicine", "Unit", "Reference", "Qty Purchased", "Unit Rate (Rs.)", "Total Value (Rs.)", "Recorded By", "Notes"])
    for m in data["months"]:
        if not m["dates"]:
            rows.append([data["year"], m["label"], "", "Month Summary (No Purchases)", "", "", "", 0, "", "0.00", "", ""])
            continue
        for d in m["dates"]:
            for item in d["items"]:
                rows.append([data["year"], m["label"], d["date"], "Purchase", item["medicine_name"], item["unit"], item["reference"], item["qty"], item["unit_cost"] or "", item["total_value"] or "", item["user_name"], item["note"] or ""])
            rows.append([data["year"], m["label"], d["date"], "Date Subtotal", "", "", "", d["units"], "", d["total"], "", ""])
        rows.append([data["year"], m["label"], "", "MONTH SUBTOTAL", "", "", "", m["units"], "", m["total"], "", ""])

    rows.append([])
    rows.append(["ANNUAL MEDICINE-WISE PURCHASE TOTALS"])
    rows.append(["Medicine", "Unit", "Transactions", "Total Qty Purchased", "Avg Rate (Rs.)", "Total Value (Rs.)", "Current Stock"])
    for mt in data["medicine_totals"]:
        rows.append([mt["medicine_name"], mt["unit"], mt["transactions"], mt["qty"], mt["avg_rate"] or "", mt["total_value"] or "", mt["current_stock"]])
    rows.append(["GRAND TOTAL", "", data["transactions"], data["units"], "", data["total"], ""])
    return _csv_bytes(rows)


def export_purchases_yearly_pdf(data: dict, hospital_name: str, tz_name: str) -> bytes:
    def build(story, w, s_sec, s_sub, s_note, Paragraph, Spacer, pal):
        story.append(Paragraph("Annual Purchase Summary (Purchase/Receipt Transactions Only)", s_sec))
        summary = [
            ["Purchase Transactions", "Distinct Medicines", "Total Units Purchased", "Total Purchase Value"],
            [str(data["transactions"]), str(data["distinct_medicines"]), str(data["units"]), _rs(data["total"])],
        ]
        story.append(_styled_table(summary, [w * 0.25] * 4, {0, 1, 2, 3}, header_bg=pal["navy"], subtotal_rows={1}))

        story.append(Paragraph("Month-wise Purchase Summary (All 12 Months)", s_sec))
        m_rows = [["Month", "Transactions", "Units Purchased", "Purchase Value"]]
        for m in data["months"]:
            m_rows.append([f"{m['label']} {data['year']}", str(m["transactions"]), str(m["units"]), _rs(m["total"])])
        m_rows.append(["YEAR TOTAL", str(data["transactions"]), str(data["units"]), _rs(data["total"])])
        story.append(_styled_table(m_rows, [w * 0.38, w * 0.18, w * 0.19, w * 0.25], {1, 2, 3}, subtotal_rows={len(m_rows) - 1}))

        story.append(Paragraph("Annual Medicine-wise Purchase Totals", s_sec))
        if data["medicine_totals"]:
            med_rows = [["Medicine", "Unit", "Txns", "Qty Purchased", "Avg Rate", "Total Value"]]
            for mt in data["medicine_totals"]:
                med_rows.append([mt["medicine_name"], mt["unit"], str(mt["transactions"]), str(mt["qty"]), _rs(mt["avg_rate"]), _rs(mt["total_value"])])
            med_rows.append(["YEAR GRAND TOTAL", "", str(data["transactions"]), str(data["units"]), "", _rs(data["total"])])
            story.append(_styled_table(med_rows, [w * 0.36, w * 0.09, w * 0.08, w * 0.14, w * 0.14, w * 0.19], {2, 3, 4, 5}, subtotal_rows={len(med_rows) - 1}))
        else:
            story.append(Paragraph("No purchase/receipt entries recorded for this year.", s_note))

        story.append(Paragraph("Detailed Monthly Drill-down (Month -> Date -> Medicine)", s_sec))
        for m in data["months"]:
            if not m["dates"]:
                continue
            story.append(Paragraph(f"{m['label']} {data['year']}  —  {m['transactions']} receipt(s), {m['units']} units, {_rs(m['total'])}", s_sub))
            rows = [["Date", "Medicine", "Reference", "Qty", "Rate", "Value"]]
            subtotals = set()
            for d in m["dates"]:
                for item in d["items"]:
                    rows.append([d["date"], item["medicine_name"], item["reference"], str(item["qty"]), _rs(item["unit_cost"]), _rs(item["total_value"])])
                subtotals.add(len(rows))
                rows.append([d["date"], "Date Subtotal", "", str(d["units"]), "", _rs(d["total"])])
            subtotals.add(len(rows))
            rows.append(["", f"{m['label']} Total", "", str(m["units"]), "", _rs(m["total"])])
            story.append(_styled_table(rows, [w * 0.14, w * 0.34, w * 0.15, w * 0.09, w * 0.12, w * 0.16], {3, 4, 5}, subtotal_rows=subtotals, font_size=7.2))
            story.append(Spacer(1, 3))

        story.append(Paragraph("Note: Only Purchase/Receipt entries are included. Physical count corrections, write-offs, and opening balances are excluded.", s_note))

    return _build_pdf(hospital_name, f"Yearly Purchase Report — {data['year']}", f"{data['start']} to {data['end']}", tz_name, build)


# ---------------------------------------------------------------------------
# 4. Monthly Purchase Report (ONLY Purchase / Receipt)
# ---------------------------------------------------------------------------

def export_purchases_monthly_csv(data: dict, hospital_name: str, tz_name: str) -> bytes:
    rows = [
        [hospital_name],
        ["Report", "Monthly Purchase Report (Receipts Only)"],
        ["Reporting Period", f"{data['label']} ({data['start']} to {data['end']})"],
        ["Generated", _generated_stamp(tz_name)],
        [],
        ["MONTHLY PURCHASE SUMMARY"],
        ["Purchase Transactions", "Distinct Medicines", "Total Quantity Purchased", "Total Purchase Value (Rs.)"],
        [data["transactions"], data["distinct_medicines"], data["units"], data["total"]],
        [],
        ["DATE-WISE PURCHASE TRANSACTIONS (ALL DATES OF MONTH)"],
        ["Date", "Record Type", "Medicine", "Unit", "Reference", "Qty Purchased", "Unit Rate (Rs.)", "Total Value (Rs.)", "Recorded By", "Notes"],
    ]
    for d in data["dates"]:
        if not d["items"]:
            rows.append([d["date"], "No Purchases", "", "", "", 0, "", "0.00", "", ""])
            continue
        for item in d["items"]:
            rows.append([d["date"], "Purchase", item["medicine_name"], item["unit"], item["reference"], item["qty"], item["unit_cost"] or "", item["total_value"] or "", item["user_name"], item["note"] or ""])
        rows.append([d["date"], "Date Subtotal", "", "", "", d["units"], "", d["total"], "", ""])
    rows.append(["", "MONTH TOTAL", "", "", "", data["units"], "", data["total"], "", ""])

    rows.append([])
    rows.append(["MONTHLY MEDICINE-WISE PURCHASE TOTALS"])
    rows.append(["Medicine", "Unit", "Transactions", "Total Qty Purchased", "Avg Rate (Rs.)", "Total Value (Rs.)", "Current Stock"])
    for mt in data["medicine_totals"]:
        rows.append([mt["medicine_name"], mt["unit"], mt["transactions"], mt["qty"], mt["avg_rate"] or "", mt["total_value"] or "", mt["current_stock"]])
    rows.append(["MONTH GRAND TOTAL", "", data["transactions"], data["units"], "", data["total"], ""])
    return _csv_bytes(rows)


def export_purchases_monthly_pdf(data: dict, hospital_name: str, tz_name: str) -> bytes:
    def build(story, w, s_sec, s_sub, s_note, Paragraph, Spacer, pal):
        story.append(Paragraph("Monthly Purchase Summary (Purchase/Receipt Transactions Only)", s_sec))
        summary = [
            ["Purchase Transactions", "Distinct Medicines", "Total Units Purchased", "Total Purchase Value"],
            [str(data["transactions"]), str(data["distinct_medicines"]), str(data["units"]), _rs(data["total"])],
        ]
        story.append(_styled_table(summary, [w * 0.25] * 4, {0, 1, 2, 3}, header_bg=pal["navy"], subtotal_rows={1}))

        story.append(Paragraph("Date-wise Purchases (All Dates of Month)", s_sec))
        d_rows = [["Date", "Medicine", "Reference", "Qty", "Rate", "Value"]]
        subtotals = set()
        for d in data["dates"]:
            if not d["items"]:
                d_rows.append([d["date"], "— No purchases —", "", "0", "-", _rs("0")])
            else:
                for item in d["items"]:
                    d_rows.append([d["date"], item["medicine_name"], item["reference"], str(item["qty"]), _rs(item["unit_cost"]), _rs(item["total_value"])])
                subtotals.add(len(d_rows))
                d_rows.append([d["date"], "Date Subtotal", "", str(d["units"]), "", _rs(d["total"])])
        subtotals.add(len(d_rows))
        d_rows.append(["TOTAL", f"{data['label']} Grand Total", "", str(data["units"]), "", _rs(data["total"])])
        story.append(_styled_table(d_rows, [w * 0.13, w * 0.35, w * 0.15, w * 0.09, w * 0.12, w * 0.16], {3, 4, 5}, subtotal_rows=subtotals, font_size=7.2))

        story.append(Paragraph("Monthly Medicine-wise Purchase Totals", s_sec))
        if data["medicine_totals"]:
            med_rows = [["Medicine", "Unit", "Txns", "Qty Purchased", "Avg Rate", "Total Value"]]
            for mt in data["medicine_totals"]:
                med_rows.append([mt["medicine_name"], mt["unit"], str(mt["transactions"]), str(mt["qty"]), _rs(mt["avg_rate"]), _rs(mt["total_value"])])
            med_rows.append(["MONTH GRAND TOTAL", "", str(data["transactions"]), str(data["units"]), "", _rs(data["total"])])
            story.append(_styled_table(med_rows, [w * 0.36, w * 0.09, w * 0.08, w * 0.14, w * 0.14, w * 0.19], {2, 3, 4, 5}, subtotal_rows={len(med_rows) - 1}))
        else:
            story.append(Paragraph("No purchase/receipt entries recorded for this month.", s_note))

        story.append(Paragraph("Note: Only Purchase/Receipt entries are included. Physical count corrections and write-offs are excluded.", s_note))

    return _build_pdf(hospital_name, f"Monthly Purchase Report — {data['label']}", f"{data['start']} to {data['end']}", tz_name, build)


# ---------------------------------------------------------------------------
# 5. Stock Ledger Report (Opening + Purchases - Sales + Net Adjustments = Closing)
# ---------------------------------------------------------------------------

def export_stock_ledger_csv(data: dict, hospital_name: str, tz_name: str) -> bytes:
    scope = f"{data['medicine']['name']} (Code {data['medicine']['code']})" if data["medicine"] else "All Medicines"
    rows = [
        [hospital_name],
        ["Report", "Stock Ledger Report"],
        ["Medicine Scope", scope],
        ["Reporting Period", f"{data['start']} to {data['end']}"],
        ["Generated", _generated_stamp(tz_name)],
        [],
        ["STOCK RECONCILIATION SUMMARY"],
        ["Opening Stock", "Purchases (+)", "Sales (-)", "Reversals (+)", "Adjustments (+/-)", "Opening Entries (+)", "Net Adjustments", "Closing Stock"],
        [data["opening_stock"], data["purchases"], data["sales"], data["reversals"], data["adjustments"], data["opening_added"], data["net_adjustments"], data["closing_stock"]],
        [],
    ]
    if not data["medicine"]:
        rows.append(["MEDICINE-WISE SUMMARY"])
        rows.append(["Code", "Medicine", "Unit", "Opening Stock", "Purchases", "Sales", "Reversals", "Adjustments", "Opening Entries", "Closing Stock"])
        for s in data["summaries"]:
            rows.append([s["medicine_id"], s["medicine_name"], s["unit"], s["opening_stock"], s["purchases"], s["sales"], s["reversals"], s["adjustments"], s["opening_added"], s["closing_stock"]])
        rows.append(["", "TOTAL", "", data["opening_stock"], data["purchases"], data["sales"], data["reversals"], data["adjustments"], data["opening_added"], data["closing_stock"]])
        rows.append([])

    rows.append(["CHRONOLOGICAL STOCK LEDGER TRANSACTIONS"])
    rows.append(["Date", "Code", "Medicine", "Transaction Type", "Reference", "Prev Balance", "Quantity Change", "Running Balance", "Unit Rate (Rs.)", "Value (Rs.)", "User", "Notes"])
    if data["medicine"]:
        rows.append([data["start"], data["medicine"]["code"], data["medicine"]["name"], "Opening Stock", "", "", "", data["opening_stock"], "", "", "", "Brought forward before period start"])
    for e in data["entries"]:
        rows.append([e["transaction_date"], e["medicine_id"], e["medicine_name"], e["transaction_type"], e["reference"], e["previous_balance"], _qty_signed(e["qty_change"]), e["running_balance"], e["unit_cost"] or "", e["total_value"] or "", e["user_name"], e["note"] or ""])
    if data["medicine"]:
        rows.append([data["end"], data["medicine"]["code"], data["medicine"]["name"], "Closing Stock", "", "", "", data["closing_stock"], "", "", "", "Closing Stock = Opening + Purchases - Sales + Net Adjustments"])
    return _csv_bytes(rows)


def export_stock_ledger_pdf(data: dict, hospital_name: str, tz_name: str) -> bytes:
    scope = f"{data['medicine']['name']} (Code {data['medicine']['code']})" if data["medicine"] else "All Medicines"

    def build(story, w, s_sec, s_sub, s_note, Paragraph, Spacer, pal):
        story.append(Paragraph(f"Stock Reconciliation Summary — {scope}", s_sec))
        summary = [
            ["Opening Stock", "Purchases (+)", "Sales (-)", "Reversals (+)", "Adjustments", "Closing Stock"],
            [str(data["opening_stock"]), str(data["purchases"]), str(data["sales"]),
             str(data["reversals"]), _qty_signed(data["adjustments"] + data["opening_added"]), str(data["closing_stock"])],
        ]
        story.append(_styled_table(summary, [w / 6] * 6, {0, 1, 2, 3, 4, 5}, header_bg=pal["navy"], subtotal_rows={1}))

        if not data["medicine"] and data["summaries"]:
            story.append(Paragraph("Medicine-wise Summary", s_sec))
            s_rows = [["Code", "Medicine", "Opening", "Purchases", "Sales", "Net Adj.", "Closing"]]
            for s in data["summaries"]:
                s_rows.append([str(s["medicine_id"]), s["medicine_name"], str(s["opening_stock"]), str(s["purchases"]),
                               str(s["sales"]), _qty_signed(s["net_adjustments"]), str(s["closing_stock"])])
            s_rows.append(["", "TOTAL", str(data["opening_stock"]), str(data["purchases"]), str(data["sales"]),
                           _qty_signed(data["net_adjustments"]), str(data["closing_stock"])])
            story.append(_styled_table(s_rows, [w * 0.08, w * 0.36, w * 0.11, w * 0.11, w * 0.10, w * 0.12, w * 0.12],
                                       {0, 2, 3, 4, 5, 6}, subtotal_rows={len(s_rows) - 1}, font_size=7.2))

        story.append(Paragraph("Chronological Stock Ledger (Continuous Running Balance)", s_sec))
        if data["medicine"]:
            rows = [["Date", "Transaction", "Reference", "Prev Bal.", "Quantity", "Balance", "By"]]
            subtotals = {1}
            rows.append([data["start"], "Opening Stock", "—", "—", "—", str(data["opening_stock"]), "—"])
            for e in data["entries"]:
                rows.append([e["transaction_date"], e["transaction_type"], e["reference"], str(e["previous_balance"]),
                             _qty_signed(e["qty_change"]), str(e["running_balance"]), e["user_name"]])
            subtotals.add(len(rows))
            rows.append([data["end"], "Closing Stock", "—", "—", "—", str(data["closing_stock"]), "—"])
            story.append(_styled_table(rows, [w * 0.13, w * 0.16, w * 0.18, w * 0.11, w * 0.11, w * 0.12, w * 0.19],
                                       {3, 4, 5}, subtotal_rows=subtotals, font_size=7.2))
        else:
            rows = [["Date", "Medicine", "Transaction", "Reference", "Prev", "Qty", "Balance", "By"]]
            for e in data["entries"][:1000]:
                rows.append([e["transaction_date"], e["medicine_name"], e["transaction_type"], e["reference"],
                             str(e["previous_balance"]), _qty_signed(e["qty_change"]), str(e["running_balance"]), e["user_name"]])
            if len(rows) == 1:
                story.append(Paragraph("No stock movements in the selected period.", s_note))
            else:
                story.append(_styled_table(rows, [w * 0.10, w * 0.25, w * 0.12, w * 0.14, w * 0.07, w * 0.07, w * 0.08, w * 0.17],
                                           {4, 5, 6}, font_size=6.8))
                if len(data["entries"]) > 1000:
                    story.append(Paragraph(f"Showing first 1,000 of {len(data['entries'])} entries in PDF. Use CSV export for the complete list.", s_note))

        story.append(Paragraph("Formula: Closing Stock = Opening Stock + Purchases - Sales + Net Adjustments (calculated from chronological transaction history).", s_note))

    return _build_pdf(hospital_name, f"Stock Ledger Report — {scope}", f"{data['start']} to {data['end']}", tz_name, build, is_landscape=True)
