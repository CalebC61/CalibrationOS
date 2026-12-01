import { useEffect, useState } from "react";
import { api } from "../lib/api";
import OwnerPage, { OwnerTitle } from "../components/OwnerPage";
import ListPager, { asPage } from "../components/ListPager";

const PAGE_SIZE = 50;

function phoenixStamp(iso) {
  if (!iso) return "";
  return new Date(iso).toLocaleString("en-US", {
    timeZone: "America/Phoenix",
    weekday: "short",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

function heldEmailDocument(body) {
  const message = body || "";
  return (
    "<!DOCTYPE html><html><head><meta charset=\"utf-8\">"
    + "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'\">"
    + "<style>html,body{margin:0;background:#2A2E37;}</style>"
    + `</head><body>${message}</body></html>`
  );
}

export default function EmailPreview({ bare = false }) {
  const [rows, setRows] = useState([]);
  const [meta, setMeta] = useState({ total: 0, page: 1, pageSize: PAGE_SIZE });
  const [page, setPage] = useState(1);
  const [error, setError] = useState("");
  const [openId, setOpenId] = useState("");

  useEffect(() => {
    api.get("/email-outbox", { params: { page, page_size: PAGE_SIZE } })
      .then(response => {
        const parsed = asPage(response.data, "emails");
        if (!parsed) {
          setRows([]);
          setError("Couldn't load the email preview.");
          return;
        }
        setRows(parsed.items);
        setMeta(parsed);
        setError("");
      })
      .catch(() => setError("Couldn't load the email preview."));
  }, [page]);

  return (
    <OwnerPage bare={bare}>
      <div style={{ maxWidth: 760 }}>
        <OwnerTitle bare={bare} style={{ marginBottom: 8 }}>Email preview</OwnerTitle>
        <p className="muted" style={{ marginTop: 0, marginBottom: 20, maxWidth: "62ch" }}>
          These messages were not sent. Shop and customer mail stays here while
          shop emails are off for testing. Nothing on this page sends mail.
        </p>
        {error && <div role="alert" style={{ color: "var(--red)", marginBottom: 16 }}>{error}</div>}
        {rows.length === 0 && !error && (
          <div className="surface" style={{ padding: 24 }} data-testid="email-preview-empty">
            No held emails yet.
          </div>
        )}
        <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          {rows.map(row => {
            const open = openId === row.id;
            return (
              <article key={row.id} className="surface" style={{ padding: 16 }} data-testid={`email-preview-${row.id}`}>
                <div style={{ display: "flex", justifyContent: "space-between", gap: 12, flexWrap: "wrap" }}>
                  <div>
                    <div style={{ fontWeight: 600 }}>{row.subject}</div>
                    <div className="muted" style={{ fontSize: 13, marginTop: 4 }}>
                      To {row.to} · {phoenixStamp(row.created_at)} Phoenix
                    </div>
                  </div>
                  <button type="button" className="btn btn-ghost" onClick={() => setOpenId(open ? "" : row.id)}
                    data-testid={`email-preview-toggle-${row.id}`}>
                    {open ? "Hide" : "Read"}
                  </button>
                </div>
                {open && (
                  <iframe
                    title={`Held email to ${row.to || "recipient"}`}
                    // No sandbox tokens: the message cannot run script or reach this page.
                    sandbox=""
                    srcDoc={heldEmailDocument(row.body)}
                    referrerPolicy="no-referrer"
                    data-testid={`email-preview-body-${row.id}`}
                    style={{
                      marginTop: 12,
                      width: "100%",
                      height: 600,
                      border: 0,
                      borderRadius: 12,
                      background: "#2A2E37",
                      display: "block",
                    }}
                  />
                )}
              </article>
            );
          })}
        </div>
        <ListPager page={meta.page} total={meta.total} pageSize={meta.pageSize}
          onPage={setPage} testId="email-preview-pager" />
      </div>
    </OwnerPage>
  );
}
