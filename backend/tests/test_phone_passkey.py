"""Face ID before typed text (app/phone_passkey.py), driven by a software authenticator
that signs exactly what a phone's platform passkey would."""

import hashlib
import json
import os
from datetime import datetime, timedelta

import cbor2
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url

from app import console_link, phone, phone_passkey
from tests.test_phone import TS, DoorClient, FakeLink, _card, _paired, _with_reply

URL = "https://mac.example.ts.net:8443"
RP = "mac.example.ts.net"
UP, UV, AT = 0x01, 0x04, 0x40


class Authenticator:
    def __init__(self, uv=True):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.cred = os.urandom(16)
        self.count = 0
        self.uv = uv

    def _client(self, kind, options, origin):
        return json.dumps({"type": kind, "challenge": options["challenge"], "origin": origin}).encode()

    def _flags(self, extra=0):
        return bytes([UP | (UV if self.uv else 0) | extra])

    def create(self, options, origin=URL, rp=RP):
        nums = self.key.public_key().public_numbers()
        cose = cbor2.dumps({1: 2, 3: -7, -1: 1, -2: nums.x.to_bytes(32, "big"), -3: nums.y.to_bytes(32, "big")})
        auth = (hashlib.sha256(rp.encode()).digest() + self._flags(AT) + self.count.to_bytes(4, "big")
                + bytes(16) + len(self.cred).to_bytes(2, "big") + self.cred + cose)
        att = cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": auth})
        cid = bytes_to_base64url(self.cred)
        return {"id": cid, "rawId": cid, "type": "public-key",
                "response": {"clientDataJSON": bytes_to_base64url(self._client("webauthn.create", options, origin)),
                             "attestationObject": bytes_to_base64url(att)}}

    def get(self, options, origin=URL, rp=RP, key=None):
        self.count += 1
        auth = hashlib.sha256(rp.encode()).digest() + self._flags() + self.count.to_bytes(4, "big")
        client = self._client("webauthn.get", options, origin)
        sig = (key or self.key).sign(auth + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256()))
        cid = bytes_to_base64url(self.cred)
        return {"id": cid, "rawId": cid, "type": "public-key",
                "response": {"clientDataJSON": bytes_to_base64url(client),
                             "authenticatorData": bytes_to_base64url(auth),
                             "signature": bytes_to_base64url(sig)}}


@pytest.fixture
def door(dbfile, monkeypatch):
    phone._set("owner_login", ME)
    phone._pair.clear()
    monkeypatch.setattr(console_link, "links", {})
    monkeypatch.setattr(phone, "phone_url", lambda ts=None: URL)
    return DoorClient(phone.door, headers=TS)


ME = TS["Tailscale-User-Login"]


def _register(door, auth, a):
    opts = door.post("/api/passkey/options", json={"purpose": "register"}, headers=auth).json()
    assert opts["authenticatorSelection"]["userVerification"] == "required"
    assert opts["authenticatorSelection"]["authenticatorAttachment"] == "platform"
    return door.post("/api/passkey/register", json={"credential": a.create(opts)}, headers=auth)


def _verify(door, auth, a, **kw):
    opts = door.post("/api/passkey/options", json={"purpose": "verify"}, headers=auth).json()
    assert opts["userVerification"] == "required"
    body = a.get(opts, **kw)
    return door.post("/api/passkey/verify", json={"credential": body}, headers=auth), body


def _ready(door, con):
    link = console_link.links["t1"] = FakeLink(said="done", idle=True)
    auth = _paired(door)
    _with_reply(con, faceid=False)
    return link, auth


def test_a_reply_needs_a_passkey_then_a_fresh_face_id(door, con):
    link, auth = _ready(door, con)
    def reply():
        return door.post("/api/tabs/t1/reply", json={"text": "go on"}, headers=auth)
    assert reply().status_code == 403
    a = Authenticator()
    assert _register(door, auth, a).json()["registered"]
    assert reply().status_code == 428
    got, _ = _verify(door, auth, a)
    assert got.status_code == 200 and got.json()["until"]
    assert reply().status_code == 200
    assert json.loads(link.inbox.get_nowait()) == {"type": "held_next"}
    kinds = {e["kind"] for e in phone.state()["events"]}
    assert {"faceid-on", "replied"} <= kinds


