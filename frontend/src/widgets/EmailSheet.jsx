import { useCallback, useRef, useState } from "react";
import { useWidgetData } from "../lib/refresh";
import { useDebounce } from "../lib/timers.js";
import EmailReader from "../ui/EmailReader.jsx";
import { fetchJSON } from "../lib/api";
import RangePicker from "../ui/RangePicker.jsx";
import Band from "../ui/Band.jsx";
import Icon from "../ui/icons.jsx";
import RefreshButton from "../ui/RefreshButton.jsx";
import { Bars, RankBars, Stat, rankNote } from "../ui/charts.jsx";
import { useSheetData } from "../lib/sheet.js";
import { capRows } from "../lib/pin.js";
import { pinEmail, dragEmail, shortLabel } from "../lib/emailPin.js";
import { useGoogleAddresses } from "../lib/googleLinks";
import { fmtDay, fmtTime, shortDay } from "../lib/time";
import { dragPin } from "../lib/drag.js";
import { useReviewQueue, TriageBar, recFor, fmtWhen, KEYS } from "./EmailReview.jsx";

// Email: Review (the queue, one decision per message), All mail (a range, searchable) and Stats, each a
// list beside the message it has selected. Design: DESIGN.md → `frontend/src/widgets/EmailSheet.jsx`.
const VIEWS = [null];
const TOP_SENDERS = 10;
const typing = (t) => /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName) || t.isContentEditable;
// Module-level so it runs once per mount: the panes hold the keys, and a re-render mustn't take focus back.
const focusOnMount = (el) => el?.focus({ preventScroll: true });

function Row({ m, on, onPick, onPin, when, rec }) {
  return (
    <li className={`mail-row${on ? " on" : ""}${m.unread ? " unread" : ""}`} {...dragEmail(m)}>
      <button className="mail-row-open" onClick={() => onPick(m.id)} aria-current={on || undefined}>
        <span className="mail-dot" aria-label={m.unread ? "unread" : undefined} />
        <span className="mail-who">{m.from_name || m.from || m.from_addr}</span>
        <span className="mail-when">{when}</span>
        <span className="mail-subject">{m.subject}</span>
        {(m.summary || m.snippet) && <span className="mail-gist">{m.summary || m.snippet}</span>}
        {rec && <span className={`mail-rec ${rec}`}>{rec}</span>}
      </button>
      <button className="pin-mini" onClick={() => pinEmail(onPin, m)}
        title="Attach this email to your next console message"><Icon name="pin" /></button>
    </li>
  );
}

function Review({ rq, onPin, sel, setSel }) {
  const [labels, setLabels] = useState({});
  const cards = rq.queue?.cards || [];
  const card = cards.find((c) => c.id === sel) || cards[0];
  const label = card && (labels[card.id] ?? card.label);
  // After an action the next message is selected, not the top of the list.
  const act = (action) => {
    if (!card) return;
    const i = cards.indexOf(card);
    setSel((cards[i + 1] || cards[i - 1])?.id ?? null);
    rq.act(card, action, label);
  };

  if (rq.error && !rq.queue) return <p className="widget-error">{rq.error}</p>;
  if (!rq.queue) return <p className="widget-empty">Loading…</p>;
  if (!cards.length) {
    return <p className="widget-empty email-done"><Icon name="checkCircle" size={15} /> Inbox reviewed — nothing waiting.</p>;
  }
  return (
    <div className="mail-panes" tabIndex={-1} ref={focusOnMount} onKeyDown={(e) => {
      if (typing(e.target) || e.metaKey || e.ctrlKey || e.altKey) return;
      const i = cards.indexOf(card);
      const go = { ArrowDown: cards[i + 1], ArrowUp: cards[i - 1], j: cards[i + 1] }[e.key];
      const action = Object.keys(KEYS).find((a) => KEYS[a] === e.key)
        || (e.key === "Enter" && e.target.tagName !== "BUTTON" ? recFor(card) : null);
      if (go) { e.preventDefault(); setSel(go.id); }
      else if (action) { e.preventDefault(); act(action); }
    }}>
      <ul className="mail-list" aria-label="To review">
        {cards.map((c) => <Row key={c.id} m={c} on={c === card} onPick={setSel} onPin={onPin}
          when={fmtWhen(c.received)} rec={recFor(c)} />)}
      </ul>
      <EmailReader key={card.id} id={card.id} row={card} inline
        tools={<TriageBar card={card} labels={rq.labels} label={label} busy={rq.busy === card.id}
          onLabel={(n) => setLabels((l) => ({ ...l, [card.id]: n }))} onAct={act} />} />
    </div>
  );
}

