import { useCallback, useEffect, useState } from "react";
import { api } from "../lib/api";
import { noteFetchError, noteFetchSuccess } from "../lib/connectivity";
import { useRefreshOnShow } from "../lib/refreshOnShow";
import { useGuardedLoad } from "../lib/retryLoad";
import OwnerPage, { OwnerTitle } from "../components/OwnerPage";

export default function Invoices({ bare = false }) {
  const [invs, setInvs] = useState([]);
  const [fees, setFees] = useState([]);
  const [loaded, setLoaded] = useState(false);
  const loadInvoices = useCallback(async () => {
    const response = await api.get("/invoices");
    setInvs(response.data);
    setLoaded(true);
    noteFetchSuccess(response);
  }, []);
  const loadFees = useCallback(() => api.get("/billing/late-fees").then(r => {
    setFees(r.data.events || []);
    noteFetchSuccess(r);
  }).catch((error) => noteFetchError(error)), []);
  const load = useCallback(() => Promise.all([loadInvoices(), loadFees()]), [loadInvoices, loadFees]);
  useGuardedLoad(loadInvoices, [loadInvoices]);
  useEffect(() => { loadFees(); }, [loadFees]);
  useRefreshOnShow(load);
  return (
    <OwnerPage bare={bare}>
      <OwnerTitle bare={bare} style={{ marginBottom: 8 }}>Invoices</OwnerTitle>
      <div className="muted" style={{ marginBottom: 20, fontSize: 14 }}>
        Each completed job gets one invoice, emailed to the shop as proof of purchase when shop mail is on. Completing a job also files one Xero draft for review. That draft stays a draft until someone sends it in Xero. A $25 late fee is added once to an unpaid invoice-mode job after 7 days.
      </div>
      {fees.length > 0 && (
        <div className="surface" style={{ padding: 16, marginBottom: 16 }} data-testid="late-fees">
          <div className="h3" style={{ marginBottom: 8 }}>Late fees</div>
          {fees.map(fee => (
            <div key={fee.id} style={{ padding: "8px 0", borderTop: "1px solid var(--border)" }}>
              ${fee.amount} · {fee.shop_name || fee.shop_id} · {new Date(fee.applied_at).toLocaleString()}
              <div className="muted" style={{ fontSize: 12 }}>{fee.reason}</div>
            </div>
          ))}
        </div>
      )}
      <div className="surface" style={{ overflow: "hidden" }}>
        <table style={{ width: "100%", borderCollapse: "collapse" }}>
          <thead><tr style={{ background: "var(--bg-elevated)", textAlign: "left" }}>
            <Th>Invoice ID</Th><Th>Shop</Th><Th>Status</Th><Th>Total</Th><Th>Due</Th><Th>Created</Th>
          </tr></thead>
          <tbody>
            {invs.map(i => (
              <tr key={i.invoice_id} style={{ borderTop: "1px solid var(--border)" }} data-testid={`invoice-${i.invoice_id}`}>
                <Td className="font-mono">
                  {i.invoice_url ? (
                    <a href={i.invoice_url} target="_blank" rel="noreferrer" style={{ color: "var(--accent-ink)" }}>{i.invoice_id}</a>
                  ) : i.invoice_id}
                </Td>
                <Td>{i.contact_name}</Td>
                <Td><span className={`badge ${String(i.status || "").toLowerCase() === "paid" ? "badge-complete" : "badge-draft"}`}>{invoiceStatusLabel(i.status)}</span></Td>
                <Td className="font-mono">${i.total.toFixed(2)}</Td>
                <Td>{formatDue(i.due_at)}</Td>
                <Td>{new Date(i.created_at).toLocaleString()}</Td>
              </tr>
            ))}
            {loaded && invs.length === 0 && <tr><Td colSpan="6" style={{ textAlign: "center", padding: 28 }} className="muted">No invoices yet — complete a job to generate one.</Td></tr>}
          </tbody>
        </table>
      </div>
    </OwnerPage>
  );
}
function invoiceStatusLabel(status) {
  const value = String(status || "");
  const lower = value.toLowerCase();
  if (lower === "paid") return "Paid";
  if (lower === "open") return "Open";
  return value;
}

function formatDue(value) {
  if (!value) return "—";
  const match = String(value).match(/^(\d{4})-(\d{2})-(\d{2})/);
  if (!match) {
    const parsed = new Date(value);
    if (Number.isNaN(parsed.getTime())) return "—";
    return parsed.toLocaleDateString("en-US", {
      month: "short", day: "numeric", year: "numeric", timeZone: "America/Phoenix",
    });
  }
  const noon = new Date(Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3]), 12));
  return noon.toLocaleDateString("en-US", {
    month: "short", day: "numeric", year: "numeric", timeZone: "UTC",
  });
}

const Th = ({ children }) => <th style={{ padding: "10px 14px", fontSize: 11, textTransform: "uppercase", letterSpacing: "0.08em", color: "var(--text-muted)", fontWeight: 600 }}>{children}</th>;
const Td = ({ children, colSpan, style, className }) => <td colSpan={colSpan} className={className} style={{ padding: "12px 14px", fontSize: 14, ...(style || {}) }}>{children}</td>;
