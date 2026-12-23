import importlib
import json
import os
import re
import sys
import time
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

import httpx
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from database.config.config import settings
from database.models import CustomerLink, PaymentCustomer, SandboxCard
from providers.iveri import portal_sandbox as sandbox, tokenization
from providers.iveri.customer_cards import Identity
from services import customer_onboarding as links


class PortalSandbox(TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        for model in (PaymentCustomer, CustomerLink, SandboxCard):
            model.__table__.create(engine)
        self.sessions = sessionmaker(engine)
        m, a, sid, self.sub, self.index = [uuid4() for _ in range(5)]
        self.test_id = str(uuid4())
        self.key = os.urandom(32)
        route = dict(source="ipay", merchant=str(m), application=str(a), company=str(a), label="Direct")
        self.enterContext(patch.dict(os.environ, IPAY_CARD_SANDBOX="1",
            IPAY_CARD_SANDBOX_APPLICATION=str(a), IPAY_CARD_SANDBOX_SUBJECT=str(self.sub),
            IPAY_ONBOARDING_ROUTES=json.dumps({"direct": route}),
            IPAY_CARD_SANDBOX_CERTIFICATE=str(uuid4()), IPAY_CARD_SANDBOX_TEST_ID=self.test_id,
            IPAY_CARD_SANDBOX_APPROVED="1", IPAY_CARD_SANDBOX_LEGACY_CONFIRMED="1",
            IPAY_CARD_SANDBOX_FIXTURE_CONFIRMED="1"))
        self.enterContext(patch.multiple(settings, ITHUTE_AUTH_ENABLED=True,
            ITHUTE_AUTH_AUDIENCE="ipay-customer-cards", ITHUTE_AUTH_ISSUER="https://auth.ithute.co.ls",
            ITHUTE_AUTH_REDIRECT_URI="https://cards.pay.ithute.co.ls/oidc/callback",
            ITHUTE_AUTH_JWKS_URL="https://auth.ithute.co.ls/.well-known/jwks.json",
            IVERI_LIVE_CAPTURE_ENABLED=False, IVERI_LIVE_VAULT_KEY_HEX="",
            IVERI_LIVE_PROFILE_PINS={f"{m}/{a}": {}}, IVERI_SANDBOX_TOKENIZATION_ENABLED=True,
            IVERI_SANDBOX_TEST_APPLICATION_ID=self.test_id))
        self.enterContext(patch.object(links, "_live"))
        self.enterContext(patch.dict(sys.modules))
        self.site = importlib.import_module("card_site")
        self.enterContext(patch.object(self.site.Storage, "begin", side_effect=self.sessions.begin))
        self.enterContext(patch.object(sandbox.Path, "read_bytes", return_value=self.key))
        scope = links.verified_scope(self.sessions, links.routes()["direct"], self.sub, sid, consent=True)
        self.identity = Identity(*scope, sid, int(time.time()))
        secret = os.urandom(32).hex()
        self.site.cache(self.site.sessions, secret, 240,
                        (str(self.sub), sid, self.identity.authenticated_at, "direct", self.identity))
        self.client = self.enterContext(httpx.Client(base_url=self.site.ORIGIN,
            transport=httpx.WSGITransport(app=self.site.application),
            headers={"Origin": self.site.ORIGIN}, cookies={self.site.SESSION: secret}))
        self.sent = []
        self.mode = "Test"
        self.late = False
        self.enterContext(patch.object(tokenization, "_client", side_effect=lambda:
            httpx.Client(transport=httpx.MockTransport(self.gateway))))

    def gateway(self, request):
        data = json.loads(request.content)["Enquiry"]
        self.assertEqual(data["Mode"], "Test")
        self.assertEqual(data["Command"], "PANToken")
        self.assertEqual(data["PAN"], tokenization._TEST_PAN)
        self.assertEqual(data["ApplicationID"], "{" + self.test_id.upper() + "}")
        self.sent.append(True)
        if self.late:
            self.assertEqual(self.post(self.csrf(), remove="yes").status_code, 303)
        data.update(Mode=self.mode, PAN=tokenization._TEST_MASK, TransactionIndex=str(self.index),
                    ExpiryDate="1220" + data["ExpiryDate"][-2:], RequestID=str(uuid4()),
                    Result={"Status": "0", "Code": "0"})
        response = dict(Version="2.0", Direction="Response", Enquiry=data)
        return httpx.Response(200, stream=httpx.ByteStream(json.dumps(response).encode()))

    def csrf(self):
        page = self.client.get(sandbox.PATH)
        self.assertEqual(page.status_code, 200)
        return re.search('name="csrf" value="(.*?)"', page.text)[1]

    def post(self, csrf, **data):
        return self.client.post(sandbox.PATH, data=dict(csrf=csrf, **data))

    def enroll(self, csrf):
        return self.post(csrf, agree="yes", enroll="yes")

    def test_consent_encryption_replay_and_removal(self):
        csrf = self.csrf()
        self.assertEqual(self.post(csrf, enroll="yes").status_code, 400)
        self.assertEqual(self.post(csrf, agree="yes", enroll="yes", pan="ignored").status_code, 400)
        self.assertEqual(self.enroll("0"*64).status_code, 400)
        self.assertFalse(self.sent)
        self.assertEqual(self.enroll(csrf).status_code, 303)
        self.assertEqual(self.enroll(csrf).status_code, 400)
        self.assertEqual(len(self.sent), 1)
        page = self.client.get(sandbox.PATH).text
        self.assertIn("•••• 4242", page)
        self.assertNotIn(str(self.index), page)
        self.assertNotIn(tokenization._TEST_PAN, page)
        with self.sessions() as db:
            row = db.scalars(select(SandboxCard)).one()
            aad = f"{sandbox.CONSENT}:{row.link_id}:{row.revision}:{row.binding}".encode()
            self.assertEqual(AESGCM(self.key).decrypt(row.sealed[:12], row.sealed[12:], aad), self.index.bytes)
        with patch.object(settings, "IVERI_SANDBOX_TOKENIZATION_ENABLED", False):
            self.assertEqual(self.post(self.csrf(), remove="yes").status_code, 303)
        with self.sessions() as db:
            row = db.scalars(select(SandboxCard)).one()
            self.assertIsNone(row.sealed)
            self.assertIsNotNone(row.removed_at)
        self.assertNotIn("••••", self.client.get(sandbox.PATH).text)

    def test_fail_closed(self):
        csrf = self.csrf()
        with patch.dict(os.environ, IPAY_CARD_SANDBOX="0"):
            self.assertEqual(self.enroll(csrf).status_code, 404)
        with patch.dict(os.environ, IPAY_CARD_SANDBOX_SUBJECT=str(uuid4())):
            self.assertEqual(self.client.get(sandbox.PATH).status_code, 404)
        self.assertFalse(sandbox.available(SimpleNamespace(source="loanhub"), self.sub))
        for name in ("TEST_ID", "FIXTURE_CONFIRMED", "LEGACY_CONFIRMED", "APPROVED"):
            with patch.dict(os.environ, {"IPAY_CARD_SANDBOX_"+name: str(uuid4())}):
                self.assertEqual(self.enroll(csrf).status_code, 400)
        self.client.headers["Origin"] = "https://other.example"
        self.assertEqual(self.enroll(csrf).status_code, 400)
        self.client.headers["Origin"] = self.site.ORIGIN
        with self.sessions.begin() as db:
            db.scalars(select(PaymentCustomer)).one().state = "disabled"
        self.assertEqual(self.enroll(csrf).status_code, 400)
        self.assertFalse(self.sent)

    def test_navigation_and_disabled_live_routes(self):
        with patch(
                "providers.iveri.customer_card_page.cards", return_value=([], False)):
            page = self.client.get("/cards")
            self.assertIn("Manage sandbox card", page.text)
            with patch.dict(os.environ, IPAY_CARD_SANDBOX_APPLICATION=str(uuid4())):
                self.assertNotIn("Manage sandbox card", self.client.get("/cards").text)
        self.assertEqual(self.client.post("/cards").status_code, 404)
        self.assertEqual(self.client.get("/save-card").status_code, 404)
        self.assertEqual(self.client.get(sandbox.PATH+"?customer=other").status_code, 404)
        self.client.cookies.clear()
        self.assertNotIn("Tokenize test card", self.client.get(sandbox.PATH).text)

    def test_mismatched_result(self):
        self.mode = "Live"
        self.assertEqual(self.enroll(self.csrf()).status_code, 303)
        self.assertIn("No token saved", self.client.get(sandbox.PATH).text)
        self.assertEqual(self.enroll(self.csrf()).status_code, 400)
        self.assertEqual(len(self.sent), 1)

    def test_removal_wins_during_exchange(self):
        self.late = True
        self.assertEqual(self.enroll(self.csrf()).status_code, 303)
        self.assertIn("removed from iPay", self.client.get(sandbox.PATH).text)
