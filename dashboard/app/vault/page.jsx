"use client";

import { useState } from "react";
import "./vault.css";

const demo = "SS-2027-0042";
const root = "/vault-api/incidents";

/**
 * @typedef {{turn:number, category:string}} Quote
 * @typedef {{kind:"assessment", state:string, previous:number, risk:number, quotes:Quote[]}
 *   | {kind:"action", actor:string, action:string, outcome:string}
 *   | {kind:"start", attestation:string}} EventData
 * @typedef {{seq:number, data:EventData & {excerpt?:string|null, role?:string|null, quotes?:Quote[]}}} VaultEvent
 * @typedef {{verified:boolean, chain:boolean, signatures:Record<string,boolean>, first_error:number|null}} Checks
 * @typedef {{result:Checks, bundle:{events:VaultEvent[]}|null}} Inspection
 */

export default function Vault() {
  const [token, setToken] = useState("");
  const [records, setRecords] = useState(/** @type {{incident:string}[]} */ ([]));
  const [selected, select] = useState("");
  const [result, show] = useState(/** @type {Inspection|null} */ (null));
  const [edited, mark] = useState(false);
  const [busy, wait] = useState(false);
  const [error, warn] = useState("");

  async function load(key, id = "", tamper = false, download = false) {
    wait(true);
    warn("");
    if (!download) show(null);
    try {
      const suffix = download ? "/export" : tamper ? "?tamper=true" : "";
      const url = id ? root + "/" + encodeURIComponent(id) + suffix : root;
      const res = await fetch(url, {headers: {Authorization:"Bearer " + key}, cache:"no-store", signal:AbortSignal.timeout(10000)});
      if (res.status === 401) {
        setToken("");
        setRecords([]);
        select("");
        show(null);
        warn("Vault access was denied. Enter a valid vault access token.");
        return;
      }
      if (!res.ok) throw new Error();
      if (!id) {
        setRecords(await res.json());
        setToken(key);
        select("");
      } else if (download) {
        const a = document.createElement("a");
        a.href = URL.createObjectURL(await res.blob());
        a.download = id + ".json";
        a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 1000);
      } else {
        select(id);
        mark(tamper);
        show(await res.json());
      }
    } catch {
      show(null);
      select("");
      warn(download ? "Export failed. Reopen the incident to verify it again." :
        "Evidence unavailable. Check your vault access or try again.");
    } finally { wait(false); }
  }

  const checks = result?.result;
  const bundle = result?.bundle;
  return <main className="vault">
    <div className="heading"><strong>ScamShield / Incident review</strong>
      {token && <button disabled={busy} onClick={() => window.location.reload()}>Lock vault</button>}
    </div>
    <h1>Quantum Evidence Vault</h1>
    <p>Check that an incident matches its signed record. A signature cannot establish the caller’s identity or prove fraud.</p>
    {!token ? <form className="card" onSubmit={e => {
      e.preventDefault();
      const key = String(new FormData(e.currentTarget).get("access"));
      e.currentTarget.reset();
      load(key);
    }}>
      <label>Vault access token<input type="password" name="access" required autoComplete="off"/></label>
      <button disabled={busy} className="primary">Open vault</button>
    </form> : <section className="card">
      <h2>Recent incidents</h2>
      <div className="vault-actions">
        {records.map(r => <button key={r.incident} disabled={busy} aria-pressed={selected===r.incident}
          onClick={() => load(token,r.incident)}>{r.incident===demo ? "Synthetic · " : ""}{r.incident}</button>)}
        <button disabled={busy} onClick={() => load(token)}>Refresh</button>
      </div>
      {!records.length && <p>No sealed incidents available.</p>}
    </section>}
    <div role="status">{busy ? "Checking evidence…" : error}</div>
    {checks && <section className="card">
      <h2 className={checks.verified ? "pass" : "fail"}>{checks.verified ? "Evidence verified" : "Verification failed"}</h2>
      {edited && <p>Edited copy. The stored original is unchanged.</p>}
      <div className="vault-actions">{Object.entries({"Event chain":checks.chain,...checks.signatures}).map(([name,ok]) =>
        <strong key={name} className={ok ? "pass" : "fail"}>{name} · {ok ? "Valid" : "Failed"}</strong>)}</div>
      {checks.first_error && <p>First inconsistent link at event {checks.first_error}.</p>}
      {bundle && <ol>{bundle.events.map(({seq,data}) => <li key={seq}>
        <b>{data.kind === "assessment" ? data.state.replaceAll("_"," ") + " · Risk " + data.previous + " → " + data.risk :
          data.kind === "action" ? [data.actor,data.action,data.outcome].join(" · ") : "Caller attestation · " + data.attestation}</b>
        {data.excerpt && <p>“{data.excerpt}”</p>}
        {data.role && !data.excerpt && <p>Excerpt omitted for privacy.</p>}
        {data.quotes?.map((q,i) => <p key={i}>Turn {q.turn} · {q.category.replaceAll("_"," ")}</p>)}
      </li>)}</ol>}
      <div className="vault-actions">
        {selected===demo && <button disabled={busy} onClick={() => load(token,selected,!edited)}>{edited ? "Restore original" : "Simulate tampering"}</button>}
        {checks.verified && !edited && <button className="primary" disabled={busy} onClick={() => load(token,selected,false,true)}>Export signed JSON</button>}
      </div>
      <p>Verification covers this record only. Archive completeness and freshness are unverified.</p>
    </section>}
  </main>;
}
