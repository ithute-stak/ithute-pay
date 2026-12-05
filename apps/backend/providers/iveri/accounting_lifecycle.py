"""Synthetic direct-settlement accounting replay. No database or network access.

Acquirer settles principal directly with the merchant; IthutePay's only
hypothetical accounting entries are separately billed commission and
synthetic fee remittances. Refund principal and provider charges stay outside
the gateway ledger. A void fixture explicitly assumes waiver of the original
commission before fee remittance; this is not an approved commercial term.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import re

from .accounting import preview_collection
from .pricing import IVeriPricingPolicy, quote

MAX_MINOR=9999999999
MAX_EVENTS=1000
ACCOUNTS=("gateway_fee_receivable","gateway_fee_revenue","synthetic_fee_cash")


@dataclass(frozen=True)
class Event:
    event_id: str
    kind: str
    collection_id: str
    amount_minor: int
    provider_cost_minor: int=0
    confirm_synthetic: bool=True


def replay(events, *, policy=IVeriPricingPolicy()):
    """Deterministic all-or-nothing replay of synthetic events in given order.

    Exact duplicate event IDs are idempotent; changed terms reject the entire
    replay. Fee remittance and void are deliberately limited to their original
    collection scope. No generic JournalEntry or real account IDs are accepted.
    """
    if type(events) is not tuple or not 1<=len(events)<=MAX_EVENTS or type(policy) is not IVeriPricingPolicy:
        raise ValueError("Bounded synthetic event sequence required")
    seen={}
    states={}
    journals=[]
    totals={account:{"debit_minor":0,"credit_minor":0} for account in ACCOUNTS}
    def journal(e,lines):
        clean=[{"account":account,"debit_minor":d,"credit_minor":c}
            for account,d,c in lines if d or c]
        if not clean:
            return
        if (any(x["account"] not in ACCOUNTS or min(x["debit_minor"],x["credit_minor"])<0
                or bool(x["debit_minor"])==bool(x["credit_minor"]) for x in clean)
                or sum(x["debit_minor"] for x in clean)!=sum(x["credit_minor"] for x in clean)):
            raise ValueError("Unbalanced synthetic journal")
        for line in clean:
            for side in ("debit_minor","credit_minor"):
                totals[line["account"]][side]+=line[side]
        journals.append({"reference":"iveri:synthetic:"+e.event_id,"event_id":e.event_id,
            "collection_id":e.collection_id,"kind":e.kind,"lines":clean})
    def accrual(e,fee):
        journal(e,[("gateway_fee_receivable",fee,0),("gateway_fee_revenue",0,fee)])
    for e in events:
        if (type(e) is not Event or e.confirm_synthetic is not True
                or not isinstance(e.event_id,str) or not re.fullmatch(r"synthetic-[a-z0-9-]{1,48}",e.event_id)
                or not isinstance(e.collection_id,str) or not re.fullmatch(r"synthetic-[a-z0-9-]{1,48}",e.collection_id)
                or e.kind not in ("collection","refund","fee_receipt","void_with_fee_waiver")
                or type(e.amount_minor) is not int or not 0<e.amount_minor<=MAX_MINOR
                or type(e.provider_cost_minor) is not int or not 0<=e.provider_cost_minor<=MAX_MINOR):
            raise ValueError("Invalid synthetic accounting event")
        if e.event_id in seen:
            if seen[e.event_id]!=e:
                raise ValueError("Conflicting duplicate accounting event")
            continue
        seen[e.event_id]=e
        if e.kind=="collection":
            if e.collection_id in states:
                raise ValueError("Collection already recorded")
            # Existing pricing and direct-settlement journal contract, with
            # explicit fixture policy rather than any real merchant agreement.
            from .commercial import CommercialQuote
            now=datetime(2026,1,1,tzinfo=timezone.utc)
            fees=quote("card_collection",Decimal(e.amount_minor)/100,Decimal(e.provider_cost_minor)/100,policy=policy)
            priced=CommercialQuote("synthetic-merchant",None,None,now,fees,policy)
            preview=preview_collection(priced,merchant_id="synthetic-merchant",
                source_id=e.collection_id,mode="provider_direct")
            fee=int(fees.commission*100)
            states[e.collection_id]={"gross_minor":e.amount_minor,"provider_cost_minor":e.provider_cost_minor,
                "refund_minor":0,"refund_provider_cost_minor":0,"original_commission_minor":fee,
                "fee_accrued_minor":fee,"fee_received_minor":0,"voided":False}
            journal(e,[(l.account,int(l.debit*100),int(l.credit*100)) for l in preview.lines])
            continue
        s=states.get(e.collection_id)
        if s is None or s["voided"]:
            raise ValueError("Active original collection required")
        if e.kind=="refund":
            if e.amount_minor>s["gross_minor"]-s["refund_minor"]:
                raise ValueError("Refund exceeds remaining principal")
            fees=quote("refund",Decimal(e.amount_minor)/100,Decimal(e.provider_cost_minor)/100,policy=policy)
            fee=int(fees.commission*100)
            s["refund_minor"]+=e.amount_minor
            s["refund_provider_cost_minor"]+=e.provider_cost_minor
            s["fee_accrued_minor"]+=fee
            accrual(e,fee)
        elif e.kind=="fee_receipt":
            if e.provider_cost_minor or e.amount_minor>s["fee_accrued_minor"]-s["fee_received_minor"]:
                raise ValueError("Receipt exceeds synthetic fee receivable")
            s["fee_received_minor"]+=e.amount_minor
            journal(e,[("synthetic_fee_cash",e.amount_minor,0),("gateway_fee_receivable",0,e.amount_minor)])
        else:
            if (e.provider_cost_minor or e.amount_minor!=s["gross_minor"]
                    or s["refund_minor"] or s["fee_received_minor"]):
                raise ValueError("Full unrefunded, unremitted void fixture required")
            fee=s["original_commission_minor"]
            s["fee_accrued_minor"]-=fee
            s["voided"]=True
            journal(e,[("gateway_fee_revenue",fee,0),("gateway_fee_receivable",0,fee)])
    debit=sum(t["debit_minor"] for t in totals.values())
    credit=sum(t["credit_minor"] for t in totals.values())
    receivable=sum(s["fee_accrued_minor"]-s["fee_received_minor"] for s in states.values())
    revenue=sum(s["fee_accrued_minor"] for s in states.values())
    cash=sum(s["fee_received_minor"] for s in states.values())
    if (debit!=credit or receivable+cash!=revenue
            or totals["gateway_fee_receivable"]["debit_minor"]-totals["gateway_fee_receivable"]["credit_minor"]!=receivable
            or totals["gateway_fee_revenue"]["credit_minor"]-totals["gateway_fee_revenue"]["debit_minor"]!=revenue
            or totals["synthetic_fee_cash"]["debit_minor"]-totals["synthetic_fee_cash"]["credit_minor"]!=cash):
        raise ValueError("Synthetic trial balance mismatch")
    report={"schema_version":1,"source":"offline_accounting_fixture","currency":"LSL",
        "mode":"provider_direct","event_count":len(seen),"journal_count":len(journals),
        "journals":journals,"collections":states,"trial_balance":totals,
        "total_debit_minor":debit,"total_credit_minor":credit,"fee_receivable_minor":receivable,
        "hypothetical_fee_revenue_minor":revenue,"synthetic_fee_cash_minor":cash,
        "actual_recognized_revenue_minor":0,"merchant_balance_effect_minor":0,
        "provider_certified":False,"payment_verified":False,"settlement_verified":False,
        "execution_authorized":False,"posting_enabled":False,"live_enabled":False}
    report["evidence_sha256"]=hashlib.sha256(json.dumps(report,sort_keys=True,separators=(",",":"),allow_nan=False).encode("ascii")).hexdigest()
    return report


def fixed_lifecycle():
    """Repeatable synthetic certification rehearsal; no external input."""
    return replay((
        Event("synthetic-collection-1","collection","synthetic-payment-1",200000,3000),
        Event("synthetic-refund-1","refund","synthetic-payment-1",50000,100),
        Event("synthetic-fee-receipt-1","fee_receipt","synthetic-payment-1",1000),
        Event("synthetic-collection-2","collection","synthetic-payment-2",10000,100),
        Event("synthetic-void-2","void_with_fee_waiver","synthetic-payment-2",10000),
    ))
