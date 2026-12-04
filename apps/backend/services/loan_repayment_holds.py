"""Bind a synthetic lender snapshot to one durable offline collection reservation.

Caller owns the transaction. No execution, hold release or retry path exists.
Existing generic card fixture schedules are not authoritative loan schedules.
"""
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from database.models import Application, CardInstallment, CollectionDraft
from database.models.collection import LoanRepaymentHold, LoanRepaymentHoldEvent
from .collection_drafts import _scope
from .collection_contract import preview_loan_repayment
from .card_installments import reserve_installment


def reserve_loan_fixture(db, *, merchant_id, application_id, installment_id, draft_id,
                         snapshot, today, expected_version):
    if type(expected_version) is not int or expected_version<0:
        raise ValueError("Invalid installment version")
    preview=preview_loan_repayment(snapshot,merchant_id=merchant_id,application_id=application_id,today=today)
    if preview["outcome"]!="offline_plan_prepared":
        raise ValueError("Repayment not eligible for fixture reservation")
    if db.scalar(select(Application.id).where(Application.id.in_(_scope(merchant_id,application_id)))) is None:
        raise ValueError("Unavailable test application")
    try:
        with db.begin_nested():
            # Existing reservation service validates ownership, token, consent,
            # exact amount, date and version using its established lock order.
            draft=db.scalar(select(CollectionDraft).where(CollectionDraft.id==draft_id,
                CollectionDraft.application_id==application_id))
            if draft is None or draft.amount_minor!=preview["planned_minor"]:
                raise ValueError("Draft amount does not match capped preview")
            existing=db.scalar(select(LoanRepaymentHold).where(
                LoanRepaymentHold.application_id==application_id,
                LoanRepaymentHold.loan_reference==snapshot.loan_reference))
            if existing is not None:
                raise ValueError("Unresolved loan reservation requires reconciliation")
            reserved=reserve_installment(db,merchant_id=merchant_id,application_id=application_id,
                installment_id=installment_id,draft_id=draft_id,today=today,expected_version=expected_version)
            row=LoanRepaymentHold(application_id=application_id,installment_id=reserved.id,
                draft_id=draft_id,loan_reference=snapshot.loan_reference,installment_reference=snapshot.installment_reference,
                snapshot_version=snapshot.snapshot_version,snapshot_fingerprint=preview["snapshot_fingerprint"],
                amount_minor=preview["planned_minor"],state="held")
            db.add(row);db.flush()
            return hold_payload(row)
    except IntegrityError:
        raise ValueError("Conflicting unresolved repayment reservation") from None


def hold_payload(row):
    return {"id":row.id,"installment_id":row.installment_id,"draft_id":row.draft_id,
        "snapshot_version":row.snapshot_version,"amount_minor":row.amount_minor,
        "currency":"LSL","state":"held","source":"offline_fixture","balance_verified":False,
        "mandate_verified":False,"dispatch_enabled":False,"posting_enabled":False,
        "execution_authorized":False,"retry_authorized":False}


def list_loan_holds(db, *, merchant_id, application_id):
    if db.scalar(select(Application.id).where(Application.id.in_(_scope(merchant_id,application_id)))) is None:
        raise ValueError("Unavailable test application")
    rows=db.scalars(select(LoanRepaymentHold).where(LoanRepaymentHold.application_id==application_id)
        .order_by(LoanRepaymentHold.created_at.desc(),LoanRepaymentHold.id).limit(100)).all()
    return [hold_payload(row) for row in rows]


def _locked_hold(db,merchant_id,application_id,hold_id):
    row=db.scalar(select(LoanRepaymentHold).where(LoanRepaymentHold.id==hold_id,
        LoanRepaymentHold.application_id==application_id,
        LoanRepaymentHold.application_id.in_(_scope(merchant_id,application_id)))
        .with_for_update().execution_options(populate_existing=True))
    if row is None:
        raise ValueError("Unavailable loan hold")
    return row


def _events(db,hold_id):
    return db.scalars(select(LoanRepaymentHoldEvent).where(LoanRepaymentHoldEvent.hold_id==hold_id)
        .order_by(LoanRepaymentHoldEvent.sequence)).all()


