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
        self.enterContext(patch.multiple(settings, IVERI_LIVE_CAPTURE_ENABLED=False, IVERI_LIVE_VAULT_KEY_HEX="",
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

    def enable_3ds(self):
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.hazmat.primitives import serialization
        from database.models import Sandbox3DS
        from providers.iveri import portal_3ds as three
        self.three = three
        Sandbox3DS.__table__.create(self.sessions.kw["bind"])
        self.signer = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem = self.signer.public_key().public_bytes(serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo).decode()
        self.enterContext(patch.dict(os.environ, IPAY_SANDBOX_3DS_DEBIT_APPROVED="1",
                                     IPAY_SANDBOX_3DS_RETURN_URL=three.RETURN_URL))
        self.enterContext(patch.multiple(settings, IVERI_SANDBOX_3DS_ENABLED=True,
            IVERI_SANDBOX_3DS_MPI="bankserv", IVERI_SANDBOX_JWT_CONTRACT_CONFIRMED=True,
            IVERI_SANDBOX_JWT_ISSUER="issuer", IVERI_SANDBOX_JWT_AUDIENCE="audience",
            IVERI_SANDBOX_JWT_PUBLIC_KEY=pem, IVERI_SANDBOX_DEBIT_TEST_ENABLED=True,
            IVERI_SANDBOX_TOKEN_DEBIT_ENABLED=True))
        self.debits = []
        self.enterContext(patch.object(three.debit, "_client", side_effect=lambda:
            httpx.Client(transport=httpx.MockTransport(self.debit_gateway))))
        self.assertEqual(self.enroll(self.csrf()).status_code, 303)

    def debit_gateway(self, request):
        envelope = json.loads(request.content)
        tx = envelope["Transaction"]
        self.debits.append(tx)
        self.assertEqual(str(request.url), "https://portal.nedsecure.co.za/api/transactions")
        self.assertEqual((tx["Command"], tx["Mode"], tx["Currency"], tx["Amount"]),
                         ("Debit", "Test", "LSL", "100"))
        self.assertEqual(tx["CardHolderPresence"], "COF")
        self.assertEqual(tx["ElectronicCommerceIndicator"], "ThreeDSecure")
        self.assertEqual(tx["CardHolderAuthenticationData"], self.fields["CardHolderAuthenticationData"])
        self.assertEqual(tx["ThreeDSecure_DSTransID"], self.fields["ThreeDSecure_DSTransID"])
        self.assertEqual(tx["MerchantReference"], self.fields["MerchantReference"])
        self.assertEqual(tx["TransactionIndex"], self.fields["TransactionIndex"])
        self.assertEqual(tx["PAN"], tokenization._TEST_MASK)
        if self.mode == "timeout":
            raise httpx.ReadTimeout("test")
        if self.mode == "255":
            reply = dict(Result=dict(Status="-1", Code="255"))
        else:
            result = dict(tx, Result=dict(Status="0", Code="0"), RequestID=str(uuid4()),
                          TransactionIndex=str(uuid4()))
            reply = dict(Version="2.0", Direction="Response", Transaction=result)
        return httpx.Response(200, stream=httpx.ByteStream(json.dumps(reply).encode()))

    def start_3ds(self):
        import base64
        self.enable_3ds()
        page = self.client.get(sandbox.PATH).text
        self.approval = re.findall('name="csrf" value="(.*?)"', page)[-1]
        self.assertEqual(self.post(self.approval, authenticate="yes").status_code, 400)
        response = self.post(self.approval, confirm="yes", authenticate="yes")
        self.assertEqual(response.status_code, 200)
        self.assertIn("https://portal.nedsecure.co.za/threedsecure/EnrollmentInitial",
                      response.headers["Content-Security-Policy"])
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        args = dict(re.findall('name="(.*?)" value="(.*?)"', response.text))
        self.assertEqual(args["ReturnUrl"], self.three.RETURN_URL)
        self.assertNotIn(os.environ["IPAY_CARD_SANDBOX_CERTIFICATE"], response.text)
        self.assertEqual(args["PANFormat"], "TransactionIndex")
        self.assertIn(str(self.index).upper(), args["TransactionIndex"])
        self.fields = {k: args[k] for k in ("MerchantReference","Amount","Currency","ApplicationID","TransactionIndex")}
        self.fields.update(ResultCode="0", ElectronicCommerceIndicator="ThreeDSecure",
            ThreeDSecure_TransactionStatus="Y", ThreeDSecure_DSTransID=str(uuid4()),
            ThreeDSecure_ProtocolVersion="2.2.0",
            CardHolderAuthenticationData=base64.b64encode(os.urandom(20)).decode())

    def callback(self, overrides=None, tamper=None):
        import jwt
        now = int(time.time())
        fields = dict(self.fields, **(overrides or {}))
        token = jwt.encode(dict(fields, iss="issuer", aud="audience", iat=now, exp=now+90),
                           self.signer, algorithm="RS256")
        fields["JWT"] = token
        fields.update(tamper or {})
        # Simulate the gateway POST without a portal cookie.
        with httpx.Client(transport=httpx.WSGITransport(app=self.site.application),
                          base_url=self.site.ORIGIN) as client:
            return client.post(self.three.RETURN_PATH, data=fields).status_code

    def test_authenticated_token_debit_once(self):
        self.start_3ds()
        self.assertEqual(self.post(self.approval, confirm="yes", authenticate="yes").status_code, 400)
        self.assertEqual(self.callback(tamper={"Amount": "999"}), 400)
        self.assertEqual(self.callback({"Currency": "ZAR"}), 400)
        self.assertEqual(self.callback({"TransactionIndex": str(uuid4())}), 400)
        with patch.object(settings, "IVERI_SANDBOX_TOKEN_DEBIT_ENABLED", False):
            self.assertEqual(self.callback(), 400)
        self.assertFalse(self.debits)
        self.assertEqual(self.callback(), 303)
        self.assertEqual(self.callback(), 400)
        self.assertEqual(len(self.debits), 1)
        page = self.client.get(sandbox.PATH).text
        self.assertIn("Simulator reported approval", page)
        self.assertNotIn(str(self.index).upper(), page)
        self.assertNotIn(self.fields["CardHolderAuthenticationData"], page)

    def test_missing_trust_no_enrollment(self):
        self.enable_3ds()
        with patch.object(settings, "IVERI_SANDBOX_JWT_CONTRACT_CONFIRMED", False):
            self.assertNotIn("Start 3DS test", self.client.get(sandbox.PATH).text)
            self.assertEqual(self.post(self.csrf(), confirm="yes", authenticate="yes").status_code, 400)
        self.assertFalse(self.debits)

    def test_signed_denial_consumed(self):
        self.start_3ds()
        self.assertEqual(self.callback({"ThreeDSecure_TransactionStatus": "N"}), 303)
        self.assertEqual(self.callback(), 400)
        self.assertFalse(self.debits)

    def test_revocation_cancels_authentication(self):
        self.start_3ds()
        self.assertEqual(self.post(self.csrf(), remove="yes").status_code, 303)
        self.assertEqual(self.callback(), 400)
        self.assertFalse(self.debits)

    def test_logout_invalidates_challenge(self):
        self.start_3ds()
        self.assertEqual(self.client.post("/logout").status_code, 303)
        self.assertEqual(self.callback(), 400)
        self.assertFalse(self.debits)

    def test_uncorrelated_255_visible_without_approval(self):
        self.start_3ds()
        self.mode = "255"
        self.assertEqual(self.callback(), 303)
        self.assertEqual(self.callback(), 400)
        page = self.client.get(sandbox.PATH).text
        self.assertIn("Gateway code 255", page)
        self.assertEqual(self.client.get("/api/v1/me/sandbox-3ds").json(),
                         dict(environment="test", state="unknown", gateway_code="255"))
        self.assertIn("Outcome unknown", page)
        self.assertEqual(len(self.debits), 1)

    def test_timeout_never_retries(self):
        self.start_3ds()
        self.mode = "timeout"
        self.assertEqual(self.callback(), 303)
        self.assertEqual(self.callback(), 400)
        self.assertIn("Outcome unknown", self.client.get(sandbox.PATH).text)
        self.assertEqual(len(self.debits), 1)

    def test_expiry_and_changed_mpi(self):
        self.start_3ds()
        with patch.object(settings, "IVERI_SANDBOX_3DS_MPI", "cybersource"):
            self.assertEqual(self.callback(), 400)
        with patch.object(self.three, "time", return_value=time.time()+301):
            self.assertEqual(self.callback(), 400)
        self.assertFalse(self.debits)

    def test_untrusted_callback_and_disabled_mode(self):
        self.start_3ds()
        with patch.dict(os.environ, IPAY_SANDBOX_3DS_DEBIT_APPROVED="0"):
            self.assertEqual(self.callback(), 404)
        with patch.object(settings, "IVERI_LIVE_CAPTURE_ENABLED", True):
            self.assertEqual(self.callback(), 400)
        self.assertEqual(self.callback(tamper={"JWT":"invalid"}), 400)
        self.assertEqual(self.callback(tamper={"merchantreference":self.fields["MerchantReference"]}), 400)
        del self.fields["TransactionIndex"]
        self.assertEqual(self.callback(), 400)
        self.assertFalse(self.debits)

    def test_hosted_reads_are_session_only_and_masked(self):
        path = "/api/v1/me/sandbox-cards"
        self.assertTrue(self.client.get("/api/v1/me/profile").json()["linked"])
        self.assertEqual(self.client.get(path).json()["cards"], [])
        self.assertEqual(self.client.get("/api/v1/me/sandbox-3ds").json()["state"], "disabled")
        self.assertEqual(self.client.post(path).status_code, 404)
        self.assertEqual(self.client.get(path+"?customer=other").status_code, 404)
        for headers in ({"Origin": "https://other.example"}, {"Authorization": "Bearer test"},
                        {"Sec-Fetch-Site": "cross-site"}, {"Host": "other.example"}):
            self.assertEqual(self.client.get(path, headers=headers).status_code, 404)
        self.enroll(self.csrf())
        result = self.client.get(path)
        self.assertIn("no-store", result.headers["cache-control"])
        self.assertEqual(result.json(), dict(environment="test", state="saved",
                         cards=[dict(brand="Visa", last4="4242")], consent_version=sandbox.CONSENT))
        with patch.dict(os.environ, IPAY_CARD_SANDBOX_SUBJECT=str(uuid4())):
            self.assertEqual(self.client.get(path).status_code, 404)
        with patch.object(self.site, "verified_scope", side_effect=ValueError):
            self.assertEqual(self.client.get(path).status_code, 403)
        self.post(self.csrf(), remove="yes")
        self.assertEqual(self.client.get(path).json()["cards"], [])
        self.client.cookies.clear()
        self.assertEqual(self.client.get(path).status_code, 401)
        self.assertEqual(len(self.sent), 1)

    def test_business_qa_origin_and_verified_subject(self):
        url = self.site.QA_PATH + "?operation=customers"
        self.client.headers["Origin"] = self.site.QA_ORIGIN
        self.assertEqual(self.client.get(url).status_code, 404)
        self.enterContext(patch.dict(os.environ, IPAY_BUSINESS_QA="1"))
        seen = []

        def worker(request):
            seen.append(request.url.path)
            self.assertNotIn("cookie", request.headers)
            self.assertNotIn("authorization", request.headers)
            return httpx.Response(200, json={} if request.url.path == "/identity" else [])

        with patch.object(httpx, "HTTPTransport", return_value=httpx.MockTransport(worker)):
            response = self.client.get(url)
            self.assertEqual(response.json(), [])
            self.assertEqual(response.headers["access-control-allow-origin"], self.site.QA_ORIGIN)
            self.assertIn("no-store", response.headers["cache-control"])
            self.assertEqual(self.client.post(url).status_code, 404)
            bad = self.client.get(url, headers={"Origin": "https://other.example"})
            self.assertNotIn("access-control-allow-origin", bad.headers)
            self.assertEqual(bad.status_code, 404)
            for extra in ("&operation=debit", "&merchant=other", "&limit=21", "&url=other"):
                self.assertEqual(self.client.get(url+extra).status_code, 403)
            with patch.dict(os.environ, IPAY_CARD_SANDBOX_SUBJECT=str(uuid4())):
                self.assertEqual(self.client.get(url).status_code, 403)
            with patch.object(self.site, "verified_scope", side_effect=ValueError):
                self.assertEqual(self.client.get(url).status_code, 403)
            self.client.cookies.clear()
            self.assertEqual(self.client.get(url).status_code, 401)
            self.assertEqual(seen, ["/identity", "/read"])

    def test_local_login_binds_only_invited_subject(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from services import card_accounts as accounts
        self.enterContext(patch.object(accounts, "STORE", Path(self.enterContext(TemporaryDirectory())) / "db"))
        self.client.cookies.clear()
        self.assertEqual(self.client.get("/oidc/callback").status_code, 404)
        self.assertNotIn("auth.ithute", self.client.get("/cards").text)
        code = accounts.invite("qa@example.com", verified_subject=self.sub)
        form = dict(email="qa@example.com", password="Secure passphrase! 012345")
        data = dict(form, code=code)
        self.assertEqual(self.client.post("/activate", data=data, headers={"Origin":"https://other.example"}).status_code, 400)
        self.assertEqual(self.client.post("/activate", data=dict(data,email="other@example.com")).status_code, 400)
        self.assertEqual(self.client.post("/activate", data=data).status_code, 303)
        self.assertEqual(self.client.post("/activate", data=data).status_code, 400)
        self.assertEqual(self.client.post("/login", data=dict(form,password="wrong")).status_code, 401)
        self.assertEqual(self.client.post("/login", data=dict(form,subject=str(uuid4()))).status_code, 400)
        self.assertEqual(self.client.post("/login", data=form, headers={"Origin":"https://other.example"}).status_code, 400)
        login = self.client.post("/login", data=form)
        self.assertEqual(login.status_code, 303)
        self.assertIn("HttpOnly", login.headers["set-cookie"])
        self.assertIn("Secure", login.headers["set-cookie"])
        self.assertIn("Max-Age=300", login.headers["set-cookie"])
        self.assertEqual(self.client.get("/api/v1/me/profile").status_code, 403)
        page = self.client.get("/profiles")
        csrf = re.search('name="csrf" value="([a-f0-9]+)"', page.text)[1]
        self.assertEqual(self.client.post("/onboard", data=dict(route="direct",csrf=csrf,open="yes")).status_code,303)
        self.assertTrue(self.client.get("/api/v1/me/profile").json()["sandbox_access"])
        self.assertEqual(self.client.post("/logout").status_code,303)
        self.assertEqual(self.client.get("/api/v1/me/profile").status_code,401)
        for _ in range(8):
            self.assertIsNone(accounts.authenticate(form["email"], "wrong"))
        self.assertIsNone(accounts.authenticate(**form))
