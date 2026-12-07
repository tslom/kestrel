// What the doc pane's reader shows: the transport bar, the menu on a selection, and the quick answer's card.
// State and handlers come from useDocReader.js. Design: DESIGN.md → Reading a document aloud.
import { useState } from "react";
import Icon from "../ui/icons.jsx";

export function ReaderBar({ reader, disabled }) {
  const { status, prefs, config } = reader;
  const active = status !== "idle";
  const going = status === "playing" || status === "loading";
  const note = reader.error ? reader.error
    : reader.preparing ? "Preparing the text…"
    : status === "saying" ? "Reading the answer"
    : status === "loading" ? `p.${reader.page ?? "…"} · loading`
    : active ? `p.${reader.page}`
    : reader.resumePage ? `Resume on p.${reader.resumePage}` : "Read aloud";
  return (
    <div className="rdr-bar" ref={reader.mounted}>
      <span className="rdr-transport">
        <button className="dp-x" onClick={() => reader.step(-1)} disabled={!active}
                aria-label="Previous sentence" title="Previous sentence · ←"><Icon name="arrowLeft" size={11} /></button>
        <button className="dp-x rdr-play" onClick={reader.toggle} disabled={disabled || status === "saying"}
                aria-label={going ? "Pause" : "Read aloud"} title={`${going ? "Pause" : "Read aloud"} · Space`}>
          <Icon name={going ? "pause" : "play"} size={13} /></button>
        <button className="dp-x" onClick={() => reader.step(1)} disabled={!active}
                aria-label="Next sentence" title="Next sentence · →"><Icon name="arrowRight" size={11} /></button>
      </span>
      <span className={`rdr-note${reader.error ? " doc-bad" : ""}`} title={note}>{note}</span>
      <label className="rdr-skip" title="Leave out inline citations, footnotes, small print and the reference list">
        <input type="checkbox" checked={prefs.skip} onChange={(e) => reader.setSkip(e.target.checked)} />
        Skip citations
      </label>
      <span className="rdr-speed" title="Speed · [ and ]">
        <button className="dp-x" onClick={() => reader.setSpeed(prefs.speed - 0.1)} aria-label="Slower">−</button>
        <span className="rdr-rate">{prefs.speed.toFixed(1)}×</span>
        <button className="dp-x" onClick={() => reader.setSpeed(prefs.speed + 0.1)} aria-label="Faster">+</button>
      </span>
      <select className="dpn-pick rdr-voice" value={reader.voice || ""} aria-label="Voice" title="Voice"
              onChange={(e) => reader.setVoice(e.target.value)}>
        {!config && <option value="">Voice…</option>}
        {config?.voices.map((v) => <option key={v.id} value={v.id}>{v.label}</option>)}
      </select>
    </div>
  );
}

export function SelectionMenu({ reader }) {
  const { menu, config } = reader;
  if (!menu || !config) return null;
  return (
    <div className="rdr-pop" role="menu" style={{ left: menu.x, top: menu.y }}
         onMouseDown={(e) => e.preventDefault()}>
      {config.actions.map((a) => (
        <button key={a.id} role="menuitem" onClick={() => reader.act(a)} title={`${a.label} · ${a.key.toUpperCase()}`}>
          {a.label}</button>
      ))}
      <button role="menuitem" onClick={reader.readFromSelection} title="Start reading aloud at this sentence">
        <Icon name="play" size={10} /> Read from here</button>
    </div>
  );
}

export function AnswerCard({ reader }) {
  const { card } = reader;
  const [question, setQuestion] = useState("");
  if (!card) return null;
  return (
    <div className="rdr-card" role="status">
      <div className="rdr-card-head">
        <b>{card.action.label.replace("…", "")}</b>
        <span className="rdr-quote" title={card.text}>“{card.text}”</span>
        <button className="dp-x" onClick={reader.closeCard} aria-label="Close the answer" title="Close · Esc">
          <Icon name="close" size={11} /></button>
      </div>
      {card.phase === "question" && (
        <form className="rdr-ask" onSubmit={(e) => { e.preventDefault(); if (question.trim()) reader.ask(question.trim()); }}>
          <input autoFocus value={question} onChange={(e) => setQuestion(e.target.value)}
                 placeholder="Ask about the selection…" aria-label="Your question about the selection" />
          <button type="submit" disabled={!question.trim()}>Ask</button>
        </form>
      )}
      {card.phase === "loading" && <p className="rdr-answer rdr-wait">Thinking…</p>}
      {card.phase === "error" && <p className="rdr-answer doc-bad">Couldn’t answer: {card.error}</p>}
      {card.phase === "done" && (
        <>
          {card.question && <p className="rdr-asked">{card.question}</p>}
          <p className="rdr-answer">{card.answer}</p>
          <div className="rdr-card-acts">
            <button onClick={reader.sayAnswer}><Icon name="volume" size={11} /> Read it</button>
            <button onClick={reader.sendToChat} title="Put the selection in the composer to ask the console">Send to chat</button>
          </div>
        </>
      )}
    </div>
  );
}
