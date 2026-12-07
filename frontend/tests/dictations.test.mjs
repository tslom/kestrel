// lib/dictations.js under node; backend/tests/test_console_models.py runs it.
import { test, beforeEach } from "node:test";
import assert from "node:assert/strict";

const store = new Map();
globalThis.localStorage = {
  getItem: (k) => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => store.set(k, String(v)),
  removeItem: (k) => store.delete(k),
};
const { DICT_MAX, agoShort, readDictations, rememberDictation } = await import("../src/lib/dictations.js");

beforeEach(() => store.clear());

test("newest first, a repeat moves up instead of doubling, capped", () => {
  rememberDictation("text Eli", 1);
  rememberDictation("call mom", 2);
  const list = rememberDictation("text Eli", 3);
  assert.deepEqual(list.map((d) => d.text), ["text Eli", "call mom"]);
  for (let i = 0; i < DICT_MAX + 5; i++) rememberDictation(`n${i}`, 10 + i);
  assert.equal(readDictations().length, DICT_MAX);
});

test("blank transcripts and junk storage are ignored", () => {
  assert.deepEqual(rememberDictation("   "), []);
  store.set("kestrel.dictations", "{not json");
  assert.deepEqual(readDictations(), []);
});

test("ago is short", () => {
  assert.equal(agoShort(0, 30_000), "now");
  assert.equal(agoShort(0, 5 * 60_000), "5m");
  assert.equal(agoShort(0, 3 * 3_600_000), "3h");
  assert.equal(agoShort(0, 72 * 3_600_000), "3d");
});
