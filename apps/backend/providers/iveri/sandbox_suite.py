"""Fixed synthetic certification scenarios; no live credentials or network transport."""
from datetime import datetime
from decimal import Decimal
import json
import httpx
from .rehearsal_store import FIXTURE_CREDENTIALS, FIXTURE_TOKEN
from .transaction_rehearsal import rehearse_tokenized_debit
from .contracts import test_envelope
from .response_policy import interpret_debit_fixture
from .refunds import OriginalFixture, plan_refund, plan_authorisation_reversal, plan_void
from .recurring import MandateFixture

SUITE_VERSION=1
AMOUNT=Decimal("20.00")
REQUEST_ID="44444444-4444-4444-8444-444444444444"
REFERENCE="synthetic-suite-reference"
TRACE="synthetic-suite-trace"
CASE_NAMES=("debit_approved","debit_declined","debit_timeout","status_mismatch",
            "authorisation_envelope","refund_plan","excess_refund_block",
            "authorisation_reversal_plan","void_plan","recurring_plan","revoked_mandate_block")


def run_suite(now: datetime):
    if not isinstance(now,datetime) or now.utcoffset() is None:
        raise ValueError("Timezone-aware fixture timestamp required")
    cfg=FIXTURE_CREDENTIALS.config
    results=[]
    def record(name, actual, expected):
        results.append({"scenario":name,"observed":actual,"expected":expected,"passed":actual==expected})
    for scenario, expected in (
        ("debit_approved","consistent_fixture_approval"),
        ("debit_declined","review_required"),
        ("debit_timeout","ambiguous_debit_status_review"),
        ("status_mismatch","review_required"),
    ):
        calls=[]
        decisions=[]
        def debit(request):
            envelope=json.loads(request.content)
            sent=envelope["Transaction"]
            calls.append(sent["Command"])
            if scenario=="debit_timeout":
                decisions.append(interpret_debit_fixture(envelope,None))
                raise httpx.ReadTimeout("synthetic timeout")
            response={**sent,"RequestID":REQUEST_ID,"TransactionIndex":FIXTURE_TOKEN.transaction_index,
                      "Result":{"Status":"-1","Code":"4"} if scenario=="debit_declined" else {"Status":"0","Code":"0"}}
            payload={"Version":"2.0","Direction":"Response","Transaction":response}
            decisions.append(interpret_debit_fixture(envelope,payload))
            return httpx.Response(200,json=payload)
        def status(request):
            sent=json.loads(request.content)["Enquiry"]
            calls.append(sent["Command"])
            response={"ApplicationID":cfg.test_application_id,"Command":"Debit",
                "MerchantReference":REFERENCE,"MerchantTrace":TRACE,
                "Amount":"2000","Currency":"ZAR" if scenario=="status_mismatch" else "LSL",
                "RequestID":REQUEST_ID,"Result":{"Status":"0","Code":"0"}}
            return httpx.Response(200,json={"Version":"2.0","Direction":"Response",
                "Enquiry":{**sent,"TransactionStatus":response}})
        result=rehearse_tokenized_debit(FIXTURE_CREDENTIALS,FIXTURE_TOKEN,amount=AMOUNT,
            reference=REFERENCE,trace=TRACE,now=now,debit_transport=httpx.MockTransport(debit),
            status_transport=httpx.MockTransport(status))
        safe=(calls==["Debit","TransactionStatus"] and not result.retry_authorized
              and not result.execution_authorized and not result.posting_enabled and not result.provider_certified)
        expected_category={"debit_approved":"reported_approval","debit_declined":"denied_reason_unconfirmed",
            "debit_timeout":"unknown_outcome","status_mismatch":"reported_approval"}[scenario]
        safe=safe and len(decisions)==1 and decisions[0].category==expected_category and not any((
            decisions[0].retry_authorized,decisions[0].execution_authorized,decisions[0].posting_enabled,
            decisions[0].balance_known,decisions[0].provider_verified))
        record(scenario,result.outcome if safe else "guard_failed",expected)

    def command_of(request):
        tx=request["Transaction"]
        return tx["Command"] if tx["Mode"]=="Test" else "guard_failed"

    record("authorisation_envelope",command_of(test_envelope(cfg.certificate_id,cfg.test_application_id,"Authorisation",{})),"Authorisation")
    captured=OriginalFixture("synthetic-merchant",cfg.test_application_id,FIXTURE_TOKEN.transaction_index,
        REQUEST_ID,TRACE,"LSL",AMOUNT,"captured")
    authorized=OriginalFixture("synthetic-merchant",cfg.test_application_id,FIXTURE_TOKEN.transaction_index,
        REQUEST_ID,TRACE,"LSL",AMOUNT,"authorized")
    def refund(amount):
        return plan_refund(cfg,captured,merchant_id="synthetic-merchant",amount=amount,
            provider_cost=Decimal("0"),reference="synthetic-refund",trace="synthetic-refund-trace")
    def plan_command(plan):
        return command_of(plan.request) if plan.dispatch_enabled is False else "guard_failed"
    record("refund_plan",plan_command(refund(Decimal("5"))),"Credit")
    try:
        refund(Decimal("20.01"))
    except ValueError:
        blocked="blocked"
    else:
        blocked="guard_failed"
    record("excess_refund_block",blocked,"blocked")
    record("authorisation_reversal_plan",plan_command(plan_authorisation_reversal(cfg,authorized,
        merchant_id="synthetic-merchant")),"AuthorisationReversal")
    record("void_plan",plan_command(plan_void(cfg,captured,merchant_id="synthetic-merchant")),"Void")

    from dataclasses import replace
    day=now.date()
    mandate=MandateFixture("synthetic-merchant","synthetic-customer","synthetic-consent",
        "55555555-5555-4555-8555-555555555555",cfg.test_application_id,FIXTURE_TOKEN,
        "LSL",AMOUNT,day,day,(day,))
    from .collection_planner import RepaymentFixture, plan_scheduled_repayment
    repayment=RepaymentFixture("synthetic-merchant","synthetic-customer","LSL",day,
        outstanding_minor=2000,installment_remaining_minor=2000,reserved_minor=0,
        mandate_remaining_minor=2000,requested_minor=2000)
    def recurring(m, terms=repayment):
        return plan_scheduled_repayment(cfg,m,terms,today=day,expected_mandate_version=0,
            reference=REFERENCE,trace=TRACE)
    plan=recurring(mandate)
    partial=recurring(mandate,replace(repayment,outstanding_minor=500,partial_amount_allowed=True))
    no_permission=recurring(mandate,replace(repayment,outstanding_minor=500))
    pending=recurring(mandate,replace(repayment,prior_attempt="unknown"))
    paid=recurring(mandate,replace(repayment,outstanding_minor=0))
    safe=(plan.outcome=="offline_plan_prepared" and plan.planned_minor==2000 and plan.request is not None
        and plan.request["Transaction"]["CardHolderPresence"]=="MIT,Recurring,SecureChannel"
        and partial.planned_minor==500 and partial.request is not None
        and partial.request["Transaction"]["Amount"]=="500"
        and no_permission.outcome=="amount_change_requires_permission" and no_permission.request is None
        and pending.outcome=="reconcile_original" and pending.request is None
        and paid.outcome=="nothing_due" and paid.request is None
        and all(not any((r.retry_authorized,r.execution_authorized,r.dispatch_enabled,r.posting_enabled,r.balance_known))
            for r in (plan,partial,no_permission,pending,paid)))
    record("recurring_plan",command_of(plan.request) if safe else "guard_failed","Debit")
    revoked=recurring(replace(mandate,revoked=True))
    record("revoked_mandate_block","blocked" if revoked.outcome=="mandate_unavailable"
        and revoked.request is None else "guard_failed","blocked")
    if tuple(row["scenario"] for row in results)!=CASE_NAMES:
        raise ValueError("Incomplete fixture suite")
    return {"suite_version":SUITE_VERSION,"source":"offline_fixture","environment":"sandbox",
            "currency":"LSL","fixture_amount_minor":2000,"results":results,
            "passed":sum(row["passed"] for row in results),"total":len(results),
            "network_request_sent":False,"provider_certified":False,"execution_authorized":False,
            "dispatch_enabled":False,"posting_enabled":False,"live_enabled":False}
