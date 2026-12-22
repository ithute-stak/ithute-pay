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
        c.Card.__table__.create(engine)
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

    def approve(self):
        with self.sessions.begin() as db:
            c._record_approval(db, self.e, self.signature, os.urandom(32).hex())

    def submit(self):
        return c.capture(self.sessions, self.e, self.signature, self.form)

    def test_wire_and_storage(self):
        self.approve()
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
        self.approve()
        self.reply["Result"] = dict(Status="-1", Code="255")
        self.assertFalse(self.submit())
        self.assertFalse(self.submit())
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.row().state, "review")
        self.assertIsNone(self.row().ciphertext)

    def test_wrong_card_is_consumed(self):
        self.approve()
        self.reply["PAN"] = "1111........2222"
        self.assertFalse(self.submit())
        self.assertEqual(self.row().state, "review")

    def test_timeout_no_retry(self):
        self.approve()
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
        self.approve()
        origin = "https://capture.example"
        app = capture_page(self.sessions, origin, lambda cookie: (self.e, self.signature))
        env = {"HTTP_HOST": "capture.example", "PATH_INFO": "/save-card", "wsgi.url_scheme": "https",
               "REQUEST_METHOD": "GET"}
        response = Mock()
        html = app(env, response)[0]
        self.assertIn(b"agree", html)
        self.assertIn(("Cache-Control", "no-store"), response.call_args.args[1])
        self.assertIn(("Referrer-Policy", "same-origin"), response.call_args.args[1])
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
        self.approve()
        self.assertTrue(self.submit())
        previous = self.e
        self.e = replace(previous, enrollment=uuid4())
        self.signature = self.signer.sign(c.consent_statement(self.e))
        self.form = self.form.replace(str(previous.enrollment).encode(), str(self.e.enrollment).encode())
        from sqlalchemy.exc import IntegrityError
        with self.assertRaises(IntegrityError):
            self.approve()
        self.assertFalse(self.submit())
        self.assertEqual(len(self.sent), 1)

    def test_changed_profile_during_exchange(self):
        self.approve()
        original = c._exchange

        def rotate(*args):
            reply = original(*args)
            self.profiles.scope.return_value.version += 1
            return reply

        with patch.object(c, "_exchange", side_effect=rotate):
            self.assertFalse(self.submit())
        self.assertEqual(self.row().state, "review")
        self.assertIsNone(self.row().ciphertext)

    def customer_app(self):
        from providers.iveri.customer_cards import Identity, assertion
        from providers.iveri.customer_card_page import customer_page
        self.origin = "https://cards.example"
        self.secret = os.urandom(32).hex()
        self.cookie = "__Host-ipay-cards=" + self.secret
        self.identity = Identity(self.e.merchant, self.e.application, self.e.customer, uuid4(),
                                 int(datetime.now(timezone.utc).timestamp()))
        issuer = Ed25519PrivateKey.generate()

        def resolve(secret):
            if secret != self.secret:
                raise ValueError
            return self.identity, issuer.sign(assertion(self.origin, self.identity, secret))

        self.authorize = Mock(side_effect=lambda identity, payload: self.signer.sign(payload))
        self.app = customer_page(self.sessions, self.origin, resolve,
                                 issuer.public_key().public_bytes_raw(), self.authorize)

    def request_page(self, body=None, path="/cards", **extra):
        env = {"HTTP_HOST": "cards.example", "PATH_INFO": path, "wsgi.url_scheme": "https",
               "HTTP_COOKIE": self.cookie, "REQUEST_METHOD": "GET"}
        if body is not None:
            env.update(REQUEST_METHOD="POST", CONTENT_TYPE="application/x-www-form-urlencoded",
                       CONTENT_LENGTH=str(len(body)), HTTP_ORIGIN=self.origin)
            env["wsgi.input"] = BytesIO(body)
        response = Mock()
        html = self.app(dict(env, **extra), response)[0]
        self.assertIn(("Cache-Control", "no-store"), response.call_args.args[1])
        self.assertIn(("Referrer-Policy", "same-origin"), response.call_args.args[1])
        return response.call_args.args[0][:3], html

    def consent(self):
        import re
        status, html = self.request_page()
        self.assertEqual(status, "200")
        self.csrf = b"csrf=" + re.search(rb'name="csrf" value="([a-f0-9]+)"', html)[1]
        self.approval = self.csrf + b"&agree=yes&approve=yes"
        self.assertEqual(self.request_page(self.approval)[0], "303")
        self.ref = self.row().id.encode()
        self.details = self.form.replace(str(self.e.enrollment).encode(), self.ref)
        self.removal = self.csrf + b"&remove=" + self.ref

    def test_customer_journey(self):
        self.customer_app()
        self.consent()
        self.assertEqual(self.request_page(self.approval)[0], "400")
        self.assertIn(self.ref, self.request_page(path="/save-card")[1])
        self.assertEqual(self.request_page(self.details, "/save-card")[0], "200")
        self.assertEqual(self.request_page(self.details, "/save-card")[0], "400")
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(json.loads(self.sent[0].content)["Enquiry"]["Command"], "PANToken")
        page = self.request_page()[1].decode()
        self.assertIn("•••• 4242", page)
        for value in (self.pan, str(self.index), str(self.request), self.secret):
            self.assertNotIn(value, page)
        self.settings.IVERI_LIVE_CAPTURE_ENABLED = False
        self.assertEqual(self.request_page(self.removal)[0], "303")
        self.assertIsNone(self.row().ciphertext)
        self.assertEqual(self.row().state, "revoked")
        with self.sessions() as db:
            card = db.get(c.Card, self.ref.decode())
            self.assertIsNotNone(card.revoked_at)
            self.assertIsNone(card.last_four)
        self.assertNotIn(b"4242", self.request_page()[1])
        self.assertEqual(self.request_page(self.removal)[0], "400")

    def test_expired_or_unknown_customer_session(self):
        self.customer_app()
        for cookie in ("", self.cookie + "; " + self.cookie, self.cookie + "0"):
            self.assertEqual(self.request_page(HTTP_COOKIE=cookie)[0], "401")
        self.identity = replace(self.identity, authenticated_at=self.identity.authenticated_at - 301)
        self.assertEqual(self.request_page()[0], "401")
        self.assertFalse(self.sent)

    def test_approval_rejects_cross_origin_csrf_and_unsigned_consent(self):
        import re
        self.customer_app()
        csrf = re.search(rb'name="csrf" value="([a-f0-9]+)"', self.request_page()[1])[1]
        body = b"csrf=" + csrf + b"&agree=yes&approve=yes"
        self.assertEqual(self.request_page(body, HTTP_ORIGIN="https://other.example")[0], "400")
        self.assertEqual(self.request_page(body.replace(csrf, b"0"*64))[0], "400")
        self.assertEqual(self.request_page(body.replace(b"agree=yes&", b""))[0], "400")
        self.authorize.assert_not_called()
        self.authorize.side_effect = lambda *_: bytes(64)
        self.assertEqual(self.request_page(body)[0], "400")
        self.assertIsNone(self.row())
        self.assertFalse(self.sent)

    def test_other_customer_cannot_manage_card(self):
        import re
        self.customer_app()
        self.consent()
        other = uuid4()
        with self.sessions.begin() as db:
            db.add(PaymentCustomer(id=str(other), application_id=str(self.e.application), state="active",
                                   external_reference="other", idempotency_key="other"))
        self.identity = replace(self.identity, customer=other, session=uuid4())
        _, html = self.request_page()
        self.assertNotIn(self.ref, html)
        csrf = re.search(rb'name="csrf" value="([a-f0-9]+)"', html)[1]
        self.assertEqual(self.request_page(b"csrf=" + csrf + b"&remove=" + self.ref)[0], "400")
        self.assertEqual(self.request_page(self.details, "/save-card")[0], "400")
        self.assertEqual(self.row().state, "claimed")
        self.assertFalse(self.sent)

    def test_cancel_before_card_entry(self):
        self.customer_app()
        self.consent()
        self.assertEqual(self.request_page(self.removal)[0], "303")
        self.assertEqual(self.request_page(self.details, "/save-card")[0], "400")
        self.assertFalse(self.sent)

    def test_revocation_during_exchange_wins(self):
        self.customer_app()
        self.consent()
        original = c._exchange

        def revoke(*args):
            response = original(*args)
            self.assertEqual(self.request_page(self.removal)[0], "303")
            return response

        with patch.object(c, "_exchange", side_effect=revoke):
            self.assertEqual(self.request_page(self.details, "/save-card")[0], "400")
        self.assertIsNone(self.row().ciphertext)
        self.assertEqual(self.row().state, "revoked")

    def test_capture_disabled(self):
        self.customer_app()
        self.settings.IVERI_LIVE_CAPTURE_ENABLED = False
        self.assertIn(b"currently closed", self.request_page()[1])
        self.assertEqual(self.request_page(path="/save-card")[0], "400")
        self.assertFalse(self.sent)
