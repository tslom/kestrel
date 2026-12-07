import { useState } from "react";
import { postJSON } from "../lib/api";
import { broadcastRefresh, useWidgetData } from "../lib/refresh";
import WidgetError from "../ui/WidgetError.jsx";

// What the delete triggers kept (app/trash.py): restore puts the row back, a list with its items.

const TOPICS = ["lists", "debts", "watchlist"];
const KIND = { lists: "list", list_items: "item", debts: "debt", beers: "beer", watchlist: "watchlist" };

function daysLeft(iso) {
  return Math.max(0, Math.ceil((new Date(iso) - Date.now()) / 86400000));
}

function when(iso) {
  return new Date(iso).toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}

export function TrashList({ tables, empty = "Nothing deleted in the last 30 days." }) {
  const { data, error, reload } = useWidgetData("/api/trash", TOPICS);
  const [notice, setNotice] = useState(null);

  const rows = (data?.entries ?? []).filter((e) => !tables || tables.includes(e.tbl));

  function restore(e) {
    setNotice(null);
    postJSON(`/api/trash/${e.id}/restore`, {})
      .then((out) => {
        setNotice(out.tbl === "lists"
          ? `Restored ${out.name} with ${out.items} item${out.items === 1 ? "" : "s"}.`
          : `Restored “${out.label}”.`);
        broadcastRefresh(out.topic);
        return reload();
      })
      .catch((err) => setNotice(String(err.message || err)));
  }

  if (error) return <WidgetError error={error} />;
  if (!data) return <div className="skel" />;
  return (
    <div className="trash">
      {notice && <p className="widget-note" role="status">{notice}</p>}
      {rows.length === 0 && <p className="widget-empty">{empty}</p>}
      {rows.length > 0 && (
        <ul className="trash-list">
          {rows.map((e) => (
            <li key={e.id} className="check-row trash-row">
              <span className="check-tag">{KIND[e.tbl] || e.tbl}</span>
              <span className="check-body">
                <span className="check-name">{e.label}</span>
                {e.tbl === "lists" && (
                  <span className="check-meta">{e.items} item{e.items === 1 ? "" : "s"}</span>
                )}
                {e.tbl === "list_items" && (
                  <span className="check-meta">{e.list_name ? `on ${e.list_name}` : "its list is gone too"}</span>
                )}
                <span className="check-meta" title={`Gone for good in ${daysLeft(e.expires_at)} days`}>
                  deleted {when(e.deleted_at)}
                </span>
              </span>
              <button className="pbtn trash-restore" onClick={() => restore(e)}
                title={`Put “${e.label}” back`}>Restore</button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export default function TrashSheet() {
  return (
    <section className="widget trash-sheet">
      <header><h2>Trash <span className="widget-sub">kept 30 days</span></h2></header>
      <p className="widget-empty trash-intro">
        Deleted lists, list items, debts, beers and watchlist rows. Restore puts a row back where it was.
      </p>
      <TrashList />
    </section>
  );
}
