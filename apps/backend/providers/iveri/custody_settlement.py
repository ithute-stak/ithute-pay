"""Offline payment facilitator settlement and payout lifecycle.

A matching fixture never authorizes custody, posting, bank transfers or routing.
Amounts are integer minor units; payout rows represent synthetic observations only.
"""
from dataclasses import dataclass
from decimal import Decimal
from datetime import datetime, timezone
import re

from .accounting import preview_collection
from .commercial import price_collection
from .posting_rehearsal import BLOCKERS, _digest
from .settlement_reconciliation import assess_direct_settlement

MAX_MINOR = 9999999999
MAX_PAYOUTS = 1000
CUSTODY_BLOCKER = "approved_payfac_custody_required"


@dataclass(frozen=True)
class PayoutFixture:
    reference: str
    amount_minor: int

    def __post_init__(self):
        if (not isinstance(self.reference, str)
                or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", self.reference)
                or type(self.amount_minor) is not int
                or not 0 < self.amount_minor <= MAX_MINOR):
            raise ValueError("Invalid synthetic payout")


def prepare_custody(*, merchant_id, application_id, acquirer, merchant_usn, cycle,
                    expected, reported, deposits, payouts=()):
    if not isinstance(application_id, str) or not application_id:
        raise ValueError("Application scope required")
    if (type(payouts) is not tuple or len(payouts) > MAX_PAYOUTS
            or any(type(p) is not PayoutFixture for p in payouts)
            or len({p.reference for p in payouts}) != len(payouts)):
        raise ValueError("Duplicate or invalid synthetic payout")
    scope = dict(merchant_id=merchant_id, acquirer=acquirer, merchant_usn=merchant_usn, cycle=cycle)
    comparison = assess_direct_settlement(**scope, expected=expected, reported=reported, deposits=deposits)
    def rows(items):
        return sorted((r.recon_reference, int(r.gross*100), int(r.provider_cost*100)) for r in items)
    evidence = {"scope": {**scope, "application_id": application_id}, "mode":"payfac_custody",
                "expected":rows(expected), "reported":rows(reported),
                "deposits":sorted((d.deposit_reference,int(d.amount*100)) for d in deposits),
                "payouts":sorted((p.reference,p.amount_minor) for p in payouts)}
    result = {"schema_version":1,"source":"offline_custody_fixture","mode":"payfac_custody","currency":"LSL",
              "pricing":"default_card_collection_fixture","outcome":comparison["outcome"],
              "reasons":comparison["reasons"],"status":"blocked","accounting":None,
              "evidence_sha256":_digest(evidence),"blockers":[*BLOCKERS,CUSTODY_BLOCKER],
              "provider_net_minor":int(comparison["reported_provider_net"]*100),
              "bank_total_minor":int(comparison["bank_total"]*100),
              "bank_difference_minor":int(comparison["bank_difference"]*100),
              "bank_authenticated":False,"settlement_verified":False,"posting_enabled":False,
              "execution_authorized":False,"payout_authorized":False,"persisted":False,"live_enabled":False}
    if comparison["outcome"] != "matched_fixture":
        result["blockers"].append("settlement_discrepancy")
        return result
    journals = []
    accounts = {k:{"debit_minor":0,"credit_minor":0} for k in (
        "provider_clearing","merchant_payable","gateway_fee_revenue","synthetic_custody_cash")}
    def journal(kind, reference, lines):
        lines=[{"account":a,"debit_minor":d,"credit_minor":c} for a,d,c in lines if d or c]
        if not lines:
            return
        if (any(a["account"] not in accounts or min(a["debit_minor"],a["credit_minor"])<0
                or (a["debit_minor"] and a["credit_minor"]) for a in lines)
                or sum(a["debit_minor"] for a in lines)!=sum(a["credit_minor"] for a in lines)):
            raise ValueError("Unbalanced synthetic custody journal")
        ref="iveri:custody:"+_digest({"scope":evidence["scope"],"kind":kind,"reference":reference})[:40]
        if any(j["reference"]==ref for j in journals):
            raise ValueError("Duplicate custody journal")
        journals.append({"reference":ref,"kind":kind,"lines":lines})
        for l in lines:
            for k in ("debit_minor","credit_minor"):
                accounts[l["account"]][k]+=l[k]
    fee = payable = gross = cost = 0
    for reference, principal, provider_cost in rows(expected):
        try:
            pricing=price_collection(merchant_id=merchant_id,operation="card_collection",
                amount=Decimal(principal)/100,provider_cost=Decimal(provider_cost)/100,
                as_of=datetime(2026,1,1,tzinfo=timezone.utc))
            preview=preview_collection(pricing,merchant_id=merchant_id,source_id=reference,mode="payfac_custody")
        except ValueError:
            result["blockers"].append("accounting_preview_unavailable")
            return result
        gross+=principal;cost+=provider_cost
        fee+=int(pricing.fees.commission*100);payable+=int(pricing.fees.merchant_net*100)
        journal("collection",reference,[(l.account,int(l.debit*100),int(l.credit*100)) for l in preview.lines])
    net=gross-cost
    if net!=result["bank_total_minor"] or net!=fee+payable:
        raise ValueError("Synthetic custody deposit mismatch")
    paid=sum(p.amount_minor for p in payouts)
    if paid>payable:
        raise ValueError("Synthetic payout exceeds merchant payable")
    for deposit in sorted(deposits,key=lambda d:d.deposit_reference):
        amount=int(deposit.amount*100)
        journal("bank_receipt",deposit.deposit_reference,[("synthetic_custody_cash",amount,0),("provider_clearing",0,amount)])
    for p in sorted(payouts,key=lambda p:p.reference):
        journal("merchant_payout",p.reference,[("merchant_payable",p.amount_minor,0),("synthetic_custody_cash",0,p.amount_minor)])
    total_debit=sum(a["debit_minor"] for a in accounts.values())
    total_credit=sum(a["credit_minor"] for a in accounts.values())
    remaining=payable-paid
    cash=net-paid
    def balance(account):
        a=accounts[account]
        return a["debit_minor"]-a["credit_minor"]
    if (total_debit!=total_credit or balance("provider_clearing")!=0
            or balance("merchant_payable")!=-remaining or balance("gateway_fee_revenue")!=-fee
            or balance("synthetic_custody_cash")!=cash or cash!=remaining+fee):
        raise ValueError("Synthetic custody trial balance mismatch")
    result["status"]="preview_available"
    result["accounting"]={"gross_minor":gross,"provider_cost_minor":cost,"hypothetical_commission_minor":fee,
        "merchant_payable_minor":payable,"synthetic_payout_minor":paid,"outstanding_merchant_payable_minor":remaining,
        "synthetic_custody_cash_minor":cash,"hypothetical_retained_commission_minor":fee,
        "actual_recognized_revenue_minor":0,"merchant_balance_effect_minor":0,"actual_payout_minor":0,
        "journal_count":len(journals),"journals":journals,"trial_balance":accounts,
        "total_debit_minor":total_debit,"total_credit_minor":total_credit}
    return result
