"""Verified onboarding for the isolated iPay portal. No money movement."""
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from time import time
from uuid import UUID, uuid4

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import httpx
import jwt
from sqlalchemy import select

from database.models import PaymentCustomer
from database.models.customer_link import CustomerLink
from providers.iveri.live_engine import _uuid

ENDPOINT = "https://api.loanhub.co.ls/api/v1/borrower-portal/ipay/verified-link"
VERSION = "ipay-link-v1"
TERMS = ("I agree to create an iPay customer profile linked to my iPay login. "
         "For a lender profile, iPay may check my verified account with LoanHub. "
         "This does not authorize a payment or save a card.")


@dataclass(frozen=True)
class Route:
    source: str
    merchant: UUID
    application: UUID
    company: UUID
    label: str


def routes():
    from database.config.config import settings
    raw = json.loads(os.getenv("IPAY_ONBOARDING_ROUTES", "{}"))
    result = {}
    seen = set()
    companies = set()
    for name, entry in raw.items():
        route = Route(entry["source"], _uuid(entry["merchant"]), _uuid(entry["application"]),
                      _uuid(entry["company"]), entry["label"])
        if (not re.fullmatch("[a-z][a-z0-9_-]{0,39}", name)
                or route.source not in {"ipay", "loanhub", "batlokoa"}
                or not isinstance(route.label, str) or not 1 <= len(route.label.strip()) <= 80
                or f"{route.merchant}/{route.application}" not in settings.IVERI_LIVE_PROFILE_PINS
                or (route.source == "ipay" and route.company != route.application)
                or route.application in seen or route.company in companies):
            raise ValueError("Invalid customer scope")
        seen.add(route.application)
        companies.add(route.company)
        result[name] = route
    return result


def evidence(route, subject):
    if route.source == "ipay":
        return subject, subject
    if route.source not in ("loanhub", "batlokoa"):
        raise ValueError
    now = int(time())
    challenge = str(uuid4())
    key = Ed25519PrivateKey.from_private_bytes(Path("/run/secrets/ipay_link_seed").read_bytes())
    proof = jwt.encode(dict(iss="ipay-customer-cards", aud="loanhub:verified-link",
                            sub=str(subject), source=route.source, company=str(route.company),
                            iat=now, exp=now + 30, jti=challenge), key, algorithm="EdDSA")
    with httpx.Client(trust_env=False, follow_redirects=False, timeout=5) as client:
        with client.stream("POST", ENDPOINT, headers={"X-Ipay-Proof": proof,
                           "Accept-Encoding": "identity"}) as response:
            if response.status_code != 200:
                raise ValueError
            data = bytearray()
            for chunk in response.iter_bytes():
                if len(data) + len(chunk) > 2048:
                    raise ValueError
                data.extend(chunk)
    payload = json.loads(data)
    account, borrower = _uuid(payload["account"]), _uuid(payload["borrower"])
    if (time() >= now + 30 or payload != dict(source=route.source, company=str(route.company),
            subject=str(subject), challenge=challenge, account=str(account), borrower=str(borrower))):
        raise ValueError
    return account, borrower


def _live(db, route):
    from providers.iveri import environment_profiles
    from providers.iveri.live_authorization import _snapshot
    mid, aid = str(route.merchant), str(route.application)
    profile, _ = _snapshot(environment_profiles.scope(db, mid, aid, "production"), mid, aid)
    if profile.currency != "LSL" or "collections" not in profile.products:
        raise ValueError


def verified_scope(sessions, route, subject, sid, *, consent=False):
    """Caller provides only verified iPay credentials and a server-selected route."""
    subject, sid = _uuid(subject), _uuid(sid)
    mid, aid = str(route.merchant), str(route.application)
    account, borrower = evidence(route, subject)
    with sessions.begin() as db:
        _live(db, route)
        row = db.scalar(select(CustomerLink).filter_by(
            application_id=aid, source=route.source, company=str(route.company),
            subject=str(subject)).with_for_update())
        if row is None:
            if consent is not True:
                raise ValueError
            # Never adopt an existing profile by name, phone or external reference.
            customer = PaymentCustomer(application_id=aid, state="active",
                                       idempotency_key=uuid4().hex, external_reference=uuid4().hex)
            db.add(customer)
            db.flush()
            row = CustomerLink(merchant_id=mid, application_id=aid, customer_id=customer.id,
                               subject=str(subject), source=route.source, company=str(route.company),
                               account=str(account), borrower=str(borrower), consent_version=VERSION,
                               session_digest=sha256(sid.bytes).hexdigest())
            db.add(row)
            db.flush()
        if (row.revoked_at is not None or row.merchant_id != mid or row.consent_version != VERSION
                or row.account != str(account) or row.borrower != str(borrower)):
            raise ValueError
        customer = db.scalar(select(PaymentCustomer).filter_by(
            id=row.customer_id, application_id=aid, state="active").with_for_update())
        if customer is None:
            raise ValueError
        return route.merchant, route.application, _uuid(customer.id)
