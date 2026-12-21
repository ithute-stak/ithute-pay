"""Offline regression tests for sandbox debit error evidence."""
from contextlib import contextmanager
from datetime import date
import json
import unittest
from uuid import uuid4

from providers.iveri import certification_status as status, sandbox_debit_test as debit
from providers.iveri.config import IVeriTestConfig


class FixtureClient:
    def __init__(self, payload):
        self.payload = payload

    @contextmanager
    def stream(self, method, url, **kwargs):
        yield self

    status_code = 200
    headers = {}

    def iter_raw(self):
        yield json.dumps(self.payload).encode()


class DebitDiagnostics(unittest.TestCase):
    def setUp(self):
        self.cfg = IVeriTestConfig(str(uuid4()), str(uuid4()))
        self.ref = "cert-debit-" + uuid4().hex
        self.trace = "cert-trace-" + uuid4().hex
        self.tx = dict(ApplicationID=self.cfg.test_application_id, Command="Debit",
                       MerchantReference=self.ref, MerchantTrace="", Amount="0", Currency="",
                       Mode="Test", RequestID=str(uuid4()), PAN="private-fixture",
                       Result=dict(Status="-1", Code="255", Description="General error private-fixture"))
        self.response = dict(Version="2.0", Direction="Response")

    def enquire(self):
        self.response["Enquiry"] = dict(Command="TransactionStatus", Mode="Test",
            ApplicationID=self.cfg.test_application_id, OriginalMerchantReference=self.ref,
            TransactionStatus=self.tx)
        return status._exchange(FixtureClient(self.response), self.cfg,
            reference=self.ref, trace=self.trace)

    def test_mismatch_keeps_only_labels_and_error_signals(self):
        result = self.enquire()
        self.assertEqual(result.outcome, "correlation_mismatch")
        self.assertIsNone(result.provider_code)
        self.assertEqual(result.gateway_evidence, {"diagnostic": {
            "field_mismatches": {"MerchantTrace": "missing", "Amount": "different", "Currency": "missing"},
            "Status": "-1", "Code": "255", "DescriptionSignals": ["general error"]}})

    def test_wrong_application_or_reference_discloses_no_evidence(self):
        for key in ("ApplicationID", "MerchantReference"):
            original = self.tx[key]
            self.tx[key] = str(uuid4())
            self.assertIsNone(self.enquire().gateway_evidence)
            self.tx[key] = original

    def test_success_code_cannot_override_mismatch(self):
        self.tx["Result"] = dict(Status="0", Code="0")
        self.assertEqual(self.enquire().outcome, "correlation_mismatch")
        self.tx.update(MerchantTrace=self.trace, Amount="100", Currency="LSL")
        self.assertEqual(self.enquire().outcome, "reported_test_approval")

    def test_direct_debit_diagnostics_never_grant_retry(self):
        self.response["Transaction"] = self.tx
        result = debit._exchange(FixtureClient(self.response), self.cfg,
            reference=self.ref, trace=self.trace, expiry="0929", today=date(2026, 12, 21))
        self.assertEqual(result.outcome, "response_review_required")
        self.assertFalse(result.retry_authorized)
        self.assertEqual(result.gateway_evidence["diagnostic"]["Code"], "255")
        self.assertNotIn("private-fixture", json.dumps(result.gateway_evidence))
