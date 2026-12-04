"""Offline normalized reconciliation; not a native iVeri report parser."""
from dataclasses import dataclass
from decimal import Decimal
from collections import Counter
import re

from .pricing import _money


@dataclass(frozen=True)
class CollectionRow:
    merchant_id: str
    acquirer: str
    merchant_usn: str
    cycle: str
    recon_reference: str
    gross: Decimal
    provider_cost: Decimal
    currency: str = "LSL"

    def __post_init__(self):
        if not self.merchant_id or not self.acquirer:
            raise ValueError("Missing merchant or acquiring scope")
        for value, pattern in ((self.merchant_usn, r"[0-9]{5,20}"),
                               (self.cycle, r"[0-9]{5,8}"),
                               (self.recon_reference, r"[0-9]{8}")):
            if not re.fullmatch(pattern, value):
                raise ValueError("Invalid reconciliation identity")
        if self.currency != "LSL" or _money(self.gross) <= 0:
            raise ValueError("Invalid collection currency or principal")
        if _money(self.provider_cost) > self.gross:
            raise ValueError("Provider cost exceeds collection")

    @property
    def key(self):
        return self.acquirer, self.merchant_usn, self.cycle, self.recon_reference


@dataclass(frozen=True)
class Finding:
    key: tuple[str, str, str, str]
    status: str
    expected: Decimal | None
    reported: Decimal | None


@dataclass(frozen=True)
class ReconciliationPreview:
    findings: tuple[Finding, ...]
    expected_net: Decimal
    reported_net: Decimal
    difference: Decimal
    posting_enabled: bool = False


def reconcile(*, merchant_id: str, acquirer: str, merchant_usn: str, cycle: str,
              expected: tuple[CollectionRow, ...],
              reported: tuple[CollectionRow, ...]) -> ReconciliationPreview:
    """Compare one merchant/acquirer/cycle; never mark a transaction paid."""
    scope = (merchant_id, acquirer, merchant_usn, cycle)
    if not merchant_id or not acquirer:
        raise ValueError("Missing scope")
    for row in (*expected, *reported):
        if (row.merchant_id, row.acquirer, row.merchant_usn, row.cycle) != scope:
            raise ValueError("Cross-scope reconciliation rejected")
    counts_e, counts_r = Counter(r.key for r in expected), Counter(r.key for r in reported)
    e, r = {x.key: x for x in expected}, {x.key: x for x in reported}
    findings = []
    for key in sorted(e.keys() | r.keys()):
        a, b = e.get(key), r.get(key)
        if counts_e[key] > 1 or counts_r[key] > 1:
            status = "duplicate_identity"
        elif a is None:
            status = "unexpected_provider_payment"
        elif b is None:
            status = "missing_provider_payment"
        elif a.gross != b.gross:
            status = "principal_mismatch"
        elif a.provider_cost != b.provider_cost:
            status = "provider_fee_mismatch"
        else:
            status = "matched_fixture"
        findings.append(Finding(key, status, a.gross if a and counts_e[key] == 1 else None,
                                b.gross if b and counts_r[key] == 1 else None))
    # Do not publish misleading aggregate balances if identities are ambiguous.
    if any(f.status == "duplicate_identity" for f in findings):
        raise ValueError("Duplicate reconciliation identities require quarantine")
    total_e = sum((x.gross - x.provider_cost for x in expected), Decimal("0.00"))
    total_r = sum((x.gross - x.provider_cost for x in reported), Decimal("0.00"))
    return ReconciliationPreview(tuple(findings), total_e, total_r, total_r - total_e)
