"""Scope checks and encryption for live PANToken evidence. No payment authority."""
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import json
import os
import re
from uuid import UUID, uuid4

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .cards import CardToken
from .contracts import decode_response
from .live_authorization import _snapshot
from .live_engine import _uuid


@dataclass(frozen=True, repr=False)
class Enrollment:
    merchant: UUID
    application: UUID
    customer: UUID
    consent: UUID
    enrollment: UUID
    provider: UUID
    version: int
    revision: str
    started: datetime


@dataclass(frozen=True)
class QuarantinedToken:
    envelope: bytes = field(repr=False)
    payment_authorized: bool = field(default=False, init=False)


def _current(db, merchant, application, customer):
    from sqlalchemy import select
    from database.models import PaymentCustomer
    from . import environment_profiles

    mid, aid = str(merchant), str(application)
    row = environment_profiles.scope(db, mid, aid, "production")
    profile, revision = _snapshot(row, mid, aid)
    # profiles.scope locked the active live application and its merchant.
    owner = db.scalar(select(PaymentCustomer).where(
        PaymentCustomer.application_id == aid, PaymentCustomer.id == str(customer)
    ).with_for_update().execution_options(populate_existing=True))
    if (profile.currency != "LSL" or "collections" not in profile.products
            or type(row.version) is not int or row.version < 1
            or owner is None or owner.state != "active"):
        raise ValueError("Unavailable enrollment scope")
    return _uuid(profile.provider_application_id), row.version, revision


def begin_enrollment(db, *, merchant, application, customer, consent):
    scope = (_uuid(merchant), _uuid(application), _uuid(customer))
    return Enrollment(*scope, _uuid(consent), uuid4(), *_current(db, *scope),
                      datetime.now(timezone.utc))


def _binding(e, request_id):
    return json.dumps(["iveri.production.PANToken.quarantine.v1",
                       str(e.merchant), str(e.application), str(e.customer),
                       str(e.consent), str(e.enrollment), str(e.provider),
                       e.version, e.revision, e.started.isoformat(), str(request_id)],
                      separators=(",", ":")).encode("ascii")


def _parse(raw, provider, request_id, now):
    packet = decode_response(raw, operation="Enquiry")
    q = packet["Enquiry"]
    result = q["Result"]
    allowed = {"ApplicationID", "Command", "Mode", "RequestID", "Result",
               "TransactionIndex", "PAN", "ExpiryDate", "BIN"}
    if (set(packet) != {"Version", "Direction", "Enquiry"}
            or packet["Direction"] != "Response" or packet["Version"] != "2.0"
            or set(q) - allowed or q["Command"] != "PANToken" or q["Mode"] != "Live"
            or _uuid(q["ApplicationID"]) != provider or _uuid(q["RequestID"]) != request_id
            or set(result) - {"Status", "Code", "Description", "AppServer", "DBServer", "Gateway"}
            or result["Status"] != "0" or result["Code"] != "0"):
        raise ValueError
    expiry = q["ExpiryDate"]
    if (not re.fullmatch(r"(0[1-9]|1[0-2])20[0-9]{2}", expiry)
            or not 0 <= (int(expiry[2:]) - now.year) * 12 + int(expiry[:2]) - now.month <= 120):
        raise ValueError
    index = _uuid(q["TransactionIndex"])
    if index == request_id:
        raise ValueError
    return CardToken(str(index), q["PAN"], expiry[:2] + expiry[-2:])


def quarantine(db, enrollment, *, request_id, http_status, raw, vault_key):
    """Seal a correlated reply under a dedicated 256-bit key. Never log inputs."""
    try:
        e = enrollment
        if (type(e) is not Enrollment or type(raw) is not bytes
                or type(http_status) is not int or http_status != 200
                or type(vault_key) is not bytes or len(vault_key) != 32
                or type(request_id) is not UUID or not request_id.int):
            raise ValueError
        for identity in (e.merchant, e.application, e.customer, e.consent, e.enrollment, e.provider):
            if type(identity) is not UUID or not identity.int:
                raise ValueError
        if (e.provider, e.version, e.revision) != _current(db, e.merchant, e.application, e.customer):
            raise ValueError
        now = datetime.now(timezone.utc)
        if not timedelta(0) <= now - e.started < timedelta(minutes=5):
            raise ValueError
        token = _parse(raw, e.provider, request_id, now)
        plaintext = json.dumps([token.transaction_index, token.masked_pan, token.expiry]).encode("ascii")
        nonce = os.urandom(12)
        sealed = AESGCM(vault_key).encrypt(nonce, plaintext, _binding(e, request_id))
        return QuarantinedToken(nonce + sealed)
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError):
        pass
    # Raise outside the handler to drop parser context, including malformed fields.
    raise ValueError("Tokenization requires review")
