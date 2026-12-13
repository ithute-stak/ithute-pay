import hashlib
import hmac
import json
import unittest
from unittest.mock import patch

import httpx

from paybridge import IPayClient, IPayError, IthutePayBridgeClient, PayBridgeClient


class LendingSDKTests(unittest.TestCase):
    def test_signed_recovery_and_credential_isolation(self):
        self.assertIs(IPayClient, IthutePayBridgeClient)
        self.assertIs(IPayClient, PayBridgeClient)
        with patch("paybridge.client.httpx.request") as request:
            request.return_value = httpx.Response(200, json={"financial_evidence": False})
            for token in ("ipb_test_alpha", "ipb_test_beta"):
                client = IPayClient(token, "https://example.invalid/api/v1", sign_requests=True)
                self.assertFalse(client.recover_payment("payout", "same-key")["financial_evidence"])
                args, options = request.call_args
                self.assertEqual(args, ("POST", "https://example.invalid/api/v1/developer/payment-recovery"))
                body, headers = options["content"], options["headers"]
                self.assertEqual(json.loads(body), {"resource_type": "payout", "idempotency_key": "same-key"})
                self.assertEqual(headers["Authorization"], f"Bearer {token}")
                canonical = "\n".join([headers["X-IPB-Timestamp"], headers["X-IPB-Nonce"], "POST",
                    "/api/v1/developer/payment-recovery", hashlib.sha256(body).hexdigest()])
                expected = hmac.new(token.encode(), canonical.encode(), hashlib.sha256).hexdigest()
                self.assertEqual(headers["X-IPB-Signature"], "sha256=" + expected)
                self.assertNotIn("Idempotency-Key", headers)
            self.assertNotEqual(request.call_args_list[0].kwargs["headers"]["X-IPB-Nonce"],
                                request.call_args_list[1].kwargs["headers"]["X-IPB-Nonce"])

    def test_company_verification_rejects_cross_company_and_unreviewed_keys(self):
        identity = {"platform": "loanhub", "external_company_id": "company-a",
                    "merchant_id": "merchant-a", "application_id": "app-a"}
        binding = {**identity, "environment": "test", "status": "active",
                   "execution_authorized": False, "live_enabled": False}
        data = {**identity, "application_environment": "test", "lending_company": binding}
        with patch("paybridge.client.httpx.request") as request:
            sdk = IPayClient("ipb_test_company")
            request.return_value = httpx.Response(200, json=data)
            self.assertEqual(sdk.verify_lending_company(**identity), binding)
            for wrong in ({"external_company_id": "company-b"}, {"merchant_id": "merchant-b"},
                          {"application_id": "app-b"}, {"live_enabled": True}, {"status": "pending"}):
                request.return_value = httpx.Response(200, json={**data, "lending_company": {**binding, **wrong}})
                with self.assertRaises(ValueError):
                    sdk.verify_lending_company(**identity)
            request.return_value = httpx.Response(200, json={**data, "lending_company": None})
            with self.assertRaises(ValueError):
                sdk.verify_lending_company(**identity)

    def test_mpesa_lending_preflight_and_plan_recovery_use_read_only_routes(self):
        with patch("paybridge.client.httpx.request") as request:
            request.return_value = httpx.Response(200, json={"execution_authorized": False})
            sdk = IPayClient("ipb_test_company")
            payload = {"reference": "loan-operation-001", "confirm_synthetic_only": True}
            for call, route in (
                (sdk.preview_lending_mpesa_disbursement, "disbursement-preview"),
                (sdk.preview_lending_mpesa_checkout, "checkout-preview"),
            ):
                self.assertFalse(call(payload)["execution_authorized"])
                args, options = request.call_args
                self.assertTrue(args[1].endswith("/payments/lending/mpesa/" + route))
                self.assertEqual(args[0], "POST")
                self.assertEqual(json.loads(options["content"]), payload)
                self.assertNotIn("Idempotency-Key", options["headers"])
            sdk.recover_lending_mpesa_plan("loan-operation-001")
            self.assertEqual(request.call_args.kwargs["params"], {"reference":"loan-operation-001"})
            self.assertEqual(request.call_args.args[0], "GET")
            sdk.get_lending_mpesa_plan("fixture-id")
            self.assertTrue(request.call_args.args[1].endswith("/disbursement-plans/fixture-id"))
            with self.assertRaises(ValueError):
                sdk.get_lending_mpesa_plan("../foreign")

    def test_durable_lending_request_routes_and_original_key(self):
        with patch("paybridge.client.httpx.request") as request:
            request.return_value = httpx.Response(201, json={"execution_authorized": False})
            sdk = IPayClient("ipb_test_company")
            for create, suffix in ((sdk.create_lending_mpesa_disbursement_request, "disbursement"),
                                   (sdk.create_lending_mpesa_checkout_request, "checkout")):
                self.assertFalse(create({"reference": "loan-op-001"}, idempotency_key="original-key")["execution_authorized"])
                self.assertTrue(request.call_args.args[1].endswith("/requests/" + suffix))
                self.assertEqual(request.call_args.kwargs["headers"]["Idempotency-Key"], "original-key")
            sdk.list_lending_mpesa_requests(limit=3, after="fixture-id")
            self.assertEqual(request.call_args.kwargs["params"], {"limit": 3, "after": "fixture-id"})
            sdk.recover_lending_mpesa_request("loan-op-001")
            self.assertEqual(request.call_args.kwargs["params"], {"reference": "loan-op-001"})
            sdk.get_lending_mpesa_request("fixture-id")
            self.assertTrue(request.call_args.args[1].endswith("/requests/fixture-id"))
            sdk.reconcile_lending_mpesa_request("fixture-id")
            self.assertTrue(request.call_args.args[1].endswith("/requests/fixture-id/reconciliation"))
            sdk.cancel_lending_mpesa_request("fixture-id", expected_version=0)
            self.assertEqual(json.loads(request.call_args.kwargs["content"]), {"expected_version": 0})
            self.assertTrue(request.call_args.args[1].endswith("/requests/fixture-id/cancel"))
            request.return_value = httpx.Response(409, json={})
            count = request.call_count
            with self.assertRaises(IPayError):
                sdk.create_lending_mpesa_checkout_request({}, idempotency_key="original-key")
            self.assertEqual(request.call_count, count + 1)
            with self.assertRaises(ValueError):
                sdk.get_lending_mpesa_request("../other")

    def test_payment_and_planner_requests_and_no_automatic_retry(self):
        with patch("paybridge.client.httpx.request") as request:
            request.return_value = httpx.Response(200, json={"status": "unknown"})
            client = IPayClient("ipb_test_fixture")
            client.create_payout({"amount": "23.45"}, idempotency_key="loan-one")
            self.assertEqual(request.call_args.kwargs["headers"]["Idempotency-Key"], "loan-one")
            client.collection_schedule(horizon_days=31, after="fixture")
            self.assertEqual(request.call_args.kwargs["params"], {"horizon_days": 31, "limit": 50, "after": "fixture"})
            request.return_value = httpx.Response(404, json={"detail": "unknown outcome"})
            count = request.call_count
            with self.assertRaises(IPayError) as error:
                client.recover_payment("payout", "loan-one")
            self.assertEqual(error.exception.status_code, 404)
            self.assertEqual(request.call_count, count + 1)
            with self.assertRaises(ValueError):
                client.get_payout("../other")
            self.assertEqual(request.call_count, count + 1)


if __name__ == "__main__":
    unittest.main()
