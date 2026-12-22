import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace as Obj
from unittest import TestCase
from unittest.mock import patch, Mock
from uuid import uuid4

from providers import iveri
from providers.iveri import live_authorization as auth
from providers.iveri.live_engine import Observation, _plan


class AuthorizationTests(TestCase):
    def setUp(self):
        self.mid, self.aid, self.cid, self.pid = [uuid4() for _ in range(4)]
        self.profile = Obj(provider_application_id=self.pid, certificate_id=self.cid,
            authentication="legacy", digest_secret=None, currency="LSL",
            products=["collections"], max_amount_minor=200)
        self.pins = {f"{self.mid}/{self.aid}": {"application_id": str(self.pid), "certificate_id": str(self.cid)}}
        self.settings = Obj(IVERI_LIVE_PROFILE_PINS=self.pins, IVERI_SANDBOX_TEST_APPLICATION_ID=str(uuid4()))
        self.plan = _plan(merchant_id=self.mid, application_id=self.aid, payment_id=uuid4(),
                          version=1, profile=self.profile, amount=Decimal("1.00"))
        self.original = Observation("reported_approval", "0", uuid4(), self.plan.fingerprint)
        self.now = datetime.now(timezone.utc)
        self.e = auth.ReviewEvidence(self.plan.fingerprint, "rev", uuid4(), uuid4(), uuid4(),
            uuid4(), uuid4(), self.now, self.now + timedelta(minutes=3), "production")
        self.row = Obj(version=1, environment="production", state="staged", application_id=str(self.aid), ciphertext="fixture")
        self.vault = Mock()
        self.vault.scope.return_value = self.row
        self.vault._decode.return_value = self.profile
        self.db = object()
        for p in (patch.object(iveri, "environment_profiles", self.vault, create=True),
                  patch.dict("sys.modules", {"database.config.config": Obj(settings=self.settings),
                    "providers.iveri.credential_binding": Obj(credential_revision=lambda value:"rev")})):
            p.start()
            self.addCleanup(p.stop)

    def test_status_only(self):
        preview = auth.prepare_authentication(self.db, self.plan, self.original)
        self.vault.scope.assert_called_once_with(self.db,str(self.mid),str(self.aid),"production")
        packet = json.loads(auth._legacy_body(self.plan, self.profile))
        self.assertNotIn("Transaction", packet)
        self.assertEqual(packet["Enquiry"], dict(Mode="Live", Command="TransactionStatus",
            ApplicationID="{"+str(self.pid).upper()+"}", OriginalMerchantReference=self.plan.reference))
        self.assertEqual(packet["CertificateID"], "{"+str(self.cid).upper()+"}")
        self.assertNotIn(str(self.cid), repr(preview))
        self.assertFalse(preview.network_sent or preview.authentication_verified)

    def test_scope_pins(self):
        self.assertEqual(set(auth.local_controls(self.row,self.mid,self.aid).values()), {"pass"})
        for delta in [dict(certificate_id=uuid4()),dict(provider_application_id=uuid4()),
                      dict(authentication="digest"),dict(digest_secret="fake")]:
            self.vault._decode.return_value = Obj(**dict(vars(self.profile), **delta))
            with self.assertRaises(ValueError):
                auth.prepare_authentication(self.db,self.plan,self.original)
        self.vault._decode.return_value = self.profile
        self.settings.IVERI_SANDBOX_TEST_APPLICATION_ID = str(self.pid)
        self.assertEqual(auth.local_controls(self.row,self.mid,self.aid)["live_identity"],"blocked")
        self.settings.IVERI_SANDBOX_TEST_APPLICATION_ID = ""
        self.pins.clear()
        self.assertEqual(auth.local_controls(self.row,self.mid,self.aid)["live_identity"],"blocked")

    def test_reject_changed_intent_and_profile(self):
        for plan in [replace(self.plan, amount_minor=200),replace(self.plan, reference="another"),
                     replace(self.plan, profile_version=2),replace(self.plan, merchant_id=uuid4())]:
            with self.assertRaises(ValueError):
                auth.review_authorization(self.db, plan, self.e, now=self.now)
        for args in [dict(environment="sandbox"),dict(state="revoked"),dict(application_id=str(uuid4()))]:
            self.vault.scope.return_value = Obj(**dict(vars(self.row), **args))
            with self.assertRaises(ValueError):
                auth.prepare_authentication(self.db,self.plan,self.original)

    def test_no_free_form_reference(self):
        for change in [dict(intent="other"),dict(request_id=None),dict(outcome="manual_review")]:
            with self.assertRaises(ValueError):
                auth.prepare_authentication(self.db,self.plan,replace(self.original, **change))

    def test_review_windows_and_scope(self):
        for change in [dict(intent="other"),dict(credential_revision="old"),dict(environment="sandbox"),
                       dict(reviewer=self.e.operator),dict(consent_record=self.e.token_record),
                       dict(expires_at=self.now),dict(expires_at=self.now+timedelta(minutes=6)),
                       dict(issued_at=self.now+timedelta(seconds=1)),dict(issued_at=self.now.replace(tzinfo=None))]:
            with self.assertRaises(ValueError):
                auth.review_authorization(self.db,self.plan,replace(self.e, **change),now=self.now)

    def test_local_success_never_grants_dispatch(self):
        decision = auth.review_authorization(self.db,self.plan,self.e,now=self.now)
        self.assertIn("live_gateway_authentication",decision.blockers)
        self.assertFalse(decision.dispatch_enabled or decision.payment_authorized or decision.posting_enabled)
        self.profile.max_amount_minor = 50
        with self.assertRaises(ValueError):
            auth.review_authorization(self.db,self.plan,self.e,now=self.now)
