"""Offline tests of the CLI credential preflight; never contact a server."""
import unittest
from unittest.mock import patch
from uuid import uuid4

from scripts import payfac_developer_smoke as smoke


class ScopePreflightTests(unittest.TestCase):
    def setUp(self):
        self.merchant = str(uuid4())
        self.application = str(uuid4())
        self.origin = "http://127.0.0.1:8001"
        self.read = "ipb_test_read"
        self.submit = "ipb_test_submit"

    def context(self, scope, **extra):
        return {
            "merchant_id": self.merchant,
            "application_id": self.application,
            "environment": "test",
            "source": "sandbox_rehearsal",
            "scope": scope,
            **{flag: False for flag in smoke.FALSE_FLAGS},
            **extra,
        }

    def test_matching_credentials(self):
        with patch.object(smoke, "request", side_effect=[
            self.context(smoke.READ_SCOPE), self.context(smoke.SUBMIT_SCOPE),
        ]) as request:
            result = smoke.preflight(self.origin, self.read, self.submit, self.application)
        self.assertEqual(result, (self.merchant, self.application))
        self.assertEqual([call.args[2:] for call in request.call_args_list],
                         [("GET", smoke.BASE + "/context")] * 2)

    def test_mismatched_contexts_and_inert_flags(self):
        for result in (
            self.context(smoke.SUBMIT_SCOPE, application_id=str(uuid4())),
            self.context(smoke.SUBMIT_SCOPE, merchant_id=str(uuid4())),
            self.context(smoke.READ_SCOPE),
            self.context(smoke.SUBMIT_SCOPE, environment="live"),
            self.context(smoke.SUBMIT_SCOPE, execution_authorized=True),
        ):
            with self.subTest(result=result), patch.object(smoke, "request", side_effect=[
                self.context(smoke.READ_SCOPE), result,
            ]):
                with self.assertRaises(ValueError):
                    smoke.preflight(self.origin, self.read, self.submit, self.application)

    def test_missing_expected_application_and_same_key_never_contact_server(self):
        with patch.object(smoke, "request") as request:
            for submit, expected in ((self.submit, None), (self.read, self.application),
                                     (self.submit, "invalid")):
                with self.assertRaises(ValueError):
                    smoke.preflight(self.origin, self.read, submit, expected)
            request.assert_not_called()

    def test_cli_aborts_before_any_mutation_on_mismatch(self):
        with patch.object(smoke, "request", side_effect=[
            self.context(smoke.READ_SCOPE),
            self.context(smoke.SUBMIT_SCOPE, application_id=str(uuid4())),
        ]) as request, patch.dict(smoke.os.environ, {
            "IPB_PAYFAC_READ_KEY": self.read, "IPB_PAYFAC_SUBMIT_KEY": self.submit,
        }), patch("sys.argv", ["smoke", "--base-url", self.origin,
                               "--submit-synthetic-fixtures",
                               "--expected-application", self.application]):
            self.assertEqual(smoke.main(), 1)
            self.assertEqual([call.args[2] for call in request.call_args_list], ["GET", "GET"])

    def test_read_only_context(self):
        with patch.object(smoke, "request", return_value=self.context(smoke.READ_SCOPE)) as request:
            self.assertEqual(smoke.preflight(self.origin, self.read), (self.merchant, self.application))
            request.assert_called_once_with(self.origin, self.read, "GET", smoke.BASE + "/context")


if __name__ == "__main__":
    unittest.main()
