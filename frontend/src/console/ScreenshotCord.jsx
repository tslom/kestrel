import { useState } from "react";
import { useWidgetData } from "../lib/refresh";
import { useTicker } from "../lib/poll.js";
import Icon from "../ui/icons.jsx";

// The screenshot cord (round 3 item 29, an A/B behind Settings → Appearance): the newest Desktop screenshots
// stacked by the composer, fanned out on hover; click or drag one to attach. Files dropped on it wait on a shelf.
// Design: DESIGN.md → Tab attention.
export const CORD_KEY = "kestrel.cord";
export const DESK_MIME = "application/x-kestrel-desk";
const SHOWN = 6;
const preview = (name) => `/api/console/desktop/preview?name=${encodeURIComponent(name)}`;
const SHOT = /^(Screenshot|Screen Shot|CleanShot|Capture)/i;

export const cordOn = () => localStorage.getItem(CORD_KEY) === "1";

export default function ScreenshotCord({ onAttach, onFiles }) {
  const { data, reload } = useWidgetData("/api/console/desktop?limit=24");
  useTicker(reload, 30000, { catchUp: true });
  const [shelf, setShelf] = useState([]);
  const [over, setOver] = useState(false);
  const shots = (data?.files || []).filter((f) => f.image && SHOT.test(f.name)).slice(0, SHOWN);
  if (!shots.length && !shelf.length) return null;
  return (
    <div className={`cord${over ? " over" : ""}`} aria-label="Recent screenshots and the shelf"
      onDragOver={(e) => { if ([...e.dataTransfer.types].includes("Files")) { e.preventDefault(); e.stopPropagation(); setOver(true); } }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => {
        const files = [...(e.dataTransfer?.files || [])];
        if (!files.length) return;
        e.preventDefault();
        e.stopPropagation();
        setOver(false);
        setShelf((s) => [...files, ...s].slice(0, 12));
      }}>
      {shots.length > 0 && (
        <div className="cord-stack" style={{ "--n": shots.length }}>
          {shots.map((f, i) => (
            <button key={f.name} type="button" className="cord-shot" style={{ "--i": i }} draggable
              title={`${f.name} · click to attach`}
              onDragStart={(e) => { e.dataTransfer.setData(DESK_MIME, f.name); e.dataTransfer.effectAllowed = "copy"; }}
              onClick={() => onAttach(f.name)}>
              <img src={preview(f.name)} alt="" loading="lazy" draggable={false} />
            </button>
          ))}
        </div>
      )}
      {shelf.length > 0 && (
        <div className="cord-shelf" aria-label="Shelf">
          {shelf.map((f, i) => (
            <span key={`${f.name}-${i}`} className="cord-file">
              <button type="button" title={`${f.name} · click to attach`} onClick={() => { onFiles([f]); setShelf((s) => s.filter((x) => x !== f)); }}>
                <Icon name="paperclip" size={10} />{f.name}</button>
              <button type="button" aria-label={`Take ${f.name} off the shelf`} onClick={() => setShelf((s) => s.filter((x) => x !== f))}>
                <Icon name="close" size={9} /></button>
            </span>
          ))}
        </div>
      )}
    </div>
  );
}
