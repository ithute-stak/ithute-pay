"""Offline digest preparation; header encoding and timestamp carriage require certification."""
from dataclasses import dataclass, field
from datetime import datetime
import json
import re
from uuid import UUID

from .config import IVeriTestConfig
from .contracts import TRANSACTION_PATH, digest_token


@dataclass(frozen=True)
class DigestCredentials:
    config: IVeriTestConfig = field(repr=False)
    secret: str = field(repr=False)

    def __post_init__(self):
        if type(self.config) is not IVeriTestConfig or self.config.live_enabled is not False:
            raise ValueError("Validated test configuration required")
        if not isinstance(self.secret, str) or not 1<=len(self.secret)<=512 or not self.secret.isascii() or not self.secret.strip() or not self.secret.isprintable():
            raise ValueError("Invalid digest credential")


@dataclass(frozen=True)
class PreparedEnquiry:
    endpoint: str
    timestamp: str
    body: bytes = field(repr=False)
    digest: str = field(repr=False)
    dispatch_enabled: bool = False


def prepare_signed_enquiry(credentials: DigestCredentials, *, reference: str,
                           now: datetime) -> PreparedEnquiry:
    """Sign exact serialized bytes; no actual authentication headers or network I/O."""
    if now.utcoffset() is None or now.timestamp() < 0:
        raise ValueError("Timezone-aware nonnegative Unix timestamp required")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", reference):
        raise ValueError("Invalid reference")
    cfg = credentials.config
    def guid(value):
        return "{" + str(UUID(value)).upper() + "}"
    body = json.dumps({"Version": "2.0", "CertificateID": guid(cfg.certificate_id),
        "ProductType": "Enterprise", "ProductVersion": "WebAPI", "Direction": "Request",
        "Enquiry": {"ApplicationID": guid(cfg.test_application_id), "Command": "TransactionStatus",
                    "Mode": "Test", "OriginalMerchantReference": reference}},
        separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    stamp = str(int(now.timestamp()))
    # Path-only resource and empty URL query are rehearsal assumptions.
    digest = digest_token(credentials.secret, stamp, TRANSACTION_PATH, "", body)
    return PreparedEnquiry(cfg.portal + TRANSACTION_PATH, stamp, body, digest)
