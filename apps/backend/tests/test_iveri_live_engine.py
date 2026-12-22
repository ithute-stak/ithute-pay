import json
import unittest
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

from providers.iveri.live_engine import _plan, require_same_intent, review


class LiveEngineTests(unittest.TestCase):
    def setUp(self):
        self.profile = SimpleNamespace(provider_application_id=uuid4(), products=["collections"],
                                       currency="LSL", max_amount_minor=1000)
        self.params = dict(merchant_id=uuid4(), application_id=uuid4(), payment_id=uuid4(),
                           version=1, profile=self.profile, amount=Decimal("1.00"))
        self.plan = _plan(**self.params)
        self.tx = dict(ApplicationID=str(self.plan.provider_application), Mode="Live", Command="Debit",
                       MerchantReference=self.plan.reference, MerchantTrace=self.plan.trace,
                       Amount="100", Currency="LSL", RequestID=str(uuid4()), Result=dict(Status="0", Code="0"))

    def response(self, original=None, **updates):
        tx = dict(self.tx, **updates)
        body = dict(Version="2.0", Direction="Response")
        if original is None:
            body["Transaction"] = tx
        else:
            body["Enquiry"] = dict(Command="TransactionStatus", Mode="Live",
                ApplicationID=str(self.plan.provider_application),
                OriginalMerchantReference=self.plan.reference, TransactionStatus=tx)
        return review(self.plan, raw=json.dumps(body).encode(), http_status=200, original=original)

    def test_production_scope(self):
        from unittest.mock import Mock, patch
        from providers import iveri
        from providers.iveri.live_engine import prepare_collection
        db = object()
        profiles = Mock()
        row = SimpleNamespace(version=1, state="staged", environment="production")
        profiles.scope.return_value = row
        profiles._decode.return_value = self.profile
        args = {k:self.params[k] for k in ("merchant_id","application_id","payment_id","amount")}
        with patch.object(iveri, "environment_profiles", profiles, create=True):
            self.assertEqual(prepare_collection(db, **args, expected_version=1), self.plan)
            profiles.scope.assert_called_once_with(db, str(self.plan.merchant_id),
                                                   str(self.plan.application_id), "production")
            for field, value in [("version",2), ("state","revoked"), ("environment","sandbox")]:
                profiles.scope.return_value = SimpleNamespace(**dict(vars(row), **{field:value}))
                with self.assertRaises(ValueError):
                    prepare_collection(db, **args, expected_version=1)
            profiles._decode.assert_called_once()

    def test_money(self):
        self.assertEqual(self.plan.amount_minor, 100)
        for amount in ("0", "-1", "0.001", "10.01", "NaN"):
            with self.assertRaises(ValueError):
                _plan(**dict(self.params, amount=Decimal(amount)))
        for limit in (None, 0, True):
            self.profile.max_amount_minor = limit
            with self.assertRaises(ValueError):
                _plan(**self.params)

    def test_scoped_replay(self):
        require_same_intent(self.plan, _plan(**self.params))
        for key in ("merchant_id", "application_id", "payment_id"):
            other = _plan(**dict(self.params, **{key:uuid4()}))
            self.assertNotEqual(self.plan.reference, other.reference)
        for change in [dict(amount=Decimal("2")), dict(version=2)]:
            other = _plan(**dict(self.params, **change))
            self.assertEqual(self.plan.reference, other.reference)
            with self.assertRaises(ValueError):
                require_same_intent(self.plan, other)

    def test_mismatches(self):
        for key, value in dict(Mode="Test", Currency="ZAR", MerchantTrace="", Amount="0",
                              Command="Credit", MerchantReference="other", ApplicationID=str(uuid4()),
                              MerchantSubID="other", RequestID="").items():
            with self.subTest(key=key):
                self.assertEqual(self.response(**{key:value}).outcome, "manual_review")

    def test_error_255_and_warning(self):
        for status, code in [("-1", "255"), ("1","0")]:
            result = self.response(Result=dict(Status=status, Code=code))
            self.assertEqual(result.outcome, "reconciliation_required")
            self.assertFalse(result.retry_authorized)
            self.assertFalse(result.posting_enabled)

    def test_status_match_does_not_post(self):
        first = self.response()
        second = self.response(first)
        self.assertEqual(second.outcome, "matching_reports_pending_settlement")
        self.assertFalse(second.posting_enabled)
        self.assertFalse(second.retry_authorized)
        self.assertEqual(self.response(first, RequestID=str(uuid4())).outcome, "manual_review")
        self.plan = _plan(**dict(self.params, version=2))
        self.assertEqual(self.response(first).outcome, "manual_review")

    def test_malformed_or_failed_transport(self):
        for raw, status in [(b"", 200), (b"{}", 503), (b'{"Transaction":{},"transaction":{}}',200),
                            (b"x"*140000, 200)]:
            self.assertEqual(review(self.plan, raw=raw, http_status=status).outcome, "manual_review")
