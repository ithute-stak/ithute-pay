import importlib
import io
import json
import os
import re
import sys
import time
from types import SimpleNamespace as Obj
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from database.config.config import settings
from database.models import PaymentCustomer
from database.models.customer_link import CustomerLink
from services import customer_onboarding as links
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker


class Onboarding(TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        PaymentCustomer.__table__.create(engine)
        CustomerLink.__table__.create(engine)
        self.sessions = sessionmaker(engine)
        self.m, self.a, self.subject, self.sid, self.company, self.account, self.borrower = [uuid4() for _ in range(7)]
        self.direct = links.Route("ipay", self.m, self.a, self.a, "iPay")
        self.lender = links.Route("batlokoa", self.m, self.a, self.company, "Batlokoa")
        self.key = Ed25519PrivateKey.generate()
        self.allowed = True
        real_client = httpx.Client
        for p in [patch.object(links, "_live"),
                  patch.object(links.Path, "read_bytes", return_value=self.key.private_bytes_raw()),
                  patch.object(httpx, "Client", side_effect=lambda **kw: real_client(
                      transport=httpx.MockTransport(self.verify), **kw))]:
            p.start()
            self.addCleanup(p.stop)

    def verify(self, request):
        assert str(request.url) == links.ENDPOINT and request.method == "POST"
        claims = jwt.decode(request.headers["X-Ipay-Proof"], self.key.public_key(),
                            algorithms=["EdDSA"], issuer="ipay-customer-cards", audience="loanhub:verified-link")
        if not self.allowed:
            return httpx.Response(403)
        return httpx.Response(200, json=dict(source=claims["source"], subject=claims["sub"],
                              company=str(self.company), challenge=claims["jti"],
                              account=str(self.account), borrower=str(self.borrower)))

    def enroll(self, route, consent=True):
        return links.verified_scope(self.sessions, route, self.subject, self.sid, consent=consent)

    def test_direct_opt_in_replay_and_disable(self):
        with self.assertRaises(ValueError):
            self.enroll(self.direct, False)
        saved = self.enroll(self.direct)
        self.assertEqual(saved, self.enroll(self.direct))
        self.assertEqual(saved, self.enroll(self.direct, False))
        with self.sessions.begin() as db:
            db.scalars(select(PaymentCustomer)).one().state = "disabled"
        with self.assertRaises(ValueError):
            self.enroll(self.direct)

    def test_batlokoa_revocation_and_reassignment(self):
        self.enroll(self.lender)
        self.allowed = False
        with self.assertRaises(ValueError):
            self.enroll(self.lender, False)
        self.allowed = True
        self.borrower = uuid4()
        with self.assertRaises(ValueError):
            self.enroll(self.lender)
        self.subject = uuid4()
        with self.assertRaises(IntegrityError):
            self.enroll(self.lender)
        with self.sessions() as db:
            self.assertEqual(len(db.scalars(select(PaymentCustomer)).all()), 1)

    def test_loanhub_company_and_local_revocation(self):
        from dataclasses import replace
        route = replace(self.lender, source="loanhub")
        with self.assertRaises(ValueError):
            self.enroll(replace(route, company=uuid4()))
        saved = self.enroll(route)
        self.assertEqual(saved, self.enroll(route, False))
        from datetime import datetime, timezone
        with self.sessions.begin() as db:
            db.scalars(select(CustomerLink)).one().revoked_at = datetime.now(timezone.utc)
        with self.assertRaises(ValueError):
            self.enroll(route, True)

    def test_cookie_consent_and_signed_identity(self):
        conf = dict(ITHUTE_AUTH_ENABLED=True, ITHUTE_AUTH_AUDIENCE="ipay-customer-cards",
                    ITHUTE_AUTH_REDIRECT_URI="https://cards.pay.ithute.co.ls/oidc/callback",
                    ITHUTE_AUTH_ISSUER="https://auth.ithute.co.ls",
                    ITHUTE_AUTH_JWKS_URL="https://auth.ithute.co.ls/.well-known/jwks.json",
                    IVERI_LIVE_CAPTURE_ENABLED=False, IVERI_LIVE_VAULT_KEY_HEX="",
                    IVERI_LIVE_PROFILE_PINS={f"{self.m}/{self.a}": {}})
        with patch.multiple(settings, **conf), patch.dict(sys.modules):
            site = importlib.import_module("card_site")
            route = dict(source="ipay", merchant=str(self.m), application=str(self.a),
                         company=str(self.a), label="iPay")
            with patch.dict(os.environ, IPAY_ONBOARDING_ROUTES=json.dumps({"direct":route})), \
                    patch.object(site.Storage, "begin", side_effect=self.sessions.begin):
                def call(secret, body=None, origin=site.ORIGIN):
                    env = dict(PATH_INFO="/profiles", REQUEST_METHOD="GET", HTTP_HOST=site.HOST,
                               HTTP_COOKIE=site.SESSION+"="+secret)
                    env["wsgi.url_scheme"] = "https"
                    if body is not None:
                        env.update(PATH_INFO="/onboard", REQUEST_METHOD="POST", HTTP_ORIGIN=origin,
                                   CONTENT_TYPE="application/x-www-form-urlencoded", CONTENT_LENGTH=str(len(body)))
                        env["wsgi.input"] = io.BytesIO(body)
                    out = []
                    page = site.application(env, lambda status, headers: out.extend([status[:3], dict(headers)]))
                    return out[0], out[1], page[0]
                secret = os.urandom(32).hex()
                site.cache(site.sessions, secret, 240, (str(self.subject),self.sid,int(time.time()),None,None))
                csrf = re.search(rb'name="csrf" value="([a-f0-9]+)"', call(secret)[2])[1]
                body = b"route=direct&csrf=" + csrf + b"&agree=yes&join=yes"
                self.assertEqual(call(secret, body, "https://other.example")[0], "400")
                self.assertEqual(call(secret, body.replace(b"agree=yes&", b""))[0], "400")
                self.assertEqual(call(secret, body+b"&customer=x")[0], "400")
                self.assertEqual(call(secret, body.replace(csrf,b"0"*64))[0], "400")
                status, headers, _ = call(secret, body)
                self.assertEqual(status,"303")
                rotated = headers["Set-Cookie"].split(";",1)[0].split("=",1)[1]
                self.assertNotEqual(secret, rotated)
                self.assertEqual(site.resolve(rotated)[0].customer, self.enroll(self.direct, False)[2])
                with self.assertRaises(KeyError):
                    site.resolve(secret)
                with self.sessions.begin() as db:
                    db.scalars(select(PaymentCustomer)).one().state = "disabled"
                with self.assertRaises(ValueError):
                    site.resolve(rotated)
