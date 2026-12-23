"""One QA-only LSL 1.00 test debit after a verified token-bound 3DS return."""
from datetime import date, datetime, timezone
from decimal import Decimal
from hashlib import sha256
import hmac
from html import escape
import json
import os
import re
from time import time
from urllib.parse import parse_qsl
from uuid import UUID, uuid4

import jwt
from sqlalchemy import select

from database.config.config import settings
from database.models import Sandbox3DS
from . import callback_verification as signatures, portal_sandbox as cards, sandbox_debit_test as debit
from .cards import CardToken
from .contracts import NEDBANK_PORTAL
from .three_ds import build_enrollment, inspect_untrusted_result
from .tokenization import _TEST_MASK, config_binding

RETURN_PATH = "/sandbox-cards/3ds-return"
RETURN_URL = "https://cards.pay.ithute.co.ls" + RETURN_PATH
TERMS = "I approve one simulated LSL 1.00 debit after successful 3DS authentication. No money moves."
LABELS = {
    "issued": "Waiting for 3DS authentication.",
    "cancelled": "Authentication cancelled.",
    "not_authenticated": "Authentication unsuccessful. No debit sent.",
    "submitting": "Submission recorded. Check the gateway before any further test.",
    "approved": "Simulator reported approval. No real payment.",
    "review": "Gateway response needs review.",
    "unknown": "Outcome unknown. Reconcile with iVeri before another test.",
}


def enabled():
    return os.getenv("IPAY_SANDBOX_3DS_DEBIT_APPROVED") == "1"


def contract():
    if (not enabled() or settings.IVERI_LIVE_CAPTURE_ENABLED or settings.IVERI_LIVE_VAULT_KEY_HEX
            or not settings.IVERI_SANDBOX_3DS_ENABLED or not settings.IVERI_SANDBOX_DEBIT_TEST_ENABLED
            or not settings.IVERI_SANDBOX_TOKEN_DEBIT_ENABLED or not settings.IVERI_SANDBOX_TOKENIZATION_ENABLED
            or settings.IVERI_SANDBOX_3DS_MPI not in ("bankserv", "cybersource")
            or os.getenv("IPAY_SANDBOX_3DS_RETURN_URL") != RETURN_URL
            or any(os.getenv("IPAY_CARD_SANDBOX_"+name) != "1"
                   for name in ("APPROVED", "LEGACY_CONFIRMED", "FIXTURE_CONFIRMED"))):
        raise ValueError
    _, issuer, audience = signatures.trust(settings)
    return sha256(json.dumps([TERMS, RETURN_URL, settings.IVERI_SANDBOX_3DS_MPI, issuer, audience,
                              settings.IVERI_SANDBOX_JWT_PUBLIC_KEY]).encode()).hexdigest()


def proof(secret, card):
    data = "|".join((contract(), card.link_id, card.revision, card.binding))
    return hmac.digest(bytes.fromhex(secret), data.encode(), "sha256").hex()


def latest(db, link):
    return db.scalar(select(Sandbox3DS).filter_by(link_id=link)
                     .order_by(Sandbox3DS.started.desc()).limit(1))


def render(db, link, card, secret):
    if not enabled():
        return ""
    last = latest(db, link)
    info = "<h2>3DS debit · Sandbox</h2>"
    if last:
        label = LABELS[last.state]
        if last.state == "issued" and time() >= last.started + 300:
            label = "Authentication expired. No debit sent."
        info += f'<p role="status">{label}</p><p>Reference <code>{escape(last.reference)}</code></p>'
        if last.code:
            info += f"<p>Gateway code {escape(last.code)}</p>"
        if last.state in ("submitting", "unknown"):
            return info
    if not card or card.state != "saved":
        return info
    if last and last.revision == card.revision:
        return info + "<p>Each token can be tested once. Remove and re-enroll for a new test.</p>"
    try:
        csrf = proof(secret, card)
    except ValueError:
        return info + "<p>3DS configuration incomplete. Testing is closed.</p>"
    return info + f"""<form method="post" action="{cards.PATH}">
<input type="hidden" name="csrf" value="{csrf}">
<label><input required type="checkbox" name="confirm" value="yes"> {TERMS}</label>
<p><button name="authenticate" value="yes">Start 3DS test</button></p></form>"""


def packet(card, attempt):
    cfg, cipher = cards.configuration()
    if (card.state != "saved" or card.revision != attempt.revision
            or card.binding != config_binding(cfg) or card.consent_version != cards.CONSENT):
        raise ValueError
    aad = f"{cards.CONSENT}:{card.link_id}:{card.revision}:{card.binding}".encode()
    raw = cipher.decrypt(card.sealed[:12], card.sealed[12:], aad)
    # Enrollment always uses December of the third following year.
    expiry = "12" + str(datetime.fromtimestamp(card.consent_at, timezone.utc).year + 3)[-2:]
    token = CardToken(str(UUID(bytes=raw)), _TEST_MASK, expiry)
    body = debit.prepare_token_debit(cfg, token, today=date.today(), reference=attempt.reference,
                                    trace=attempt.trace)
    form = build_enrollment(cfg, token, amount=Decimal("1.00"), currency="LSL",
                            reference=attempt.reference, return_url=RETURN_URL, approved_return_url=RETURN_URL)
    return form, json.loads(body)


