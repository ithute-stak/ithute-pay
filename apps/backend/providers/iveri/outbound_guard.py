"""Outbound enquiry guard; no authorization for network dispatch."""
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import hmac
import re
from .authentication import DigestCredentials, PreparedEnquiry, prepare_signed_enquiry
from .contracts import NEDBANK_PORTAL, TRANSACTION_PATH

MAX_AGE_SECONDS = 60
MAX_FUTURE_SECONDS = 5


@dataclass(frozen=True)
class GuardResult:
    body_fingerprint: str
    dispatch_enabled: bool = False


def validate_test_enquiry(credentials: DigestCredentials, prepared: PreparedEnquiry,
                          *, reference: str, now: datetime) -> GuardResult:
    """Require canonical exact bytes, scope and freshness, never a money command."""
    if (type(prepared) is not PreparedEnquiry or prepared.dispatch_enabled is not False
            or prepared.endpoint != NEDBANK_PORTAL + TRANSACTION_PATH
            or now.utcoffset() is None or not isinstance(prepared.timestamp,str)
            or not re.fullmatch(r"[0-9]{1,12}",prepared.timestamp)
            or not isinstance(prepared.body,bytes) or len(prepared.body)>4096
            or not isinstance(prepared.digest,str) or not re.fullmatch(r"[0-9a-f]{64}",prepared.digest)):
        raise ValueError("Invalid outbound enquiry")
    stamp = int(prepared.timestamp)
    age = now.timestamp()-stamp
    if not -MAX_FUTURE_SECONDS <= age <= MAX_AGE_SECONDS:
        raise ValueError("Enquiry timestamp outside local freshness window")
    try:
        expected = prepare_signed_enquiry(credentials,reference=reference,
            now=datetime.fromtimestamp(stamp,tz=timezone.utc))
    except (ValueError,OverflowError,OSError):
        raise ValueError("Invalid enquiry timestamp or reference") from None
    if (prepared.timestamp != expected.timestamp
            or not hmac.compare_digest(prepared.body,expected.body)
            or not hmac.compare_digest(prepared.digest,expected.digest)):
        raise ValueError("Enquiry integrity or scope mismatch")
    return GuardResult(hashlib.sha256(prepared.body).hexdigest())
