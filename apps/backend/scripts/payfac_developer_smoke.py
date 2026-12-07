"""Opt-in, test-only LoanHub integration smoke check (standard Python).

Run against an explicitly chosen isolated sandbox. Keys are supplied in the
environment, not arguments or output. Default is read-only; proposals require
--submit-synthetic-fixtures. No approval, bank call or financial execution.
"""
import argparse
import hashlib
import hmac
import json
import os
import re
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import UUID, uuid4

BASE = "/api/v1/payments/payfac"
EVENT_ID = re.compile(r"evt_[A-Za-z0-9]{1,22}")
SECRET = b"payfac-offline-rehearsal-v1"  # public OFFLINE FIXTURE only
READ_SCOPE = "payments:disbursements:test"
SUBMIT_SCOPE = "payments:disbursements:submit:test"
FALSE_FLAGS = ("execution_authorized", "live_enabled", "dispatch_enabled",
               "posting_enabled", "provider_certified", "bank_accounts_verified")


def sandbox_origin(url):
    parsed = urlsplit(url)
    if (not parsed.hostname or parsed.username or parsed.password
            or parsed.path not in ("", "/") or parsed.query or parsed.fragment
            or (parsed.scheme != "https" and not (
                parsed.scheme == "http" and parsed.hostname in ("localhost", "127.0.0.1", "::1")))):
        raise ValueError("Use an explicit HTTPS sandbox origin or loopback development origin")
    return url.rstrip("/")


def signed_headers(key, method, path, body=b""):
    if not re.fullmatch(r"ipb_test_[A-Za-z0-9_-]+", key):
        raise ValueError("An ipb_test_ credential is required")
    timestamp, nonce = str(int(time.time())), str(uuid4())
    canonical = "\n".join((timestamp, nonce, method.upper(), urlsplit(path).path,
                           hashlib.sha256(body).hexdigest())).encode()
    signature = hmac.new(key.encode(), canonical, hashlib.sha256).hexdigest()
    return {"Authorization": "Bearer " + key, "Content-Type": "application/json",
            "X-IPB-Timestamp": timestamp, "X-IPB-Nonce": nonce, "X-IPB-Signature": "sha256=" + signature}


def assert_inert(data):
    if data.get("source") != "sandbox_rehearsal" or any(data.get(flag) is not False for flag in FALSE_FLAGS):
        raise ValueError("Response is not an inert PayFac rehearsal")


def verify_preview(fixture):
    if fixture.get("mode") != "offline_fixture" or fixture.get("webhook_delivery_enabled") is not False:
        raise ValueError("Not an offline webhook fixture")
    body = fixture["body"].encode("utf-8")
    headers = fixture["headers"]
    timestamp, signature = headers["X-IPB-Signature"].split(",")
    if not timestamp.startswith("t=") or abs(time.time() - int(timestamp[2:])) > 300:
        raise ValueError("Stale webhook fixture")
    expected = hmac.new(SECRET, timestamp[2:].encode() + b"." + body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature, "v1=" + expected):
        raise ValueError("Invalid fixture signature")
    event = json.loads(body)
    if (not EVENT_ID.fullmatch(event["id"]) or event["id"] != headers["X-IPB-Event-ID"]
            or event["type"] != headers["X-IPB-Event"]
            or event["type"] not in {
                "payfac.rehearsal.disbursement.proposed", "payfac.rehearsal.disbursement.reviewed",
                "payfac.rehearsal.beneficiary.proposed", "payfac.rehearsal.beneficiary.reviewed",
                "payfac.rehearsal.beneficiary.suspended", "payfac.rehearsal.beneficiary.renewed"}):
        raise ValueError("Mismatched webhook fixture")
    assert_inert(event["data"])
    return event


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def request(origin, key, method, path, payload=None):
    body = b"" if payload is None else json.dumps(payload, separators=(",", ":")).encode()
    if not path.startswith(BASE + "/"):
        raise ValueError("Only the PayFac rehearsal API is supported")
    request = Request(origin + path, data=body if method == "POST" else None,
                      headers=signed_headers(key, method, path, body), method=method)
    with build_opener(NoRedirect()).open(request, timeout=15) as response:
        raw = response.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise ValueError("Response too large")
        return json.loads(raw)