// Finding a message again: ranked over every cached message, not the range; Gmail's search is one click further.
function useMailSearch() {
  const [q, setQ] = useState("");
  const [label, setLabel] = useState("");
  const { data: labelList } = useWidgetData("/api/email/labels");
  const labels = labelList || [];
  const [res, setRes] = useState(null);
  const [error, setError] = useState(null);
  const seq = useRef(0);
  const run = useCallback((text, lab, gmail) => {
    const mine = ++seq.current;          // a slow answer to an old query loses
    const params = new URLSearchParams({ q: text });
    if (lab) params.set("label", lab);
    if (gmail) params.set("gmail", "true");
    fetchJSON(`/api/email/search?${params}`)
      .then((r) => { if (mine === seq.current) { setRes(r); setError(null); } })
      .catch((e) => { if (mine === seq.current) setError(e.message); });
  }, []);
  const asking = Boolean(q.trim() || label);
  useDebounce(() => {
    if (!asking) { seq.current++; setRes(null); setError(null); return; }
    run(q, label, false);
  }, asking ? 250 : 0, [q, label, run]);
  return { q, setQ, label, setLabel, labels, res: asking ? res : null, error: asking ? error : null,
           gmail: () => run(q, label, true) };
}

function SearchField({ s }) {
  return (
    <label className="mail-search">
      <Icon name="search" size={13} />
      <input value={s.q} placeholder="Find mail"
        onChange={(e) => s.setQ(e.target.value)}
        onKeyDown={(e) => { if (e.key === "Escape" && (s.q || s.label)) { e.stopPropagation(); s.setQ(""); s.setLabel(""); } }} />
      <select value={s.label} onChange={(e) => s.setLabel(e.target.value)} aria-label="Only this label">
        <option value="">all labels</option>
        {s.labels.map((l) => <option key={l.name} value={l.name}>{shortLabel(l.name)}</option>)}
      </select>
    </label>
  );
}

function AllMail({ mail, s, onPin, sel, setSel, loading, error }) {
  useGoogleAddresses();
  const found = s.res;
  const list = found ? found.data : mail;
  const m = list.find((x) => x.id === sel) || list[0];
  const byDay = new Map();
  for (const x of list) {
    if (!byDay.has(x.day)) byDay.set(x.day, []);
    byDay.get(x.day).push(x);
  }
  if (error && !found) return <p className="widget-error">{error}</p>;
  if (loading && !list.length) return <p className="widget-empty">Loading…</p>;
  return (
    <div className="mail-panes" tabIndex={-1} ref={focusOnMount} onKeyDown={(e) => {
      if (typing(e.target) || !m) return;
      const i = list.indexOf(m);
      const go = { ArrowDown: list[i + 1], ArrowUp: list[i - 1], j: list[i + 1], k: list[i - 1] }[e.key];
      if (go) { e.preventDefault(); setSel(go.id); }
    }}>
      <div className="mail-list-wrap">
        {s.error && <p className="widget-error">{s.error}</p>}
        {found && <p className="mail-found">{found.count} found{found.gmail ? " · incl. Gmail" : ""}
          {!found.gmail && s.q.trim() && !s.label && <> · <button className="link" onClick={s.gmail}>search Gmail too</button></>}</p>}
        {!list.length && <p className="widget-empty">{found ? "Nothing matches." : "No mail in this range."}</p>}
        {[...byDay.entries()].map(([day, msgs]) => (
          <section key={day} {...dragPin(`email · ${fmtDay(day)}`, capRows(msgs))}>
            <h3 className="mail-day">{fmtDay(day)}<span>{msgs.length}</span></h3>
            <ul className="mail-list">
              {msgs.map((x) => <Row key={x.id} m={x} on={x === m} onPick={setSel} onPin={onPin}
                when={found ? fmtDay(x.day) : fmtTime(x.received)} />)}
            </ul>
          </section>
        ))}
      </div>
      {m ? <EmailReader key={m.id} id={m.id} row={m} inline /> : <div className="email-reader inline empty" />}
    </div>
  );
}

