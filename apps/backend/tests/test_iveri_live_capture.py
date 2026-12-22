from dataclasses import replace
from datetime import datetime, timezone
from io import BytesIO
import json
import os
from types import SimpleNamespace as Obj
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from database.models import PaymentCustomer
from providers import iveri
from providers.iveri import live_capture as c, live_tokenization as live
from providers.iveri.capture_page import capture_page


class CaptureTests(TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        PaymentCustomer.__table__.create(engine)
        c.Claim.__table__.create(engine)
        self.sessions = sessionmaker(engine)
        self.key = os.urandom(32)
        self.signer = Ed25519PrivateKey.generate()
        self.settings = Obj(is_production=True, IVERI_LIVE_CAPTURE_ENABLED=True,
                            IVERI_LIVE_VAULT_KEY_HEX=self.key.hex(),
                            IVERI_LIVE_CONSENT_PUBLIC_KEY_HEX=self.signer.public_key().public_bytes_raw().hex())
        self.profile = Obj(currency="LSL", products=["collections"], certificate_id=uuid4(),
                           provider_application_id=uuid4())
        self.profiles = Mock()
        self.profiles.scope.return_value = Obj(version=1)
        snapshot = (self.profile, "r" * 64)
        for p in (patch.object(iveri, "environment_profiles", self.profiles, create=True),
                  patch.object(live, "_snapshot", return_value=snapshot),
                  patch.object(c, "_snapshot", return_value=snapshot),
                  patch.dict("sys.modules", {"database.config.config": Obj(settings=self.settings)})):
            p.start()
            self.addCleanup(p.stop)
        aid, cid = uuid4(), uuid4()
        with self.sessions.begin() as db:
            db.add(PaymentCustomer(id=str(cid), application_id=str(aid), state="active",
                                   external_reference="fixture", idempotency_key="test"))
            db.flush()
            self.e = live.begin_enrollment(db, merchant=uuid4(), application=aid, customer=cid, consent=uuid4())
        self.signature = self.signer.sign(c.consent_statement(self.e))
        self.expiry = "12" + str(datetime.now(timezone.utc).year + 1)[2:]
        self.pan = "42" * 8
        self.form = f"enrollment={self.e.enrollment}&pan={self.pan}&expiry={self.expiry}&agree=yes".encode()
        self.request, self.index = uuid4(), uuid4()
        self.reply = dict(Command="PANToken", Mode="Live", ApplicationID=str(self.e.provider),
                          RequestID=str(self.request), TransactionIndex=str(self.index),
                          PAN="4242........4242", ExpiryDate="1220" + self.expiry[-2:],
                          Result=dict(Status="0", Code="0"))
        self.sent = []
        real_client = httpx.Client
        factory = patch.object(c.httpx, "Client", side_effect=lambda **opts: real_client(
            transport=httpx.MockTransport(self.gateway), **opts))
        factory.start()
        self.addCleanup(factory.stop)

    def gateway(self, request):
        self.sent.append(request)
        payload = dict(Version="2.0", Direction="Response", Enquiry=self.reply)
        return httpx.Response(200, stream=httpx.ByteStream(json.dumps(payload).encode()))

    def row(self):
        with self.sessions() as db:
            return db.scalar(select(c.Claim))

    def submit(self):
        return c.capture(self.sessions, self.e, self.signature, self.form)

    def test_wire_and_storage(self):
        self.assertTrue(self.submit())
        self.assertFalse(self.submit())
        self.assertEqual(len(self.sent), 1)
        req = self.sent[0]
        self.assertEqual(str(req.url), c.NEDBANK_PORTAL + c.TRANSACTION_PATH)
        packet = json.loads(req.content)
        self.assertEqual(packet["Enquiry"], dict(Mode="Live", Command="PANToken", PAN=self.pan,
                         ExpiryDate=self.expiry, ApplicationID="{" + str(self.e.provider).upper() + "}"))
        self.assertNotIn("Transaction", packet)
        row = self.row()
        self.assertEqual(row.state, "quarantined")
        self.assertNotIn(self.pan, str(vars(row)))
        self.assertNotIn(str(self.index), str(vars(row)))
        blob = row.ciphertext
        data = AESGCM(self.key).decrypt(blob[:12], blob[12:], live._binding(self.e, self.request))
        self.assertEqual(json.loads(data), [str(self.index), self.reply["PAN"], self.expiry])

    def test_decline_is_consumed(self):
        self.reply["Result"] = dict(Status="-1", Code="255")
        self.assertFalse(self.submit())
        self.assertFalse(self.submit())
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.row().state, "review")
        self.assertIsNone(self.row().ciphertext)

    def test_wrong_card_is_consumed(self):
        self.reply["PAN"] = "1111........2222"
        self.assertFalse(self.submit())
        self.assertEqual(self.row().state, "review")

    def test_timeout_no_retry(self):
        with patch.object(c, "_exchange", side_effect=httpx.ReadTimeout("timeout")) as exchange:
            self.assertFalse(self.submit())
            self.assertFalse(self.submit())
            exchange.assert_called_once()
        self.assertEqual(self.row().state, "review")

    def test_consent_and_profile(self):
        self.assertFalse(c.capture(self.sessions, self.e, bytes(64), self.form))
        for field in ("merchant", "customer", "application", "consent"):
            self.assertFalse(c.capture(self.sessions, replace(self.e, **{field: uuid4()}),
                                       self.signature, self.form))
        self.profiles.scope.return_value.version += 1
        self.assertFalse(self.submit())
        self.assertIsNone(self.row())
        self.assertFalse(self.sent)

    def test_wrong_application_even_with_valid_signature(self):
        self.e = replace(self.e, application=uuid4())
        self.signature = self.signer.sign(c.consent_statement(self.e))
        self.assertFalse(self.submit())
        self.assertFalse(self.sent)

    def test_extra_fields_invalid_card_and_gate(self):
        for form in [self.form + b"&cvv=unused", self.form[:-10],
                     self.form.replace(self.pan.encode(), b"1" * 16)]:
            self.assertFalse(c.capture(self.sessions, self.e, self.signature, form))
        self.settings.IVERI_LIVE_CAPTURE_ENABLED = False
        self.assertFalse(self.submit())
        self.assertFalse(self.sent)
        self.assertIsNone(self.row())

    def test_capture_page(self):
        origin = "https://capture.example"
        app = capture_page(self.sessions, origin, lambda cookie: (self.e, self.signature))
        env = {"HTTP_HOST": "capture.example", "PATH_INFO": "/save-card", "wsgi.url_scheme": "https",
               "REQUEST_METHOD": "GET"}
        response = Mock()
        html = app(env, response)[0]
        self.assertIn(b"agree", html)
        self.assertIn(("Cache-Control", "no-store"), response.call_args.args[1])
        env.update(REQUEST_METHOD="POST", CONTENT_TYPE="application/x-www-form-urlencoded",
                   CONTENT_LENGTH=str(len(self.form)), HTTP_ORIGIN="https://wrong.example")
        env["wsgi.input"] = BytesIO(self.form)
        app(env, response)
        self.assertFalse(self.sent)
        self.assertEqual(env["wsgi.input"].tell(), 0)
        env["HTTP_ORIGIN"] = origin
        self.assertIn(b"No payment", app(env, response)[0])
        self.assertEqual(self.row().state, "quarantined")

    def test_consent_cannot_be_reused_for_second_enrollment(self):
        self.assertTrue(self.submit())
        previous = self.e
        self.e = replace(previous, enrollment=uuid4())
        self.signature = self.signer.sign(c.consent_statement(self.e))
        self.form = self.form.replace(str(previous.enrollment).encode(), str(self.e.enrollment).encode())
        self.assertFalse(self.submit())
        self.assertEqual(len(self.sent), 1)

    def test_changed_profile_during_exchange(self):
        original = c._exchange

        def rotate(*args):
            reply = original(*args)
            self.profiles.scope.return_value.version += 1
            return reply

        with patch.object(c, "_exchange", side_effect=rotate):
            self.assertFalse(self.submit())
        self.assertEqual(self.row().state, "review")
        self.assertIsNone(self.row().ciphertext)
