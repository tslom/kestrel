import { useWidgetData } from "../lib/refresh";
import { NEEDS, QUIET } from "../lib/salience";
import { OWED, age } from "../lib/asks.js";
import { GLANCE } from "../lib/glance.js";

// The email card is a tile (its glance below) over the Email sheet (EmailSheet.jsx), where the queue is worked.
export function useEmailCard() {
  // Topic "email": the review queue broadcasts after every action. /api/email/queue is an app.db read.
  const { data: queue, error, reload, busy: refreshing } =
    useWidgetData("/api/email/queue", "email");

  // The queue is the whole card: either it's asking for something or it isn't.
  const level = !queue ? null : queue.count > 0 ? NEEDS : QUIET;
  const summary = !queue?.count ? "inbox reviewed"
    : `${queue.count} to review${queue.unread ? ` · ${queue.unread} unread` : ""}`;

  // One row for the whole queue (seventeen would bury the list); the reason names the oldest.
  const oldest = queue?.cards.reduce(
    (o, c) => (!o || c.received < o.received ? c : o), null);
  const asks = queue?.count ? [{
    id: "email:review", card: "email", tier: OWED, kind: "",
    title: summary,
    why: oldest ? `oldest: “${oldest.subject}” · waiting ${age(oldest.received)}` : "",
    acts: [{ label: "Review", style: "go", sheet: "email" }],
  }] : [];

  return { queue, error, reload, refreshing, level, summary, asks };
}

GLANCE.email = ({ queue }) => {
  if (!queue) return null;
  if (!queue.count) return { big: null, unit: "Inbox reviewed", line: "nothing waiting" };
  const top = queue.cards[0];
  return { big: String(queue.count), unit: "to review",
           line: top ? `${top.from_name || top.from_addr} · ${top.subject}` : "" };
};
