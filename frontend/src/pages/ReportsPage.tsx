import { useState } from "react";
import type {
  Listing,
  Medicine,
  PurchasesMonthlyReport,
  PurchasesYearlyReport,
  Report,
  SalesMonthlyReport,
  SalesYearlyReport,
  StockLedgerReport,
} from "../api/types";
import { Icon } from "../components/Icon";
import { useToast } from "../components/Toasts";
import { Notice, PageHeader, Panel, SourceBadge, Stat, Table, Tabs } from "../components/ui";
import { downloadCSV, downloadReport, fmtDate, money, todayISO } from "../lib/format";
import { useGet, useStatus } from "../lib/hooks";

type Section = "sales_yearly" | "sales_monthly" | "sales_daily" | "purchases" | "ledger";
type PurchasePeriod = "monthly" | "yearly";
type LedgerPreset = "day" | "month" | "year" | "custom";

function pad2(n: number) {
  return String(n).padStart(2, "0");
}

function monthRange(ym: string): [string, string] {
  const [y, m] = ym.split("-").map(Number);
  const last = new Date(y, m, 0).getDate();
  return [`${y}-${pad2(m)}-01`, `${y}-${pad2(m)}-${pad2(last)}`];
}

function TxnBadge({ type }: { type: string }) {
  const cls =
    type === "Purchase"
      ? "pill"
      : type === "Sale"
        ? "pill pill-bad"
        : type === "Reversal"
          ? "pill pill-accent"
          : type === "Opening Stock"
            ? "pill pill-grey"
            : "pill pill-warn";
  return <span className={cls}>{type}</span>;
}

