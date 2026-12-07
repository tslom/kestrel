import { useRef, useState } from "react";
import { CARD_NAME } from "../widgets/cards.js";
import { glanceOf, toneOf } from "../lib/glance.js";
import { grow } from "../lib/morph.js";
import { sheetFor } from "../widgets/views.jsx";

// A card collapsed to a glance (lib/glance.js) with its ask on it; a click grows it into its sheet.
// Design: DESIGN.md → Tiles. The whole tile is one button under the ask's own buttons.


const fromConsole = (a) => String(a.id).startsWith("console:");

function TileAsk({ a, more, act, snooze, open, said }) {
  const [later, setLater] = useState(false);
  const opts = snooze && !fromConsole(a) ? snooze.options(a) : [];
  // The ask's title often is the glance ("39 to review"); then its reason is the line.
  const title = a.title && a.title !== said.name && !said.fact.includes(a.title) && !a.title.startsWith(said.fact)
    ? a.title : null;
  const run = (x) => (x.open ? open() : act(a, x));
  return (
    <div className="tile-ask" onKeyDown={(e) => {
      if (e.key === "Escape" && later) { e.stopPropagation(); setLater(false); }
    }}>
      {title && <p className="tile-line tile-ask-title">{title}</p>}
      {a.why && <p className="tile-sub" title={a.why}>{a.why}</p>}
      <div className="tile-acts" role={later ? "group" : undefined} aria-label={later ? "Snooze until" : undefined}>
        {later ? (
          <>
            {opts.map((o) => <button key={o.label} className="pbtn" title={o.hint}
              onClick={() => { setLater(false); snooze.run(a, o); }}>{o.label}</button>)}
            <button className="pbtn ghost" onClick={() => setLater(false)}>Cancel</button>
          </>
        ) : (
          <>
            {a.acts.slice(0, 2).map((x, i) => (
              <button key={x.label} className={`pbtn${i === 0 ? " go" : ""}`} onClick={() => run(x)}>{x.label}</button>
            ))}
            {opts.length > 0 && <button className="pbtn ghost" onClick={() => setLater(true)} title="Snooze it">Later</button>}
            {more > 0 && <span className="tile-more">+{more} more</span>}
          </>
        )}
      </div>
    </div>
  );
}

export default function Tile({ id, card, asks, act, snooze, openFull, focus, snoozed }) {
  const g = glanceOf(id, card);
  const tone = snoozed ? "" : toneOf(card);
  const key = sheetFor(id);
  const self = useRef(null);
  const scrolled = useRef(false);
  const open = () => grow(self.current, () => openFull(key));
  const fact = [g.big, g.unit].filter(Boolean).join(" ");
  const [ask] = asks;
  return (
    <article className={`tile${tone ? ` ${tone}` : ""}${focus ? " focus" : ""}`} data-card={id} data-tile-sheet={key}
      ref={(el) => {
        self.current = el;
        if (el && focus && !scrolled.current) { scrolled.current = true; el.scrollIntoView({ block: "nearest", behavior: "smooth" }); }
        if (!focus) scrolled.current = false;
      }}>
      <button className="tile-open" onClick={open} aria-label={`${CARD_NAME[id]}: ${fact || card?.summary || ""}. Open`} />
      <header className="tile-head">
        <span className="tile-name">{CARD_NAME[id]}</span>
        {snoozed && <span className="tile-snoozed">snoozed</span>}
        <span className="tile-dot" aria-hidden="true" />
      </header>
      <div className="tile-fact">
        {g.big && <b>{g.big}</b>}
        {g.unit && <span className={g.big ? "" : "alone"}>{g.unit}</span>}
      </div>
      {ask ? <TileAsk a={ask} more={asks.length - 1} act={act} snooze={snooze} open={open}
                said={{ name: CARD_NAME[id], fact }} />
        : <>
            {g.line && <p className="tile-line">{g.line}</p>}
            {g.sub && <p className="tile-sub">{g.sub}</p>}
          </>}
    </article>
  );
}
