"""Three-way direct-settlement rehearsal, not a native report or bank feed parser."""
from dataclasses import dataclass, field
from decimal import Decimal
import re
from .reconciliation import CollectionRow, reconcile
from .pricing import _money

MAX_ROWS=10000
MAX_AMOUNT=Decimal("99999999.99")


@dataclass(frozen=True)
class BankSettlementFixture:
    merchant_id: str
    acquirer: str
    merchant_usn: str
    cycle: str
    deposit_reference: str=field(repr=False)
    amount: Decimal
    currency: str="LSL"

    def __post_init__(self):
        if (not isinstance(self.deposit_reference,str)
                or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}",self.deposit_reference)
                or self.currency!="LSL" or not isinstance(self.amount,Decimal)
                or not self.amount.is_finite() or not 0<self.amount<=MAX_AMOUNT):
            raise ValueError("Invalid bank settlement fixture")
        _money(self.amount)


def assess_direct_settlement(*, merchant_id, acquirer, merchant_usn, cycle,
                             expected, reported, deposits):
    """One merchant/acquirer/cycle; provider net excludes separately billed commission."""
    if (not isinstance(merchant_id,str) or not merchant_id
            or not isinstance(acquirer,str) or not acquirer
            or not isinstance(merchant_usn,str) or not re.fullmatch(r"[0-9]{5,20}",merchant_usn)
            or not isinstance(cycle,str) or not re.fullmatch(r"[0-9]{5,8}",cycle)):
        raise ValueError("Invalid settlement scope")
    for rows,kind in ((expected,CollectionRow),(reported,CollectionRow),(deposits,BankSettlementFixture)):
        if type(rows) is not tuple or len(rows)>MAX_ROWS or any(type(row) is not kind for row in rows):
            raise ValueError("Invalid settlement fixture collection")
    scope=(merchant_id,acquirer,merchant_usn,cycle)
    references=set()
    for row in deposits:
        if (row.merchant_id,row.acquirer,row.merchant_usn,row.cycle)!=scope:
            raise ValueError("Cross-scope bank settlement rejected")
        if row.deposit_reference in references:
            raise ValueError("Duplicate bank deposit requires quarantine")
        references.add(row.deposit_reference)
    for row in (*expected,*reported):
        if not 0<row.gross<=MAX_AMOUNT:
            raise ValueError("Collection exceeds rehearsal amount bounds")
    comparison=reconcile(merchant_id=merchant_id,acquirer=acquirer,merchant_usn=merchant_usn,
                         cycle=cycle,expected=expected,reported=reported)
    bank_total=sum((row.amount for row in deposits),Decimal("0.00"))
    bank_difference=bank_total-comparison.reported_net
    discrepancies=sum(f.status!="matched_fixture" for f in comparison.findings)
    reasons=[]
    if not expected or not reported:
        reasons.append("missing_collection_evidence")
    if discrepancies:
        reasons.append("transaction_discrepancy")
    if not deposits:
        reasons.append("missing_bank_evidence")
    if bank_difference:
        reasons.append("bank_net_mismatch")
    return {"outcome":"review_required" if reasons else "matched_fixture",
            "reasons":reasons,"transaction_discrepancies":discrepancies,
            "expected_provider_net":comparison.expected_net,"reported_provider_net":comparison.reported_net,
            "bank_total":bank_total,"bank_difference":bank_difference,
            "transaction_net_difference":comparison.difference,"currency":"LSL",
            "commission_billed_separately":True,"source":"offline_fixture",
            "settlement_verified":False,"posting_enabled":False,"execution_authorized":False}
