import { useEffect, useState, useCallback, useRef } from "react";
import { useNavigate } from "react-router-dom";
import { api, formatTime, getStoredAuth, setStoredAuth, phoenixTodayStr, isPhoenixToday, isOnDayBoard, jobStatusLabel } from "../lib/api";
import { getConnectivity, noteFetchError, noteFetchSuccess, subscribeConnectivity } from "../lib/connectivity";
import { nextPollDelay } from "../lib/pollDelay";
import { fresherJob, jobLooksPaid, mergeJobList } from "../lib/jobState";
import { useRefreshOnShow } from "../lib/refreshOnShow";
import JobEditModal from "../components/JobEditModal";
import WarrantyBadge from "../components/WarrantyBadge";
import OfflineBanner from "../components/OfflineBanner";

const CAL_TYPES = [
  ["static", "Static"],
  ["dynamic", "Dynamic"],
  ["dual", "Dual"],
  ["triple", "Triple / Subaru"],
  ["tesla", "Tesla"],
];

function isPdfDoc(doc) {
  if (!doc) return false;
  const name = (doc.file_name || "").toLowerCase();
  const type = (doc.content_type || "").toLowerCase();
  return name.endsWith(".pdf") || type.includes("pdf");
}

function fieldJobFromSearch() {
  if (typeof window === "undefined") return "";
  const value = new URLSearchParams(window.location.search).get("job") || "";
  return /^[\w-]+$/.test(value) ? value : "";
}