def lifecycle_payload(db,row):
    history=_events(db,row.id)
    return {**hold_payload(row),"lifecycle_state":history[-1].event if history else "held",
        "lifecycle_version":len(history),"loan_hold_released":False,"payment_verified":False,
        "history":[{"sequence":e.sequence,"event":e.event,"reason":e.reason} for e in history]}


def inspect_loan_lifecycle(db, *, merchant_id, application_id, hold_id):
    return lifecycle_payload(db,_locked_hold(db,merchant_id,application_id,hold_id))


def transition_loan_fixture(db, *, merchant_id, application_id, hold_id, expected_version,
                            event, reason):
    """Mark review or atomically cancel offline records; never release the loan exclusion."""
    if type(expected_version) is not int or not 0<=expected_version<=1:
        raise ValueError("Invalid lifecycle version")
    if not ((event=="review_required" and reason in ("unknown_outcome","conflicting_evidence"))
            or (event=="cancelled_offline" and reason=="operator_cancelled")):
        raise ValueError("Unsupported offline lifecycle transition")
    try:
        with db.begin_nested():
            row=_locked_hold(db,merchant_id,application_id,hold_id)
            history=_events(db,row.id)
            if len(history)!=expected_version or (history and (
                    history[-1].event!="review_required" or event!="cancelled_offline")):
                raise ValueError("Stale or terminal lifecycle")
            if event=="cancelled_offline":
                # Only offline draft and its exact reserved installment; do not
                # cancel unrelated or already modified records. Savepoint rolls back both.
                draft=db.execute(update(CollectionDraft).where(CollectionDraft.id==row.draft_id,
                    CollectionDraft.application_id==application_id,CollectionDraft.provider=="iveri",
                    CollectionDraft.state=="draft",CollectionDraft.amount_minor==row.amount_minor)
                    .values(state="cancelled",version=CollectionDraft.version+1))
                item=db.execute(update(CardInstallment).where(CardInstallment.id==row.installment_id,
                    CardInstallment.draft_id==row.draft_id,CardInstallment.state=="reserved",
                    CardInstallment.amount_minor==row.amount_minor)
                    .values(state="cancelled",version=CardInstallment.version+1))
                if draft.rowcount!=1 or item.rowcount!=1:
                    raise ValueError("Inconsistent offline reservation; manual review required")
            db.add(LoanRepaymentHoldEvent(hold_id=row.id,sequence=expected_version+1,event=event,reason=reason))
            db.flush()
            return lifecycle_payload(db,row)
    except IntegrityError:
        raise ValueError("Concurrent lifecycle transition") from None


def list_loan_lifecycles(db, *, merchant_id, application_id, limit=100, offset=0):
    """Bounded administrator view of synthetic holds, with batched event history."""
    if type(limit) is not int or not 1<=limit<=100 or type(offset) is not int or not 0<=offset<=10000:
        raise ValueError("Invalid lifecycle page bounds")
    if db.scalar(_scope(merchant_id,application_id)) is None:
        raise ValueError("Unavailable test application")
    rows=db.scalars(select(LoanRepaymentHold).where(LoanRepaymentHold.application_id==application_id)
        .order_by(LoanRepaymentHold.created_at.desc(),LoanRepaymentHold.id)
        .offset(offset).limit(limit+1)).all()
    page=rows[:limit]
    history={row.id:[] for row in page}
    if page:
        for event in db.scalars(select(LoanRepaymentHoldEvent).where(
                LoanRepaymentHoldEvent.hold_id.in_(list(history))).order_by(
                LoanRepaymentHoldEvent.hold_id,LoanRepaymentHoldEvent.sequence)):
            history[event.hold_id].append({"sequence":event.sequence,"event":event.event,"reason":event.reason})
    items=[]
    for row in page:
        events=history[row.id]
        items.append({**hold_payload(row),"lifecycle_state":events[-1]["event"] if events else "held",
            "lifecycle_version":len(events),"loan_hold_released":False,"payment_verified":False,
            "history":events})
    return {"schema_version":1,"source":"offline_fixture","items":items,
        "offset":offset,"limit":limit,"has_more":len(rows)>limit,
        "dispatch_enabled":False,"posting_enabled":False,"live_enabled":False}
