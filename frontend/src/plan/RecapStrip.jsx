import Icon from "../ui/icons.jsx";

// "While you were away": one row under the top bar after ten minutes or more elsewhere (DESIGN.md → Tab attention).
const WORD = { needs: "needs you", yourturn: "your turn", done: "finished" };
const nameOf = (t) => (t.name || t.title || t.goal || "a tab").replace(/\s+/g, " ").slice(0, 32);
const awayFor = (ms) => (ms < 3600e3 ? `${Math.round(ms / 60000)} min` : `${Math.round(ms / 3600e3)} h`);

export default function RecapStrip({ recap, onShow, onDismiss, handled, onHandled }) {
  if (!recap || (!recap.items.length && !handled)) return null;
  return (
    <div className="recap" role="status">
      <span className="recap-title">While you were away <i>{awayFor(recap.away)}</i></span>
      {recap.items.map(({ tab, kind }) => (
        <button key={tab.id} className={`recap-chip ${kind}`} onClick={() => { onShow(tab.id); }}
          title={tab.goal ? `Started on: ${tab.goal}` : undefined}>
          <span className="recap-dot" />{nameOf(tab)} <em>{WORD[kind]}</em>
        </button>
      ))}
      {handled > 0 && <button className="recap-chip handled" onClick={onHandled}>{handled} handled for you</button>}
      <span className="grow" />
      <button className="cx-icon-btn" aria-label="Dismiss the recap" title="Dismiss" onClick={onDismiss}>
        <Icon name="close" size={12} /></button>
    </div>
  );
}
