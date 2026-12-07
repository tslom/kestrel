"""Face ID before a phone's typed text: a WebAuthn platform passkey per paired phone.

Challenges, the public key, its counter and the step-up window live in app.db
(phone_passkeys, phone_challenges). Design: DESIGN.md → The phone door → Face ID.
"""
from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from fastapi import HTTPException
from webauthn import (generate_authentication_options, generate_registration_options,
                      options_to_json, verify_authentication_response,
                      verify_registration_response)
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
from webauthn.helpers.cose import COSEAlgorithmIdentifier
from webauthn.helpers.exceptions import InvalidAuthenticationResponse, InvalidRegistrationResponse
from webauthn.helpers.structs import (AuthenticatorAttachment, AuthenticatorSelectionCriteria,
                                      PublicKeyCredentialDescriptor, ResidentKeyRequirement,
                                      UserVerificationRequirement)

from . import db

WINDOW_S = 300          # one Face ID covers typed text for this long
CHALLENGE_S = 300
RP_NAME = "Kestrel"
PURPOSES = ("register", "verify")
ALGS = [COSEAlgorithmIdentifier.ECDSA_SHA_256, COSEAlgorithmIdentifier.EDDSA, COSEAlgorithmIdentifier.RSASSA_PKCS1_v1_5_SHA_256]


def _now() -> datetime:
    return datetime.now()


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def origin_and_rp(url: str | None) -> tuple[str, str]:
    """The origin the phone's page runs on and its RP ID (the host): WebAuthn signs both."""
    parts = urlsplit(url or "")
    if parts.scheme != "https" or not parts.hostname:
        raise HTTPException(409, "Face ID needs the door's https address (Settings → Phone on the Mac)")
    return f"https://{parts.netloc}", parts.hostname


def stored(device_id: int, con=None) -> dict | None:
    with db.borrow(con) as con:
        r = con.execute("SELECT * FROM phone_passkeys WHERE device_id = ?", (device_id,)).fetchone()
    return dict(r) if r else None


def status(device_id: int) -> dict:
    """What the phone and Settings show: is one set up, and until when typed text is open."""
    row, now = stored(device_id), _now()
    until = row["verified_until"] if row else None
    left = max(0, int((datetime.fromisoformat(until) - now).total_seconds())) if until else 0
    return {"registered": bool(row), "since": row["created_at"] if row else None,
            "until": until if left else None, "left_s": left}


def _challenge(device_id: int, purpose: str) -> bytes:
    raw = secrets.token_bytes(32)
    with db.session() as con, con:
        con.execute("INSERT INTO phone_challenges (device_id, purpose, challenge, expires_at) VALUES (?,?,?,?)"
                    " ON CONFLICT(device_id, purpose) DO UPDATE SET challenge = excluded.challenge,"
                    " expires_at = excluded.expires_at",
                    (device_id, purpose, bytes_to_base64url(raw), _iso(_now() + timedelta(seconds=CHALLENGE_S))))
    return raw


def _spend(device_id: int, purpose: str) -> bytes:
    """The live challenge, deleted as it's read: an assertion can only ever answer one."""
    with db.session() as con, con:
        r = con.execute("DELETE FROM phone_challenges WHERE device_id = ? AND purpose = ?"
                        " RETURNING challenge, expires_at", (device_id, purpose)).fetchone()
    if r is None or r["expires_at"] <= _iso(_now()):
        raise HTTPException(409, "that Face ID request expired; try again")
    return base64url_to_bytes(r["challenge"])


