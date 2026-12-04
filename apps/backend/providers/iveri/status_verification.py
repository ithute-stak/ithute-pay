"""Strict offline status enquiry rehearsal. No certified authentication or dispatch."""
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
import json
import re
from uuid import UUID
import httpx

from .authentication import DigestCredentials, prepare_signed_enquiry
from .cards import minor_units
from .outbound_guard import validate_test_enquiry

MAX_RESPONSE = 131072


@dataclass(frozen=True)
class StatusEvidence:
    outcome: str
    code: str | None = None
    request_id: str | None = field(default=None, repr=False)
    posting_enabled: bool = False


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate response field")
        result[key] = value
    return result


def rehearse_status(credentials: DigestCredentials, *, reference: str, trace: str,
                    amount: Decimal, now: datetime, transport: httpx.MockTransport,
                    expected_request_id: str | None = None) -> StatusEvidence:
    if not isinstance(transport, httpx.MockTransport):
        raise ValueError("Only offline transport is permitted")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", trace):
        raise ValueError("Invalid trace")
    units = minor_units(amount)
    app = UUID(credentials.config.test_application_id)
    expected = UUID(expected_request_id) if expected_request_id is not None else None
    if expected is not None and not expected.int:
        raise ValueError("Invalid expected request identity")
    prepared = prepare_signed_enquiry(credentials, reference=reference, now=now)
    validate_test_enquiry(credentials, prepared, reference=reference, now=now)
    try:
        with httpx.Client(transport=transport, timeout=httpx.Timeout(5),
                          follow_redirects=False, trust_env=False) as client:
            # No invented authentication headers. Exact signed bytes are rehearsed
            # with MockTransport; digest header formatting awaits certification.
            with client.stream("POST", prepared.endpoint, content=prepared.body,
                               headers={"Content-Type":"application/json","Accept":"application/json","Accept-Encoding":"identity"}) as response:
                if (response.status_code != 200
                        or response.headers.get("content-encoding","identity").lower()!="identity"):
                    return StatusEvidence("unknown")
                buffer = bytearray()
                for chunk in response.iter_bytes():
                    if len(buffer) + len(chunk) > MAX_RESPONSE:
                        return StatusEvidence("unknown")
                    buffer.extend(chunk)
        data = json.loads(buffer.decode("utf-8"), object_pairs_hook=_unique)
        enquiry = data["Enquiry"]
        tx = enquiry["TransactionStatus"]
        if (data["Version"] != "2.0" or data["Direction"] != "Response"
                or enquiry["Command"] != "TransactionStatus" or enquiry["Mode"].lower() != "test"
                or UUID(enquiry["ApplicationID"]) != app
                or enquiry["OriginalMerchantReference"] != reference
                or UUID(tx["ApplicationID"]) != app or tx["Command"] != "Debit"
                or tx["MerchantReference"] != reference or tx["MerchantTrace"] != trace
                or tx["Amount"] != units or tx["Currency"] != "LSL"
                or ("Mode" in tx and tx["Mode"].lower() != "test")):
            return StatusEvidence("correlation_mismatch")
        request_id = UUID(tx["RequestID"])
        if not request_id.int or (expected is not None and request_id != expected):
            return StatusEvidence("correlation_mismatch")
        result = tx["Result"]
        code, status = result["Code"], result["Status"]
        if not isinstance(code, str) or not re.fullmatch(r"[0-9]{1,3}", code) or status not in ("-1","0","1"):
            return StatusEvidence("unknown")
        return StatusEvidence("unverified_reported_approval" if status == code == "0"
                              else "review_required", code, str(request_id))
    except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return StatusEvidence("unknown")
