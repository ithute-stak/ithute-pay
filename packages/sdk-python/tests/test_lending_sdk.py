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