/** Mobile-optimized PWA technician field view. Works on phone or desktop. */
export default function Field() {
  const nav = useNavigate();
  const auth = getStoredAuth();
  const [jobs, setJobs] = useState([]);
  const [active, setActive] = useState(null);
  const [completing, setCompleting] = useState(false);
  const [result, setResult] = useState("pass");
  const [notes, setNotes] = useState("");
  const [docName, setDocName] = useState("");
  const [loading, setLoading] = useState(true);
  const [editing, setEditing] = useState(false);
  const [authExpired, setAuthExpired] = useState(false);
  const [link, setLink] = useState(getConnectivity);
  useEffect(() => subscribeConnectivity(setLink), []);

  const loadGen = useRef(0);
  const load = useCallback(async () => {
    const gen = ++loadGen.current;
    let expired = false;
    try {
      const j = await api.get(`/jobs?date_str=${phoenixTodayStr()}`);
      if (gen !== loadGen.current) return true;
      noteFetchSuccess(j);
      setAuthExpired(false);
      const visible = (j.data || []).filter(isOnDayBoard);
      const pin = fieldJobFromSearch();
      setJobs(current => {
        const merged = mergeJobList(current, visible);
        if (!pin || merged.some(item => item.id === pin)) return merged;
        const kept = (current || []).find(item => item.id === pin);
        return kept ? [...merged, kept] : merged;
      });
      return true;
    } catch (error) {
      if (gen !== loadGen.current) return false;
      noteFetchError(error);
      if (error?.response?.status === 401) {
        expired = true;
        setAuthExpired(true);
        return "auth";
      }
      return false;
    } finally {
      if (gen === loadGen.current && !expired) setLoading(false);
    }
  }, []);
  useEffect(() => {
    let cancelled = false;
    let timer = null;
    let failures = 0;
    let lastOk = true;
    const hidden = () => typeof document !== "undefined" && document.visibilityState === "hidden";
    const arm = () => {
      if (timer) clearTimeout(timer);
      timer = setTimeout(tick, nextPollDelay({ ok: lastOk, failures, hidden: hidden() }));
    };
    async function tick() {
      const result = await load();
      if (cancelled || result === "auth") return;
      lastOk = result === true;
      failures = lastOk ? 0 : failures + 1;
      arm();
    }
    function onVisibility() {
      if (!cancelled) arm();
    }
    tick();
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [load]);
  useRefreshOnShow(load);

  const openedPin = useRef("");
  useEffect(() => {
    const pin = fieldJobFromSearch();
    if (!pin || openedPin.current === pin) return undefined;
    if (jobs.some(item => item.id === pin)) {
      openedPin.current = pin;
      setActive(pin);
      return undefined;
    }
    let cancel = false;
    api.get(`/jobs/${pin}`).then(({ data }) => {
      if (cancel || !data?.id || !isOnDayBoard(data)) return;
      openedPin.current = pin;
      setJobs(current => current.some(item => item.id === data.id) ? current : [...current, data]);
      setActive(data.id);
    }).catch((error) => noteFetchError(error));
    return () => { cancel = true; };
  }, [jobs]);

  function showJob(job) {
    if (!job?.id) return;
    loadGen.current += 1;
    setJobs(current => current.map(item => item.id === job.id ? fresherJob(item, job) : item));
  }

  function logout() { setStoredAuth(null); nav("/login"); }

  const [uploadedDoc, setUploadedDoc] = useState(null);
  const [uploading, setUploading] = useState(false);
  const [tripReason, setTripReason] = useState("bad_install");
  const [confirmTrip, setConfirmTrip] = useState(false);
  const [tripBusy, setTripBusy] = useState(false);
  const [calType, setCalType] = useState("");
  const [popChoice, setPopChoice] = useState("");
  const [popAmount, setPopAmount] = useState("");
  const [retrying, setRetrying] = useState(false);
  const jobsRef = useRef(jobs);
  jobsRef.current = jobs;

  useEffect(() => {
    if (!active) return undefined;
    setResult("pass");
    setNotes("");
    setConfirmTrip(false);
    const current = jobsRef.current.find(item => item.id === active);
    setCalType(current?.calibration_type || "");
    setPopChoice("");
    setPopAmount("");
    setUploadedDoc(null);
    let cancel = false;
    api.get(`/jobs/${active}/documents`).then(({ data }) => {
      if (cancel) return;
      const pdf = [...(data || [])].reverse().find(isPdfDoc);
      if (pdf) setUploadedDoc(pdf);
    }).catch((error) => noteFetchError(error));
    return () => { cancel = true; };
  }, [active]);

  async function uploadDoc(jobId, file) {
    setUploading(true);
    try {
      const form = new FormData();
      form.append("file", file);
      const { data } = await api.post(`/jobs/${jobId}/upload-document`, form, {
        headers: { "Content-Type": "multipart/form-data" },
      });
      setUploadedDoc(data);
    } catch (e) {
      alert(e.response?.data?.detail || "Upload failed");
    } finally { setUploading(false); }
  }

  async function setStatus(jobId, status) {
    try {
      await api.post(`/jobs/${jobId}/status`, { status });
      load();
    } catch (e) {
      alert(e.response?.data?.detail || "Could not update this job.");
    }
  }
  async function complete(jobId) {
    setCompleting(true);
    try {
      const { data } = await api.post(`/jobs/${jobId}/complete`, {
        result,
        notes: notes || null,
        calibration_type: calType,
        pop: popChoice === "none" ? "none" : String(popAmount).trim(),
      });
      showJob(data?.job);
      await load();
    } catch (e) {
      alert(e.response?.data?.detail || "Could not complete the job.");
    } finally { setCompleting(false); }
  }

  async function retryXero(jobId) {
    setRetrying(true);
    try {
      const { data } = await api.post(`/jobs/${jobId}/retry-xero-draft`);
      showJob(data?.job);
      await load();
    } catch (e) {
      alert(e.response?.data?.detail || "Could not retry the Xero draft.");
    } finally { setRetrying(false); }
  }

  if (active) {
    const j = jobs.find(x => x.id === active);
    if (!j) { setActive(null); return null; }
    return (
      <Phone>
        <Header name={auth?.name} onLogout={logout} back={() => setActive(null)} />
        <div className="surface page-fade" style={{ padding: 18, margin: 12 }} data-testid="job-detail">
          <div className="muted" style={{ fontSize: 12 }}>{formatTime(j.scheduled_start)}</div>
          <div className="h2" style={{ marginTop: 4 }}>{j.shop_name}</div>
          {auth?.role === "owner" && (
            <button className="btn btn-ghost" style={{ marginTop: 12, width: "100%" }}
              onClick={() => setEditing(true)} data-testid="job-edit">Edit</button>
          )}
          <div className="muted" style={{ fontSize: 14, marginTop: 4 }}>
            {j.vehicle_year} {j.vehicle_make} {j.vehicle_model}
          </div>
          <a className="btn btn-ghost" style={{ marginTop: 12, width: "100%" }}
            href={`https://maps.google.com/?q=${encodeURIComponent(j.job_address)}`} target="_blank" rel="noreferrer">
            📍 {j.job_address}
          </a>
          {j.notification_phone && <a className="btn btn-ghost" style={{ marginTop: 8, width: "100%" }} href={`tel:${j.notification_phone}`}>📞 Call shop</a>}
          <div style={{ marginTop: 16, fontSize: 14, padding: 10, background: "var(--bg-elevated)", borderRadius: 8 }}>
            {(j.customer_first_name || j.customer_last_name) && (
              <div><b>Customer:</b> {[j.customer_first_name, j.customer_last_name].filter(Boolean).join(" ")}</div>
            )}
            <div><b>Service:</b> {j.calibration_label}</div>
            <div><b>Price:</b> ${j.price.toFixed(2)}</div>
            <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
              <b>Status:</b> <span className={`badge badge-${j.status}`}>{jobStatusLabel(j.status)}</span>
            </div>
            {j.status !== "complete" && <WarrantyBadge job={j} />}
            {j.warranty_skip_reason && (
              <div style={{ marginTop: 8 }} data-testid={`warranty-reason-${j.id}`}>{j.warranty_skip_reason}</div>
            )}
            {j.notes && (
              <div style={{ marginTop: 8, whiteSpace: "pre-wrap" }} data-testid="job-booking-notes">
                <b>Booking notes:</b> {j.notes}
              </div>
            )}
          </div>

          {auth?.role !== "owner" && j.status !== "complete" && (
            <p className="muted" style={{ marginTop: 16 }}>Only Caleb can change this job.</p>
          )}
          {auth?.role === "owner" && j.status === "booked" && (
            isPhoenixToday(j.scheduled_start) ? (
              <button className="btn btn-primary" style={{ width: "100%", marginTop: 16, padding: 14 }}
                onClick={() => setStatus(j.id, "driving")} data-testid="action-start-driving">Start Driving</button>
            ) : (
              <p className="muted" style={{ marginTop: 16, fontSize: 14 }} data-testid="action-travel-wait">Available on the day of the job</p>
            )
          )}
          {auth?.role === "owner" && j.status === "driving" && (
            isPhoenixToday(j.scheduled_start) ? (
              <button className="btn btn-primary" style={{ width: "100%", marginTop: 16, padding: 14 }}
                onClick={() => setStatus(j.id, "on_site")} data-testid="action-arrived">I&apos;ve Arrived</button>
            ) : (
              <p className="muted" style={{ marginTop: 16, fontSize: 14 }} data-testid="action-travel-wait">Available on the day of the job</p>
            )
          )}
          {auth?.role === "owner" && j.status === "on_site" && (
            <div style={{ marginTop: 16 }}>
              <div className="label">Result *</div>
              <div style={{ display: "flex", gap: 8 }}>
                <button className={"btn " + (result === "pass" ? "btn-primary" : "btn-ghost")} onClick={() => setResult("pass")}
                  style={{ flex: 1 }} data-testid="result-pass">PASS</button>
                <button className={"btn " + (result === "fail" ? "btn-primary" : "btn-ghost")} onClick={() => setResult("fail")}
                  style={{ flex: 1 }} data-testid="result-fail">FAIL</button>
              </div>
              <div style={{ marginTop: 14 }}>
                <div className="label">Notes (optional)</div>
                <textarea className="input" rows={3} value={notes} onChange={e => setNotes(e.target.value)} data-testid="field-notes" />
              </div>
              <div style={{ marginTop: 14 }}>
                <div className="label">Calibration type *</div>
                <select className="input" value={calType} onChange={e => setCalType(e.target.value)} data-testid="field-cal-type">
                  <option value="">Choose</option>
                  {CAL_TYPES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                </select>
              </div>
              <div style={{ marginTop: 14 }}>
                <div className="label">POP approved by insurance *</div>
                <div style={{ display: "flex", gap: 8 }}>
                  <button type="button" className={"btn " + (popChoice === "none" ? "btn-primary" : "btn-ghost")}
                    style={{ flex: 1 }} onClick={() => setPopChoice("none")} data-testid="field-pop-none">None</button>
                  <button type="button" className={"btn " + (popChoice === "amount" ? "btn-primary" : "btn-ghost")}
                    style={{ flex: 1 }} onClick={() => setPopChoice("amount")} data-testid="field-pop-amount">Dollar amount</button>
                </div>
                {popChoice === "amount" && (
                  <input className="input" style={{ marginTop: 8 }} inputMode="decimal" value={popAmount}
                    placeholder="450.00" onChange={e => setPopAmount(e.target.value)} data-testid="field-pop-value" />
                )}
              </div>
              <div style={{ marginTop: 14 }}>
                <div className="label">Signed post-scan PDF *</div>
                <ScanPicker uploadedDoc={uploadedDoc} uploading={uploading}
                  onFile={file => uploadDoc(j.id, file)} onReplace={() => setUploadedDoc(null)} />
                <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>
                  {j.warranty_eligible
                    ? "This redo is free. Completing it does not file a Xero draft or charge the card."
                    : "This PDF is attached to the Xero draft when that draft is filed."}
                </div>
              </div>
              {!canFileDraft(uploadedDoc, calType, popChoice, popAmount) && (
                <div className="muted" style={{ fontSize: 13, marginTop: 12 }}>
                  Add the signed post-scan PDF, the calibration type, and POP (or None) before completing.
                </div>
              )}
              <button className="btn btn-primary" style={{ width: "100%", marginTop: 16, padding: 14 }}
                disabled={completing || !canFileDraft(uploadedDoc, calType, popChoice, popAmount)}
                onClick={() => complete(j.id)} data-testid="action-complete">
                {completing ? "Submitting…" : "Complete job"}
              </button>
            </div>
          )}
          {auth?.role === "owner" && !j.warranty_eligible && !j.invoice_id && !j.charged_at && j.payment_status !== "paid"
            && j.status !== "cancelled" && j.status !== "declined" && (
            <div style={{ marginTop: 16, display: "flex", flexDirection: "column", gap: 8 }}>
              <button className="btn btn-ghost" type="button" style={{ width: "100%", padding: 12 }}
                onClick={async () => {
                  try {
                    await api.post(`/jobs/${j.id}/outside-service-area`, { enabled: !j.outside_service_area });
                    load();
                  } catch (err) {
                    alert(err.response?.data?.detail || "Could not update the trip fee.");
                  }
                }}
                data-testid="field-outside">
                {j.outside_service_area ? "Remove outside-area $30" : "Outside service area, +$30"}
              </button>
              <select className="input" value={tripReason} onChange={e => setTripReason(e.target.value)}
                data-testid="field-trip-reason">
                <option value="bad_install">Bad install</option>
                <option value="customer_vehicle">Customer or vehicle</option>
              </select>
              {confirmTrip ? (
                <div data-testid="field-trip-confirm">
                  <p style={{ margin: "0 0 10px", fontSize: 14, lineHeight: 1.45 }}>
                    This completes the job and bills the shop $30.
                  </p>
                  <div style={{ display: "flex", gap: 8 }}>
                  <button className="btn btn-ghost" type="button" style={{ flex: 1, padding: 12 }}
                    disabled={tripBusy} onClick={() => setConfirmTrip(false)} data-testid="field-trip-cancel">
                    Cancel
                  </button>
                  <button className="btn btn-primary" type="button" style={{ flex: 1, padding: 12 }}
                    disabled={tripBusy}
                    onClick={async () => {
                      setTripBusy(true);
                      try {
                        await api.post(`/jobs/${j.id}/trip-fee`, { reason: tripReason });
                        setConfirmTrip(false);
                        load();
                      } catch (err) {
                        alert(err.response?.data?.detail || "Could not charge the trip fee.");
                      } finally {
                        setTripBusy(false);
                      }
                    }}
                    data-testid="field-trip-confirm-yes">
                    {tripBusy ? "Charging…" : "Charge $30"}
                  </button>
                  </div>
                </div>
              ) : (
                <button className="btn btn-ghost" type="button" style={{ width: "100%", padding: 12 }}
                  onClick={() => setConfirmTrip(true)}
                  data-testid="field-trip-fee">
                  Couldn&apos;t calibrate, charge $30 trip fee
                </button>
              )}
            </div>
          )}
          {j.status === "complete" && (
            <XeroOutcome job={j} uploadedDoc={uploadedDoc} uploading={uploading} retrying={retrying}
              onFile={file => uploadDoc(j.id, file)} onReplace={() => setUploadedDoc(null)}
              onRetry={() => retryXero(j.id)} />
          )}
        </div>
        <JobEditModal open={editing} job={j} onClose={() => setEditing(false)} onDone={load} />
      </Phone>
    );
  }

  return (
    <Phone>
      <Header name={auth?.name} onLogout={logout} />
      <div style={{ padding: 12 }}>
        <div className="muted" style={{ fontSize: 12, letterSpacing: "0.12em", textTransform: "uppercase", marginBottom: 4 }}>Today</div>
        <h1 className="h1" style={{ marginBottom: 12, fontSize: 28 }}>
          {new Date().toLocaleDateString("en-US", { weekday: "long", month: "long", day: "numeric", timeZone: "America/Phoenix" })}
        </h1>
        {loading && <div className="muted">Loading…</div>}

        {!loading && !authExpired && !link.offline && jobs.filter(j => isPhoenixToday(j.scheduled_start)).length === 0 && (
          <div className="surface muted" style={{ padding: 24, textAlign: "center" }}>No jobs today.</div>
        )}
        <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
          {jobs.filter(j => isPhoenixToday(j.scheduled_start)).map((j, idx) => (
            <button key={j.id} className="card-job" style={{ textAlign: "left", width: "100%", cursor: "pointer", background: "var(--bg-surface)" }}
              onClick={() => setActive(j.id)} data-testid={`field-job-${j.id}`}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <div className="font-mono" style={{ fontSize: 12, padding: "2px 8px", background: "var(--bg-elevated)", borderRadius: 6 }}>
                  #{idx + 1}
                </div>
                <div className="font-display" style={{ fontSize: 18, fontWeight: 700 }}>{formatTime(j.scheduled_start)}</div>
              </div>
              <div className="h3" style={{ marginTop: 6 }}>{j.shop_name}</div>
              <div className="muted" style={{ fontSize: 13 }}>{j.vehicle_year} {j.vehicle_make} {j.vehicle_model}</div>
              <WarrantyBadge job={j} />
              <div style={{ marginTop: 8 }}><span className={`badge badge-${j.status}`}>{jobStatusLabel(j.status)}</span></div>
            </button>
          ))}
        </div>
      </div>
    </Phone>
  );
}

function canFileDraft(doc, calType, popChoice, popAmount) {
  const amount = Number(String(popAmount || "").replace(/[$,]/g, ""));
  const popReady = popChoice === "none" || (popChoice === "amount" && amount > 0);
  return Boolean(isPdfDoc(doc) && calType && popReady);
}

function ScanPicker({ uploadedDoc, uploading, onFile, onReplace }) {
  if (!uploadedDoc) {
    return (
      <label className="btn btn-ghost" style={{ width: "100%", padding: 14, cursor: "pointer", justifyContent: "center" }}>
        {uploading ? "Uploading…" : "Upload PDF"}
        <input type="file" accept="application/pdf" style={{ display: "none" }} disabled={uploading}
          onChange={(e) => { if (e.target.files[0]) onFile(e.target.files[0]); }}
          data-testid="doc-upload" />
      </label>
    );
  }
  const size = uploadedDoc.size_bytes ? `${(uploadedDoc.size_bytes / 1024).toFixed(1)} KB` : "PDF";
  return (
    <div className="elevated" style={{ padding: 12 }} data-testid="doc-uploaded">
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
        <div>
          <div style={{ fontSize: 13, fontWeight: 600 }}>{uploadedDoc.file_name}</div>
          <div className="muted" style={{ fontSize: 12 }}>{size}</div>
        </div>
        {onReplace && (
          <button className="btn btn-ghost" style={{ padding: "4px 10px", fontSize: 12 }}
            onClick={onReplace} data-testid="doc-remove">Replace</button>
        )}
      </div>
    </div>
  );
}

function formatDueDate(value) {
  if (!value) return "";
  const match = String(value).match(/^(\d{4})-(\d{2})-(\d{2})/);
  if (!match) {
    const parsed = new Date(value);
    if (Number.isNaN(parsed.getTime())) return "";
    return parsed.toLocaleDateString("en-US", {
      month: "short", day: "numeric", year: "numeric", timeZone: "America/Phoenix",
    });
  }
  const noon = new Date(Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3]), 12));
  return noon.toLocaleDateString("en-US", {
    month: "short", day: "numeric", year: "numeric", timeZone: "UTC",
  });
}

