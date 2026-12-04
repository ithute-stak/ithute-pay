"""Read-only operational counts for scoped offline evidence, never payment metrics."""
from datetime import datetime, timezone
from sqlalchemy import select, func
from database.models import AuditLog
from database.models.iveri import (IVeriTransactionDraft, IVeriAttempt, IVeriRehearsalRecord,
    IVeriNotificationReceipt, IVeriJournalPreparation, IVeriVerificationObservation)
from database.models.iveri_settlement import IVeriSettlementCase
from .environment_profiles import scope, summary
from .sandbox_suite import CASE_NAMES, SUITE_VERSION


def _counts(db,model,column,where,states):
    rows=db.execute(select(column,func.count()).select_from(model).where(*where).group_by(column)).all()
    found=dict(rows)
    if set(found)-set(states):
        raise ValueError("Unexpected offline evidence state")
    return {state:found.get(state,0) for state in states}


def _latest(db,merchant_id,application_id,action,resource_type,environment):
    # Profile and transport events are separately scoped; no arbitrary metadata is exposed.
    rows=db.scalars(select(AuditLog).where(AuditLog.merchant_id==merchant_id,
        AuditLog.resource_id==application_id,AuditLog.action==action,
        AuditLog.resource_type==resource_type).order_by(AuditLog.created_at.desc(),AuditLog.id.desc()).limit(20)).all()
    for row in rows:
        meta=row.metadata_json
        if isinstance(meta,dict) and meta.get("environment")==environment:
            return row
    return None


def _stamp(row):
    stamp=row.created_at
    return (stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)).isoformat()


def operational_snapshot(db, *, merchant_id, application_id, environment):
    row=scope(db,merchant_id,application_id,environment,active=False)
    profile=summary(row,environment,merchant_id)
    probe=_latest(db,merchant_id,application_id,"iveri.environment_transport.probe",
        "iveri_environment_transport",environment)
    transport=None
    if probe is not None:
        meta=probe.metadata_json
        outcome=meta.get("outcome")
        code=meta.get("http_status")
        if ((outcome=="https_reachable" and type(code) is int and 200<=code<=599)
                or (outcome in ("started","transport_unavailable") and code is None)):
            transport={"outcome":outcome,"http_status":code,"observed_at":_stamp(probe)}
    counts=None
    suite=None
    if environment=="sandbox":
        d=IVeriTransactionDraft
        a=IVeriAttempt
        drafts=select(d.id).where(d.application_id==application_id)
        attempts=select(a.id).where(a.draft_id.in_(drafts))
        r=IVeriNotificationReceipt
        j=IVeriJournalPreparation
        o=IVeriVerificationObservation
        rehearsal=IVeriRehearsalRecord
        settlement=IVeriSettlementCase
        counts={
            "drafts":_counts(db,d,d.state,[d.application_id==application_id],("draft","review","cancelled")),
            "rehearsals":_counts(db,rehearsal,rehearsal.outcome,[rehearsal.attempt_id.in_(attempts)],
                ("consistent_fixture_approval","ambiguous_debit_status_review","review_required")),
            "notification_receipts":_counts(db,r,r.outcome,[r.draft_id.in_(drafts)],
                ("unverified_success","unverified_review")),
            "verification_observations":_counts(db,o,o.outcome,[o.attempt_id.in_(attempts)],
                ("unknown","correlation_mismatch","review_required","unverified_reported_approval")),
            "settlement_cases":_counts(db,settlement,settlement.state,[settlement.application_id==application_id],
                ("open","reviewed","rejected")),
            "prepared_attempts":db.scalar(select(func.count()).select_from(a).where(a.draft_id.in_(drafts))),
            "blocked_journal_preparations":db.scalar(select(func.count()).select_from(j).where(j.draft_id.in_(drafts))),
            "receipts_with_conflicts":db.scalar(select(func.count()).select_from(r).where(r.draft_id.in_(drafts),r.conflict_count>0)),
        }
        last=_latest(db,merchant_id,application_id,"iveri.sandbox_suite.completed",
            "iveri_environment_profile",environment)
        if last is not None:
            meta=last.metadata_json
            if (meta.get("source")=="offline_fixture" and meta.get("suite_version")==SUITE_VERSION
                    and meta.get("network_request_sent") is False and meta.get("total")==len(CASE_NAMES)
                    and type(meta.get("passed")) is int and 0<=meta["passed"]<=len(CASE_NAMES)):
                suite={"passed":meta["passed"],"total":len(CASE_NAMES),"observed_at":_stamp(last)}
    return {"schema_version":1,"source":"local_operational_snapshot","environment":environment,
        "observed_at":datetime.now(timezone.utc).isoformat(),"profile_state":profile["state"],
        "profile_version":profile["version"],"configuration_valid":profile["configuration_valid"],
        "latest_transport":transport,"latest_suite":suite,"offline_counts":counts,
        "live_metrics_available":False,"isolated_queue_metrics_available":False,
        "loan_balance_metrics_available":False,"provider_certified":False,"authentication_verified":False,
        "dispatch_enabled":False,"posting_enabled":False,"live_enabled":False,"release_decision":"no_go"}
