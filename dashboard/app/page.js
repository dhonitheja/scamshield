"use client";

import { useEffect, useRef, useState } from "react";

function cognito() { return process.env.NEXT_PUBLIC_COGNITO_ENABLED === "1"; }

function headers(token, extra = {}) {
  /** @type {Record<string,string>} */
  const auth = cognito() ? { "X-ScamShield-Request": "dashboard" } : { Authorization: "Bearer " + token };
  return { ...auth, ...extra };
}

async function session(action, data) {
  const response = await fetch("/api/session/" + action, {
    method: "POST", cache: "no-store", credentials: "same-origin",
    headers: headers("", { "Content-Type": "application/json" }), body: JSON.stringify(data),
  });
  if (!response.ok) throw new Error();
  return (await response.json()).step;
}

function CognitoLogin({ onReady, connecting }) {
  const [challenge, setChallenge] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  async function submit(event) {
    event.preventDefault();
    if (pending || connecting) return;
    const values = Object.fromEntries(new FormData(event.currentTarget));
    event.currentTarget.reset();
    setPending(true);
    setError("");
    try {
      const step = await session(challenge ? "mfa" : "login", values);
      if (!challenge && step === "mfa") setChallenge(true);
      else if (challenge && step === "authenticated") onReady();
      else throw new Error();
    } catch {
      setChallenge(false);
      setError("Sign-in failed. Start again with your username and password.");
    } finally { setPending(false); }
  }
  return <form onSubmit={submit}>
    {challenge ? <label>Authenticator code
      <input name="code" autoComplete="one-time-code" inputMode="numeric" pattern="[0-9]{6}" required/>
    </label> : <>
      <label>Username<input name="username" autoComplete="username" required/></label>
      <label>Password<input type="password" name="password" autoComplete="current-password" required/></label>
    </>}
    <button className="primary" disabled={pending || connecting}>
      {connecting ? "Connecting…" : challenge ? "Verify code" : "Continue"}
    </button>
    {challenge && !connecting && <button type="button" disabled={pending} onClick={() => setChallenge(false)}>Start over</button>}
    {error && <p role="alert">{error}</p>}
  </form>;
}

const terminal = (call) => ["MESSAGE_CLOSED", "APPROVED_TRANSFER"].includes(call?.state);
const label = (state) => state.toLowerCase().replaceAll("_", " ");
const band = (risk) => risk >= 70 ? "urgent" : risk >= 40 ? "review" : "low";

function Brand() {
  return <div className="brand"><span className="shield" aria-hidden="true">S</span>ScamShield</div>;
}

function Meter({ name, value }) {
  return <div className={"meter " + band(value)}>
    <div>{name}<strong>{value}<small> / 100</small></strong></div>
    <meter min="0" max="100" value={value} aria-label={name}/>
  </div>;
}

function receive(previous, event, id) {
  const old = previous[event.callSid];
  const turns = old?.turns || [];
  return { ...previous, [event.callSid]: {
    ...old, ...event,
    turns: event.transcript ? [...turns.slice(-199), { ...event.transcript, id }] : turns,
    evidence: event.evidence ?? old?.evidence ?? [],
  }};
}

async function readStream(response, onEvent) {
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) return;
      buffer += value;
      let boundary;
      while ((boundary = /\r?\n\r?\n/.exec(buffer))) {
        const block = buffer.slice(0, boundary.index);
        buffer = buffer.slice(boundary.index + boundary[0].length);
        const lines = block.split(/\r?\n/);
        if (!lines.includes("event: call")) continue;
        const data = lines.find(line => line.startsWith("data: "));
        const id = lines.find(line => line.startsWith("id: "));
        if (data && id) onEvent(JSON.parse(data.slice(6)), id.slice(4));
      }
    }
  } finally {
    await reader.cancel();
  }
}

