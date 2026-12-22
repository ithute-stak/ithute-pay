"""One explicit fixed-instrument certification test, not merchant collection.

The Enterprise guide documents a Test Debit with a synthetic PAN and legacy
certificate envelope. LSL, exact fixture, legacy authentication and test
application assignment require Nedbank approval. No customer-supplied card,
amount, token, merchant reference, endpoint, retry or live mode is accepted.
"""
from dataclasses import dataclass, field
import hashlib
from uuid import UUID
from datetime import date
import json
import re

import httpx

from database.config.config import settings
from .cards import classify_debit
from .config import IVeriTestConfig
from .lab_evidence import debit_diagnostics, project_gateway_result
from .connectivity_probe import _client, _unique_pairs, MAX_RESPONSE
from .contracts import NEDBANK_PORTAL, TRANSACTION_PATH, test_envelope
from .tokenization import _body as validate_test_instrument, _TEST_PAN

TEST_AMOUNT_MINOR=100


@dataclass(frozen=True)
class TestDebitEvidence:
    outcome: str
    http_status: int | None = None
    provider_code: str | None = None
    payment_verified: bool = False
    provider_certified: bool = False
    retry_authorized: bool = False
    posting_enabled: bool = False
    live_enabled: bool = False
    request_sha256: str | None = field(default=None,repr=False)
    gateway_evidence: dict | None = field(default=None, repr=False)


def prepare(config, *, expiry,today,reference,trace):
    # Reuse the fixed test instrument and bounded expiry validation, not its
    # Enquiry wire request. The Debit has its own documented envelope.
    validate_test_instrument(config,expiry=expiry,today=today)
    if (type(config) is not IVeriTestConfig or config.live_enabled is not False
            or config.portal!=NEDBANK_PORTAL
            or not isinstance(reference,str) or not re.fullmatch(r"cert-debit-[0-9a-f]{32}",reference)
            or not isinstance(trace,str) or not re.fullmatch(r"cert-trace-[0-9a-f]{32}",trace)):
        raise ValueError("Fixed certification test identity required")
    body=test_envelope(config.certificate_id,config.test_application_id,"Debit",{})
    body["Transaction"].update({"MerchantReference":reference,"MerchantTrace":trace,
        "Currency":"LSL","Amount":str(TEST_AMOUNT_MINOR),"ExpiryDate":expiry,"PAN":_TEST_PAN})
    return json.dumps(body,separators=(",",":")).encode("ascii")


def _exchange(client, config, *, expiry,today,reference,trace):
    body=prepare(config,expiry=expiry,today=today,reference=reference,trace=trace)
    return _send(client, body, trace)


def _send(client, body, trace):
    status=None
    try:
        with client.stream("POST",NEDBANK_PORTAL+TRANSACTION_PATH,content=body,
                headers={"Content-Type":"application/json","Accept":"application/json","Accept-Encoding":"identity"}) as response:
            status=response.status_code
            if status!=200:
                return TestDebitEvidence("http_review_required",status)
            if response.headers.get("content-encoding","identity").lower()!="identity":
                return TestDebitEvidence("response_review_required",status)
            data=bytearray()
            for chunk in response.iter_raw():
                if len(data)+len(chunk)>MAX_RESPONSE:
                    return TestDebitEvidence("response_review_required",status)
                data.extend(chunk)
        response=json.loads(data,object_pairs_hook=_unique_pairs)
        projection={"request":project_gateway_result(json.loads(body)), "response":project_gateway_result(response)}
        if isinstance(response, dict):
            projection["diagnostic"] = debit_diagnostics(
                response.get("Transaction"), trace=trace, amount=str(TEST_AMOUNT_MINOR), currency="LSL")
        evidence=classify_debit(json.loads(body),response)
        if evidence.outcome=="reported_approved":
            return TestDebitEvidence("reported_test_approval",status,evidence.result_code,
                request_sha256=hashlib.sha256(str(UUID(evidence.request_id)).encode("ascii")).hexdigest(), gateway_evidence=projection)
        if evidence.outcome=="review_required":
            return TestDebitEvidence("review_required",status,evidence.result_code,gateway_evidence=projection)
        return TestDebitEvidence("response_review_required",status,gateway_evidence=projection)
    except (httpx.HTTPError,httpx.StreamError):
        return TestDebitEvidence("transport_unavailable",status)
    except (ValueError,KeyError,TypeError,AttributeError,OverflowError,RecursionError):
        return TestDebitEvidence("response_review_required",status)


def execute_confirmed_test(config, *, expiry,today,reference,trace,
                           confirm_test_application,confirm_legacy_authentication,
                           confirm_test_instrument,confirm_lsl_test_debit):
    if (settings.IVERI_SANDBOX_DEBIT_TEST_ENABLED is not True
            or confirm_test_application is not True or confirm_legacy_authentication is not True
            or confirm_test_instrument is not True or confirm_lsl_test_debit is not True):
        raise ValueError("Acquirer-confirmed certification test and explicit server opt-in required")
    prepare(config,expiry=expiry,today=today,reference=reference,trace=trace)
    with _client() as client:
        return _exchange(client,config,expiry=expiry,today=today,reference=reference,trace=trace)


def require_test_id(config):
    """The operator pins the acquirer-issued Test Application ID independently."""
    if (type(config) is not IVeriTestConfig or config.live_enabled is not False
            or config.portal != NEDBANK_PORTAL
            or UUID(config.test_application_id) != UUID(settings.IVERI_SANDBOX_TEST_APPLICATION_ID)):
        raise ValueError("Unapproved test application")


def prepare_token_debit(config, token, *, today, reference, trace):
    from decimal import Decimal
    from .cards import build_tokenized_cit, CardToken
    from .tokenization import _TEST_MASK
    require_test_id(config)
    if type(token) is not CardToken or token.masked_pan != _TEST_MASK:
        raise ValueError("Only the retained simulator fixture is eligible")
    # Reuse fixed expiry, reference, trace and environment validation.
    prepare(config, expiry=token.expiry, today=today, reference=reference, trace=trace)
    packet = build_tokenized_cit(config, token, amount=Decimal("1.00"), currency="LSL",
                                 reference=reference, trace=trace)
    return json.dumps(packet, separators=(",", ":")).encode("ascii")


def execute_token_debit(config, token, *, today, reference, trace, confirmed):
    if (settings.IVERI_SANDBOX_DEBIT_TEST_ENABLED is not True
            or settings.IVERI_SANDBOX_TOKEN_DEBIT_ENABLED is not True
            or settings.IVERI_SANDBOX_TOKENIZATION_ENABLED is not True
            or confirmed is not True):
        raise ValueError("Non-3DS simulator debit disabled")
    body = prepare_token_debit(config, token, today=today, reference=reference, trace=trace)
    with _client() as client:
        return _send(client, body, trace)
