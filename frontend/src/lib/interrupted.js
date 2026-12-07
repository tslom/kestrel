// Tabs cut off mid-work and the "continue" each is sent on Resume: a quit or the reaper (console_work.py), or the usage limit.
// Nothing but the limit resumes on its own; the model has to look before it redoes anything. DESIGN.md → `app/console_work.py`.

const kindLabel = (k) => (/bash|shell/.test(k || "") ? "background command" : "background agent");

// "a turn and 2 background agents" — what the row and the tab's banner say.
export function cutWhat(row) {
  const parts = [];
  if (row.turn) parts.push("a turn");
  const agents = (row.agents || []).filter((a) => kindLabel(a.kind) === "background agent").length;
  const shells = (row.agents || []).length - agents;
  if (agents) parts.push(`${agents} background agent${agents === 1 ? "" : "s"}`);
  if (shells) parts.push(`${shells} background command${shells === 1 ? "" : "s"}`);
  return parts.join(" and ") || "its work";
}

export const cutWhy = (row) => (["reaped", "restarted"].includes(row?.boot) ? row.boot : "quit");

const WHO = {
  reaped: { short: "Closed after 3h alone mid-turn", long: "Kestrel closed this tab after 3 hours with no window on it",
            resume: "Kestrel closed this session after 3 hours with no window on it", title: "Kestrel closed it" },
  restarted: { short: "Restarted for new code mid-turn", long: "Kestrel restarted to load new code while this tab was working",
               resume: "Kestrel restarted to load new code", title: "Kestrel restarted to load new code" },
  quit: { short: "Kestrel quit mid-turn", long: "Kestrel quit while this tab was working",
          resume: "Kestrel quit", title: "Kestrel quit" },
};

export function cutLine(row, { short = false } = {}) {
  const who = WHO[cutWhy(row)][short ? "short" : "long"];
  return `${who}, which cut off ${cutWhat(row)}`;
}

export const LIMIT_RESUME_TEXT = "Continue where you left off: the usage limit cut the last turn off mid-work.";

// One tab, one resume: a quit's or reaper's row (a click) outranks the usage limit's banner and its auto-resume.
export function cutOff({ limited, row, busy }) {
  if (busy) return null;
  if (row) return cutWhy(row);
  return limited ? "limit" : null;
}

export function resumeText(row) {
  const who = WHO[cutWhy(row)].resume;
  const lines = [row.turn
    ? `${who} while you were working, which cut your last turn off mid-work.`
    : `${who} while background work you started was still running.`];
  const agents = row.agents || [];
  if (agents.length) {
    lines.push("", "These were stopped with it:");
    for (const a of agents)
      lines.push(`- ${kindLabel(a.kind)} ${a.description ? `"${a.description}"` : ""}${a.id ? ` (${a.id})` : ""}`.replace(/ {2,}/g, " "));
  }
  lines.push("", "Pick up where you left off. Before redoing anything, check what already landed: "
    + "partial output files, what the stopped agents and commands wrote, and the worktree's "
    + "git status and diff. Restart only what didn't finish.");
  return lines.join("\n");
}

// The rows Resume can act on: a tab whose console is mounted. A resting one keeps its row until it's back.
export function interruptedRows(rows, tabs, { gone, mounted }) {
  const open = new Map(tabs.map((t, i) => [t.id, { t, n: i + 1 }]));
  return (rows || [])
    .filter((r) => open.has(r.tab) && mounted(open.get(r.tab).t) && !gone.has(r.tab))
    .map((r) => ({ ...r, ...open.get(r.tab) }));
}

export function interruptedTitle(rows) {
  const whys = new Set(rows.map(cutWhy));
  const when = whys.size === 1 ? WHO[[...whys][0]].title.replace(/^Kestrel/, "when Kestrel") : "by Kestrel";
  return rows.length === 1 ? `A tab was interrupted ${when}` : `${rows.length} tabs were interrupted ${when}`;
}
