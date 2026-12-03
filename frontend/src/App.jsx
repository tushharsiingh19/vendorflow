import { useState, useEffect } from "react";
import { Show, SignIn, UserButton, useAuth, useUser } from "@clerk/react";

const BASE = (import.meta.env.VITE_API_BASE_URL || "/api").replace(/\/$/, "");
const CLERK_KEY = import.meta.env.VITE_CLERK_PUBLISHABLE_KEY;
let tokenGetter = async () => null;     // set to Clerk's getToken once the user is signed in
const api = async (path, opts = {}) => {
  let r;
  try {
    const t = await tokenGetter();
    r = await fetch(BASE + path, { ...opts, headers: { ...(opts.headers || {}), ...(t ? { Authorization: `Bearer ${t}` } : {}) } });
  } catch { throw new Error("Cannot reach the server. Check your connection and try again."); }
  if (r.status === 401) throw new Error("Your session has expired. Please sign in again.");
  if (!r.ok) {
    let msg = r.statusText || "Request failed";
    try { const j = await r.json(); msg = typeof j.detail === "string" ? j.detail : Array.isArray(j.detail) ? j.detail.map(x => x.msg).join("; ") : msg; } catch { /* non-JSON error body */ }
    throw new Error(msg);
  }
  return r.json();
};
const FIELDS = [["company_name","Company name"],["contact_email","Contact email"],["registered_state","Registered state"],["pan","PAN"],["gstin","GSTIN"],
  ["bank_name","Bank name"],["account_holder","Account holder name"],["account_number","Account number"],["ifsc","IFSC"]];
const DOCS = [["incorporation","Certificate of Incorporation"],["pan_doc","PAN card"],["gst","GST certificate"],["bank","Cancelled cheque / bank proof"]];
const DOC_KEY = { incorporation: "incorporation", pan_doc: "pan", gst: "gst", bank: "bank" };
const DOC_LABEL = { incorporation: "Certificate of Incorporation", pan: "PAN card", gst: "GST certificate", bank: "Bank proof" };
const SAMPLE = { company_name:"ABC Pvt Ltd", contact_email:"accounts@abc.example", registered_state:"Karnataka", pan:"ABCDE1234F", gstin:"29ABCDE1234F1Z5",
  bank_name:"HDFC Bank", account_holder:"ABC Private Limited", account_number:"123456789012", ifsc:"HDFC0001234" };
const fmt = d => new Date(d).toLocaleString();
const Badge = ({ s }) => <span className={"badge " + s}>{s}</span>;

function SubmitForm({ initial = {}, resubmitId, existing = [], onDone }) {
  const [vals, setVals] = useState(Object.fromEntries(FIELDS.map(([k]) => [k, initial[k] || ""])));
  const [files, setFiles] = useState({});
  const [meta, setMeta] = useState({ states: [], max_upload_mb: 10 });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  useEffect(() => { api("/meta").then(setMeta).catch(e => setErr(e.message)); }, []);
  const pick = (k, f) => {
    if (f && f.size > meta.max_upload_mb * 1024 * 1024) { setErr(`${f.name} is larger than ${meta.max_upload_mb} MB.`); return; }
    setErr(""); setFiles({ ...files, [k]: f });
  };
  const submit = async e => {
    e.preventDefault(); setBusy(true); setErr("");
    const fd = new FormData();
    FIELDS.forEach(([k]) => fd.append(k, vals[k]));
    Object.entries(files).forEach(([k, f]) => f && fd.append(k, f));
    try {
      const sub = await api(resubmitId ? `/submissions/${resubmitId}/resubmit` : "/submissions", { method: "POST", body: fd });
      onDone(sub, resubmitId);
    } catch (x) { setErr(x.message); setBusy(false); }
  };
  return (
    <form onSubmit={submit}>
      <h2>Company, tax and bank details</h2>
      <div className="card grid">
        {FIELDS.map(([k, l]) => (
          <label key={k}>{l}
            {k === "registered_state"
              ? <select value={vals[k]} onChange={e => setVals({ ...vals, [k]: e.target.value })}><option value="">Select a state</option>{meta.states.map(s => <option key={s}>{s}</option>)}</select>
              : <input value={vals[k]} onChange={e => setVals({ ...vals, [k]: e.target.value })} readOnly={!!resubmitId && k === "contact_email"} maxLength={200} />}
          </label>
        ))}
      </div>
      {resubmitId && <p className="sub" style={{ marginTop: 8 }}>Masked values (****) stay unchanged unless you type a new value.</p>}
      <h2>Documents</h2>
      <div className="card grid">
        {DOCS.map(([k, l]) => (
          <label key={k}>{l}{existing.includes(DOC_KEY[k]) && " (on file; upload to replace)"}
            <input type="file" accept=".pdf,.png,.jpg,.jpeg,.txt" onChange={e => pick(k, e.target.files[0])} />
          </label>
        ))}
      </div>
      <p className="sub" style={{ marginTop: 8 }}>PDF, JPG, PNG or TXT, up to {meta.max_upload_mb} MB each. Scanned files are read with OCR, so clear, upright, high-resolution copies work best.</p>
      <div className="row">
        <button className="primary" disabled={busy}>{busy ? "Reading documents and checking… this can take up to a minute" : resubmitId ? "Resubmit for review" : "Submit for review"}</button>
        {!resubmitId && <button type="button" className="ghost" onClick={() => setVals(SAMPLE)}>Fill sample details</button>}
      </div>
      {err && <p className="err" role="alert">{err}</p>}
    </form>
  );
}