def options(device: dict, purpose: str, url: str | None) -> dict:
    if purpose not in PURPOSES:
        raise HTTPException(422, "register or verify")
    _, rp_id = origin_and_rp(url)
    have = stored(device["id"])
    if purpose == "register":
        if have:
            raise HTTPException(409, "Face ID is already set up; remove it in Settings → Phone on the Mac first")
        opts = generate_registration_options(
            rp_id=rp_id, rp_name=RP_NAME, user_name=f"phone-{device['id']}", user_display_name="Kestrel phone",
            user_id=f"kestrel-phone-{device['id']}".encode(), challenge=_challenge(device["id"], purpose),
            timeout=CHALLENGE_S * 1000, supported_pub_key_algs=ALGS,
            authenticator_selection=AuthenticatorSelectionCriteria(
                authenticator_attachment=AuthenticatorAttachment.PLATFORM,
                resident_key=ResidentKeyRequirement.DISCOURAGED,
                user_verification=UserVerificationRequirement.REQUIRED))
    else:
        if not have:
            raise HTTPException(403, "set up Face ID on this phone first")
        opts = generate_authentication_options(
            rp_id=rp_id, challenge=_challenge(device["id"], purpose), timeout=CHALLENGE_S * 1000,
            allow_credentials=[PublicKeyCredentialDescriptor(id=base64url_to_bytes(have["credential_id"]))],
            user_verification=UserVerificationRequirement.REQUIRED)
    return json.loads(options_to_json(opts))


def register(device: dict, credential: dict, url: str | None) -> dict:
    origin, rp_id = origin_and_rp(url)
    challenge = _spend(device["id"], "register")
    if stored(device["id"]):
        raise HTTPException(409, "Face ID is already set up")
    try:
        got = verify_registration_response(
            credential=credential, expected_challenge=challenge, expected_rp_id=rp_id,
            expected_origin=origin, require_user_verification=True, supported_pub_key_algs=ALGS)
    except (InvalidRegistrationResponse, ValueError, KeyError, TypeError) as e:
        raise HTTPException(403, f"Face ID setup didn't verify: {e}") from None
    with db.session() as con, con:
        con.execute("INSERT INTO phone_passkeys (device_id, credential_id, public_key, sign_count, rp_id,"
                    " created_at) VALUES (?,?,?,?,?,?)",
                    (device["id"], bytes_to_base64url(got.credential_id),
                     bytes_to_base64url(got.credential_public_key), got.sign_count, rp_id, _iso(_now())))
    return status(device["id"])


def verify(device: dict, credential: dict, url: str | None) -> dict:
    """A fresh assertion against this phone's own passkey opens typed text for WINDOW_S."""
    origin, rp_id = origin_and_rp(url)
    challenge = _spend(device["id"], "verify")
    have = stored(device["id"])
    if not have:
        raise HTTPException(403, "set up Face ID on this phone first")
    if str((credential or {}).get("id") or "") != have["credential_id"] or have["rp_id"] != rp_id:
        raise HTTPException(403, "that isn't this phone's Face ID")
    try:
        got = verify_authentication_response(
            credential=credential, expected_challenge=challenge, expected_rp_id=rp_id,
            expected_origin=origin, credential_public_key=base64url_to_bytes(have["public_key"]),
            credential_current_sign_count=have["sign_count"], require_user_verification=True)
    except (InvalidAuthenticationResponse, ValueError, KeyError, TypeError) as e:
        raise HTTPException(403, f"Face ID didn't verify: {e}") from None
    now = _now()
    with db.session() as con, con:
        con.execute("UPDATE phone_passkeys SET sign_count = ?, last_used_at = ?, verified_until = ?"
                    " WHERE device_id = ?",
                    (got.new_sign_count, _iso(now), _iso(now + timedelta(seconds=WINDOW_S)), device["id"]))
    return status(device["id"])


def require(device_id: int) -> None:
    """Typed text from a phone needs its passkey and a Face ID inside the window; 428 asks the page for one."""
    st = status(device_id)
    if not st["registered"]:
        raise HTTPException(403, "typed text needs Face ID: set it up on the phone (Face ID, below the cards)")
    if not st["until"]:
        raise HTTPException(428, "confirm with Face ID first")


def forget(device_id: int) -> bool:
    with db.session() as con, con:
        n = con.execute("DELETE FROM phone_passkeys WHERE device_id = ?", (device_id,)).rowcount
        con.execute("DELETE FROM phone_challenges WHERE device_id = ?", (device_id,))
    return bool(n)