export default function ReportsPage() {
  const toast = useToast();
  const { data: status } = useStatus();
  const today = todayISO();

  const [section, setSection] = useState<Section>("sales_yearly");
  const [year, setYear] = useState<number>(Number(today.slice(0, 4)));
  const [monthValue, setMonthValue] = useState<string>(today.slice(0, 7)); // YYYY-MM
  const [day, setDay] = useState<string>(today);
  const [purchasePeriod, setPurchasePeriod] = useState<PurchasePeriod>("monthly");

  // Stock ledger controls
  const [ledgerPreset, setLedgerPreset] = useState<LedgerPreset>("month");
  const [ledgerStart, setLedgerStart] = useState<string>(today.slice(0, 7) + "-01");
  const [ledgerEnd, setLedgerEnd] = useState<string>(today);
  const [ledgerMedId, setLedgerMedId] = useState<string>("");

  // Drill-down expanded rows
  const [openMonths, setOpenMonths] = useState<Record<number, boolean>>({});
  const [openDates, setOpenDates] = useState<Record<string, boolean>>({});
  const [showEmptyDates, setShowEmptyDates] = useState<boolean>(true);
  const [exporting, setExporting] = useState<"csv" | "pdf" | null>(null);

  const [selYearM, selMonthM] = monthValue.split("-").map(Number);

  const dailySales = useGet<Report>(
    ["report", "daily"],
    "/reports/dispensing",
    { period: "day", day },
    { enabled: section === "sales_daily" },
  );
  const yearlySales = useGet<SalesYearlyReport>(
    ["report", "sales_yearly"],
    "/reports/sales/yearly",
    { year },
    { enabled: section === "sales_yearly" },
  );
  const monthlySales = useGet<SalesMonthlyReport>(
    ["report", "sales_monthly"],
    "/reports/sales/monthly",
    { year: selYearM, month: selMonthM },
    { enabled: section === "sales_monthly" },
  );
  const yearlyPurchases = useGet<PurchasesYearlyReport>(
    ["report", "purchases_yearly"],
    "/reports/purchases/yearly",
    { year },
    { enabled: section === "purchases" && purchasePeriod === "yearly" },
  );
  const monthlyPurchases = useGet<PurchasesMonthlyReport>(
    ["report", "purchases_monthly"],
    "/reports/purchases/monthly",
    { year: selYearM, month: selMonthM },
    { enabled: section === "purchases" && purchasePeriod === "monthly" },
  );
  const meds = useGet<Listing<Medicine>>(["medicines"], "/medicines", undefined, { enabled: section === "ledger" });
  const ledger = useGet<StockLedgerReport>(
    ["report", "stock_ledger"],
    "/reports/stock-ledger",
    { start: ledgerStart, end: ledgerEnd, medicine_id: ledgerMedId ? Number(ledgerMedId) : undefined },
    { enabled: section === "ledger" },
  );

  const activeSource =
    section === "sales_yearly"
      ? yearlySales.data?.source
      : section === "sales_monthly"
        ? monthlySales.data?.source
        : section === "sales_daily"
          ? dailySales.data?.source
          : section === "purchases"
            ? purchasePeriod === "yearly"
              ? yearlyPurchases.data?.source
              : monthlyPurchases.data?.source
            : ledger.data?.source;

  const activeError =
    section === "sales_yearly"
      ? yearlySales.error
      : section === "sales_monthly"
        ? monthlySales.error
        : section === "sales_daily"
          ? dailySales.error
          : section === "purchases"
            ? purchasePeriod === "yearly"
              ? yearlyPurchases.error
              : monthlyPurchases.error
            : ledger.error;

  function toggleMonth(m: number) {
    setOpenMonths((prev) => ({ ...prev, [m]: !prev[m] }));
  }
  function toggleDate(d: string) {
    setOpenDates((prev) => ({ ...prev, [d]: !prev[d] }));
  }

  function applyLedgerPreset(preset: LedgerPreset) {
    setLedgerPreset(preset);
    if (preset === "day") {
      setLedgerStart(day);
      setLedgerEnd(day);
    } else if (preset === "month") {
      const [s, e] = monthRange(monthValue);
      setLedgerStart(s);
      setLedgerEnd(e);
    } else if (preset === "year") {
      setLedgerStart(`${year}-01-01`);
      setLedgerEnd(`${year}-12-31`);
    }
  }

  async function handleExport(fmt: "csv" | "pdf") {
    let reportKey = "";
    let params: Record<string, string | number | undefined> = {};
    let fallback = `report.${fmt}`;

    if (section === "sales_yearly") {
      reportKey = "sales_yearly";
      params = { year };
      fallback = `yearly-sales-report-${year}.${fmt}`;
    } else if (section === "sales_monthly") {
      reportKey = "sales_monthly";
      params = { year: selYearM, month: selMonthM };
      fallback = `monthly-sales-report-${selYearM}-${pad2(selMonthM)}.${fmt}`;
    } else if (section === "sales_daily") {
      reportKey = "sales_monthly";
      const [dy, dm] = day.split("-").map(Number);
      params = { year: dy, month: dm };
      fallback = `monthly-sales-report-${dy}-${pad2(dm)}.${fmt}`;
    } else if (section === "purchases") {
      if (purchasePeriod === "yearly") {
        reportKey = "purchases_yearly";
        params = { year };
        fallback = `yearly-purchase-report-${year}.${fmt}`;
      } else {
        reportKey = "purchases_monthly";
        params = { year: selYearM, month: selMonthM };
        fallback = `monthly-purchase-report-${selYearM}-${pad2(selMonthM)}.${fmt}`;
      }
    } else {
      reportKey = "stock_ledger";
      params = { start: ledgerStart, end: ledgerEnd, medicine_id: ledgerMedId ? Number(ledgerMedId) : undefined };
      fallback = `stock-ledger-${ledgerStart}-to-${ledgerEnd}.${fmt}`;
    }

    setExporting(fmt);
    try {
      if (fmt === "csv" && section === "sales_daily" && dg) {
        downloadCSV(
          [
            [status?.hospital_name ?? "Hospital Dispensary"],
            ["Report", "Daily Sales Report"],
            ["Date", dg.start],
            ["Bills", dg.bills, "Reversed (Excluded)", dg.reversed_bills, "Total Units", dg.units, "Total Sales (Rs.)", dg.total],
            [],
            ["Medicine", "Unit", "Quantity Sold", "Current Stock", "Sales Value (Rs.)"],
            ...dg.items.map((i) => [i.medicine_name, i.unit, i.qty, i.current_stock ?? "", i.amount]),
            ["TOTAL", "", dg.units, "", dg.total],
          ],
          `daily-sales-report-${day}.csv`,
        );
        toast("CSV report downloaded.");
        return;
      }
      await downloadReport({ report: reportKey, format: fmt, ...params }, fallback);
      toast(`${fmt.toUpperCase()} report downloaded.`);
    } catch (e) {
      const msg = e instanceof Error && e.message ? e.message : `Failed to download ${fmt.toUpperCase()} report.`;
      toast(msg, "error");
    } finally {
      setExporting(null);
    }
  }

  const yrSales = yearlySales.data;
  const moSales = monthlySales.data;
  const yrPurch = yearlyPurchases.data;
  const moPurch = monthlyPurchases.data;
  const dg = dailySales.data;
  const lg = ledger.data;

  return (
    <>
      <PageHeader
        title="Reports & Stock Ledger"
        sub="Hierarchical sales, purchase receipts, and continuous chronological stock ledger reports with CSV & PDF exports."
        actions={
          <>
            <SourceBadge source={activeSource} lastSync={status?.last_sync} />
            <button className="btn" disabled={exporting !== null} onClick={() => handleExport("csv")}>
              <Icon name="download" className="h-4 w-4" />
              {exporting === "csv" ? "Exporting…" : "Export CSV"}
            </button>
            <button className="btn btn-primary" disabled={exporting !== null} onClick={() => handleExport("pdf")}>
              <Icon name="printer" className="h-4 w-4" />
              {exporting === "pdf" ? "Generating…" : "Download PDF"}
            </button>
          </>
        }
      />

      <div className="mb-5 flex flex-wrap items-center gap-3">
        <Tabs
          value={section}
          onChange={(v) => {
            setSection(v);
            setOpenMonths({});
            setOpenDates({});
          }}
          tabs={[
            ["sales_yearly", "Yearly Sales"],
            ["sales_monthly", "Monthly Sales"],
            ["sales_daily", "Daily Sales"],
            ["purchases", "Purchase Report"],
            ["ledger", "Stock Ledger"],
          ]}
        />
      </div>

      {activeError && (
        <div className="mb-5">
          <Notice tone="error">
            <b>Could not load report data from the server.</b> The backend API returned an error (if it says 404 / Not Found, make sure the latest backend code is deployed on Render with <code>alembic upgrade head</code>).
          </Notice>
        </div>
      )}

      {/* ================================================================ */}
      {/* 1. YEARLY SALES (Year -> Month -> Date -> Medicine)              */}
      {/* ================================================================ */}
      {section === "sales_yearly" && (
        <>
          <div className="mb-5 flex flex-wrap items-center gap-3">
            <label className="flex items-center gap-2 text-[13px] font-medium text-ink">
              Year
              <input
                className="input w-28"
                type="number"
                min={2000}
                max={2100}
                value={year}
                onChange={(e) => {
                  const v = Number(e.target.value);
                  if (v >= 2000 && v <= 2100) setYear(v);
                }}
              />
            </label>
            {yrSales && (
              <span className="text-[13px] text-muted">
                {fmtDate(yrSales.start)} – {fmtDate(yrSales.end)}
              </span>
            )}
            <button
              className="btn btn-sm ml-auto"
              onClick={() => {
                const allOpen = yrSales?.months.some((m) => openMonths[m.month]);
                if (allOpen) setOpenMonths({});
                else {
                  const next: Record<number, boolean> = {};
                  yrSales?.months.forEach((m) => { if (m.dates.length) next[m.month] = true; });
                  setOpenMonths(next);
                }
              }}
            >
              {yrSales?.months.some((m) => openMonths[m.month]) ? "Collapse all months" : "Expand active months"}
            </button>
          </div>

          <div className="mb-6 grid grid-cols-2 gap-4 xl:grid-cols-4">
            <Stat label="Annual sales total" value={money(yrSales?.total)} icon="rupee" tone="accent" note="Confirmed bills only" />
            <Stat label="Bills" value={yrSales?.bills ?? "—"} icon="bills" tone="info" note={`${yrSales?.reversed_bills ?? 0} reversed, excluded`} />
            <Stat label="Units sold" value={yrSales?.units ?? "—"} icon="pill" tone="slate" note={`Year ${year}`} />
            <Stat label="Distinct medicines" value={yrSales?.distinct_medicines ?? "—"} icon="layers" tone="good" note="Dispensed during year" />
          </div>

          <Panel title={`Year ${year} — Month-by-Month Sales Hierarchy`} sub="Click any month to drill down into date-wise sales, medicine quantities, and monthly medicine totals." flush>
            <div className="divide-y divide-line">
              {yrSales?.months.map((m) => {
                const isOpen = !!openMonths[m.month];
                const hasData = m.bills > 0 || m.reversed_bills > 0;
                return (
                  <div key={m.month}>
                    <button
                      type="button"
                      onClick={() => toggleMonth(m.month)}
                      className={`flex w-full items-center justify-between gap-4 px-5 py-3.5 text-left transition hover:bg-slate-50 ${isOpen ? "bg-accent-soft/40" : ""}`}
                    >
                      <div className="flex items-center gap-3">
                        <Icon name={isOpen ? "chevronDown" : "chevronRight"} className="h-4 w-4 text-muted" />
                        <div>
                          <div className="font-semibold text-ink">{m.label} {year}</div>
                          <div className="text-xs text-muted">
                            {hasData ? `${m.dates.length} active day(s) · ${m.bills} bill(s)${m.reversed_bills ? ` · ${m.reversed_bills} reversed` : ""}` : "No sales recorded"}
                          </div>
                        </div>
                      </div>
                      <div className="flex items-center gap-6 text-right tnum">
                        <div>
                          <div className="text-[11px] uppercase tracking-wide text-muted">Units</div>
                          <div className="font-semibold text-ink">{m.units}</div>
                        </div>
                        <div className="min-w-[110px]">
                          <div className="text-[11px] uppercase tracking-wide text-muted">Total Sales</div>
                          <div className="font-semibold text-ink">{money(m.total)}</div>
                        </div>
                      </div>
                    </button>

                    {isOpen && (
                      <div className="border-t border-line bg-slate-50/60 px-5 py-4 space-y-4">
                        {m.dates.length === 0 ? (
                          <div className="text-[13px] text-muted">No transactions in {m.label} {year}.</div>
                        ) : (
                          <>
                            <div className="space-y-2">
                              <div className="text-xs font-semibold uppercase tracking-wide text-muted">Date-wise sales</div>
                              {m.dates.map((d) => {
                                const dOpen = openDates[d.date] ?? true;
                                return (
                                  <div key={d.date} className="overflow-hidden rounded-lg border border-line bg-white">
                                    <button
                                      type="button"
                                      onClick={() => toggleDate(d.date)}
                                      className="flex w-full items-center justify-between gap-3 px-4 py-2.5 text-left hover:bg-slate-50"
                                    >
                                      <span className="flex items-center gap-2 text-[13px] font-semibold text-ink">
                                        <Icon name={dOpen ? "chevronDown" : "chevronRight"} className="h-3.5 w-3.5 text-muted" />
                                        {fmtDate(d.date)}
                                        <span className="text-xs font-normal text-muted">· {d.bills} bill(s)</span>
                                      </span>
                                      <span className="text-[13px] font-semibold text-ink tnum">
                                        {d.units} units · {money(d.total)}
                                      </span>
                                    </button>
                                    {dOpen && d.items.length > 0 && (
                                      <div className="border-t border-line">
                                        <table className="tbl">
                                          <thead>
                                            <tr><th>Medicine</th><th>Unit</th><th className="num">Quantity Sold</th><th className="num">Amount</th></tr>
                                          </thead>
                                          <tbody>
                                            {d.items.map((it) => (
                                              <tr key={it.medicine_id}>
                                                <td className="font-medium text-ink">{it.medicine_name}</td>
                                                <td>{it.unit}</td>
                                                <td className="num font-semibold">{it.qty}</td>
                                                <td className="num">{money(it.amount)}</td>
                                              </tr>
                                            ))}
                                          </tbody>
                                        </table>
                                      </div>
                                    )}
                                  </div>
                                );
                              })}
                            </div>

                            <div className="overflow-hidden rounded-lg border border-line bg-white">
                              <div className="border-b border-line bg-slate-100/70 px-4 py-2 text-xs font-semibold uppercase tracking-wide text-ink">
                                {m.label} Medicine-wise Totals
                              </div>
                              <table className="tbl">
                                <thead>
                                  <tr><th>Medicine</th><th>Unit</th><th className="num">Monthly Qty</th><th className="num">Monthly Sales</th></tr>
                                </thead>
                                <tbody>
                                  {m.medicine_totals.map((mt) => (
                                    <tr key={mt.medicine_id}>
                                      <td className="font-semibold text-ink">{mt.medicine_name}</td>
                                      <td>{mt.unit}</td>
                                      <td className="num font-semibold">{mt.qty}</td>
                                      <td className="num font-semibold">{money(mt.amount)}</td>
                                    </tr>
                                  ))}
                                  <tr className="bg-accent-soft/50 font-semibold">
                                    <td colSpan={2}>{m.label} Subtotal</td>
                                    <td className="num">{m.units}</td>
                                    <td className="num">{money(m.total)}</td>
                                  </tr>
                                </tbody>
                              </table>
                            </div>
                          </>
                        )}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          </Panel>

          <Panel className="mt-5" title={`Annual Medicine-wise Totals — ${year}`} sub="Aggregated strictly from confirmed bill transactions across all 12 months." flush>
            <Table colSpan={5} empty={`No confirmed sales recorded in ${year}.`}
              head={<><th>Medicine</th><th>Unit</th><th className="num">Total Qty Sold</th><th className="num">Current Stock</th><th className="num">Total Sales Value</th></>}>
              {(yrSales?.medicine_totals ?? []).map((mt) => (
                <tr key={mt.medicine_id}>
                  <td className="font-semibold text-ink">{mt.medicine_name}</td>
                  <td>{mt.unit}</td>
                  <td className="num font-semibold">{mt.qty}</td>
                  <td className={`num ${mt.current_stock !== null && mt.current_stock < 0 ? "text-danger font-semibold" : ""}`}>{mt.current_stock ?? "—"}</td>
                  <td className="num font-semibold text-ink">{money(mt.amount)}</td>
                </tr>
              ))}
              {yrSales && yrSales.medicine_totals.length > 0 && (
                <tr className="bg-accent-soft/50 font-semibold">
                  <td colSpan={2}>Overall Yearly Grand Total</td>
                  <td className="num">{yrSales.units}</td>
                  <td />
                  <td className="num">{money(yrSales.total)}</td>
                </tr>
              )}
            </Table>
          </Panel>
        </>
      )}

      {/* ================================================================ */}
      {/* 2. MONTHLY SALES (All dates of month -> Medicine)                */}
      {/* ================================================================ */}
      {section === "sales_monthly" && (
        <>
          <div className="mb-5 flex flex-wrap items-center gap-3">
            <input
              className="input w-auto"
              type="month"
              value={monthValue}
              onChange={(e) => e.target.value && setMonthValue(e.target.value)}
            />
            {moSales && (
              <span className="text-[13px] text-muted">
                {fmtDate(moSales.start)} – {fmtDate(moSales.end)}
              </span>
            )}
            <label className="ml-auto flex cursor-pointer items-center gap-2 text-[13px] text-muted">
              <input type="checkbox" checked={showEmptyDates} onChange={(e) => setShowEmptyDates(e.target.checked)} />
              Show dates with no sales
            </label>
          </div>

          <div className="mb-6 grid grid-cols-2 gap-4 xl:grid-cols-4">
            <Stat label="Monthly sales total" value={money(moSales?.total)} icon="rupee" tone="accent" note="Confirmed bills only" />
            <Stat label="Bills" value={moSales?.bills ?? "—"} icon="bills" tone="info" note={`${moSales?.reversed_bills ?? 0} reversed, excluded`} />
            <Stat label="Units sold" value={moSales?.units ?? "—"} icon="pill" tone="slate" note={moSales?.label} />
            <Stat label="Distinct medicines" value={moSales?.distinct_medicines ?? "—"} icon="layers" tone="good" note="Across selected month" />
          </div>

          <Panel title={`${moSales?.label ?? "Monthly"} — Date-wise Sales`} sub="All calendar dates of the selected month. Click a date to inspect medicine-wise quantities." flush>
            <div className="divide-y divide-line">
              {moSales?.dates
                .filter((d) => showEmptyDates || d.bills > 0 || d.reversed_bills > 0)
                .map((d) => {
                  const isOpen = !!openDates[d.date];
                  const hasData = d.bills > 0;
                  return (
                    <div key={d.date}>
                      <button
                        type="button"
                        onClick={() => hasData && toggleDate(d.date)}
                        className={`flex w-full items-center justify-between gap-4 px-5 py-2.5 text-left transition ${hasData ? "hover:bg-slate-50 cursor-pointer" : "opacity-60 cursor-default"} ${isOpen ? "bg-accent-soft/40" : ""}`}
                      >
                        <div className="flex items-center gap-2.5">
                          {hasData ? <Icon name={isOpen ? "chevronDown" : "chevronRight"} className="h-4 w-4 text-muted" /> : <span className="w-4" />}
                          <span className="font-semibold text-ink">{fmtDate(d.date)}</span>
                          <span className="text-xs text-muted">
                            {hasData ? `${d.bills} bill(s)${d.reversed_bills ? ` · ${d.reversed_bills} rev.` : ""}` : "No sales"}
                          </span>
                        </div>
                        <div className="flex items-center gap-6 text-right tnum text-[13px]">
                          <span className="w-20 text-muted">{d.units} units</span>
                          <span className="w-28 font-semibold text-ink">{money(d.total)}</span>
                        </div>
                      </button>
                      {isOpen && hasData && (
                        <div className="border-t border-line bg-slate-50/60 px-8 py-3">
                          <div className="overflow-hidden rounded-lg border border-line bg-white">
                            <table className="tbl">
                              <thead><tr><th>Medicine</th><th>Unit</th><th className="num">Quantity Sold</th><th className="num">Amount</th></tr></thead>
                              <tbody>
                                {d.items.map((it) => (
                                  <tr key={it.medicine_id}>
                                    <td className="font-medium text-ink">{it.medicine_name}</td>
                                    <td>{it.unit}</td>
                                    <td className="num font-semibold">{it.qty}</td>
                                    <td className="num">{money(it.amount)}</td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        </div>
                      )}
                    </div>
                  );
                })}
            </div>
          </Panel>

          <Panel className="mt-5" title={`${moSales?.label ?? "Monthly"} — Medicine-wise Totals`} flush>
            <Table colSpan={5} empty="No confirmed sales in this month."
              head={<><th>Medicine</th><th>Unit</th><th className="num">Monthly Qty Sold</th><th className="num">Current Stock</th><th className="num">Monthly Sales</th></>}>
              {(moSales?.medicine_totals ?? []).map((mt) => (
                <tr key={mt.medicine_id}>
                  <td className="font-semibold text-ink">{mt.medicine_name}</td>
                  <td>{mt.unit}</td>
                  <td className="num font-semibold">{mt.qty}</td>
                  <td className={`num ${mt.current_stock !== null && mt.current_stock < 0 ? "text-danger font-semibold" : ""}`}>{mt.current_stock ?? "—"}</td>
                  <td className="num font-semibold text-ink">{money(mt.amount)}</td>
                </tr>
              ))}
              {moSales && moSales.medicine_totals.length > 0 && (
                <tr className="bg-accent-soft/50 font-semibold">
                  <td colSpan={2}>Overall Monthly Grand Total</td>
                  <td className="num">{moSales.units}</td>
                  <td />
                  <td className="num">{money(moSales.total)}</td>
                </tr>
              )}
            </Table>
          </Panel>
        </>
      )}

      {/* ================================================================ */}
      {/* 3. DAILY SALES (Quick single-day summary)                        */}
      {/* ================================================================ */}
      {section === "sales_daily" && (
        <>
          <div className="mb-5 flex flex-wrap items-center gap-3">
            <input className="input w-auto" type="date" value={day} onChange={(e) => e.target.value && setDay(e.target.value)} />
            <span className="text-[13px] text-muted">{fmtDate(day)}</span>
          </div>
          <div className="mb-6 grid grid-cols-2 gap-4 xl:grid-cols-4">
            <Stat label="Daily sales" value={money(dg?.total)} icon="rupee" tone="accent" note="Confirmed bills only" />
            <Stat label="Bills" value={dg?.bills ?? "—"} icon="bills" tone="info" note={`${dg?.reversed_bills ?? 0} reversed, excluded`} />
            <Stat label="Units sold" value={dg?.units ?? "—"} icon="pill" tone="slate" />
            <Stat label="Medicines" value={dg?.distinct_medicines ?? "—"} icon="layers" tone="good" />
          </div>
          <Panel title={`Medicine-wise Sales — ${fmtDate(day)}`} flush>
            <Table colSpan={5} empty="No confirmed sales on this date."
              head={<><th>Medicine</th><th>Unit</th><th className="num">Qty Sold</th><th className="num">Current Stock</th><th className="num">Amount</th></>}>
              {(dg?.items ?? []).map((i) => (
                <tr key={i.medicine_id}>
                  <td className="font-semibold text-ink">{i.medicine_name}</td>
                  <td>{i.unit}</td>
                  <td className="num font-semibold">{i.qty}</td>
                  <td className={`num ${i.current_stock !== null && i.current_stock < 0 ? "text-danger font-semibold" : ""}`}>{i.current_stock ?? "—"}</td>
                  <td className="num font-semibold text-ink">{money(i.amount)}</td>
                </tr>
              ))}
            </Table>
          </Panel>
        </>
      )}

      {/* ================================================================ */}
      {/* 4. PURCHASE REPORT (Receipts ONLY)                               */}
      {/* ================================================================ */}
      {section === "purchases" && (
        <>
          <div className="mb-4">
            <Notice tone="info">
              Only stock additions classified as <b>Purchase / Receipt</b> appear here. Physical count corrections, write-offs, and opening stock entries are tracked separately in the Stock Ledger.
            </Notice>
          </div>
          <div className="mb-5 flex flex-wrap items-center gap-3">
            <Tabs value={purchasePeriod} onChange={(v) => { setPurchasePeriod(v); setOpenMonths({}); setOpenDates({}); }}
              tabs={[["monthly", "Monthly Purchase Report"], ["yearly", "Yearly Purchase Report"]]} />
            {purchasePeriod === "monthly" ? (
              <input className="input w-auto" type="month" value={monthValue} onChange={(e) => e.target.value && setMonthValue(e.target.value)} />
            ) : (
              <input className="input w-28" type="number" min={2000} max={2100} value={year} onChange={(e) => { const v = Number(e.target.value); if (v >= 2000 && v <= 2100) setYear(v); }} />
            )}
          </div>

          {purchasePeriod === "monthly" ? (
            <>
              <div className="mb-6 grid grid-cols-2 gap-4 xl:grid-cols-4">
                <Stat label="Monthly purchase value" value={money(moPurch?.total)} icon="rupee" tone="accent" note={moPurch?.has_unvalued ? "Some receipts have no unit rate" : "Sum of receipt values"} />
                <Stat label="Purchase transactions" value={moPurch?.transactions ?? "—"} icon="bills" tone="info" note="Receipt entries only" />
                <Stat label="Units purchased" value={moPurch?.units ?? "—"} icon="pill" tone="good" note={moPurch?.label} />
                <Stat label="Distinct medicines" value={moPurch?.distinct_medicines ?? "—"} icon="layers" tone="slate" />
              </div>

              <Panel title={`${moPurch?.label ?? "Monthly"} — Date-wise Purchases`} sub="Click any date with purchases to inspect individual receipt entries and rates." flush>
                <div className="divide-y divide-line">
                  {moPurch?.dates
                    .filter((d) => d.transactions > 0 || showEmptyDates)
                    .map((d) => {
                      const isOpen = !!openDates[d.date];
                      const hasData = d.transactions > 0;
                      return (
                        <div key={d.date}>
                          <button
                            type="button"
                            onClick={() => hasData && toggleDate(d.date)}
                            className={`flex w-full items-center justify-between gap-4 px-5 py-2.5 text-left ${hasData ? "hover:bg-slate-50 cursor-pointer" : "opacity-60 cursor-default"} ${isOpen ? "bg-accent-soft/40" : ""}`}
                          >
                            <div className="flex items-center gap-2.5">
                              {hasData ? <Icon name={isOpen ? "chevronDown" : "chevronRight"} className="h-4 w-4 text-muted" /> : <span className="w-4" />}
                              <span className="font-semibold text-ink">{fmtDate(d.date)}</span>
                              <span className="text-xs text-muted">{hasData ? `${d.transactions} receipt(s)` : "No purchases"}</span>
                            </div>
                            <div className="flex items-center gap-6 text-right tnum text-[13px]">
                              <span className="w-20 text-muted">+{d.units} units</span>
                              <span className="w-28 font-semibold text-ink">{money(d.total)}</span>
                            </div>
                          </button>
                          {isOpen && hasData && (
                            <div className="border-t border-line bg-slate-50/60 px-8 py-3">
                              <div className="overflow-hidden rounded-lg border border-line bg-white">
                                <table className="tbl">
                                  <thead><tr><th>Medicine</th><th>Reference</th><th className="num">Qty</th><th className="num">Rate</th><th className="num">Total Value</th><th>By / Note</th></tr></thead>
                                  <tbody>
                                    {d.items.map((it) => (
                                      <tr key={it.id}>
                                        <td className="font-medium text-ink">{it.medicine_name}</td>
                                        <td className="font-mono text-xs">{it.reference}</td>
                                        <td className="num font-semibold text-good">+{it.qty}</td>
                                        <td className="num">{it.unit_cost ? money(it.unit_cost) : "—"}</td>
                                        <td className="num font-semibold">{it.total_value ? money(it.total_value) : "—"}</td>
                                        <td className="text-xs text-muted">{it.user_name}{it.note ? ` · ${it.note}` : ""}</td>
                                      </tr>
                                    ))}
                                  </tbody>
                                </table>
                              </div>
                            </div>
                          )}
                        </div>
                      );
                    })}
                </div>
              </Panel>

              <Panel className="mt-5" title={`${moPurch?.label ?? "Monthly"} — Medicine-wise Purchase Totals`} flush>
                <Table colSpan={6} empty="No purchase receipts in this month."
                  head={<><th>Medicine</th><th>Unit</th><th className="num">Receipts</th><th className="num">Qty Purchased</th><th className="num">Avg Rate</th><th className="num">Total Value</th></>}>
                  {(moPurch?.medicine_totals ?? []).map((mt) => (
                    <tr key={mt.medicine_id}>
                      <td className="font-semibold text-ink">{mt.medicine_name}</td>
                      <td>{mt.unit}</td>
                      <td className="num">{mt.transactions}</td>
                      <td className="num font-semibold text-good">+{mt.qty}</td>
                      <td className="num">{mt.avg_rate ? money(mt.avg_rate) : "—"}</td>
                      <td className="num font-semibold text-ink">{mt.total_value ? money(mt.total_value) : "—"}</td>
                    </tr>
                  ))}
                  {moPurch && moPurch.medicine_totals.length > 0 && (
                    <tr className="bg-accent-soft/50 font-semibold">
                      <td colSpan={2}>Monthly Grand Total</td>
                      <td className="num">{moPurch.transactions}</td>
                      <td className="num">+{moPurch.units}</td>
                      <td />
                      <td className="num">{money(moPurch.total)}</td>
                    </tr>
                  )}
                </Table>
              </Panel>
            </>
          ) : (
            <>
              <div className="mb-6 grid grid-cols-2 gap-4 xl:grid-cols-4">
                <Stat label="Annual purchase value" value={money(yrPurch?.total)} icon="rupee" tone="accent" note={yrPurch?.has_unvalued ? "Some receipts have no unit rate" : "Sum of receipt values"} />
                <Stat label="Purchase transactions" value={yrPurch?.transactions ?? "—"} icon="bills" tone="info" note="Receipt entries only" />
                <Stat label="Units purchased" value={yrPurch?.units ?? "—"} icon="pill" tone="good" note={`Year ${year}`} />
                <Stat label="Distinct medicines" value={yrPurch?.distinct_medicines ?? "—"} icon="layers" tone="slate" />
              </div>

              <Panel title={`Year ${year} — Month-by-Month Purchases`} sub="All 12 months. Expand any month to inspect date-wise purchase receipts." flush>
                <div className="divide-y divide-line">
                  {yrPurch?.months.map((m) => {
                    const isOpen = !!openMonths[m.month];
                    return (
                      <div key={m.month}>
                        <button
                          type="button"
                          onClick={() => toggleMonth(m.month)}
                          className={`flex w-full items-center justify-between gap-4 px-5 py-3.5 text-left hover:bg-slate-50 ${isOpen ? "bg-accent-soft/40" : ""}`}
                        >
                          <div className="flex items-center gap-3">
                            <Icon name={isOpen ? "chevronDown" : "chevronRight"} className="h-4 w-4 text-muted" />
                            <div>
                              <div className="font-semibold text-ink">{m.label} {year}</div>
                              <div className="text-xs text-muted">{m.transactions ? `${m.transactions} receipt(s) across ${m.dates.length} date(s)` : "No purchases recorded"}</div>
                            </div>
                          </div>
                          <div className="flex items-center gap-6 text-right tnum">
                            <div>
                              <div className="text-[11px] uppercase tracking-wide text-muted">Units</div>
                              <div className="font-semibold text-good">+{m.units}</div>
                            </div>
                            <div className="min-w-[110px]">
                              <div className="text-[11px] uppercase tracking-wide text-muted">Purchase Value</div>
                              <div className="font-semibold text-ink">{money(m.total)}</div>
                            </div>
                          </div>
                        </button>
                        {isOpen && (
                          <div className="border-t border-line bg-slate-50/60 px-5 py-4 space-y-3">
                            {m.dates.length === 0 ? (
                              <div className="text-[13px] text-muted">No purchase receipts in {m.label} {year}.</div>
                            ) : (
                              m.dates.map((d) => (
                                <div key={d.date} className="overflow-hidden rounded-lg border border-line bg-white">
                                  <div className="flex items-center justify-between border-b border-line bg-slate-100/70 px-4 py-2 text-[12.5px] font-semibold text-ink">
                                    <span>{fmtDate(d.date)} · {d.transactions} receipt(s)</span>
                                    <span className="tnum">+{d.units} units · {money(d.total)}</span>
                                  </div>
                                  <table className="tbl">
                                    <thead><tr><th>Medicine</th><th>Reference</th><th className="num">Qty</th><th className="num">Rate</th><th className="num">Value</th><th>By</th></tr></thead>
                                    <tbody>
                                      {d.items.map((it) => (
                                        <tr key={it.id}>
                                          <td className="font-medium text-ink">{it.medicine_name}</td>
                                          <td className="font-mono text-xs">{it.reference}</td>
                                          <td className="num font-semibold text-good">+{it.qty}</td>
                                          <td className="num">{it.unit_cost ? money(it.unit_cost) : "—"}</td>
                                          <td className="num">{it.total_value ? money(it.total_value) : "—"}</td>
                                          <td className="text-xs text-muted">{it.user_name}</td>
                                        </tr>
                                      ))}
                                    </tbody>
                                  </table>
                                </div>
                              ))
                            )}
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              </Panel>

              <Panel className="mt-5" title={`Annual Medicine-wise Purchase Totals — ${year}`} flush>
                <Table colSpan={6} empty={`No purchase receipts recorded in ${year}.`}
                  head={<><th>Medicine</th><th>Unit</th><th className="num">Receipts</th><th className="num">Qty Purchased</th><th className="num">Avg Rate</th><th className="num">Total Value</th></>}>
                  {(yrPurch?.medicine_totals ?? []).map((mt) => (
                    <tr key={mt.medicine_id}>
                      <td className="font-semibold text-ink">{mt.medicine_name}</td>
                      <td>{mt.unit}</td>
                      <td className="num">{mt.transactions}</td>
                      <td className="num font-semibold text-good">+{mt.qty}</td>
                      <td className="num">{mt.avg_rate ? money(mt.avg_rate) : "—"}</td>
                      <td className="num font-semibold text-ink">{mt.total_value ? money(mt.total_value) : "—"}</td>
                    </tr>
                  ))}
                  {yrPurch && yrPurch.medicine_totals.length > 0 && (
                    <tr className="bg-accent-soft/50 font-semibold">
                      <td colSpan={2}>Annual Grand Total</td>
                      <td className="num">{yrPurch.transactions}</td>
                      <td className="num">+{yrPurch.units}</td>
                      <td />
                      <td className="num">{money(yrPurch.total)}</td>
                    </tr>
                  )}
                </Table>
              </Panel>
            </>
          )}
        </>
      )}

      {/* ================================================================ */}
      {/* 5. STOCK LEDGER (Continuous chronological running balance)       */}
      {/* ================================================================ */}
      {section === "ledger" && (
        <>
          <div className="mb-5 flex flex-wrap items-center gap-3">
            <select
              className="input max-w-xs"
              value={ledgerMedId}
              onChange={(e) => setLedgerMedId(e.target.value)}
              aria-label="Filter stock ledger by medicine"
            >
              <option value="">All medicines (summary + movements)</option>
              {(meds.data?.items ?? []).map((m) => (
                <option key={m.id} value={m.id}>{m.name} (Code {m.code})</option>
              ))}
            </select>
            <Tabs value={ledgerPreset} onChange={applyLedgerPreset} tabs={[["day", "Day"], ["month", "Month"], ["year", "Year"], ["custom", "Custom"]]} />
            <input className="input w-auto" type="date" value={ledgerStart} onChange={(e) => { setLedgerPreset("custom"); e.target.value && setLedgerStart(e.target.value); }} aria-label="Start date" />
            <span className="text-muted">to</span>
            <input className="input w-auto" type="date" value={ledgerEnd} onChange={(e) => { setLedgerPreset("custom"); e.target.value && setLedgerEnd(e.target.value); }} aria-label="End date" />
          </div>

          {lg && (
            <div className="mb-6 grid grid-cols-2 gap-3 lg:grid-cols-6">
              <Stat label="Opening Stock" value={lg.opening_stock} tone="slate" />
              <Stat label="Purchases (+)" value={`+${lg.purchases}`} tone="good" />
              <Stat label="Sales (−)" value={`−${lg.sales}`} tone="danger" />
              <Stat label="Reversals (+)" value={`+${lg.reversals}`} tone="info" />
              <Stat label="Adjustments" value={`${lg.adjustments + lg.opening_added >= 0 ? "+" : ""}${lg.adjustments + lg.opening_added}`} tone="warn" note="Includes count corrections" />
              <Stat label="Closing Stock" value={<span className={lg.closing_stock < 0 ? "text-danger" : ""}>{lg.closing_stock}</span>} tone="accent" note="Chronological balance" />
            </div>
          )}

          {!ledgerMedId && lg && (
            <Panel className="mb-5" title="Medicine-wise Stock Summary" sub="Click any medicine row to inspect its continuous individual running balance ledger." flush>
              <Table colSpan={8} empty="No medicines with activity or balance in this period." maxHeight="420px"
                head={<><th>Code</th><th>Medicine</th><th className="num">Opening</th><th className="num">Purchases (+)</th><th className="num">Sales (−)</th><th className="num">Reversals (+)</th><th className="num">Adj.</th><th className="num">Closing</th></>}>
                {lg.summaries.map((s) => (
                  <tr key={s.medicine_id} className="cursor-pointer hover:bg-accent-soft/40" onClick={() => setLedgerMedId(String(s.medicine_id))}>
                    <td className="text-muted tnum">{s.medicine_id}</td>
                    <td className="font-semibold text-accent hover:underline">{s.medicine_name}</td>
                    <td className="num">{s.opening_stock}</td>
                    <td className="num text-good">{s.purchases > 0 ? `+${s.purchases}` : "0"}</td>
                    <td className="num text-danger">{s.sales > 0 ? `−${s.sales}` : "0"}</td>
                    <td className="num">{s.reversals > 0 ? `+${s.reversals}` : "0"}</td>
                    <td className="num">{(s.adjustments + s.opening_added) !== 0 ? `${s.adjustments + s.opening_added > 0 ? "+" : ""}${s.adjustments + s.opening_added}` : "0"}</td>
                    <td className={`num font-semibold ${s.closing_stock < 0 ? "text-danger" : "text-ink"}`}>{s.closing_stock}</td>
                  </tr>
                ))}
              </Table>
            </Panel>
          )}

          <Panel
            title={lg?.medicine ? `Stock Ledger — ${lg.medicine.name} (Code ${lg.medicine.code})` : "Chronological Movement Ledger"}
            sub="Closing Stock = Opening Stock + Purchases − Sales + Net Adjustments. Running balance is computed strictly from chronological transaction history."
            actions={ledgerMedId ? <button className="btn btn-sm" onClick={() => setLedgerMedId("")}>View all medicines</button> : undefined}
            flush
          >
            <Table
              colSpan={lg?.medicine ? 7 : 8}
              empty="No stock movements recorded in this period."
              maxHeight="calc(100vh - 300px)"
              head={
                lg?.medicine ? (
                  <><th>Date</th><th>Transaction</th><th>Reference</th><th className="num">Quantity</th><th className="num">Balance</th><th>Rate / Value</th><th>By / Note</th></>
                ) : (
                  <><th>Date</th><th>Medicine</th><th>Transaction</th><th>Reference</th><th className="num">Prev Bal.</th><th className="num">Quantity</th><th className="num">Balance</th><th>By</th></>
                )
              }
            >
              {lg?.medicine && (
                <tr className="bg-slate-50 font-semibold">
                  <td>{fmtDate(lg.start)}</td>
                  <td><TxnBadge type="Opening Stock" /></td>
                  <td className="text-muted">—</td>
                  <td className="num text-muted">—</td>
                  <td className={`num ${lg.opening_stock < 0 ? "text-danger" : "text-ink"}`}>{lg.opening_stock}</td>
                  <td className="text-muted">—</td>
                  <td className="text-xs font-normal text-muted">Brought forward</td>
                </tr>
              )}
              {(lg?.entries ?? []).map((e) => (
                lg?.medicine ? (
                  <tr key={e.id}>
                    <td className="tnum">{fmtDate(e.transaction_date)}</td>
                    <td><TxnBadge type={e.transaction_type} /></td>
                    <td className="font-mono text-xs">{e.reference}</td>
                    <td className={`num font-semibold ${e.qty_change < 0 ? "text-danger" : e.qty_change > 0 ? "text-good" : ""}`}>
                      {e.qty_change > 0 ? `+${e.qty_change}` : e.qty_change}
                    </td>
                    <td className={`num font-semibold ${e.running_balance < 0 ? "text-danger" : "text-ink"}`}>{e.running_balance}</td>
                    <td className="text-xs text-muted tnum">
                      {e.unit_cost ? `${money(e.unit_cost)}` : "—"}
                      {e.total_value ? ` · ${money(e.total_value)}` : ""}
                    </td>
                    <td className="text-xs text-muted">{e.user_name}{e.note ? ` · ${e.note}` : ""}</td>
                  </tr>
                ) : (
                  <tr key={e.id}>
                    <td className="tnum">{fmtDate(e.transaction_date)}</td>
                    <td className="font-medium text-ink">{e.medicine_name}</td>
                    <td><TxnBadge type={e.transaction_type} /></td>
                    <td className="font-mono text-xs">{e.reference}</td>
                    <td className="num text-muted">{e.previous_balance}</td>
                    <td className={`num font-semibold ${e.qty_change < 0 ? "text-danger" : e.qty_change > 0 ? "text-good" : ""}`}>
                      {e.qty_change > 0 ? `+${e.qty_change}` : e.qty_change}
                    </td>
                    <td className={`num font-semibold ${e.running_balance < 0 ? "text-danger" : "text-ink"}`}>{e.running_balance}</td>
                    <td className="text-xs text-muted">{e.user_name}</td>
                  </tr>
                )
              ))}
              {lg?.medicine && (
                <tr className="bg-accent-soft/50 font-semibold">
                  <td>{fmtDate(lg.end)}</td>
                  <td>Closing Stock</td>
                  <td className="text-muted">—</td>
                  <td className="num text-muted">—</td>
                  <td className={`num ${lg.closing_stock < 0 ? "text-danger" : "text-ink"}`}>{lg.closing_stock}</td>
                  <td className="text-muted">—</td>
                  <td className="text-xs font-normal text-muted">Opening + Purchases − Sales + Net Adj.</td>
                </tr>
              )}
            </Table>
          </Panel>
        </>
      )}
    </>
  );
}
