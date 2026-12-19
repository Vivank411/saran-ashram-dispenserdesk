import { useEffect, useState } from "react";
import { newRequestId } from "../api/client";
import type { Adjustment, Medicine } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { KIND_LABELS, money } from "../lib/format";
import { useAction } from "../lib/hooks";
import { useToast } from "./Toasts";
import { Field, Modal } from "./ui";

type Kind = Adjustment["kind"];

export default function AdjustmentModal({ medicines, initialId, onClose }: { medicines: Medicine[]; initialId: number | null; onClose: () => void }) {
  const toast = useToast();
  const { can } = useAuth();
  const isAdmin = can("stock.approve");
  const [medicineId, setMedicineId] = useState<number>(initialId ?? medicines[0]?.id);
  const [kind, setKind] = useState<Kind>("add");
  const [quantity, setQuantity] = useState("1");
  const [rate, setRate] = useState("");
  const [unitCost, setUnitCost] = useState(() => {
    const med = medicines.find((m) => m.id === (initialId ?? medicines[0]?.id));
    return med && Number(med.cost) > 0 ? String(med.cost) : "";
  });
  const [stockUpdateDate, setStockUpdateDate] = useState("");
  const [reason, setReason] = useState("");
  const [requestId] = useState(() => newRequestId());

  const selectedMed = medicines.find((m) => m.id === medicineId);

  useEffect(() => {
    if (selectedMed && kind === "add") {
      setUnitCost(Number(selectedMed.cost) > 0 ? String(selectedMed.cost) : "");
    }
  }, [medicineId, kind, selectedMed?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  const submit = useAction<object, Adjustment & { alerts?: string[]; duplicate?: boolean }>("post", "/adjustments", (a) => {
    if (a.duplicate) {
      toast(`${a.request_no} was already submitted.`);
    } else {
      toast(a.status === "approved" ? `${a.request_no} applied to stock` : `${a.request_no} sent to Admin for approval`);
    }
    a.alerts?.forEach((m) => toast(m, "warn"));
    onClose();
  });

  const qtyNum = Number(quantity);
  const isStockChange = kind !== "set_rate";
  const projectedStock = selectedMed && Number.isFinite(qtyNum)
    ? kind === "add"
      ? selectedMed.stock + Math.max(0, Math.floor(qtyNum))
      : kind === "remove"
        ? selectedMed.stock - Math.max(0, Math.floor(qtyNum))
        : kind === "set_count"
          ? Math.max(0, Math.floor(qtyNum))
          : selectedMed.stock
    : null;

  const missingDate = isStockChange && !stockUpdateDate;
  const badQty = isStockChange && (!Number.isFinite(qtyNum) || (kind === "set_count" ? qtyNum < 0 : qtyNum < 1));
  const badRate = kind === "set_rate" && (!rate || Number(rate) <= 0);
  const canSubmit = !submit.isPending && reason.trim().length >= 3 && !missingDate && !badQty && !badRate;

  function send() {
    if (missingDate) {
      toast("Please select the Stock Update Date.", "error");
      return;
    }
    if (kind === "set_rate") {
      submit.mutate({
        medicine_id: medicineId,
        kind,
        new_rate: rate,
        stock_update_date: stockUpdateDate || undefined,
        request_id: requestId,
        reason: reason.trim(),
      });
    } else {
      submit.mutate({
        medicine_id: medicineId,
        kind,
        quantity: Math.floor(qtyNum),
        unit_cost: kind === "add" && unitCost.trim() !== "" ? unitCost.trim() : undefined,
        stock_update_date: stockUpdateDate,
        request_id: requestId,
        reason: reason.trim(),
      });
    }
  }

  return (
    <Modal title={isAdmin ? "Stock update / adjustment" : "Stock adjustment request"} onClose={onClose}
      sub={isAdmin ? "As Admin, this change is applied immediately and recorded in the ledger and audit log."
        : "Your change is sent to the Admin and applied only after the Admin approves it."}
      footer={<><button className="btn" onClick={onClose}>Cancel</button>
        <button className="btn btn-primary" disabled={!canSubmit} onClick={send}>
          {isAdmin ? "Apply change" : "Send for approval"}</button></>}>
      <div className="flex flex-col gap-3">
        <Field label="Medicine">
          <select className="input" value={medicineId} onChange={(e) => setMedicineId(Number(e.target.value))}>
            {medicines.map((m) => (
              <option key={m.id} value={m.id}>
                {m.name} (stock {m.stock}, rate {Number(m.rate) > 0 ? money(m.rate) : "not set"})
              </option>
            ))}
          </select>
        </Field>

        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Update type">
            <select className="input" value={kind} onChange={(e) => setKind(e.target.value as Kind)}>
              {(["add", "remove", "set_count", "set_rate"] as Kind[]).map((k) => <option key={k} value={k}>{KIND_LABELS[k]}</option>)}
            </select>
          </Field>
          {kind === "set_rate"
            ? <Field label="New selling rate (₹)"><input className="input" type="number" step="0.01" min="0.01" value={rate} onChange={(e) => setRate(e.target.value)} /></Field>
            : <Field label={kind === "set_count" ? "Counted quantity" : "Quantity"}><input className="input" type="number" step={1} min={kind === "set_count" ? 0 : 1} value={quantity} onChange={(e) => setQuantity(e.target.value)} /></Field>}
        </div>

        <div className="grid gap-3 sm:grid-cols-2">
          <Field
            label={isStockChange ? "Stock Update Date *" : "Effective Date"}
            hint={isStockChange ? "Select the actual date the stock was received or adjusted." : "Optional; defaults to today for rate changes."}
          >
            <input
              className={`input ${missingDate ? "border-amber-400" : ""}`}
              type="date"
              required={isStockChange}
              value={stockUpdateDate}
              onChange={(e) => setStockUpdateDate(e.target.value)}
            />
          </Field>
          {kind === "add" && (
            <Field label="Purchase rate / unit (₹)" hint="Optional — included in Purchase Report totals.">
              <input
                className="input"
                type="number"
                step="0.01"
                min="0"
                placeholder="e.g. 12.50"
                value={unitCost}
                onChange={(e) => setUnitCost(e.target.value)}
              />
            </Field>
          )}
        </div>

        {selectedMed && isStockChange && projectedStock !== null && (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-line bg-slate-50 px-3.5 py-2.5 text-[12.5px]">
            <span className="text-muted">Balance preview</span>
            <span className="font-semibold text-ink tnum">
              <span className={selectedMed.stock <= 0 ? "text-danger" : ""}>{selectedMed.stock}</span>
              {" → "}
              <span className={projectedStock < 0 ? "text-danger" : projectedStock === 0 ? "text-warn" : "text-good"}>{projectedStock}</span>
              {" "}{selectedMed.unit}
              {kind === "add" && projectedStock - selectedMed.stock > 0 && (
                <span className="ml-2 text-xs font-medium text-good">(+{projectedStock - selectedMed.stock} purchase)</span>
              )}
              {kind === "remove" && (
                <span className="ml-2 text-xs font-medium text-danger">(−{Math.max(0, Math.floor(qtyNum || 0))} adjustment)</span>
              )}
              {kind === "set_count" && (
                <span className="ml-2 text-xs font-medium text-muted">
                  ({projectedStock - selectedMed.stock >= 0 ? "+" : ""}{projectedStock - selectedMed.stock} count correction)
                </span>
              )}
            </span>
          </div>
        )}

        <Field label="Reason / reference *">
          <input className="input" value={reason} maxLength={200} onChange={(e) => setReason(e.target.value)} placeholder="Purchase invoice no., expiry, damage, count sheet…" />
        </Field>

        {kind === "add" && (
          <p className="text-[11.5px] text-muted">
            Recorded as a <b>Purchase / Receipt</b> — appears in both the Purchase Report and Stock Ledger.
          </p>
        )}
        {(kind === "remove" || kind === "set_count") && (
          <p className="text-[11.5px] text-muted">
            Recorded as an <b>Adjustment</b> — tracked in the Stock Ledger and excluded from Purchase Reports.
          </p>
        )}
      </div>
    </Modal>
  );
}