function Operations({ token }) {
  const [data, setData] = useState(/** @type {{control:string, active:number, capacity:number, budget:number, reserved:number, reserve:number, ai_restricted:boolean, coach_loss:boolean} | null} */ (null));
  useEffect(() => {
    const controller = new AbortController();
    let timer;
    async function poll() {
      try {
        const response = await fetch("/api/operations", {
          headers: headers(token),
          cache: "no-store", signal: AbortSignal.any([controller.signal, AbortSignal.timeout(5000)]),
        });
        if (!response.ok) throw new Error();
        const result = await response.json();
        if (!controller.signal.aborted) setData(result);
      } catch {
        if (!controller.signal.aborted) setData(null);
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(poll, 15000);
      }
    }
    poll();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [token]);
  if (!data) return <p role="status">Protection status unavailable</p>;
  return <section aria-label="Protection status" className="operations">
    <strong>Transfers {data.control}</strong>
    <span>{data.active} of {data.capacity} slots reserved</span>
    {data.budget > 0 && <span>Estimated daily reserve {data.reserved} / {data.budget} cents</span>}
    {data.budget > 0 && data.reserved + data.reserve > data.budget && <strong role="alert">Transfer budget reached</strong>}
    {data.ai_restricted && <strong role="alert">AI screening unavailable</strong>}
    {data.coach_loss && <strong role="alert">Recent warning connection loss. Check active calls.</strong>}
  </section>;
}

export default function Dashboard() {
  const [token, setToken] = useState("");
  const [authenticated, setAuthenticated] = useState(false);
  const [connection, setConnection] = useState("Connecting");
  const [calls, setCalls] = useState({});
  const [selected, select] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const operation = useRef(/** @type {AbortController | null} */ (null));
  const call = calls[selected];
  const records = Object.values(calls).reverse();
  const active = records.filter(item => !terminal(item)).length;
  const urgent = records.filter(item => !terminal(item) && item.peak_risk >= 70).length;
  const quotes = records.reduce((sum, item) => sum + (item.evidence?.length || 0), 0);

  function signOut(message = "") {
    if (cognito() && !message) {
      setNotice("Signing out…");
      session("logout", {}).then(() => setNotice("Signed out.")).catch(() =>
        setNotice("Could not confirm sign-out on all devices. Contact your administrator."));
    }
    operation.current?.abort();
    operation.current = null;
    setBusy(false);
    setToken("");
    setAuthenticated(false);
    setCalls({});
    select("");
    if (message || !cognito()) setNotice(message);
  }

  useEffect(() => {
    if (!token) return;
    const controller = new AbortController();
    let cursor = "0-0";
    let timer;
    async function connect() {
      try {
        const response = await fetch("/api/events", {
          headers: headers(token, { "Last-Event-ID": cursor }),
          signal: controller.signal, cache: "no-store",
        });
        if (controller.signal.aborted) return;
        if (response.status === 401 || (cognito() && !response.ok)) {
          signOut(cognito() ? "Session unavailable. Sign in again." : "The caregiver access token was rejected.");
          return;
        }
        if (!response.ok) throw new Error();
        if (controller.signal.aborted) return;
        setAuthenticated(true);
        setConnection("Live");
        setNotice("");
        await readStream(response, (event, id) => {
          if (controller.signal.aborted) return;
          cursor = id;
          setCalls(old => receive(old, event, id));
          select(current => current || event.callSid);
        });
      } catch {
        if (controller.signal.aborted) return;
        if (cognito()) { signOut("Connection lost. Sign in again."); return; }
      }
      if (!controller.signal.aborted) {
        if (cognito()) { timer = setTimeout(connect, 250); return; }
        setConnection("Reconnecting");
        setNotice("Connection interrupted. Retrying in two seconds.");
        timer = setTimeout(connect, 2000);
      }
    }
    connect();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [token]);

  async function control(action) {
    if (operation.current || !call) return;
    const controller = new AbortController();
    operation.current = controller;
    setBusy(true);
    setNotice("");
    async function post(path, body) {
      const res = await fetch("/api/calls/" + encodeURIComponent(call.callSid) + "/" + path, {
        method: "POST", headers: headers(token, { "Content-Type": "application/json" }),
        body: JSON.stringify(body), signal: controller.signal,
      });
      if (res.status === 401) { signOut("Sign in again to control this call."); throw new Error(); }
      if (!res.ok) throw new Error({
        409: "This action is no longer available for this call.",
        502: action === "contain" ? "Your loved one may still be connected. Use Hang up now and check on them."
           : action === "transfer" ? "The phone service could not transfer the call. Screening continues; you can try again."
                                   : "The phone service did not confirm the action. Check the call before trying again.",
        503: "The call service is busy. Try again in a moment.",
      }[res.status] || "The call service could not confirm the action.");
      return res;
    }
    try {
      if (action === "rose") {
        await post(action, { enabled: !call.rose_active });
        setNotice(call.rose_active ? "Containment agent stopped." : "Containment agent started.");
      } else {
        const credential = await (await post("token", { action })).json();
        await post(action, credential);
        setNotice({ transfer: "Transfer approved.", hangup: "Hangup confirmed.",
                    contain: "Caller moved to the containment agent." }[action]);
      }
    } catch (err) {
      if (!controller.signal.aborted) setNotice(err.message || "Connection interrupted.");
    } finally {
      if (operation.current === controller) { operation.current = null; setBusy(false); }
    }
  }

  async function saveSafeword(form) {
    const digits = String(new FormData(form).get("safeword") || "");
    form.reset(); // the digits are never kept in state or shown again
    try {
      const res = await fetch("/api/safeword", {
        method: "PUT", headers: headers(token, { "Content-Type": "application/json" }),
        body: JSON.stringify({ digits }),
      });
      if (res.status === 401) return signOut("Sign in again to set the safe word.");
      setNotice(res.ok ? "Safe word saved." : "The safe word must be 6 to 12 digits.");
    } catch {
      setNotice("Connection interrupted. The safe word was not saved.");
    }
  }

  if (!authenticated) return <main className="entry">
    <div className="login"><Brand/><h1>Caregiver sign in</h1>
      <p>Monitor screened calls and respond to family alerts.</p>
      {cognito() ? <CognitoLogin connecting={Boolean(token)} onReady={() => { setNotice(""); setToken("session"); }}/> : <form onSubmit={e => {
        e.preventDefault();
        const value = new FormData(e.currentTarget).get("token");
        if (value) { setConnection("Connecting"); setNotice(""); setToken(String(value)); }
      }}>
        <label htmlFor="token">Caregiver access token</label>
        <input id="token" type="password" name="token" autoComplete="current-password" required/>
        <button className="primary" disabled={Boolean(token)}> {token ? connection + "…" : "Open dashboard"} </button>
        {token && <button type="button" onClick={() => signOut()}>Cancel</button>}
      </form>}<p role="status">{notice}</p>
    </div></main>;

  return <>
    <header><Brand/><div><span className={"connection " + (connection === "Live" ? "online" : "")}>{connection}</span>
      <button onClick={() => signOut()}>Sign out</button></div></header>
    <main className="workspace">
      <Operations token={token}/>
      <div className="title"><h1>Call monitor</h1><span>{active} active {active === 1 ? "call" : "calls"}</span></div>
      <div className="stats">
        <div className="stat"><b>{records.length}</b><span>Calls screened</span></div>
        <div className={"stat " + (urgent ? "urgent" : "")}><b>{urgent}</b><span>High-risk now</span></div>
        <div className="stat"><b>{quotes}</b><span>Verified quotes</span></div>
      </div>
      <div className="grid"><aside><h2>Recent calls</h2>
        {records.length === 0 && <p>Waiting for the first screened call.</p>}
        {records.map(item => <button key={item.callSid} className={"pick " + (selected === item.callSid ? "selected" : "")}
          aria-pressed={selected === item.callSid} onClick={() => { select(item.callSid); setNotice(""); }}>
          <strong>{item.callSid}</strong><span><i className={"dot " + band(item.peak_risk)} aria-hidden="true"/>{label(item.state)}</span>
        </button>)}
        <form className="safeword" onSubmit={e => { e.preventDefault(); saveSafeword(e.currentTarget); }}>
          <h2>Family safe word</h2>
          <p>Callers who claim to be family may be asked to type it on their keypad. Only a salted hash is stored.</p>
          <label htmlFor="safeword">New safe word (6 to 12 digits)</label>
          <input id="safeword" name="safeword" type="password" inputMode="numeric" pattern="[0-9]{6,12}"
            autoComplete="new-password" required/>
          <button>Save safe word</button>
        </form>
      </aside>
      {call ? <section className="details">
        {call.peak_risk >= 70 && !terminal(call) && <div className="alert" role="alert">
          <strong>Likely scam in progress</strong>
          <span>{call.rose_active ? "The containment agent is handling the caller. Nothing can be transferred." : "Review the evidence below, then hang up or start the containment agent."}</span>
        </div>}
        <div className="card summary">
        <div className="heading"><h2>Call overview</h2><span className={"badge " + band(call.peak_risk)}>{label(call.state)}</span></div>
        <code>{call.callSid}</code>
        <div className="meters"><Meter name="Current risk" value={call.current_risk}/><Meter name="Peak risk" value={call.peak_risk}/></div>
        <fieldset disabled={busy || terminal(call) || connection !== "Live"}>
          <legend>Caregiver controls</legend>
          <button className="primary" disabled={call.peak_risk >= 70 || !call.turn_id} onClick={() => control("transfer")}>Approve transfer</button>
          <button disabled={call.peak_risk < 70} onClick={() => control("rose")}>{call.rose_active ? "Stop containment agent" : "Start containment agent"}</button>
          <button className="danger" onClick={() => control("hangup")}>Hang up</button>
        </fieldset>
        {call.state === "APPROVED_TRANSFER" && <div className="hint" role="note">
          <p>Connected to your loved one. If it turns into a scam, Contain pulls the caller back to the containment
            agent and drops your loved one from the call.</p>
          <button className="danger" disabled={busy || connection !== "Live"} onClick={() => control("contain")}>Contain</button>
        </div>}
        {call.peak_risk >= 70 && !terminal(call) && <p className="hint" role="note">
          {call.rose_active ? "The containment agent is on. The call ends when its 60-second limit is reached."
                            : "High risk: this call ends automatically after about 45 seconds (default setting) unless you start the containment agent."}
        </p>}</div>
        <section className="card"><h2>Verified evidence</h2>
          {call.evidence.length ? call.evidence.map((s,i) => <blockquote key={i}><span>{label(s.category)} · Turn {s.turn_id}</span>“{s.quote}”</blockquote>)
            : <p>No verified quotes for the latest assessment.</p>}</section>
        <section className="card"><h2>Redacted transcript</h2>
          {call.turns.map(t => <div className={"utterance " + (t.role === "user" ? "caller" : "screener")} key={t.id}><b>{t.role === "user" ? "Caller" : "Screener"}</b><span>{t.text}</span></div>)}
          {!call.turns.length && <p>Waiting for speech.</p>}</section>
      </section> : <section className="card empty"><h2>No call selected</h2><p>Incoming calls appear here as screening begins.</p></section>}
      </div><div className={notice ? "toast" : ""} role="status">{notice}</div>
    </main></>;
}

