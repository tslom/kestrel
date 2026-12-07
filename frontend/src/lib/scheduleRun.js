// One pass of the scheduled-prompt runner (lib/schedules.js holds the clock).
// A tab that opened but whose /ran didn't land is remembered here and retried,
// so the lapsing claim can't open it a second time.

const KEY = "schedules:ran-pending";
const GIVE_UP_MS = 6 * 3600_000;

function readPending() {
  try { return JSON.parse(localStorage.getItem(KEY) || "{}") || {}; } catch { return {}; }
}

function writePending(p) {
  if (Object.keys(p).length) localStorage.setItem(KEY, JSON.stringify(p));
  else localStorage.removeItem(KEY);
}

async function landRan(api, pending, id) {
  try {
    await api.postJSON(`/api/schedules/${id}/ran`, { tab: pending[id].tab });
    delete pending[id];
  } catch { /* backend away: the next pass tries again */ }
  if (pending[id] && api.now() - pending[id].at > GIVE_UP_MS) delete pending[id];
  writePending(pending);
}

export async function runDue(handOff, api) {
  const pending = readPending();
  for (const id of Object.keys(pending)) await landRan(api, pending, id);
  const { due = [] } = await api.fetchJSON("/api/schedules/due");
  for (const d of due) {
    if (String(d.id) in pending) continue;
    const { ok, schedule: s } = await api.postJSON(`/api/schedules/${d.id}/claim`, {});
    if (!ok || !s) continue;
    const res = handOff({ mode: s.mode, project: s.project_path || null,
                          brief: s.brief, from: null, model: s.model || null });
    if (!res?.ok) continue;
    pending[d.id] = { tab: res.id ?? null, at: api.now() };
    writePending(pending);
    await landRan(api, pending, String(d.id));
  }
}
