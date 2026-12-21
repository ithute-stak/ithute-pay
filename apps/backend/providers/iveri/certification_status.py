"""Read-only status observation for a fixed synthetic certification Debit.

Uses the existing legacy TransactionStatus enquiry contract. A correlated
response is evidence, not financial verification, settlement or authority to
submit another Debit. The caller must bind the request to a committed attempt.
"""
from dataclasses import dataclass, field
import hashlib
import json
import re
from uuid import UUID

import httpx

from database.config.config import settings
from .connectivity_probe import _client, _unique_pairs, MAX_RESPONSE, prepare_legacy_test_enquiry
from .lab_evidence import debit_diagnostics, project_gateway_result
from .contracts import NEDBANK_PORTAL, TRANSACTION_PATH
from .sandbox_debit_test import TEST_AMOUNT_MINOR


@dataclass(frozen=True)
class CertificationStatusEvidence:
    outcome: str
    http_status: int | None = None
    provider_code: str | None = None
    payment_verified: bool = False
    provider_certified: bool = False
    retry_authorized: bool = False
    posting_enabled: bool = False
    gateway_evidence: dict | None = field(default=None, repr=False)


def prepare(config, *, reference,trace,expected_request_sha256=None):
    if (not isinstance(reference,str) or not re.fullmatch(r"cert-debit-[0-9a-f]{32}",reference)
            or not isinstance(trace,str) or not re.fullmatch(r"cert-trace-[0-9a-f]{32}",trace)
            or (expected_request_sha256 is not None and
                (not isinstance(expected_request_sha256,str) or not re.fullmatch(r"[0-9a-f]{64}",expected_request_sha256)))):
        raise ValueError("Exact certification attempt identity required")
    return prepare_legacy_test_enquiry(config,reference)


def _exchange(client, config, *, reference,trace,expected_request_sha256=None):
    body=prepare(config,reference=reference,trace=trace,expected_request_sha256=expected_request_sha256)
    status=None
    try:
        with client.stream("POST",NEDBANK_PORTAL+TRANSACTION_PATH,content=body,
                headers={"Content-Type":"application/json","Accept":"application/json","Accept-Encoding":"identity"}) as response:
            status=response.status_code
            if status!=200:
                return CertificationStatusEvidence("http_review_required",status)
            if response.headers.get("content-encoding","identity").lower()!="identity":
                return CertificationStatusEvidence("response_review_required",status)
            data=bytearray()
            for chunk in response.iter_raw():
                if len(data)+len(chunk)>MAX_RESPONSE:
                    return CertificationStatusEvidence("response_review_required",status)
                data.extend(chunk)
        payload=json.loads(data,object_pairs_hook=_unique_pairs)
        projection={"request":project_gateway_result(json.loads(body)),"response":project_gateway_result(payload)}
        if not isinstance(payload,dict) or 'Enquiry' not in payload:
            return CertificationStatusEvidence('response_review_required',status,gateway_evidence=projection)
        enquiry=payload["Enquiry"]
        tx=enquiry["TransactionStatus"]
        app=UUID(config.test_application_id)
        if (payload["Version"]!="2.0" or payload["Direction"]!="Response"
                or enquiry["Command"]!="TransactionStatus" or enquiry["Mode"].lower()!="test"
                or UUID(enquiry["ApplicationID"])!=app
                or enquiry["OriginalMerchantReference"]!=reference
                or UUID(tx["ApplicationID"])!=app or tx["Command"]!="Debit"
                or tx["MerchantReference"]!=reference
                or ("Mode" in tx and tx["Mode"].lower()!="test")):
            return CertificationStatusEvidence("correlation_mismatch",status)
        diagnostic = debit_diagnostics(tx, trace=trace, amount=str(TEST_AMOUNT_MINOR), currency="LSL")
        if diagnostic["field_mismatches"]:
            return CertificationStatusEvidence("correlation_mismatch", status,
                gateway_evidence={"diagnostic": diagnostic})
        request_id=UUID(tx["RequestID"])
        if not request_id.int or (expected_request_sha256 is not None and
                hashlib.sha256(str(request_id).encode("ascii")).hexdigest()!=expected_request_sha256):
            return CertificationStatusEvidence("correlation_mismatch",status)
        result=tx["Result"]
        code,decision=result["Code"],result["Status"]
        if not isinstance(code,str) or not re.fullmatch(r"[0-9]{1,3}",code) or decision not in ("-1","0","1"):
            return CertificationStatusEvidence("response_review_required",status)
        return CertificationStatusEvidence("reported_test_approval" if decision==code=="0" else "review_required",status,code,gateway_evidence=projection)
    except (httpx.HTTPError,httpx.StreamError):
        return CertificationStatusEvidence("transport_unavailable",status)
    except (ValueError,KeyError,TypeError,AttributeError,OverflowError,RecursionError):
        return CertificationStatusEvidence("response_review_required",status)


def observe_confirmed_test(config, *, reference,trace,expected_request_sha256=None,
                           confirm_test_application,confirm_legacy_authentication,confirm_readonly_only):
    if (settings.IVERI_SANDBOX_READONLY_ENABLED is not True
            or confirm_test_application is not True or confirm_legacy_authentication is not True
            or confirm_readonly_only is not True):
        raise ValueError("Explicit acquirer-approved read-only test and server opt-in required")
    prepare(config,reference=reference,trace=trace,expected_request_sha256=expected_request_sha256)
    with _client() as client:
        return _exchange(client,config,reference=reference,trace=trace,expected_request_sha256=expected_request_sha256)
