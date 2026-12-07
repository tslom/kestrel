// rigGuard.js: which proxied requests the verify rig refuses. backend/tests/test_rig_guard.py runs it.
import { test } from "node:test";
import assert from "node:assert/strict";
import { refusesWrite } from "../rigGuard.js";

const rig = { host: "localhost:5199", backendPort: "8788", rigWrites: false };

test("the rig reads freely", () => {
  for (const method of ["GET", "HEAD", "OPTIONS"]) assert.equal(refusesWrite({ ...rig, method }), false);
});

test("the rig refuses every write to the real backend", () => {
  for (const method of ["POST", "PATCH", "PUT", "DELETE"]) assert.equal(refusesWrite({ ...rig, method }), true);
});

test("KESTREL_RIG_WRITES can't open writes to the real backend on 8788", () => {
  assert.equal(refusesWrite({ ...rig, method: "POST", rigWrites: true }), true);
});

test("a scratch backend with writes switched on takes them", () => {
  assert.equal(refusesWrite({ ...rig, method: "POST", backendPort: "8799", rigWrites: true }), false);
  assert.equal(refusesWrite({ ...rig, method: "POST", backendPort: "8799", rigWrites: false }), true);
});

test("the user's own dev server writes as before", () => {
  assert.equal(refusesWrite({ ...rig, method: "POST", host: "localhost:5173" }), false);
  assert.equal(refusesWrite({ ...rig, method: "POST", host: "127.0.0.1:5173" }), false);
});
