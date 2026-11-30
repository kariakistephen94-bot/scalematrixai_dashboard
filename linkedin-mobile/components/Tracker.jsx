"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { call, loadEveryone } from "../lib/api.mjs";
import { bodyFor, createStore, discard, enqueue, readCache, readQueue, replay, writeCache } from "../lib/queue.mjs";
import { DUE, FILTERS, STAGES, STAGE_LABEL, STAGE_TONE, applyQueue, canReply, dueFor, localLimits, matchesFilter, matchesSearch, nextStep } from "../lib/steps.mjs";

const THEME_KEY = "li-mobile:theme";
const PAGE = 40;
const CHECK_EVERY_MS = 20000;

const day = (iso) => (iso ? new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short" }) : "");
const moment = (iso) => (iso ? new Date(iso).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "");
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

/** localStorage can be missing or blocked (private mode, strict settings). The store then keeps everything in memory. */
function browserStore() {
  let storage = null;
  try {
    storage = window.localStorage;
  } catch {
    storage = null;
  }
  const none = {
    getItem() {
      throw new Error("no storage");
    },
    setItem() {
      throw new Error("no storage");
    },
    removeItem() {},
  };
  return createStore(storage || none);
}

function Meter({ label, used, cap, note }) {
  const over = used >= cap;
  return (
    <div className="meter">
      <div className="meter-top">
        <span>{label}</span>
        <strong className={over ? "over" : ""}>
          {used} of {cap}
        </strong>
      </div>
      <div className="meter-track" role="img" aria-label={`${used} of ${cap}`}>
        <div className={over ? "over" : ""} style={{ width: `${Math.min(100, (100 * used) / cap)}%` }} />
      </div>
      <small>{over ? "Stop here. Sending more risks a restriction." : note}</small>
    </div>
  );
}

function describe(item) {
  if (item.change.stage) return `Stage set to ${STAGE_LABEL[item.change.stage] || item.change.stage}`;
  return "Note edited";
}

function Card({ p, busy, waiting, onStage, onNote }) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState(p.note || "");
  const step = nextStep(p);
  const role = [p.title, p.company].filter(Boolean).join(" at ") || "No company";
  const where = [p.location, p.niche, p.channel === "open" ? "open profile" : ""].filter(Boolean).join(" · ");
  const dates = [
    p.requested_at && `Requested ${day(p.requested_at)}`,
    p.accepted_at && `Accepted ${day(p.accepted_at)}`,
    p.messaged_at && `Messaged ${day(p.messaged_at)}`,
    p.followup1_at && `Follow-up 1 ${day(p.followup1_at)}`,
    p.followup2_at && `Follow-up 2 ${day(p.followup2_at)}`,
    p.replied_at && `Replied ${day(p.replied_at)}`,
    p.call_at && `Call booked ${day(p.call_at)}`,
    !p.requested_at && !p.messaged_at && `Added ${day(p.created_at)}`,
  ].filter(Boolean);

  function toggle() {
    if (!open) setDraft(p.note || "");
    setOpen(!open);
  }

  return (
    <li className="card">
      <div className="card-head">
        <h3>{p.name}</h3>
        <span className={`badge ${STAGE_TONE[p.stage] || "neutral"}`}>{STAGE_LABEL[p.stage] || p.stage}</span>
      </div>
      <p className="role">{role}</p>
      {where && <p className="where">{where}</p>}
      {p.note && !open && <p className="note">{p.note}</p>}
      <p className="dates">{dates.join(" · ")}</p>
      {waiting > 0 && <p className="local">{plural(waiting, "change")} saved on this device, not on the server yet</p>}
      {p.due && DUE[p.due] && <p className="due">{DUE[p.due].text}</p>}

      <div className="actions">
        {step && (
          <button type="button" className="button primary" disabled={busy} onClick={() => onStage(p, step.stage, step.button)}>
            {busy ? "Saving" : step.button}
          </button>
        )}
        {canReply(p) && (
          <button type="button" className="button" disabled={busy} onClick={() => onStage(p, "replied", "They replied")}>
            They replied
          </button>
        )}
        <div className="actions-row">
          {p.url ? (
            <a className="button" href={p.url} target="_blank" rel="noopener noreferrer">
              Open profile
            </a>
          ) : (
            <span className="button disabled" aria-disabled="true">
              No profile link
            </span>
          )}
          <button type="button" className="button" aria-expanded={open} onClick={toggle}>
            {open ? "Close" : "Stage and note"}
          </button>
        </div>
      </div>

      {open && (
        <div className="more">
          <label>
            Stage
            <select value={p.stage} disabled={busy} onChange={(e) => onStage(p, e.target.value, STAGE_LABEL[e.target.value])}>
              {STAGES.map(([value, text]) => (
                <option key={value} value={value}>
                  {text}
                </option>
              ))}
            </select>
          </label>
          <label>
            Your note
            <textarea rows={3} maxLength={500} value={draft} onChange={(e) => setDraft(e.target.value)} placeholder="Add a note" />
          </label>
          <button
            type="button"
            className="button primary"
            disabled={busy || draft.trim() === (p.note || "")}
            onClick={async () => {
              await onNote(p, draft.trim());
              setOpen(false);
            }}
          >
            Save note
          </button>
        </div>
      )}
    </li>
  );
}