def begin(sessions, identity, subject, secret, body):
    match = re.fullmatch(rb"csrf=([0-9a-f]{64})&confirm=yes&authenticate=yes", body)
    if not match:
        raise ValueError
    with sessions.begin() as db:
        link, card = cards.slot(db, identity, subject)
        if not card or not hmac.compare_digest(match[1].decode(), proof(secret, card)):
            raise ValueError
        last = latest(db, link)
        now = int(time())
        if last and (last.revision == card.revision or last.state in ("submitting", "unknown")
                     or now - last.started < 60):
            raise ValueError
        attempt = Sandbox3DS(reference="cert-debit-"+uuid4().hex, trace="cert-trace-"+uuid4().hex,
                            revision=card.revision, link_id=link, contract=contract(), started=now,
                            session_digest=sha256(secret.encode()).hexdigest(), state="issued")
        form, _ = packet(card, attempt)
        db.add(attempt)
    # Only the allowlisted QA browser receives the simulator form. No certificate or raw PAN.
    fields = "".join(f'<input type="hidden" name="{k}" value="{escape(v)}">' for k, v in form.fields.items())
    return (f'<h2>Authenticate with iVeri</h2><p>Simulator •••• 4242 · LSL 1.00</p>'
            f'<form method="post" action="{escape(form.endpoint)}">{fields}'
            '<button>Continue to iVeri</button></form>')


def parse(data):
    pairs = parse_qsl(data.decode("utf-8"), strict_parsing=True, keep_blank_values=True,
                      max_num_fields=64, errors="strict")
    if len({k.casefold() for k, _ in pairs}) != len(pairs):
        raise ValueError
    fields = dict(pairs)
    if not re.fullmatch(r"cert-debit-[a-f0-9]{32}", fields.get("MerchantReference", "")):
        raise ValueError
    return fields


def authenticated(form, fields, attempt, payload):
    created = datetime.fromtimestamp(attempt.started, timezone.utc)
    result = signatures.verify(form, fields, settings, created)
    if not result["authentication_verified"]:
        return False
    # Only use claims from the verified JWT. Confirm the provider's token binding
    # independently of the browser-controlled enrollment form.
    key, issuer, audience = signatures.trust(settings)
    claims = jwt.decode(fields["JWT"], key, algorithms=["RS256"], audience=audience, issuer=issuer)
    tx = payload["Transaction"]
    if UUID(claims["TransactionIndex"]) != UUID(tx["TransactionIndex"]):
        raise ValueError
    evidence = inspect_untrusted_result(form, claims)
    if evidence.outcome != "unverified_shape":
        raise ValueError
    tx.update(evidence.debit_fields)
    tx["CardHolderPresence"] = "COF"
    for name in ("ThreeDSecure_ServerTransID", "ThreeDSecure_RequestID"):
        if name in claims:
            if not UUID(claims[name]).int:
                raise ValueError
            tx[name] = claims[name]
    for name, pattern in (("ThreeDSecure_AuthenticationType", r"[0-9]{2}"),
                          ("ThreeDSecure_VEResEnrolled", "Y|N|U"), ("ThreeDSecure_ChallengeRequired", "Y|N"),
                          ("ThreeDSecure_TransactionStatus", "Y"), ("ThreeDSecure_PAResStatus", "Y")):
        if name in claims:
            if not re.fullmatch(pattern, claims[name]):
                raise ValueError
            tx[name] = claims[name]
    return True


def finish(sessions, data, resolve_session):
    fingerprint = contract()
    fields = parse(data)
    ref = fields["MerchantReference"]
    with sessions.begin() as db:
        attempt = db.get(Sandbox3DS, ref)
        if not attempt or attempt.state != "issued":
            raise ValueError
        digest = attempt.session_digest
    # Cross-site POSTs may omit SameSite cookies. Require the original active
    # server-side session, never create a session from a callback.
    identity, subject = resolve_session(digest)
    with sessions.begin() as db:
        link, card = cards.slot(db, identity, subject)
        attempt = db.get(Sandbox3DS, ref, with_for_update=True)
        if (not attempt or not card or attempt.link_id != link or attempt.session_digest != digest
                or attempt.state != "issued" or attempt.contract != fingerprint
                or not 0 <= time()-attempt.started < 300):
            raise ValueError
        form, payload = packet(card, attempt)
        if not authenticated(form, fields, attempt, payload):
            attempt.state, attempt.finished = "not_authenticated", int(time())
            return
        trace = attempt.trace
        attempt.state = "submitting"

    # Commit before I/O. A crash leaves a blocking claim for manual reconciliation.
    state, code, status = "unknown", None, None
    try:
        with debit._client() as client:
            result = debit._send(client, json.dumps(payload, separators=(",", ":")).encode("ascii"), trace)
        status = result.http_status
        code = result.provider_code
        if result.outcome == "reported_test_approval":
            state = "approved"
        elif result.outcome == "review_required" and code and code != "0":
            state = "review"
        else:
            # Preserve diagnostic codes such as 255 even on uncorrelated replies.
            projection = (result.gateway_evidence or {}).get("response", {})
            for section in (projection.get("Transaction", {}), projection):
                value = section.get("Result", {}).get("Code")
                if value and re.fullmatch(r"[0-9]{1,4}", value):
                    code = value
                    break
    finally:
        with sessions.begin() as db:
            attempt = db.get(Sandbox3DS, ref, with_for_update=True)
            if attempt.state == "submitting":
                attempt.state, attempt.http_status, attempt.code = state, status, code
                attempt.finished = int(time())
