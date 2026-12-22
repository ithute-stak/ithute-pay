"""Isolated customer card service. Never register with the merchant or payments API.

The authenticated identity service resolves an opaque session on every request,
including revocation checks. Its Ed25519 verification key is distinct from the
consent key. Neither signing key belongs in the card application.
"""
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
import hmac
import json
import re
from time import time
from uuid import UUID, uuid4

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from sqlalchemy import select

from .live_capture import Card, Claim, _keys, _record_approval, _verify, consent_statement
from .live_tokenization import Enrollment, _current, begin_enrollment


@dataclass(frozen=True, repr=False)
class Identity:
    merchant: UUID
    application: UUID
    customer: UUID
    session: UUID
    authenticated_at: int


def assertion(origin, identity, secret):
    return json.dumps(["ipay.customer-cards.v1", origin, str(identity.merchant),
                       str(identity.application), str(identity.customer), str(identity.session),
                       identity.authenticated_at, sha256(secret.encode()).hexdigest()],
                      separators=(",", ":")).encode()


def authenticate(origin, cookie, resolve, verification_key):
    from database.config.config import settings
    tokens = [v.strip().partition("=")[2] for v in cookie.split(";")
              if v.strip().partition("=")[0] == "__Host-ipay-cards"]
    if len(tokens) != 1 or not re.fullmatch("[0-9a-f]{64}", tokens[0]):
        raise ValueError
    if verification_key == bytes.fromhex(settings.IVERI_LIVE_CONSENT_PUBLIC_KEY_HEX):
        raise ValueError
    secret = tokens[0]
    identity, signature = resolve(secret)
    if (type(identity) is not Identity or type(identity.authenticated_at) is not int
            or not 0 <= time() - identity.authenticated_at < 300
            or not all(type(x) is UUID and x.int for x in
                       (identity.merchant, identity.application, identity.customer, identity.session))):
        raise ValueError
    payload = assertion(origin, identity, secret)
    Ed25519PublicKey.from_public_bytes(verification_key).verify(signature, payload)
    csrf = hmac.digest(bytes.fromhex(secret), b"csrf:" + payload, "sha256").hex()
    return identity, csrf


def _session(i):
    return sha256(i.session.bytes).hexdigest()


def _scope(i):
    return (Claim.merchant_id == str(i.merchant), Claim.application_id == str(i.application),
            Claim.customer_id == str(i.customer), Claim.id == Card.id, Card.revoked_at.is_(None))


def approve(sessions, i, sign):
    _keys()
    with sessions.begin() as db:
        e = begin_enrollment(db, merchant=i.merchant, application=i.application,
                             customer=i.customer, consent=uuid4())
    # Separate issuer must authorize the session and exact statement before signing.
    signature = sign(i, consent_statement(e))
    with sessions.begin() as db:
        _record_approval(db, e, signature, _session(i))


def pending(sessions, i):
    with sessions.begin() as db:
        key, signer = _keys()
        row = db.scalar(select(Claim).join(Card, Claim.id == Card.id).where(
            *_scope(i), Card.session_digest == _session(i), Card.consumed_at.is_(None),
            Claim.state == "claimed"))
        if row is None or row.key_id != sha256(key).hexdigest():
            raise ValueError
        fields = json.loads(row.statement)
        e = Enrollment(i.merchant, i.application, i.customer, UUID(row.consent_id), UUID(row.id),
                       UUID(fields[7]), fields[8], fields[9], datetime.fromisoformat(fields[10]))
        if row.statement != consent_statement(e):
            raise ValueError
        _verify(db, e, row.signature, signer)
        return e, row.signature


def cards(sessions, i):
    with sessions.begin() as db:
        _current(db, i.merchant, i.application, i.customer)
        records = db.execute(select(Card.id, Card.last_four, Claim.state, Card.session_digest,
                                    Card.consumed_at, Card.approved_at).where(*_scope(i)).order_by(Card.approved_at.desc()))
        result = []
        for ref, last, state, digest, consumed, approved in records:
            label = "Enrollment under review"
            resume = False
            if state == "quarantined" and last and re.fullmatch("[0-9]{4}", last):
                label = "•••• " + last
            elif state == "claimed" and consumed is None:
                fresh = 0 <= time() - approved < 300
                label = "Consent approved" if fresh else "Enrollment expired"
                resume = fresh and digest == _session(i)
            result.append((str(UUID(ref)), label, resume))
        used = db.scalar(select(Card.id).where(Card.session_digest == _session(i))) is not None
        return result, used


def remove(sessions, i, ref):
    """Erase local token and display data. Keep the consent and replay tombstone."""
    with sessions.begin() as db:
        _current(db, i.merchant, i.application, i.customer)
        row, card = db.execute(select(Claim, Card).join(Card, Claim.id == Card.id)
                               .where(*_scope(i), Claim.id == str(UUID(ref))).with_for_update()).one()
        row.state, row.ciphertext = "revoked", None
        card.revoked_at, card.last_four = int(time()), None
