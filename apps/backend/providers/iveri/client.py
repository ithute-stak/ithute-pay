"""Offline REST enquiry transport. No real network transport or payment dispatch."""
import json
import re
from dataclasses import dataclass
from uuid import UUID

import httpx

from .config import IVeriTestConfig
from .contracts import TRANSACTION_PATH, MAX_RESPONSE, decode_response


@dataclass(frozen=True)
class EnquiryEvidence:
    outcome: str
    result_code: str | None = None


class IVeriOfflineClient:
    def __init__(self, config: IVeriTestConfig, transport: httpx.MockTransport):
        if not isinstance(transport, httpx.MockTransport):
            raise ValueError("Only offline mock transport is allowed")
        self._config = config
        self._transport = transport

    def query_by_reference(self, reference: str) -> EnquiryEvidence:
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", reference):
            raise ValueError("Invalid merchant reference")
        config = self._config
        application = "{" + str(UUID(config.test_application_id)).upper() + "}"
        request = {
            "Version": "2.0",
            "CertificateID": "{" + str(UUID(config.certificate_id)).upper() + "}",
            "ProductType": "Enterprise",
            "Direction": "Request",
            "Enquiry": {"ApplicationID": application, "Command": "TransactionStatus",
                        "Mode": "TEST", "OriginalMerchantReference": reference},
        }
        try:
            with httpx.Client(transport=self._transport, trust_env=False,
                              follow_redirects=False, timeout=10) as client:
                with client.stream("POST", config.portal + TRANSACTION_PATH,
                    content=json.dumps(request, separators=(",", ":")).encode(),
                    headers={"Content-Type": "application/json", "Accept-Encoding": "identity"}) as response:
                    if (response.status_code != 200
                            or response.headers.get("content-encoding", "identity").lower() != "identity"):
                        return EnquiryEvidence("unknown")
                    raw = bytearray()
                    for chunk in response.iter_bytes():
                        if len(raw) + len(chunk) > MAX_RESPONSE:
                            return EnquiryEvidence("unknown")
                        raw.extend(chunk)
            body = decode_response(raw, operation="Enquiry")
            if body["Version"] != "2.0" or body["Direction"] != "Response":
                return EnquiryEvidence("unknown")
            enquiry = body["Enquiry"]
            transaction = enquiry["TransactionStatus"]
            if (enquiry["OriginalMerchantReference"] != reference
                    or UUID(enquiry["ApplicationID"]) != UUID(application)
                    or enquiry["Command"] != "TransactionStatus"
                    or enquiry["Mode"].lower() != "test"
                    or transaction["MerchantReference"] != reference
                    or UUID(transaction["ApplicationID"]) != UUID(application)):
                return EnquiryEvidence("unknown")
            result = transaction["Result"]
            code = result["Code"]
            if (not isinstance(code, str) or not re.fullmatch(r"[0-9]{1,4}", code)
                    or result["Status"] not in ("-1", "0", "1")):
                return EnquiryEvidence("unknown")
            # Evidence only; no authorization to post or settle a transaction.
            outcome = "reported_approved" if result["Status"] == "0" and code == "0" else "review_required"
            return EnquiryEvidence(outcome, code)
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            return EnquiryEvidence("unknown")