function dueDateLabel(job) {
  if (job.invoice_due_at || job.due_at) return formatDueDate(job.invoice_due_at || job.due_at);
  if (!job.actual_completion) return "";
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/Phoenix", year: "numeric", month: "2-digit", day: "2-digit",
  }).formatToParts(new Date(job.actual_completion));
  const get = (type) => parts.find((part) => part.type === type).value;
  const due = new Date(Date.UTC(Number(get("year")), Number(get("month")) - 1, Number(get("day"))));
  due.setUTCDate(due.getUTCDate() + 7);
  return formatDueDate(due.toISOString().slice(0, 10));
}

function paymentSummary(job) {
  if (!job || job.warranty_eligible) return "";
  const paid = jobLooksPaid(job);
  if (paid) {
    const amount = job.charged_amount != null && job.charged_amount !== ""
      ? Number(job.charged_amount)
      : Number(job.price || 0) + Number(job.late_fee || 0);
    const shown = Number.isFinite(amount) ? amount.toFixed(2) : "0.00";
    return `Paid $${shown}`;
  }
  if (job.payment_status === "payment_failed") return "Charge failed";
  const invoiced = job.invoice_id || job.payment_mode === "invoice_hold" || job.invoice_status === "open";
  if (!invoiced) return "";
  const due = dueDateLabel(job);
  return due ? `Invoiced, due ${due}` : "Invoiced";
}