function Passcode({ locked, message, onDone }) {
  const [value, setValue] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event) {
    event.preventDefault();
    if (!value || busy) return;
    setBusy(true);
    const result = await call("session", { method: "POST", body: { passcode: value } });
    setBusy(false);
    if (result.kind === "ok" && result.data?.authed) {
      setValue("");
      onDone();
    } else {
      setError(result.status === 0 ? "No connection. Try again when you are online." : result.message);
    }
  }

  return (
    <main className="shell gate">
      <p className="kicker">LinkedIn tracker</p>
      <h1>{locked ? "This site is locked" : "Enter the passcode"}</h1>
      {locked ? (
        <p className="lede">{message || "No passcode is set on the server, so the site only works on the computer it runs on."}</p>
      ) : (
        <form onSubmit={submit}>
          <p className="lede">Your saved changes stay on this device while you sign in.</p>
          <label>
            Passcode
            <input type="password" autoComplete="current-password" autoCapitalize="none" autoCorrect="off" value={value} onChange={(e) => setValue(e.target.value)} autoFocus />
          </label>
          {error && (
            <p className="error" role="alert">
              {error}
            </p>
          )}
          <button type="submit" className="button primary" disabled={busy || !value}>
            {busy ? "Checking" : "Continue"}
          </button>
        </form>
      )}
    </main>
  );
}