def check_context(origin, key, scope, expected_application=None):
    context = request(origin, key, "GET", BASE + "/context")
    assert_inert(context)
    if context.get("environment") != "test" or context.get("scope") != scope:
        raise ValueError("Unexpected credential context")
    for name in ("merchant_id", "application_id"):
        value = context[name]
        if str(UUID(value)) != value or not UUID(value).int:
            raise ValueError("Invalid credential context reference")
    if expected_application is not None and context["application_id"] != expected_application:
        raise ValueError("Unexpected test application")
    return (context["merchant_id"], context["application_id"])


def preflight(origin, read, submit=None, expected_application=None):
    if submit is not None and (read == submit or expected_application is None):
        raise ValueError("Distinct keys and explicit expected application required")
    if expected_application is not None:
        expected_application = str(UUID(expected_application))
        if not UUID(expected_application).int:
            raise ValueError("Nonzero expected application required")
    identity = check_context(origin, read, READ_SCOPE, expected_application)
    if submit is not None and check_context(origin, submit, SUBMIT_SCOPE, expected_application) != identity:
        raise ValueError("Read and submit credentials must share a company and application")
    return identity


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True, help="Explicit isolated sandbox origin")
    parser.add_argument("--submit-synthetic-fixtures", action="store_true",
                        help="Create a pending synthetic beneficiary and loan instruction")
    parser.add_argument("--expected-application", help="Expected sandbox application UUID (required for proposals)")
    args = parser.parse_args()
    try:
        origin = sandbox_origin(args.base_url)
        read = os.environ["IPB_PAYFAC_READ_KEY"]
        # Validate credentials before any network operation.
        signed_headers(read, "GET", BASE + "/events")
        submit = None
        if args.submit_synthetic_fixtures:
            submit = os.environ["IPB_PAYFAC_SUBMIT_KEY"]
            signed_headers(submit, "POST", BASE + "/beneficiaries")
        merchant_id, application_id = preflight(origin, read, submit, args.expected_application)
        print("Authenticated test credential context verified.")
        if args.submit_synthetic_fixtures:
            loan, borrower, account = (str(uuid4()) for _ in range(3))
            # Print references before submission so interrupted runs can be inspected.
            print("Synthetic loan:", loan, "borrower:", borrower, flush=True)
            ben = request(origin, submit, "POST", BASE + "/beneficiaries/" + borrower,
                          {"account_reference": account, "confirm_synthetic_only": True})
            assert_inert(ben)
            if (ben.get("state") != "pending" or ben.get("borrower_reference") != borrower
                    or ben.get("application_id") != application_id):
                raise ValueError("Unexpected beneficiary result")
            data = request(origin, submit, "POST", BASE + "/disbursements/" + loan,
                           {"borrower_reference": borrower, "principal_minor": 100025,
                            "commission_bps": 200, "provider_cost_minor": 35, "confirm_synthetic_only": True})
            assert_inert(data)
            if (data.get("state") != "pending" or data.get("loan_reference") != loan
                    or data.get("application_id") != application_id or data.get("merchant_id") != merchant_id):
                raise ValueError("Unexpected loan result")
            status = request(origin, read, "GET", BASE + "/disbursements/" + loan + "/readiness")
            assert_inert(status)
            if (status.get("rehearsal_ready") is not False or status.get("loan_reference") != loan
                    or status.get("application_id") != application_id or status.get("merchant_id") != merchant_id):
                raise ValueError("Unreviewed loan unexpectedly ready")
            print("Proposals pending; independent administrator review required.")
        history = request(origin, read, "GET", BASE + "/events?limit=10")
        if history.get("webhook_delivery_enabled") is not False or not isinstance(history.get("items"), list):
            raise ValueError("Unexpected event history")
        for event in history["items"]:
            assert_inert(event["data"])
            if event["data"].get("application_id") != application_id:
                raise ValueError("Event application mismatch")
        print("Scoped event count:", len(history["items"]))
        if history["items"]:
            event_id = history["items"][0]["id"]
            if not EVENT_ID.fullmatch(event_id):
                raise ValueError("Invalid event reference")
            fixture = request(origin, read, "GET", BASE + "/events/" + event_id + "/webhook-preview")
            if verify_preview(fixture) != history["items"][0]:
                raise ValueError("Fixture does not match history")
            print("Offline webhook signature verified.")
        print("Sandbox API smoke check passed; no financial execution.")
        return 0
    except HTTPError as exc:
        print("Sandbox request rejected (HTTP " + str(exc.code) + "). Check scope/application configuration.")
    except Exception:
        # Do not print exceptions, request headers or response bodies containing secrets.
        print("Sandbox smoke check failed; check configuration and inert response contract.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
