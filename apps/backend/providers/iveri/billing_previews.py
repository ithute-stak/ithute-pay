"""Internal non-billable monthly snapshots. Caller owns authorization and transaction."""
import calendar
import hashlib
import json
from datetime import date, datetime
from zoneinfo import ZoneInfo
from sqlalchemy import select
from database.models import IVeriBillingPreview
from services.collection_drafts import _scope
from services.card_due_worker import lock_due_application
from .commission_reporting import commission_statement

MAX_BYTES=8*1024*1024


def _period(month):
    if type(month) is not date or month.day!=1:
        raise ValueError("Use the first day of a calendar month")
    end=month.replace(day=calendar.monthrange(month.year,month.month)[1])
    if end>=datetime.now(ZoneInfo("Africa/Maseru")).date():
        raise ValueError("Only closed calendar months are supported")
    return end


def _canonical(merchant_id,application_id,report):
    return json.dumps({"schema":1,"merchant_id":merchant_id,"application_id":application_id,
        "report":report},sort_keys=True,separators=(",",":"),ensure_ascii=True,allow_nan=False)


def _digest(encoded):
    return hashlib.sha256(encoded.encode("ascii")).hexdigest()


def _validate(row,merchant_id,application_id):
    if (row.application_id!=application_id or row.ends_on!=_period(row.starts_on)
            or not 1<=row.revision<=100 or (row.revision==1)!=(row.supersedes_id is None)
            or row.supersedes_id==row.id
            or row.state!="preview" or row.billable_minor!=0 or len(row.snapshot_json)>MAX_BYTES):
        raise ValueError("Invalid stored preview terms")
    try:
        data=json.loads(row.snapshot_json)
        report=data["report"]
        if (_canonical(merchant_id,application_id,report)!=row.snapshot_json
                or _digest(row.snapshot_json)!=row.evidence_sha256
                or report["starts_on"]!=row.starts_on.isoformat() or report["ends_on"]!=row.ends_on.isoformat()
                or report["source"]!="offline_fixture" or report["currency"]!="LSL"
                or report["quoted_count"]!=row.quoted_count or len(report["lines"])!=row.quoted_count
                or any(report[k] is not False for k in ("invoice_issued","posting_enabled","execution_authorized"))
                or report["billable_minor"]!=0 or report["recognized_revenue_minor"]!=0
                or any(line["billable"] is not False for line in report["lines"])
                or sum(line["commission_minor"] for line in report["lines"])!=row.quoted_commission_minor):
            raise ValueError("Stored preview conflict")
    except (KeyError,TypeError,ValueError,OverflowError,RecursionError):
        raise ValueError("Invalid stored preview evidence") from None
    return report


def prepare_billing_preview(db, *, merchant_id, application_id, month):
    end=_period(month)
    lock_due_application(db,merchant_id=merchant_id,application_id=application_id)
    existing=db.scalar(select(IVeriBillingPreview).where(
        IVeriBillingPreview.application_id==application_id,
        IVeriBillingPreview.starts_on==month).order_by(IVeriBillingPreview.revision.desc()).limit(1).execution_options(populate_existing=True))
    report=commission_statement(db,merchant_id=merchant_id,application_id=application_id,
        starts_on=month,ends_on=end)
    encoded=_canonical(merchant_id,application_id,report)
    if len(encoded)>MAX_BYTES:
        raise ValueError("Preview exceeds evidence size limit")
    if existing is not None:
        _validate(existing,merchant_id,application_id)
        if existing.snapshot_json!=encoded:
            raise ValueError("Quotation history changed; existing preview retained for review")
        return existing
    row=IVeriBillingPreview(application_id=application_id,starts_on=month,ends_on=end,
        snapshot_json=encoded,evidence_sha256=_digest(encoded),quoted_count=report["quoted_count"],
        quoted_commission_minor=sum(x["commission_minor"] for x in report["lines"]))
    db.add(row);db.flush()
    return row


def retrieve_billing_preview(db, *, merchant_id, application_id, preview_id):
    row=db.scalar(select(IVeriBillingPreview).where(IVeriBillingPreview.id==preview_id,
        IVeriBillingPreview.application_id==application_id,
        IVeriBillingPreview.application_id.in_(_scope(merchant_id,application_id)))
        .execution_options(populate_existing=True))
    if row is None:
        raise ValueError("Unavailable billing preview")
    report=_validate(row,merchant_id,application_id)
    return {"id":row.id,"revision":row.revision,"supersedes_id":row.supersedes_id,"evidence_sha256":row.evidence_sha256,"state":"preview",
        "frozen":True,"quoted_commission_minor":row.quoted_commission_minor,
        "statement":report,"billable_minor":0,"invoice_issued":False,
        "recognized_revenue_minor":0,"posting_enabled":False,"execution_authorized":False}