function Stats({ mail, range }) {
  const unread = mail.filter((m) => m.unread);
  const inbox = mail.filter((m) => m.in_inbox);
  const byDay = new Map();
  for (const m of mail) {
    const cur = byDay.get(m.day) || { read: 0, unread: 0 };
    cur[m.unread ? "unread" : "read"] += 1;
    byDay.set(m.day, cur);
  }
  const dayBars = [...byDay.entries()].sort(([a], [b]) => a.localeCompare(b))
    .map(([day, v]) => ({ key: day, label: shortDay(day), v }));
  const bySender = new Map();
  for (const m of mail) {
    const cur = bySender.get(m.from) || { from: m.from, count: 0, unread: 0 };
    cur.count += 1;
    if (m.unread) cur.unread += 1;
    bySender.set(m.from, cur);
  }
  const senders = [...bySender.values()].sort((a, b) => b.count - a.count);
  const days = byDay.size;
  return (
    <div className="mail-stats">
      <Band title="Mail" note={`${mail.length}`} pin={[`email · ${range}`, capRows(mail)]}>
        <div className="hero-row">
          <Stat value={mail.length.toLocaleString()} label="Messages" sub={days > 1 ? `${Math.round(mail.length / days)}/day` : ""} />
          <Stat value={unread.length.toLocaleString()} label="Unread"
            sub={mail.length ? `${Math.round((unread.length / mail.length) * 100)}%` : ""} />
          <Stat value={inbox.length.toLocaleString()} label="Still in inbox"
            sub={mail.length - inbox.length ? `${mail.length - inbox.length} filed` : ""} />
          <Stat value={senders.length.toLocaleString()} label="Senders" />
        </div>
        <Bars items={dayBars} series={[{ key: "read", label: "read", cls: "seg-read" }, { key: "unread", label: "unread", cls: "seg-unread" }]}
          pin={(it) => [`email · ${it.label}`, capRows(mail.filter((m) => m.day === it.key))]} empty="No mail in this range." />
      </Band>
      <Band title="Senders" note={rankNote(TOP_SENDERS, senders.length)}>
        <RankBars rows={senders.slice(0, TOP_SENDERS).map((x) => ({
          key: x.from, label: x.from, value: x.count,
          title: x.unread ? `${x.from} · ${x.unread} unread` : x.from,
          data: { from: x.from, count: x.count, unread: x.unread },
        }))} pinLabel={(r) => `sender · ${r.label}`} empty="No mail in this range." />
      </Band>
    </div>
  );
}

export default function EmailSheet({ onPin, start }) {
  const rq = useReviewQueue();
  const s = useMailSearch();
  const { ranges, range, pickRange, rows, error, loading, payloads, reload } = useSheetData("email", VIEWS, "this-week");
  const [view, setView] = useState(start || null);
  const [sel, setSel] = useState(null);
  const shown = view || (rq.queue && !rq.queue.count ? "all" : "review");
  const mail = payloads && !error ? rows() : [];
  const n = rq.queue?.count;
  const tab = (key, label, count) => (
    <button role="tab" aria-selected={shown === key} className={shown === key ? "on" : undefined}
      onClick={() => { setView(key); setSel(null); }}>{label}{count ? <i>{count}</i> : null}</button>
  );
  return (
    <div className="mail">
      <header className="sheet-head">
        <span className="seg" role="tablist">{tab("review", "Review", n)}{tab("all", "All mail")}{tab("stats", "Stats")}</span>
        {shown === "all" && <SearchField s={s} />}
        {shown !== "review" && !s.res && <RangePicker menu ranges={ranges} range={range} onPick={pickRange} />}
        <span className="grow" />
        {shown === "review" && rq.last && (
          <button className="pbtn ghost" onClick={rq.undo} title="Put the last one back in the inbox and the queue">
            <Icon name="undo" size={12} /> Undo {rq.last.action}</button>
        )}
        {shown === "review"
          ? <button className="pbtn ghost" onClick={rq.refresh} disabled={rq.refreshing} title="Sync Gmail and summarize new mail">
              {rq.refreshing ? "syncing…" : <><Icon name="refresh" size={12} /> Sync</>}</button>
          : <RefreshButton onClick={reload} busy={loading} />}
      </header>
      {rq.error && rq.queue && shown === "review" && <p className="widget-error">{rq.error}</p>}
      {shown === "review" && <Review rq={rq} onPin={onPin} sel={sel} setSel={setSel} />}
      {shown === "all" && <AllMail mail={mail} s={s} onPin={onPin} sel={sel} setSel={setSel} loading={loading} error={error} />}
      {shown === "stats" && (error ? <p className="widget-error">{error}</p> : <Stats mail={mail} range={range} />)}
    </div>
  );
}