function Results({ id, go, notice }) {
  const [sub, setSub] = useState(null), [res, setRes] = useState([]), [fix, setFix] = useState(false), [err, setErr] = useState("");
  useEffect(() => {
    setFix(false); setErr(""); setSub(null);
    Promise.all([api("/submissions/" + id), api(`/submissions/${id}/results`)]).then(([s, r]) => { setSub(s); setRes(r); }).catch(e => setErr(e.message));
  }, [id]);
  if (err) return <p className="err" role="alert">{err}</p>;
  if (!sub) return <p className="empty">Loading…</p>;
  const latest = sub.history[sub.history.length - 1].id === sub.id;
  const todo = res.filter(r => r.status !== "pass");
  const unread = sub.documents.filter(d => d.extraction_status !== "ok").length;
  return (
    <>
      {notice && <div className="card" role="status" style={{ marginBottom: 14 }}>{notice}</div>}
      <h1>{sub.vendor_name} <Badge s={sub.status} /></h1>
      <p className="sub">Submission #{sub.id}, version {sub.version}, received {fmt(sub.created_at)}</p>
      <div className="stages">
        <span>Received</span>
        <span className={unread ? "warn" : ""}>{unread ? `Documents read (${unread} need review)` : "Documents read"}</span>
        <span>Checks run</span><span>Decision made</span>
      </div>
      <h2>Why this decision</h2>
      <div className="card">{sub.reasons.map((r, i) => <p key={i} style={{ margin: "4px 0" }}>{r}</p>)}</div>
      {todo.length > 0 && sub.status !== "Rejected" && (<>
        <h2>What to fix</h2>
        <div className="card"><ul style={{ margin: 0, paddingLeft: 20 }}>{todo.map((r, i) => <li key={i}>{r.message}</li>)}</ul>
          {sub.can_resubmit && <div className="row"><button className="primary" onClick={() => setFix(!fix)}>{fix ? "Cancel" : "Correct and resubmit"}</button></div>}</div>
      </>)}
      {fix && <SubmitForm initial={sub.form} resubmitId={sub.id} existing={sub.documents.map(d => d.type)} onDone={(s, rid) => go(s.id, resubmitNote(s, sub, rid))} />}
      <h2>Documents</h2>
      <div className="card">{sub.documents.length === 0 ? <p className="empty">No documents on file.</p> : sub.documents.map(d => (
        <div className="check" key={d.type}><Badge s={d.extraction_status === "ok" ? "pass" : "warn"} />
          <div>{DOC_LABEL[d.type]} <small>{d.filename}</small><small>{d.extraction_message}</small></div></div>))}</div>
      <h2>Validation checklist</h2>
      <div className="card">{res.map((r, i) => (
        <div className="check" key={i}><Badge s={r.status} /><div>{r.check}<small>{r.message}</small></div></div>))}</div>
      <p className="sub" style={{ marginTop: 10 }}>Checks are automated and compare your details with your documents. Government registrations and bank accounts are not verified with the issuing authorities.</p>
      <h2>Submission history</h2>
      <div className="card"><table><tbody>{sub.history.map(h => (
        <tr key={h.id} className="click" onClick={() => go(h.id)}><td>Version {h.version}</td><td>{fmt(h.created_at)}</td><td><Badge s={h.status} /></td></tr>))}</tbody></table></div>
    </>
  );
}
const resubmitNote = (s, prev, rid) => rid ? `Resubmission received as version ${s.version}. Status changed from ${prev.status} to ${s.status}.` : null;

