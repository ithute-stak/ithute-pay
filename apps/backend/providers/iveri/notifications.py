"""Offline OOB notification inspection; no callback endpoint or financial authority."""
import base64
import hashlib
import json
import re
from dataclasses import dataclass, field
from decimal import Decimal
from uuid import UUID
from xml.etree import ElementTree as ET

from .cards import minor_units

MAX_BODY = 131072


@dataclass(frozen=True)
class ExpectedNotification:
    application_id: str = field(repr=False)
    reference: str
    trace: str
    amount: Decimal
    currency: str = "LSL"


@dataclass(frozen=True)
class NotificationEvidence:
    outcome: str
    identity: str | None = field(default=None, repr=False)
    fingerprint: str | None = field(default=None, repr=False)
    posting_enabled: bool = False


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def _scalar(node, name):
    children = node.findall(name)
    if len(children) != 1 or len(children[0]) or children[0].text is None:
        raise ValueError("Missing or ambiguous field")
    return children[0].text


def inspect_notification(body: bytes, expected: ExpectedNotification) -> NotificationEvidence:
    """Return unverified evidence only, even when all correlation fields match."""
    try:
        if not isinstance(body, bytes) or not 0 < len(body) <= MAX_BODY:
            raise ValueError("Invalid body size")
        data = json.loads(body.decode("utf-8"), object_pairs_hook=_unique_pairs)
        xml = base64.b64decode(data["Response"], validate=True)
        # ASCII-only documented sample; reject DTD, entities and other declarations.
        decoded = xml.decode("ascii")
        if "<!" in decoded or "<?" in decoded:
            raise ValueError("XML declarations prohibited in rehearsal")
        root = ET.fromstring(decoded)
        if root.tag != "V_XML" or root.get("Version") != "2.0" or root.get("Direction") != "Response":
            raise ValueError("Unexpected envelope")
        if len(root) != 1 or root[0].tag != "Transaction":
            raise ValueError("Ambiguous transaction")
        tx = root[0]
        if (tx.get("Mode") != "Test" or tx.get("Command") != "Debit"
                or UUID(tx.attrib["ApplicationID"]) != UUID(expected.application_id)
                or _scalar(tx, "MerchantReference") != expected.reference
                or _scalar(tx, "MerchantTrace") != expected.trace
                or _scalar(tx, "Currency") != expected.currency
                or _scalar(tx, "Amount") != minor_units(expected.amount)):
            return NotificationEvidence("correlation_mismatch")
        results = tx.findall("Result")
        if len(results) != 1:
            raise ValueError("Ambiguous result")
        status, code = results[0].get("Status"), results[0].get("Code")
        if status not in {"-1", "0", "1"} or not re.fullmatch(r"[0-9]{1,3}", code or ""):
            raise ValueError("Invalid result")
        request_id = UUID(tx.attrib["RequestID"])
        if not request_id.int:
            raise ValueError("Invalid request identity")
        identity = str(UUID(expected.application_id)) + ":" + str(request_id)
        fingerprint = hashlib.sha256(json.dumps([
            identity, expected.reference, expected.trace, minor_units(expected.amount),
            expected.currency, status, code], separators=(",", ":")).encode()).hexdigest()
        return NotificationEvidence("unverified_success" if status == code == "0"
                                    else "unverified_review", identity, fingerprint)
    except (ValueError, TypeError, KeyError, AttributeError, ET.ParseError):
        return NotificationEvidence("invalid")


def compare_notification(previous: NotificationEvidence, current: NotificationEvidence) -> str:
    """In-memory classification only; durable deduplication remains required."""
    if not previous.identity or not current.identity or not previous.fingerprint or not current.fingerprint:
        return "invalid"
    if previous.identity != current.identity:
        return "distinct"
    return "duplicate" if previous.fingerprint == current.fingerprint else "conflict"
