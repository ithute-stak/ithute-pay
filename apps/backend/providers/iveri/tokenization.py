"""Nedbank test-only PANToken adapter.

Not registered as a provider or exposed by any HTTP route. Only a fixed documented
test instrument is accepted; no customer PAN, CVV, live application, debit, or
payment authority. Acquirer confirmation is mandatory before using the transport.
"""
from dataclasses import dataclass, field
from datetime import date
import hashlib
import json
import re
from uuid import UUID

import httpx

from database.config.config import settings
from .cards import CardToken
from .lab_evidence import project_gateway_result
from .config import IVeriTestConfig
from .connectivity_probe import _client, _unique_pairs, MAX_RESPONSE
from .contracts import NEDBANK_PORTAL, TRANSACTION_PATH

# Documented PANToken example, not an assertion of Nedbank Lesotho test approval.
_TEST_PAN = "4242424242424242"
_TEST_MASK = "4242........4242"


@dataclass(frozen=True)
class TokenizationEvidence:
    outcome: str
    http_status: int | None = None
    provider_code: str | None = None
    token: CardToken | None = field(default=None, repr=False)
    request_id: str | None = field(default=None, repr=False)
    config_binding: str | None = field(default=None, repr=False)
    provider_certified: bool = False
    payment_authorized: bool = False
    posting_enabled: bool = False
    live_enabled: bool = False
    gateway_evidence: dict | None = field(default=None, repr=False)


def _guid(value):
    result = UUID(value)
    if not result.int:
        raise ValueError("Nonzero identifier required")
    return "{" + str(result).upper() + "}"


def config_binding(config):
    """Bind internal evidence to the exact test certificate and application."""
    if type(config) is not IVeriTestConfig or config.live_enabled is not False or config.portal != NEDBANK_PORTAL:
        raise ValueError("Test configuration required")
    return hashlib.sha256(("iveri-sandbox-tokenization-v1:"+str(UUID(config.certificate_id))+":"+
                           str(UUID(config.test_application_id))).encode("ascii")).hexdigest()


def _body(config, *, expiry, today):
    if type(config) is not IVeriTestConfig or config.live_enabled is not False or config.portal != NEDBANK_PORTAL:
        raise ValueError("Test configuration required")
    if type(today) is not date or not isinstance(expiry, str) or not re.fullmatch(r"(0[1-9]|1[0-2])[0-9]{2}", expiry):
        raise ValueError("Expected current or future MMYY test expiry")
    month, year = int(expiry[:2]), 2000 + int(expiry[2:])
    if not (today.year * 12 + today.month <= year * 12 + month <= today.year * 12 + today.month + 120):
        raise ValueError("Test expiry outside allowed interval")
    return json.dumps({
        "Version": "2.0", "CertificateID": _guid(config.certificate_id),
        "ProductType": "Enterprise", "ProductVersion": "WebAPI", "Direction": "Request",
        "Enquiry": {"ApplicationID": _guid(config.test_application_id), "Command": "PANToken",
                    "Mode": "Test", "ExpiryDate": expiry, "PAN": _TEST_PAN},
    }, separators=(",", ":")).encode("ascii")


def _exchange(client, config, *, expiry, today):
    body = _body(config, expiry=expiry, today=today)
    status = None
    try:
        with client.stream("POST", NEDBANK_PORTAL + TRANSACTION_PATH, content=body,
                           headers={"Content-Type": "application/json", "Accept": "application/json",
                                    "Accept-Encoding": "identity"}) as response:
            status = response.status_code
            if status != 200:
                return TokenizationEvidence("http_review_required", status)
            if response.headers.get("content-encoding", "identity").lower() != "identity":
                return TokenizationEvidence("response_review_required", status)
            data = bytearray()
            for chunk in response.iter_raw():
                if len(data) + len(chunk) > MAX_RESPONSE:
                    return TokenizationEvidence("response_review_required", status)
                data.extend(chunk)
        payload = json.loads(data, object_pairs_hook=_unique_pairs)
        projection = {'request': project_gateway_result(json.loads(body)), 'response': project_gateway_result(payload)}
        # A gateway-level failure may have no correlated Enquiry at all.
        # Preserve only a bounded nonzero numeric error code; never interpret it
        # as token evidence, authentication confirmation, or a correlated result.
        if isinstance(payload, dict) and "Enquiry" not in payload and "Transaction" not in payload:
            result = payload.get("Result")
            if isinstance(result, dict) and result.get("Status") == "-1":
                code = result.get("Code")
                if isinstance(code, str) and re.fullmatch(r"[0-9]{1,4}", code) and int(code) != 0:
                    return TokenizationEvidence("uncorrelated_gateway_error", status, code, gateway_evidence=projection)
            return TokenizationEvidence("response_review_required", status)
        enquiry = payload["Enquiry"]
        if (payload["Version"] != "2.0" or payload["Direction"] != "Response"
                or enquiry["Command"] != "PANToken" or enquiry["Mode"].lower() != "test"
                or UUID(enquiry["ApplicationID"]) != UUID(config.test_application_id)):
            return TokenizationEvidence("correlation_mismatch", status)
        result = enquiry["Result"]
        code = result["Code"]
        if not isinstance(code, str) or not re.fullmatch(r"[0-9]{1,4}", code) or result["Status"] not in ("-1", "0", "1"):
            return TokenizationEvidence("response_review_required", status)
        if result["Status"] != "0" or code != "0":
            return TokenizationEvidence("review_required", status, code, gateway_evidence=projection)
        # The guide shows MMYYYY in the reply, versus MMYY in the request.
        if (enquiry["PAN"] != _TEST_MASK or enquiry["ExpiryDate"] != expiry[:2] + "20" + expiry[2:]):
            return TokenizationEvidence("correlation_mismatch", status)
        token = CardToken(_guid(enquiry["TransactionIndex"]), _TEST_MASK, expiry)
        request_id = _guid(enquiry["RequestID"])
        return TokenizationEvidence("reported_test_token", status, code, token, request_id, config_binding(config), gateway_evidence=projection)
    except (httpx.HTTPError, httpx.StreamError):
        return TokenizationEvidence("transport_unavailable", status)
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
        return TokenizationEvidence("response_review_required", status)


def tokenize_approved_test_fixture(config, *, expiry, operator_confirmed_test,
                                   legacy_confirmed, acquirer_confirmed_test_instrument):
    """Explicit operator sandbox adapter, no automatic retries or fallback.

    Bank must verify application assignment, legacy auth and the exact fixture
    before this helper is ever called. Never use this helper for customer cards.
    Caller must independently handle scope, audit and test evidence storage.
    """
    if (settings.IVERI_SANDBOX_TOKENIZATION_ENABLED is not True
            or operator_confirmed_test is not True or legacy_confirmed is not True
            or acquirer_confirmed_test_instrument is not True):
        raise ValueError("Bank-confirmed sandbox tokenization and server opt-in required")
    today = date.today()
    _body(config, expiry=expiry, today=today)
    with _client() as client:
        return _exchange(client, config, expiry=expiry, today=today)
