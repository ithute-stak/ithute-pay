"""Direct-profile simulator only. No card input, customer token export or debit."""
from datetime import date
import hmac
import os
from pathlib import Path
import re
from time import time
from uuid import UUID, uuid4

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import select

from database.config.config import settings
from database.models import CustomerLink, PaymentCustomer, SandboxCard
from services.customer_onboarding import VERSION
from .config import IVeriTestConfig
from .sandbox_debit_test import require_test_id
from .tokenization import config_binding, tokenize_approved_test_fixture

PATH = "/sandbox-cards"
CONSENT = "ipay-sandbox-v1"
TERMS = "I agree to tokenize the simulator card ending in 4242 and save its test token in this profile."


def available(route, subject):
    return (os.getenv("IPAY_CARD_SANDBOX") == "1" and route.source == "ipay"
            and str(route.company) == str(route.application)
            and str(route.application) == os.getenv("IPAY_CARD_SANDBOX_APPLICATION")
            and str(subject) == os.getenv("IPAY_CARD_SANDBOX_SUBJECT")
            and not settings.IVERI_LIVE_CAPTURE_ENABLED and not settings.IVERI_LIVE_VAULT_KEY_HEX)


def configuration():
    if not settings.IVERI_SANDBOX_TOKENIZATION_ENABLED:
        raise ValueError
    config = IVeriTestConfig(os.environ["IPAY_CARD_SANDBOX_CERTIFICATE"],
                             os.environ["IPAY_CARD_SANDBOX_TEST_ID"])
    require_test_id(config)
    key = Path("/run/secrets/ipay_sandbox_card_key").read_bytes()
    if len(key) != 32:
        raise ValueError
    return config, AESGCM(key)


def slot(db, identity, subject):
    link = db.scalar(select(CustomerLink).filter_by(
        subject=str(subject), source="ipay", revoked_at=None, consent_version=VERSION,
        merchant_id=str(identity.merchant), application_id=str(identity.application),
        company=str(identity.application), customer_id=str(identity.customer),
        account=str(subject), borrower=str(subject)).with_for_update())
    if not link or not db.scalar(select(PaymentCustomer.id).filter_by(
            id=link.customer_id, application_id=link.application_id, state="active").with_for_update()):
        raise ValueError
    return link.id, db.get(SandboxCard, link.id)


def action_for(row):
    return "remove" if row and row.state in ("saved", "pending") else "enroll"


def proof(secret, link, row):
    context = "|".join((PATH, CONSENT, TERMS, link, action_for(row), row.revision if row else "-"))
    return hmac.digest(bytes.fromhex(secret), context.encode(), "sha256").hex()


def form(db, identity, subject, secret):
    link, row = slot(db, identity, subject)
    message = {"saved": "Simulator Visa •••• 4242 · Test token saved",
               "pending": "Waiting for iVeri. Removing this attempt discards any late result.",
               "removed": "Test card removed from iPay.",
               "failed": "No token saved. Check the simulator configuration before trying again."}
    from . import portal_3ds
    panel = portal_3ds.render(db, link, row, secret)
    status = message[row.state] if row else "No test card saved."
    button = '<button name="remove" value="yes">Remove test card</button>'
    if action_for(row) == "enroll":
        button = (f'<label><input required type="checkbox" name="agree" value="yes"> {TERMS}</label>'
                  '<p><button name="enroll" value="yes">Tokenize test card</button></p>')
    return f"""<h2>iVeri sandbox</h2><p>Test only · No real card or payment. One simulator card per profile.</p>
<p role="status">{status}</p><form method="post" action="{PATH}">
<input type="hidden" name="csrf" value="{proof(secret, link, row)}">{button}</form>{panel}
<p><a href="/cards">Back to my cards</a></p>"""


def change(sessions, identity, subject, secret, body):
    match = re.fullmatch(rb"csrf=([0-9a-f]{64})&(agree=yes&enroll=yes|remove=yes)", body)
    if not match:
        raise ValueError
    remove = match[2] == b"remove=yes"
    now = int(time())
    revision = str(uuid4())
    with sessions.begin() as db:
        link, row = slot(db, identity, subject)
        if (not hmac.compare_digest(match[1].decode(), proof(secret, link, row))
                or remove != (action_for(row) == "remove")):
            raise ValueError
        if remove:
            from . import portal_3ds
            if portal_3ds.enabled():
                pending = portal_3ds.latest(db, link)
                if pending and pending.state == "issued" and pending.revision == row.revision:
                    pending.state, pending.finished = "cancelled", now
            row.revision, row.state, row.sealed, row.removed_at = revision, "removed", None, now
            return
        if row and now - row.consent_at < 60:
            raise ValueError
        config, cipher = configuration()
        confirmed = [os.getenv("IPAY_CARD_SANDBOX_" + flag) == "1"
                     for flag in ("APPROVED", "LEGACY_CONFIRMED", "FIXTURE_CONFIRMED")]
        if not all(confirmed):
            raise ValueError
        binding = config_binding(config)
        if row is None:
            row = SandboxCard(link_id=link)
            db.add(row)
        row.revision, row.state, row.binding = revision, "pending", binding
        row.consent_version, row.consent_at, row.removed_at = CONSENT, now, None

    # Commit the single-use claim before I/O. Never retry a transport failure.
    sealed = None
    try:
        expiry = "12" + str(date.today().year + 3)[-2:]
        result = tokenize_approved_test_fixture(config, expiry=expiry,
            operator_confirmed_test=confirmed[0], legacy_confirmed=confirmed[1],
            acquirer_confirmed_test_instrument=confirmed[2])
        if (result.outcome == "reported_test_token" and result.config_binding == binding
                and result.token and result.token.masked_pan == "4242........4242"
                and result.token.expiry == expiry):
            nonce = os.urandom(12)
            aad = f"{CONSENT}:{link}:{revision}:{binding}".encode()
            sealed = nonce + cipher.encrypt(nonce, UUID(result.token.transaction_index).bytes, aad)
    finally:
        with sessions.begin() as db:
            current, row = slot(db, identity, subject)
            if current == link and row and row.revision == revision and row.state == "pending":
                row.state, row.sealed = ("saved", sealed) if sealed else ("failed", None)