def test_an_assertion_can_be_used_once(door, con):
    _, auth = _ready(door, con)
    a = Authenticator()
    _register(door, auth, a)
    got, body = _verify(door, auth, a)
    assert got.status_code == 200
    again = door.post("/api/passkey/verify", json={"credential": body}, headers=auth)
    assert again.status_code == 409
    door.post("/api/passkey/options", json={"purpose": "verify"}, headers=auth)
    stale = door.post("/api/passkey/verify", json={"credential": body}, headers=auth)
    assert stale.status_code == 403


def test_a_wrong_key_another_credential_or_another_origin_is_refused(door, con):
    _, auth = _ready(door, con)
    a = Authenticator()
    _register(door, auth, a)
    assert _verify(door, auth, a, key=ec.generate_private_key(ec.SECP256R1()))[0].status_code == 403
    other = Authenticator()
    assert _verify(door, auth, other)[0].status_code == 403
    assert _verify(door, auth, a, origin="https://evil.example.ts.net:8443")[0].status_code == 403
    assert _verify(door, auth, a, rp="evil.example.ts.net")[0].status_code == 403
    assert phone_passkey.status(phone.devices()[0]["id"])["until"] is None
    assert "faceid-failed" in {e["kind"] for e in phone.state()["events"]}


def test_a_counter_that_goes_backwards_is_refused(door, con):
    _, auth = _ready(door, con)
    a = Authenticator()
    _register(door, auth, a)
    a.count = 5
    assert _verify(door, auth, a)[0].status_code == 200
    a.count = 2
    assert _verify(door, auth, a)[0].status_code == 403


def test_the_window_expires(door, con):
    _, auth = _ready(door, con)
    a = Authenticator()
    _register(door, auth, a)
    _verify(door, auth, a)
    assert door.post("/api/tabs/t1/reply", json={"text": "one"}, headers=auth).status_code == 200
    with con:
        con.execute("UPDATE phone_passkeys SET verified_until = ?",
                    ((datetime.now() - timedelta(seconds=1)).isoformat(timespec="seconds"),))
    assert door.post("/api/tabs/t1/reply", json={"text": "two"}, headers=auth).status_code == 428


def test_an_expired_challenge_is_refused(door, con):
    _, auth = _ready(door, con)
    a = Authenticator()
    opts = door.post("/api/passkey/options", json={"purpose": "register"}, headers=auth).json()
    with con:
        con.execute("UPDATE phone_challenges SET expires_at = '2000-01-01T00:00:00'")
    assert door.post("/api/passkey/register", json={"credential": a.create(opts)}, headers=auth).status_code == 409


def test_setup_needs_user_verification_and_happens_once(door, con):
    _, auth = _ready(door, con)
    assert _register(door, auth, Authenticator(uv=False)).status_code == 403
    assert _register(door, auth, Authenticator()).status_code == 200
    again = door.post("/api/passkey/options", json={"purpose": "register"}, headers=auth)
    assert again.status_code == 409


def test_typed_answers_and_notes_need_face_id_but_allow_and_deny_do_not(door, con):
    console_link.links["t1"] = FakeLink(_card("r1"), _card("r2"), _card("r3", plan="the plan"))
    auth = _paired(door)
    _with_reply(con, faceid=False)
    assert door.post("/api/cards/r1", json={"allow": True}, headers=auth).status_code == 200
    assert door.post("/api/cards/r2", json={"allow": False, "reason": "not that"}, headers=auth).status_code == 403
    assert door.post("/api/cards/r2", json={"allow": False}, headers=auth).status_code == 200


def test_settings_can_remove_it_and_unpairing_removes_it(door, con, router_client):
    _, auth = _ready(door, con)
    _register(door, auth, Authenticator())
    dev, settings = phone.devices()[0], router_client(phone.router)
    assert dev["faceid"]["registered"]
    assert settings.delete(f"/api/phone/devices/{dev['id']}/passkey").status_code == 200
    assert not phone.devices()[0]["faceid"]["registered"]
    assert settings.delete(f"/api/phone/devices/{dev['id']}/passkey").status_code == 404
    _register(door, auth, Authenticator())
    phone.revoke(dev["id"])
    assert phone_passkey.stored(dev["id"]) is None


def test_it_needs_the_https_address(door, con, monkeypatch):
    _, auth = _ready(door, con)
    monkeypatch.setattr(phone, "phone_url", lambda ts=None: None)
    assert door.post("/api/passkey/options", json={"purpose": "register"}, headers=auth).status_code == 409


def test_a_stored_credential_id_round_trips():
    raw = os.urandom(20)
    assert base64url_to_bytes(bytes_to_base64url(raw)) == raw
