"""Fixed simulator enrollment only. Browser returns are untrusted observations."""
from datetime import date
from urllib.parse import parse_qsl
from uuid import UUID

from .three_ds import Enrollment, ENROLLMENT_PATH, inspect_untrusted_result
from .sandbox_debit_test import require_test_id

RETURN_URL = "https://api.pay.ithute.co.ls/iveri-test/3ds-return"
# iVeri Test Phase, Visa test instruments. No caller-supplied PAN or return URL.
CARDS = {
    "bankserv": {"frictionless": "4070426536557386", "failure": "4069421358347845",
                 "challenge": "4070427646039018"},
    "cybersource": {"frictionless": "4456530000001005", "failure": "4456530000001013",
                    "challenge": "4456530000001096"},
}


def start(config, *, mpi, scenario, audit_id, today):
    require_test_id(config)
    if type(today) is not date or scenario not in CARDS.get(mpi, {}):
        raise ValueError("Unknown simulator configuration")
    fields = {
        "ApplicationID": "{" + str(UUID(config.test_application_id)).upper() + "}",
        "MerchantReference": "lab3ds-" + UUID(str(audit_id)).hex,
        "Currency": "LSL", "Amount": "100", "ReturnUrl": RETURN_URL,
        "PAN": CARDS[mpi][scenario], "ExpiryDate": "01" + str(today.year + 3),
    }
    return Enrollment(config.portal + ENROLLMENT_PATH, fields)


def parse_return(body):
    pairs = parse_qsl(body.decode("utf-8"), keep_blank_values=True, strict_parsing=True,
                      errors="strict", max_num_fields=64)
    if len({name.casefold() for name, _ in pairs}) != len(pairs):
        raise ValueError("Ambiguous form")
    result = dict(pairs)
    ref = result["MerchantReference"]
    audit_id = str(UUID(ref.removeprefix("lab3ds-")))
    if ref != "lab3ds-" + UUID(audit_id).hex:
        raise ValueError("Unknown reference")
    return audit_id, result


def observe(enrollment, result):
    shape = inspect_untrusted_result(enrollment, result)
    if shape.outcome in {"invalid", "mismatch"}:
        raise ValueError("Invalid or mismatched response")
    return {"outcome": shape.outcome, "jwt_present": bool(result.get("JWT")),
            "authentication_verified": False, "debit_authorized": False}