function PaymentLine({ job }) {
  const line = paymentSummary(job);
  if (!line) return null;
  const paid = line.startsWith("Paid");
  if (paid) {
    return (
      <div style={{ marginTop: 10 }} data-testid="payment-status-line">
        <span className="paid-flag">{line}</span>
      </div>
    );
  }
  return <div style={{ marginTop: 8, fontSize: 14 }} data-testid="payment-status-line">{line}</div>;
}

function XeroOutcome({ job, uploadedDoc, uploading, retrying, onFile, onReplace, onRetry }) {
  const draft = job.xero_draft_status === "draft" && (job.xero_invoice_number || job.xero_invoice_id);
  const number = job.xero_invoice_number || job.xero_invoice_id;
  if (job.xero_draft_status === "skipped" || job.warranty_eligible) {
    return (
      <div style={{ marginTop: 16, padding: 14 }} data-testid="job-complete-confirmation">
        <div className="h3">Job complete</div>
        <WarrantyBadge job={job} />
        <PaymentLine job={job} />
        <div style={{ marginTop: 8, fontSize: 14 }} data-testid="xero-draft-status">
          {job.xero_skipped_reason || job.warranty_skip_reason || "Warranty redo (free). No Xero draft was filed."}
        </div>
      </div>
    );
  }
  return (
    <div style={{ marginTop: 16, padding: 14 }} data-testid="job-complete-confirmation">
      <div className="h3">Job complete</div>
      <WarrantyBadge job={job} />
      <PaymentLine job={job} />
      {draft ? (
        <div style={{ marginTop: 8, fontSize: 14 }} data-testid="xero-draft-status">
          Draft {number} created. It is waiting in Xero for review.
          {job.xero_invoice_url && (
            <div style={{ marginTop: 8 }}>
              <a href={job.xero_invoice_url} target="_blank" rel="noreferrer" style={{ color: "var(--accent-ink)" }}>
                Open the draft
              </a>
            </div>
          )}
        </div>
      ) : (
        <div style={{ marginTop: 8, fontSize: 14 }} data-testid="xero-draft-status">
          <div>The Xero draft needs attention.</div>
          <div className="muted" style={{ marginTop: 6 }}>{job.xero_attention_reason || "It was not filed."}</div>
          <div style={{ marginTop: 12 }}>
            <ScanPicker uploadedDoc={isPdfDoc(uploadedDoc) ? uploadedDoc : null} uploading={uploading}
              onFile={onFile} onReplace={onReplace} />
          </div>
          <button className="btn btn-primary" type="button" style={{ width: "100%", marginTop: 12 }}
            disabled={retrying} onClick={onRetry} data-testid="retry-xero-draft">
            {retrying ? "Retrying…" : "Retry Xero draft"}
          </button>
        </div>
      )}
    </div>
  );
}

function Phone({ children }) {
  return (
    <div style={{ minHeight: "100vh", background: "var(--bg-primary)", maxWidth: 480, margin: "0 auto" }}>
      {children}
    </div>
  );
}

function Header({ name, onLogout, back }) {
  return (
    <header style={{
      borderBottom: "1px solid var(--border)", position: "sticky", top: 0, background: "var(--bg-primary)", zIndex: 10,
    }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", padding: "12px 14px" }}>
        {back ? (
          <button className="btn btn-ghost" onClick={back} data-testid="field-back">← Back</button>
        ) : (
          <span className="brand-mark" style={{ fontSize: 18 }}>
            <span className="brand-word">CAL</span>
            <span className="brand-suffix">OS</span>
          </span>
        )}
        <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
          <span className="muted" style={{ fontSize: 12 }}>{name}</span>
          <button className="btn btn-ghost" onClick={onLogout} data-testid="field-logout">Out</button>
        </div>
      </div>
      <OfflineBanner />
    </header>
  );
}
