// lib/scheduleRun.js under node's test runner; backend/tests/test_schedules.py runs it.
import { test, beforeEach } from "node:test";
import assert from "node:assert/strict";

const store = new Map();
globalThis.localStorage = {
  getItem: (k) => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => store.set(k, String(v)),
  removeItem: (k) => store.delete(k),
};
const { runDue } = await import("../src/lib/scheduleRun.js");

function fakeApi({ ranFails = 0 } = {}) {
  const calls = [];
  let ran = false;                  // the backend lists it until a /ran moves next_at
  const api = {
    t: 0,
    now: () => api.t,
    fetchJSON: async () => ({ due: ran ? [] : [{ id: 7 }] }),
    postJSON: async (url, body) => {
      calls.push(url);
      if (url.endsWith("/claim")) return { ok: true, schedule: { mode: "general", brief: "b" } };
      if (url.endsWith("/ran")) {
        if (ranFails-- > 0) throw new Error("backend reloading");
        assert.equal(body.tab, "tab-1");
        ran = true;
        return {};
      }
      throw new Error(url);
    },
  };
  return { api, calls };
}

beforeEach(() => store.clear());

test("a /ran that failed is retried, and the claim that lapsed meanwhile opens no second tab", async () => {
  const { api, calls } = fakeApi({ ranFails: 1 });
  const opened = [];
  const handOff = (spec) => { opened.push(spec); return { ok: true, id: "tab-1" }; };
  await runDue(handOff, api);
  assert.equal(opened.length, 1);
  assert.equal(store.size, 1);
  // Five minutes on: the backend still lists it as due (next_at never moved).
  await runDue(handOff, api);
  assert.equal(opened.length, 1);
  assert.deepEqual(calls, ["/api/schedules/7/claim", "/api/schedules/7/ran", "/api/schedules/7/ran"]);
  assert.equal(store.size, 0);
});

test("while /ran keeps failing, a due listing of the same prompt is skipped", async () => {
  const { api, calls } = fakeApi({ ranFails: 2 });
  const opened = [];
  const handOff = (spec) => { opened.push(spec); return { ok: true, id: "tab-1" }; };
  await runDue(handOff, api);
  await runDue(handOff, api);
  assert.equal(opened.length, 1);
  assert.equal(calls.filter((c) => c.endsWith("/claim")).length, 1);
});

test("a /ran that lands first time leaves nothing pending", async () => {
  const { api } = fakeApi();
  let n = 0;
  await runDue(() => ({ ok: true, id: "tab-1", n: ++n }), api);
  assert.equal(n, 1);
  assert.equal(store.size, 0);
});

test("a refused handoff isn't remembered, so the lapsed claim offers it again", async () => {
  const { api, calls } = fakeApi();
  await runDue(() => ({ ok: false }), api);
  assert.equal(store.size, 0);
  assert.deepEqual(calls, ["/api/schedules/7/claim"]);
});

test("a /ran that never lands is dropped after hours, not retried forever", async () => {
  const { api } = fakeApi({ ranFails: 99 });
  await runDue(() => ({ ok: true, id: "tab-1" }), api);
  assert.equal(store.size, 1);
  api.t = 7 * 3600_000;
  api.fetchJSON = async () => ({ due: [] });
  await runDue(() => ({ ok: true, id: "tab-1" }), api);
  assert.equal(store.size, 0);
  process.exitCode = 0;
});
