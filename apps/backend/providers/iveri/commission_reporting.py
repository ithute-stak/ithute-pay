"""Read-only quotation history; not earned revenue, a receivable or an invoice.

Periods refer to quotation creation in Africa/Maseru, not payment or settlement dates.
Current lifecycle state is displayed, not reconstructed as of the period end.
"""
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo
from sqlalchemy import select, literal, union_all
from database.models import CardPOSSale, CardPOSTerminal, CardRefundDraft, CardRefundOriginal, CardInstallment, CardConsent, PaymentToken, CollectionDraft
from database.models.card_installment import CardInstallmentFeeSnapshot
from database.models.card_pos import CardPOSFeeSnapshot
from database.models.card_refund import CardRefundFeeSnapshot
from database.models.iveri import IVeriPricingSnapshot, IVeriTransactionDraft
from services.collection_drafts import _scope

MAX_ROWS=10000
MAX_MINOR=9999999999


def commission_statement(db, *, merchant_id, application_id, starts_on, ends_on):
    if (type(starts_on) is not date or type(ends_on) is not date
            or not 0<=(ends_on-starts_on).days<=92 or ends_on==date.max):
        raise ValueError("Invalid statement period")
    if db.scalar(_scope(merchant_id,application_id)) is None:
        raise ValueError("Unavailable test application")
    zone=ZoneInfo("Africa/Maseru")
    start=datetime.combine(starts_on,time.min,zone).astimezone(timezone.utc)
    end=datetime.combine(ends_on+timedelta(days=1),time.min,zone).astimezone(timezone.utc)

    def columns(operation,identity,snapshot,principal,state,source_amount,currency):
        return ((literal(operation) if isinstance(operation,str) else operation).label("operation"),identity.label("source_id"),
            snapshot.created_at.label("quoted_at"),principal.label("principal_minor"),
            snapshot.provider_cost_minor.label("provider_cost_minor"),snapshot.commission_minor.label("commission_minor"),
            state.label("state"),source_amount.label("source_amount"),currency.label("currency"),
            snapshot.source.label("source"),snapshot.agreement_id.label("agreement_id"),
            snapshot.agreement_version.label("agreement_version"))

    from sqlalchemy import case
    draft=IVeriTransactionDraft
    card=IVeriPricingSnapshot
    pos=CardPOSFeeSnapshot
    sale=CardPOSSale
    terminal=CardPOSTerminal
    refund=CardRefundFeeSnapshot
    rd=CardRefundDraft
    original=CardRefundOriginal
    installment=CardInstallment
    installment_fee=CardInstallmentFeeSnapshot
    collection=CollectionDraft
    queries=[
        select(*columns("card_collection",draft.id,card,card.amount_minor,draft.state,draft.amount_minor,draft.currency))
            .select_from(card).join(draft,draft.id==card.draft_id)
            .where(draft.application_id.in_(_scope(merchant_id,application_id)),card.created_at>=start,card.created_at<end),
        select(*columns("pos",sale.id,pos,pos.principal_minor,
            case((terminal.state=="revoked","terminal_revoked"),else_=sale.state),sale.amount_minor,sale.currency))
            .select_from(pos).join(sale,sale.id==pos.sale_id).join(terminal,terminal.id==sale.terminal_id)
            .where(terminal.application_id.in_(_scope(merchant_id,application_id)),pos.created_at>=start,pos.created_at<end),
        select(*columns("refund",rd.id,refund,refund.principal_minor,rd.state,rd.amount_minor,original.currency))
            .select_from(refund).join(rd,rd.id==refund.refund_id).join(original,original.id==rd.original_id)
            .where(original.application_id.in_(_scope(merchant_id,application_id)),refund.created_at>=start,refund.created_at<end),
        select(*columns(installment_fee.operation,installment.id,installment_fee,installment_fee.principal_minor,
            case((collection.state=="cancelled","cancelled"),else_=installment.state),installment.amount_minor,collection.currency))
            .select_from(installment_fee).join(installment,installment.id==installment_fee.installment_id)
            .join(collection,collection.id==installment_fee.draft_id)
            .join(CardConsent,CardConsent.id==installment.consent_id).join(PaymentToken,PaymentToken.id==CardConsent.token_id)
            .where(collection.application_id.in_(_scope(merchant_id,application_id)),
                PaymentToken.application_id==collection.application_id,installment_fee.created_at>=start,installment_fee.created_at<end),
    ]
    history=union_all(*queries).subquery()
    rows=db.execute(select(history).order_by(history.c.quoted_at,history.c.operation,history.c.source_id)
        .limit(MAX_ROWS+1)).mappings().all()
    if len(rows)>MAX_ROWS:
        raise ValueError("Statement exceeds row limit; narrow the period")
    lines=[]
    totals={}
    states={"card_collection":{"draft","review","cancelled"},"pos":{"blocked","terminal_revoked"},
            "refund":{"blocked","cancelled"},"recurring":{"reserved","cancelled"},"batch":{"reserved","cancelled"}}
    for row in rows:
        principal,cost,commission=(row[k] for k in ("principal_minor","provider_cost_minor","commission_minor"))
        if (row["source"]!="offline_fixture" or row["currency"]!="LSL"
                or row["state"] not in states.get(row["operation"],set())
                or any(type(v) is not int for v in (principal,cost,commission))
                or not 1<=principal<=MAX_MINOR or not 0<=cost<=MAX_MINOR
                or not 0<=commission<=999999999999 or principal!=row["source_amount"]
                or (row["operation"]!="refund" and cost+commission>principal)
                or (row["agreement_id"] is None)!=(row["agreement_version"] is None)
                or (row["agreement_version"] is not None and row["agreement_version"]<=0)):
            raise ValueError("Inconsistent quotation history")
        quoted=row["quoted_at"]
        if quoted.tzinfo is None:
            quoted=quoted.replace(tzinfo=timezone.utc)
        line={k:row[k] for k in ("operation","source_id","state","principal_minor",
            "provider_cost_minor","commission_minor","agreement_id","agreement_version")}
        line["quoted_on"]=quoted.astimezone(zone).date().isoformat()
        line["billable"]=False
        lines.append(line)
        key=(row["operation"],row["state"])
        bucket=totals.setdefault(key,{"operation":key[0],"current_state":key[1],"count":0,
            "quoted_provider_cost_minor":0,"quoted_commission_minor":0})
        bucket["count"]+=1
        bucket["quoted_provider_cost_minor"]+=cost
        bucket["quoted_commission_minor"]+=commission
    return {"starts_on":starts_on.isoformat(),"ends_on":ends_on.isoformat(),
        "timezone":"Africa/Maseru","period_basis":"quotation_creation","state_basis":"current",
        "currency":"LSL","source":"offline_fixture","lines":lines,
        "summary":[totals[k] for k in sorted(totals)],"quoted_count":len(lines),
        "covered_operations":["card_collection","pos","refund","recurring","batch"],
        "uncovered_operations":[],
        "billable_minor":0,"recognized_revenue_minor":0,"invoice_issued":False,
        "posting_enabled":False,"execution_authorized":False}