export default function Tracker() {
  const storeRef = useRef(null);
  const baseRef = useRef([]);
  const stateRef = useRef(null);
  const queueRef = useRef([]);
  const serverRef = useRef("unknown");
  const syncingRef = useRef(false);

  const [ready, setReady] = useState(false);
  const [auth, setAuth] = useState("checking"); // checking | ok | need | locked
  const [authNote, setAuthNote] = useState("");
  const [passcodeUsed, setPasscodeUsed] = useState(false);
  const [base, setBaseState] = useState([]); // the last list the server gave us
  const [state, setStateState] = useState(null); // the last numbers the server gave us
  const [savedAt, setSavedAt] = useState(null);
  const [queue, setQueueState] = useState([]);
  const [server, setServerState] = useState("unknown"); // unknown | up | down
  const [persistent, setPersistent] = useState(true);
  const [filter, setFilter] = useState("new");
  const [q, setQ] = useState("");
  const [shown, setShown] = useState(PAGE);
  const [busy, setBusy] = useState({});
  const [notice, setNotice] = useState(null);
  const [syncing, setSyncing] = useState(false);
  const [syncNote, setSyncNote] = useState(null);
  const [loading, setLoading] = useState(false);
  const [theme, setTheme] = useState("auto");
  const [now, setNow] = useState(0);

  // Refs are written at the same moment as state so a second tap, made before React has drawn again, sees the truth.
  const putQueue = useCallback((items) => {
    queueRef.current = items;
    setQueueState(items);
    if (storeRef.current) setPersistent(storeRef.current.persistent);
  }, []);
  const putServer = useCallback((value) => {
    serverRef.current = value;
    setServerState(value);
  }, []);
  const putSnapshot = useCallback((nextState, prospects) => {
    baseRef.current = prospects;
    stateRef.current = nextState;
    setBaseState(prospects);
    setStateState(nextState);
    if (storeRef.current) {
      setSavedAt(writeCache(storeRef.current, { state: nextState, prospects }).savedAt);
      setPersistent(storeRef.current.persistent);
    }
  }, []);
  const needPasscode = useCallback((result) => {
    setAuth(result.code === "locked" ? "locked" : "need");
    setAuthNote(result.code === "locked" ? result.message : "");
  }, []);

  /** Pull the list and the numbers from the server. Reading is always safe; it never sends a saved change. */
  const refresh = useCallback(async () => {
    setLoading(true);
    const [numbers, people] = await Promise.all([call("linkedin"), loadEveryone()]);
    setLoading(false);
    const bad = [numbers, people].find((result) => result.kind !== "ok");
    if (bad) {
      if (bad.kind === "auth") needPasscode(bad);
      else putServer("down");
      return false;
    }
    putSnapshot(numbers.data, people.data);
    putServer("up");
    setNow(Date.now());
    return true;
  }, [needPasscode, putServer, putSnapshot]);

  // First paint: show what is saved on this device, then ask the site whether we are signed in.
  useEffect(() => {
    const store = browserStore();
    storeRef.current = store;
    const cache = readCache(store);
    if (cache) {
      baseRef.current = cache.prospects;
      stateRef.current = cache.state || null;
      setBaseState(cache.prospects);
      setStateState(cache.state || null);
      setSavedAt(cache.savedAt || null);
    }
    putQueue(readQueue(store));
    const savedTheme = store.read(THEME_KEY, "auto");
    if (savedTheme === "light" || savedTheme === "dark") setTheme(savedTheme);
    setNow(Date.now());
    setReady(true);

    let alive = true;
    (async () => {
      const session = await call("session");
      if (!alive) return;
      if (session.kind === "ok" && session.data?.authed) {
        setPasscodeUsed(Boolean(session.data.required));
        setAuth("ok");
        refresh();
      } else if (session.kind === "ok") {
        setAuth(session.data?.code === "locked" ? "locked" : "need");
        setAuthNote(session.data?.code === "locked" ? session.data.detail || "" : "");
      } else {
        // The site itself did not answer (no signal). Carry on with what is saved here.
        setAuth("ok");
        putServer("down");
      }
    })();

    const onStorage = () => putQueue(readQueue(store)); // another tab changed the queue
    window.addEventListener("storage", onStorage);
    return () => {
      alive = false;
      window.removeEventListener("storage", onStorage);
    };
  }, [putQueue, putServer, refresh]);

  useEffect(() => {
    if (theme === "auto") delete document.documentElement.dataset.theme;
    else document.documentElement.dataset.theme = theme;
  }, [theme]);

  // Watch for the server coming back. This only looks; it never sends saved changes. That waits for the button.
  useEffect(() => {
    if (auth !== "ok") return undefined;
    const check = async () => {
      setNow(Date.now());
      if (document.visibilityState === "hidden" || syncingRef.current) return;
      if (serverRef.current === "up" && !queueRef.current.length) return;
      const result = await call("linkedin");
      if (result.kind === "ok") {
        if (!queueRef.current.length && serverRef.current !== "up") refresh();
        else putServer("up");
      } else if (result.kind === "auth") needPasscode(result);
      else putServer("down");
    };
    const timer = setInterval(check, CHECK_EVERY_MS);
    window.addEventListener("online", check);
    document.addEventListener("visibilitychange", check);
    return () => {
      clearInterval(timer);
      window.removeEventListener("online", check);
      document.removeEventListener("visibilitychange", check);
    };
  }, [auth, needPasscode, putServer, refresh]);

  useEffect(() => {
    if (!notice) return undefined;
    const timer = setTimeout(() => setNotice(null), 7000);
    return () => clearTimeout(timer);
  }, [notice]);

  /**
   * Record one change. It goes straight to the server when the server is up and nothing is waiting; otherwise it is saved on
   * this device. Once anything is waiting, every later change waits behind it so they reach the server in the order they were made.
   * Resolves { result: "sent" | "queued" | "rejected", itemId }.
   */
  const change = useCallback(
    async (p, body) => {
      const store = storeRef.current;
      const at = new Date().toISOString();
      const save = () => {
        const items = enqueue(store, { prospectId: p.id, name: p.name, change: body, at });
        putQueue(items);
        return { result: "queued", itemId: items[items.length - 1].id };
      };
      if (queueRef.current.length || serverRef.current === "down" || syncingRef.current) return save();

      setBusy((current) => ({ ...current, [p.id]: true }));
      const result = await call(`linkedin/prospects/${p.id}`, { method: "PUT", body: bodyFor({ change: body, at }) });
      setBusy((current) => {
        const next = { ...current };
        delete next[p.id];
        return next;
      });
      if (result.kind === "ok" && result.data && result.data.id === p.id) {
        putSnapshot(stateRef.current, baseRef.current.map((row) => (row.id === p.id ? result.data : row)));
        call("linkedin").then((numbers) => {
          if (numbers.kind === "ok") putSnapshot(numbers.data, baseRef.current);
        });
        return { result: "sent" };
      }
      if (result.kind === "rejected") {
        // The server understood and said no (for example the person was removed). That is not "offline", so nothing is saved.
        setNotice({ tone: "error", text: result.message });
        if (result.status === 404) refresh();
        return { result: "rejected" };
      }
      const saved = save();
      if (result.kind === "auth") needPasscode(result);
      else putServer("down");
      return saved;
    },
    [needPasscode, putQueue, putServer, putSnapshot, refresh],
  );

  const setStage = useCallback(
    async (p, stage, label) => {
      if (stage === p.stage) return;
      const previous = p.stage;
      const outcome = await change(p, { stage });
      if (outcome.result === "rejected") return;
      setNotice({
        tone: "ok",
        text: `${p.name}: ${label}${outcome.result === "queued" ? ". Saved on this device" : ""}`,
        undo: { p: { id: p.id, name: p.name }, previous, itemId: outcome.itemId },
      });
    },
    [change],
  );

  const undo = useCallback(
    async ({ p, previous, itemId }) => {
      setNotice(null);
      const store = storeRef.current;
      // A change that never left this device is simply taken back out of the queue.
      if (itemId && !syncingRef.current && readQueue(store).some((item) => item.id === itemId)) {
        putQueue(discard(store, [itemId]));
        return;
      }
      await change(p, { stage: previous });
    },
    [change, putQueue],
  );

  const setNote = useCallback(
    async (p, note) => {
      const outcome = await change(p, { note });
      if (outcome.result !== "rejected") setNotice({ tone: "ok", text: `${p.name}: note saved${outcome.result === "queued" ? " on this device" : ""}` });
    },
    [change],
  );

  /** The "Move to server" button. Nothing else ever sends the saved changes. */
  const sync = useCallback(async () => {
    if (syncingRef.current) return;
    syncingRef.current = true;
    setSyncing(true);
    setSyncNote(null);
    const store = storeRef.current;
    let pingResult = null;
    const run = () =>
      replay({
        store,
        ping: async () => {
          pingResult = await call("linkedin");
          return pingResult.kind === "ok";
        },
        send: async (item) => {
          const result = await call(`linkedin/prospects/${item.prospectId}`, { method: "PUT", body: bodyFor(item) });
          return { kind: result.kind, status: result.status, message: result.message };
        },
        onProgress: () => putQueue(readQueue(store)),
      });
    let result = null;
    try {
      // The lock stops two open tabs from sending the same queue at once, where the browser supports it.
      result = typeof navigator !== "undefined" && navigator.locks?.request ? await navigator.locks.request("li-mobile-sync", run) : await run();
    } catch {
      result = null;
    }
    putQueue(readQueue(store));
    if (!result) {
      setSyncNote({ tone: "error", text: "Something went wrong while moving your changes. They are still saved on this device." });
    } else if (pingResult?.kind === "auth" || result.stopped === "auth") {
      needPasscode(pingResult?.kind === "auth" ? pingResult : { code: "passcode", message: "" });
    } else if (result.stopped === "offline") {
      putServer("down");
      setSyncNote({
        tone: "error",
        text: result.sent
          ? `${plural(result.sent, "change")} moved, then the server stopped answering. ${plural(result.remaining, "change")} still saved on this device.`
          : "The server is not reachable yet. Nothing was sent and your changes are still saved on this device.",
      });
    } else {
      putServer("up");
      const moved = `${plural(result.sent, "change")} moved to the server.`;
      setSyncNote(result.failed.length ? { tone: "error", text: `${moved} ${plural(result.failed.length, "change")} could not be moved. See below.` } : { tone: "ok", text: moved });
    }
    if (result && (result.sent > 0 || result.stopped === null)) await refresh();
    syncingRef.current = false;
    setSyncing(false);
  }, [needPasscode, putQueue, putServer, refresh]);

  const drop = useCallback(
    (items) => {
      const text = items.length === 1 ? `Discard this change for ${items[0].name || "this person"}? It was never saved on the server.` : `Discard ${items.length} changes? They were never saved on the server.`;
      if (!window.confirm(text)) return;
      putQueue(discard(storeRef.current, items.map((item) => item.id)));
    },
    [putQueue],
  );

  const pickTheme = () => {
    const next = theme === "auto" ? "light" : theme === "light" ? "dark" : "auto";
    setTheme(next);
    storeRef.current?.write(THEME_KEY, next);
  };

  const signOut = async () => {
    await call("session", { method: "DELETE" });
    setAuth("need");
  };

  const followupDays = state?.followup_days || [3, 7];
  const view = useMemo(
    () => applyQueue(base, queue).map((p) => ({ ...p, due: dueFor(p, now || Date.now(), followupDays) })),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [base, queue, now, followupDays[0], followupDays[1]],
  );
  const failed = queue.filter((item) => item.error);
  const waitingById = useMemo(() => {
    const counts = {};
    for (const item of queue) if (!item.error) counts[item.prospectId] = (counts[item.prospectId] || 0) + 1;
    return counts;
  }, [queue]);
  const counts = useMemo(() => Object.fromEntries(FILTERS.map(([value]) => [value, view.filter((p) => matchesFilter(p, value)).length])), [view]);
  const people = useMemo(() => view.filter((p) => matchesFilter(p, filter) && matchesSearch(p, q)), [view, filter, q]);
  const limits = state?.limits ? (queue.length > failed.length ? localLimits(view, state.limits, now || Date.now()) : state.limits) : null;

  if (!ready || auth === "checking") {
    return (
      <main className="shell gate">
        <p className="kicker">LinkedIn tracker</p>
        <p className="lede">Loading</p>
      </main>
    );
  }
  if (auth !== "ok") {
    return (
      <Passcode
        locked={auth === "locked"}
        message={authNote}
        onDone={() => {
          setPasscodeUsed(true);
          setAuth("ok");
          refresh();
        }}
      />
    );
  }

  const offline = server === "down";
  const status = offline ? "Server offline" : server === "up" ? "Server connected" : "Checking the server";

  return (
    <main className="shell">
      <header className="top">
        <div>
          <p className="kicker">LinkedIn tracker</p>
          <h1>Today&apos;s sending</h1>
        </div>
        <p className={`status ${offline ? "down" : server === "up" ? "up" : ""}`} role="status">
          <span aria-hidden="true" />
          {status}
        </p>
      </header>

      {queue.length > 0 && (
        <section className={`banner ${offline ? "warn" : "ready"}`} aria-live="polite">
          <p className="banner-title">
            {offline ? "Server offline." : server === "up" ? "Server is back." : "Checking the server."} {plural(queue.length, "change")} saved on this device
          </p>
          <p>
            {offline
              ? "Keep working. Press the button when the server is running again."
              : "Nothing is sent until you press the button. New changes wait in line behind these."}
          </p>
          <button type="button" className="button primary" disabled={syncing} onClick={sync}>
            {syncing ? "Moving" : "Move to server"}
          </button>
        </section>
      )}
      {queue.length === 0 && offline && (
        <section className="banner warn" aria-live="polite">
          <p className="banner-title">Server offline. 0 changes saved on this device</p>
          <p>
            {savedAt ? `You are looking at the list saved ${moment(savedAt)}.` : "There is no saved list on this device yet."} Anything you tick now is kept here until you move it to
            the server.
          </p>
          <button type="button" className="button" disabled={loading} onClick={refresh}>
            {loading ? "Checking" : "Check again"}
          </button>
        </section>
      )}
      {syncNote && (
        <p className={`flash ${syncNote.tone}`} role="status">
          {syncNote.text}
        </p>
      )}
      {!persistent && (
        <p className="flash error" role="alert">
          This browser is not letting the app save to the device. Keep this page open until your changes are moved to the server.
        </p>
      )}

      {failed.length > 0 && (
        <section className="failed">
          <h2>Could not be moved</h2>
          <p>The server refused these. They stay here until you discard them or the next move succeeds.</p>
          <ul>
            {failed.map((item) => (
              <li key={item.id}>
                <div>
                  <strong>{item.name || `Person ${item.prospectId}`}</strong>
                  <span>
                    {describe(item)}, {moment(item.at)}
                  </span>
                  <span className="why">
                    {item.error.message}
                    {item.error.status ? ` (${item.error.status})` : ""}
                  </span>
                </div>
                <button type="button" className="button" onClick={() => drop([item])}>
                  Discard
                </button>
              </li>
            ))}
          </ul>
          {failed.length > 1 && (
            <button type="button" className="button" onClick={() => drop(failed)}>
              Discard all {failed.length}
            </button>
          )}
        </section>
      )}

      {limits ? (
        <section className="meters">
          <Meter label="Requests today" used={limits.requests_today} cap={limits.requests_per_day} note="Spread them through the day." />
          <Meter label="Requests, last 7 days" used={limits.requests_week} cap={limits.requests_per_week} note="This is the limit LinkedIn enforces." />
          <Meter label="Open-profile messages today" used={limits.open_today} cap={limits.open_per_day} note="Free messages. They do not use up requests." />
          {queue.length > failed.length && <p className="meters-note">These counts include the changes saved on this device.</p>}
        </section>
      ) : (
        <p className="empty">{loading ? "Loading your list" : "No numbers yet. Open this page once while the server is running and they are saved for next time."}</p>
      )}

      <section className="people">
        <div className="filters" role="tablist" aria-label="Who to show">
          {FILTERS.map(([value, text]) => (
            <button
              key={value}
              type="button"
              role="tab"
              aria-selected={filter === value}
              className={filter === value ? "active" : ""}
              onClick={() => {
                setFilter(value);
                setShown(PAGE);
              }}
            >
              <span>{text}</span>
              <b>{counts[value]}</b>
            </button>
          ))}
        </div>
        <input
          className="search"
          type="search"
          inputMode="search"
          enterKeyHint="search"
          placeholder="Search name, company, niche or location"
          aria-label="Search people"
          value={q}
          onChange={(e) => {
            setQ(e.target.value);
            setShown(PAGE);
          }}
        />

        {people.length === 0 ? (
          <p className="empty">
            {base.length === 0
              ? "Nobody is loaded on this device yet."
              : q.trim()
                ? "Nobody matches that search."
                : filter === "due"
                  ? "Nothing is waiting on you. Send today's requests."
                  : "Nobody here."}
          </p>
        ) : (
          <ul className="cards">
            {people.slice(0, shown).map((p) => (
              <Card key={p.id} p={p} busy={Boolean(busy[p.id])} waiting={waitingById[p.id] || 0} onStage={setStage} onNote={setNote} />
            ))}
          </ul>
        )}
        {people.length > shown && (
          <button type="button" className="button wide" onClick={() => setShown(shown + PAGE)}>
            Show {Math.min(PAGE, people.length - shown)} more of {people.length}
          </button>
        )}
      </section>

      <footer className="foot">
        <p>
          {savedAt ? `List saved ${moment(savedAt)}. ` : ""}Follow-up 1 is due {followupDays[0]} days after the first message and follow-up 2 after {followupDays[1]}. This app never
          sends anything on LinkedIn.
        </p>
        <div className="foot-actions">
          <button type="button" className="link" disabled={loading || syncing} onClick={refresh}>
            {loading ? "Refreshing" : "Refresh"}
          </button>
          <button type="button" className="link" onClick={pickTheme}>
            Theme: {theme}
          </button>
          {passcodeUsed && (
            <button type="button" className="link" onClick={signOut}>
              Sign out
            </button>
          )}
        </div>
      </footer>

      {notice && (
        <div className={`toast ${notice.tone}`} role="status">
          <span>{notice.text}</span>
          {notice.undo && (
            <button type="button" onClick={() => undo(notice.undo)}>
              Undo
            </button>
          )}
          <button type="button" aria-label="Dismiss" onClick={() => setNotice(null)}>
            Close
          </button>
        </div>
      )}
    </main>
  );
}
