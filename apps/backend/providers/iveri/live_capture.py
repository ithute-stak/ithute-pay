"""Server-only card enrollment. No retry, payment command or public API."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import re

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from sqlalchemy import update
from database.models.iveri_capture import IVeriCard as Card

from database.models.iveri_capture import IVeriCapture as Claim
from .contracts import MAX_RESPONSE, NEDBANK_PORTAL, TRANSACTION_PATH, decode_response
from .live_authorization import _snapshot
from .live_engine import _uuid
from .live_tokenization import Enrollment, _current, quarantine

TERMS = ("I agree to send this card to Nedbank iVeri for tokenization and let this merchant "
         "store an encrypted token for my account. This does not authorize any charge.")


def consent_statement(e):
    """For a trusted identity service after recent customer authentication and explicit opt-in."""
    return json.dumps(["ipay.iveri.live.save-card.v1", TERMS, str(e.merchant), str(e.application),
                       str(e.customer), str(e.consent), str(e.enrollment), str(e.provider),
                       e.version, e.revision, e.started.isoformat()], separators=(",", ":")).encode()


def _keys():
    from database.config.config import settings
    if not settings.is_production or settings.IVERI_LIVE_CAPTURE_ENABLED is not True:
        raise ValueError
    key = bytes.fromhex(settings.IVERI_LIVE_VAULT_KEY_HEX)
    signer = bytes.fromhex(settings.IVERI_LIVE_CONSENT_PUBLIC_KEY_HEX)
    if len(key) != 32 or len(signer) != 32 or key == signer or not any(key) or not any(signer):
        raise ValueError
    return key, signer


def _verify(db, e, signature, signer):
    if type(e) is not Enrollment or type(signature) is not bytes or len(signature) != 64:
        raise ValueError
    Ed25519PublicKey.from_public_bytes(signer).verify(signature, consent_statement(e))
    if (e.provider, e.version, e.revision) != _current(db, e.merchant, e.application, e.customer):
        raise ValueError
    if not timedelta(0) <= datetime.now(timezone.utc) - e.started < timedelta(minutes=5):
        raise ValueError


def _card(form, e):
    # No framework validation errors, request tracing, CVV or optional fields.
    match = re.fullmatch(rb"enrollment=([a-f0-9-]{36})&pan=([0-9]{12,19})&expiry=(0[1-9]|1[0-2])([0-9]{2})&agree=yes", form)
    if not match or match[1] != str(e.enrollment).encode():
        raise ValueError
    pan = match[2].decode("ascii")
    total = sum(int(c) if i % 2 == 0 else (int(c) * 2 - 9 if int(c) >= 5 else int(c) * 2)
                for i, c in enumerate(reversed(pan)))
    now = datetime.now(timezone.utc)
    if (total % 10 or len(set(pan)) == 1
            or not 0 <= (2000 + int(match[4]) - now.year) * 12 + int(match[3]) - now.month <= 120):
        raise ValueError
    return pan, (match[3] + match[4]).decode("ascii")


def _exchange(e, certificate, pan, expiry):
    def guid(v):
        return "{" + str(_uuid(v)).upper() + "}"
    body = {"Version": "2.0", "CertificateID": guid(certificate), "ProductType": "Enterprise",
            "ProductVersion": "WebAPI", "Direction": "Request",
            "Enquiry": {"Command": "PANToken", "Mode": "Live", "ApplicationID": guid(e.provider),
                        "PAN": pan, "ExpiryDate": expiry}}
    data = bytearray()
    with httpx.Client(verify=True, trust_env=False, follow_redirects=False,
                      timeout=httpx.Timeout(10, connect=5)) as client:
        with client.stream("POST", NEDBANK_PORTAL + TRANSACTION_PATH, json=body,
                           headers={"Accept": "application/json", "Accept-Encoding": "identity"}) as r:
            if r.status_code != 200 or r.headers.get("content-encoding", "identity").lower() != "identity":
                raise ValueError
            for chunk in r.iter_raw():
                if len(data) + len(chunk) > MAX_RESPONSE:
                    raise ValueError
                data.extend(chunk)
    # RequestID is assigned by the gateway on this synchronous exchange.
    q = decode_response(data, operation="Enquiry")["Enquiry"]
    if (q["PAN"] != pan[:4] + "." * (len(pan) - 8) + pan[-4:]
            or q["ExpiryDate"] != expiry[:2] + "20" + expiry[2:]):
        raise ValueError
    return _uuid(q["RequestID"]), bytes(data)


def _record_approval(db, e, signature, session_digest):
    key, signer = _keys()
    _verify(db, e, signature, signer)
    db.add(Claim(id=str(e.enrollment), merchant_id=str(e.merchant),
                 application_id=str(e.application), customer_id=str(e.customer),
                 consent_id=str(e.consent), statement=consent_statement(e), signature=signature,
                 signer_id=sha256(signer).hexdigest(), key_id=sha256(key).hexdigest(),
                 state="claimed"))
    db.flush()
    db.add(Card(id=str(e.enrollment), session_digest=session_digest,
                approved_at=int(e.started.timestamp())))
    db.flush()


def capture(sessions, e, signature, form):
    """Require fresh independent sessions. Only accept server-held enrollment and signature."""
    claimed = False
    try:
        key, signer = _keys()
        pan, expiry = _card(form, e)
        with sessions.begin() as db:
            _verify(db, e, signature, signer)
            row = db.get(Claim, str(e.enrollment), with_for_update=True)
            if (row is None or row.state != "claimed" or row.statement != consent_statement(e)
                    or row.signature != signature or row.key_id != sha256(key).hexdigest()
                    or row.signer_id != sha256(signer).hexdigest()):
                raise ValueError
            result = db.execute(update(Card).where(
                Card.id == row.id, Card.consumed_at.is_(None), Card.revoked_at.is_(None)
            ).values(consumed_at=int(datetime.now(timezone.utc).timestamp())))
            if result.rowcount != 1:
                raise ValueError
        # Commit before the only HTTP attempt. A crash leaves a non-retryable claim.
        claimed = True
        with sessions.begin() as db:
            from . import environment_profiles
            _verify(db, e, signature, signer)
            mid, aid = str(e.merchant), str(e.application)
            profile, revision = _snapshot(environment_profiles.scope(db, mid, aid, "production"), mid, aid)
            row = db.get(Claim, str(e.enrollment), with_for_update=True)
            if (row.state != "claimed" or row.statement != consent_statement(e)
                    or row.signature != signature or revision != e.revision or _keys() != (key, signer)):
                raise ValueError
        # Release merchant and customer locks during gateway I/O.
        request, raw = _exchange(e, profile.certificate_id, pan, expiry)
        with sessions.begin() as db:
            _verify(db, e, signature, signer)
            row = db.get(Claim, str(e.enrollment), with_for_update=True)
            if (row.state != "claimed" or row.statement != consent_statement(e)
                    or row.signature != signature or _keys() != (key, signer)):
                raise ValueError
            sealed = quarantine(db, e, request_id=request, http_status=200, raw=raw, vault_key=key)
            row.ciphertext, row.request_id, row.state = sealed.envelope, str(request), "quarantined"
            card = db.get(Card, row.id, with_for_update=True)
            if card.revoked_at is not None or card.consumed_at is None:
                raise ValueError
            card.last_four = pan[-4:]
        return True
    except Exception:
        # Never propagate transport, card, SQL or validation details into a request handler.
        if claimed:
            with sessions.begin() as db:
                db.execute(update(Claim).where(Claim.id == str(e.enrollment),
                                              Claim.state == "claimed").values(state="review"))
        return False
