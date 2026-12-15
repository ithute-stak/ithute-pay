"""Operator-only connectivity checks. Never imported by payment dispatch routes.

Legacy authentication is opt-in, never a fallback from digest authentication.
The operator must independently verify the test ApplicationID with the acquirer.
"""
from dataclasses import dataclass, field
import json
import re
from uuid import UUID
import httpx
from .config import IVeriTestConfig
from .lab_evidence import project_gateway_result
from .contracts import NEDBANK_PORTAL, TRANSACTION_PATH

MAX_RESPONSE=65536


@dataclass(frozen=True)
class ProbeResult:
    outcome: str
    http_status: int | None = None
    provider_code: str | None = None
    execution_authorized: bool = False
    posting_enabled: bool = False
    gateway_evidence: dict | None = field(default=None, repr=False)


def _client():
    return httpx.Client(trust_env=False,follow_redirects=False,verify=True,
                        timeout=httpx.Timeout(10.0,connect=5.0),http2=False)


def tls_probe():
    """HEAD only: any verified HTTPS response demonstrates transport reachability."""
    try:
        with _client() as client:
            with client.stream("HEAD",NEDBANK_PORTAL+TRANSACTION_PATH) as response:
                return ProbeResult("https_reachable",response.status_code)
    except httpx.HTTPError:
        return ProbeResult("transport_unavailable")


def _unique_pairs(pairs):
    result={}
    for key,value in pairs:
        if key in result:
            raise ValueError("Duplicate response key")
        result[key]=value
    return result


def prepare_legacy_test_enquiry(config, reference):
    """Prepare the existing legacy enquiry shape without transmitting it."""
    if type(config) is not IVeriTestConfig or config.live_enabled is not False or config.portal!=NEDBANK_PORTAL:
        raise ValueError("Test configuration required")
    if not isinstance(reference,str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}",reference):
        raise ValueError("Invalid test reference")
    def guid(value):
        return "{"+str(UUID(value)).upper()+"}"
    body={"Version":"2.0","CertificateID":guid(config.certificate_id),
          "ProductType":"Enterprise","Direction":"Request","Enquiry":{
          "ApplicationID":guid(config.test_application_id),"Command":"TransactionStatus",
          "Mode":"Test","OriginalMerchantReference":reference}}
    return json.dumps(body,separators=(",",":")).encode("ascii")


def _read_enquiry(client, config, reference):
    body=prepare_legacy_test_enquiry(config,reference)
    try:
        with client.stream("POST",NEDBANK_PORTAL+TRANSACTION_PATH,
                content=body,
                headers={"Content-Type":"application/json","Accept":"application/json","Accept-Encoding":"identity"}) as response:
            status=response.status_code
            if status!=200:
                return ProbeResult("http_review_required",status)
            if response.headers.get("content-encoding","identity").lower()!="identity":
                return ProbeResult("response_review_required",status)
            data=bytearray()
            for chunk in response.iter_raw():
                if len(data)+len(chunk)>MAX_RESPONSE:
                    return ProbeResult("response_review_required",status)
                data.extend(chunk)
        payload=json.loads(data,object_pairs_hook=_unique_pairs)
        projection={"request":project_gateway_result(json.loads(body)), "response":project_gateway_result(payload)}
        if not isinstance(payload,dict) or "Enquiry" not in payload:
            return ProbeResult("response_review_required",status,gateway_evidence=projection)
        enquiry=payload["Enquiry"]
        if (payload["Version"]!="2.0" or payload["Direction"]!="Response"
                or enquiry["Command"]!="TransactionStatus" or enquiry["Mode"].lower()!="test"
                or UUID(enquiry["ApplicationID"])!=UUID(config.test_application_id)
                or enquiry["OriginalMerchantReference"]!=reference):
            return ProbeResult("response_review_required",status)
        transaction=enquiry["TransactionStatus"]
        if (transaction["MerchantReference"]!=reference
                or UUID(transaction["ApplicationID"])!=UUID(config.test_application_id)
                or ("Mode" in transaction and transaction["Mode"].lower()!="test")):
            return ProbeResult("response_review_required",status)
        code=transaction["Result"]["Code"]
        if not isinstance(code,str) or not re.fullmatch(r"[0-9]{1,4}",code):
            return ProbeResult("response_review_required",status)
        # A correlated response is connectivity evidence, never proof of payment.
        return ProbeResult("correlated_test_response",status,code,gateway_evidence=projection)
    except httpx.HTTPError:
        return ProbeResult("transport_unavailable")
    except (ValueError,KeyError,TypeError,AttributeError,OverflowError,RecursionError):
        return ProbeResult("response_review_required")


def legacy_test_enquiry(config, *, reference, operator_confirmed_test, legacy_confirmed):
    if operator_confirmed_test is not True or legacy_confirmed is not True:
        raise ValueError("Acquirer-confirmed test application and legacy authentication required")
    with _client() as client:
        return _read_enquiry(client,config,reference)