function Dashboard({ go, admin }) {
  const [rows, setRows] = useState(null), [err, setErr] = useState("");
  useEffect(() => { api("/submissions").then(setRows).catch(e => setErr(e.message)); }, []);
  if (err) return <p className="err" role="alert">{err}</p>;
  if (!rows) return <p className="empty">Loading…</p>;
  return (<>
    <h1>{admin ? "All submissions" : "Your submissions"}</h1><p className="sub">{admin ? "Reviewer view: every vendor's submissions." : "Every submission and resubmission is kept."}</p>
    <div className="card">{rows.length === 0 ? <p className="empty">No submissions yet. Start with a new vendor submission.</p> :
      <table><thead><tr><th>Vendor</th><th>Version</th><th>Submitted</th><th>Status</th></tr></thead><tbody>
        {rows.map(r => <tr key={r.id} className="click" onClick={() => go(r.id)}><td>{r.vendor_name}</td><td>{r.version}</td><td>{fmt(r.created_at)}</td><td><Badge s={r.status} /></td></tr>)}
      </tbody></table>}</div>
  </>);
}

function Shell({ email, menu }) {
  const [view, setView] = useState("submit"), [id, setId] = useState(null), [notice, setNotice] = useState(null), [admin, setAdmin] = useState(false);
  useEffect(() => { api("/me").then(m => setAdmin(m.is_admin)).catch(() => {}); }, []);
  const go = (i, note = null) => { setId(i); setNotice(note); setView("results"); };
  return (<>
    <header><b>VendorFlow</b><nav>
      <button className={view === "submit" ? "on" : ""} onClick={() => setView("submit")}>New submission</button>
      <button className={view === "dashboard" ? "on" : ""} onClick={() => setView("dashboard")}>{admin ? "All submissions" : "My submissions"}</button></nav>{menu}</header>
    <main>
      {view === "submit" && <><h1>Vendor onboarding</h1><p className="sub">Submit your details and documents. You will get a decision with reasons.</p><SubmitForm initial={{ contact_email: email }} onDone={s => go(s.id)} /></>}
      {view === "results" && <Results id={id} go={go} notice={notice} />}
      {view === "dashboard" && <Dashboard go={go} admin={admin} />}
    </main></>);
}

function ClerkShell() {
  const { getToken } = useAuth(), { user } = useUser();
  tokenGetter = getToken;               // assigned during render so child effects already use it
  return <Shell email={user?.primaryEmailAddress?.emailAddress || ""} menu={<UserButton />} />;
}

export default function App() {
  if (CLERK_KEY) return (
    <>
      <Show when="signed-out"><div className="signin"><h1>VendorFlow</h1><p className="sub">Sign in to submit or review vendor applications.</p><SignIn routing="hash" /></div></Show>
      <Show when="signed-in"><ClerkShell /></Show></>
  );
  if (import.meta.env.DEV) return <Shell email="" menu={<span className="sub">Dev mode: sign-in off</span>} />;   // pair with backend AUTH_DISABLED=true
  return <main><p className="err" role="alert">Sign-in is not configured. Set VITE_CLERK_PUBLISHABLE_KEY and redeploy.</p></main>;
}
