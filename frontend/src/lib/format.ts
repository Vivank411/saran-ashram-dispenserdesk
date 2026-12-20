import { api } from "../api/client";

export const money = (v: string | number | null | undefined) =>
  "₹" + Number(v || 0).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

export const fmtDateTime = (s: string | null | undefined) =>
  s ? new Date(s).toLocaleString("en-IN", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }) : "—";

export const fmtDate = (s: string | null | undefined) =>
  s ? new Date(s.length === 10 ? s + "T00:00:00" : s).toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric" }) : "—";

export const fmtTime = (s: string) => new Date(s).toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit" });

export function ago(s: string | null | undefined): string {
  if (!s) return "never";
  const d = (Date.now() - new Date(s).getTime()) / 1000;
  if (d < 10) return "just now";
  if (d < 60) return `${Math.floor(d)}s ago`;
  if (d < 3600) return `${Math.floor(d / 60)} min ago`;
  if (d < 86400) return `${Math.floor(d / 3600)} h ago`;
  return `${Math.floor(d / 86400)} d ago`;
}

export const todayISO = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
};

export const KIND_LABELS: Record<string, string> = {
  add: "Purchase / Receipt (add stock)", remove: "Remove stock (expiry/damage)", set_count: "Physical count correction", set_rate: "Change selling rate",
  bill_issue: "Sale (bill issue)", bill_reversal: "Reversal (bill reversed)", receipt: "Purchase / Receipt", write_off: "Adjustment (write-off)",
  count_correction: "Adjustment (count correction)", rate_change: "Rate change", opening: "Opening stock",
};

export async function downloadReport(params: Record<string, string | number | undefined>, fallbackName: string) {
  const clean: Record<string, string | number> = {};
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== "") clean[k] = v;
  }
  try {
    const res = await api.get("/reports/export", { params: clean, responseType: "blob" });
    const disposition = String(res.headers?.["content-disposition"] || "");
    const match = disposition.match(/filename="?([^"]+)"?/i);
    const filename = match?.[1] || fallbackName;
    const blobUrl = window.URL.createObjectURL(new Blob([res.data], { type: res.headers?.["content-type"] || "application/octet-stream" }));
    const link = document.createElement("a");
    link.href = blobUrl;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => window.URL.revokeObjectURL(blobUrl), 1500);
  } catch (err: unknown) {
    const resp = (err as { response?: { status?: number; data?: unknown } })?.response;
    if (resp?.data instanceof Blob) {
      const txt = await resp.data.text();
      try {
        const parsed = JSON.parse(txt) as { error?: { message?: string }; detail?: string };
        throw new Error(parsed.error?.message || parsed.detail || `Export failed (HTTP ${resp.status})`);
      } catch (e) {
        if (e instanceof Error && e.message && !e.message.startsWith("Unexpected")) throw e;
      }
    }
    throw new Error(resp?.status ? `Export failed (HTTP ${resp.status}). Make sure the backend server is updated.` : "Export failed. Check server connection.");
  }
}

export function downloadCSV(rows: (string | number)[][], name: string) {
  const csv = rows.map((r) => r.map((v) => `"${String(v ?? "").replace(/"/g, '""')}"`).join(",")).join("\r\n");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8;" }));
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
