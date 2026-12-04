"""Isolated synthetic loan reconciliation, not a provider callback handler.

Only offline notification inspection and fixture accounting. No real loan updates,
provider authentication, network operations or production database writes.
"""
from dataclasses import dataclass, field
from decimal import Decimal
from hashlib import sha256
import json
import re
from uuid import UUID
from sqlalchemy import (BigInteger, CheckConstraint, Column, ForeignKey, MetaData,
    String, Table, UniqueConstraint, insert, select, update)
from .notifications import ExpectedNotification, inspect_notification
from .cards import minor_units
from .schedule_store import OfflineScheduleStore

metadata=MetaData()
attempts=Table("iveri_fixture_loan_attempts",metadata,
    Column("id",String(64),primary_key=True),
    Column("merchant_id",String(64),nullable=False),
    Column("application_id",String(36),nullable=False),
    Column("loan_reference",String(64),nullable=False),
    Column("installment_reference",String(64),nullable=False),
    Column("reference",String(64),nullable=False),
    Column("trace",String(64),nullable=False),
    Column("amount_minor",BigInteger,nullable=False),
    Column("state",String(24),nullable=False),
    UniqueConstraint("application_id","reference"),
    UniqueConstraint("application_id","trace"),
    UniqueConstraint("application_id","loan_reference","installment_reference"),
    CheckConstraint("amount_minor > 0 AND state IN ('awaiting','observed','review','quarantined')"))
events=Table("iveri_fixture_loan_notifications",metadata,
    Column("identity",String(73),primary_key=True),
    Column("attempt_id",ForeignKey(attempts.c.id),nullable=False),
    Column("fingerprint",String(64),nullable=False),
    Column("outcome",String(24),nullable=False))


def _ref(value):
    if not isinstance(value,str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}",value):
        raise ValueError("Invalid opaque fixture reference")
    return value


def _scope(merchant_id,application_id,attempt_id):
    return (attempts.c.merchant_id==_ref(merchant_id),
        attempts.c.application_id==str(UUID(application_id)),attempts.c.id==_ref(attempt_id))


def _result(outcome, **extra):
    return {"outcome":outcome,"source":"offline_fixture","provider_authenticated":False,
        "payment_verified":False,"loan_update_authorized":False,"posting_enabled":False,
        "dispatch_enabled":False,"retry_authorized":False,**extra}


class OfflineLoanReconciliation(OfflineScheduleStore):
    def __init__(self,engine):
        super().__init__(engine)
        metadata.create_all(engine)

    def register_attempt(self, *, merchant_id, application_id, attempt_id, loan_reference,
                         installment_reference, reference, trace, amount_minor):
        for value in (merchant_id,attempt_id,loan_reference,installment_reference,reference,trace):
            _ref(value)
        app=UUID(application_id)
        if not app.int or reference==trace or type(amount_minor) is not int or not 1<=amount_minor<=9999999999:
            raise ValueError("Invalid synthetic attempt")
        with self.engine.begin() as conn:
            conn.execute(insert(attempts).values(id=attempt_id,merchant_id=merchant_id,
                application_id=str(app),loan_reference=loan_reference,installment_reference=installment_reference,
                reference=reference,trace=trace,amount_minor=amount_minor,state="awaiting"))

    def observe(self, *, merchant_id, application_id, attempt_id, body):
        scope=_scope(merchant_id,application_id,attempt_id)
        with self.engine.begin() as conn:
            # Obtain the SQLite write lock before checking for duplicate evidence.
            claimed=conn.execute(update(attempts).where(*scope).values(state=attempts.c.state))
            if claimed.rowcount!=1:
                raise LookupError("Fixture attempt unavailable")
            row=conn.execute(select(attempts).where(*scope)).mappings().one()
            expected=ExpectedNotification(row["application_id"],row["reference"],row["trace"],
                Decimal(row["amount_minor"])/100)
            evidence=inspect_notification(body,expected)
            if not evidence.identity or not evidence.fingerprint:
                return _result(evidence.outcome)
            existing=conn.execute(select(events).where(events.c.identity==evidence.identity)).mappings().one_or_none()
            if existing:
                if existing["attempt_id"]!=attempt_id or existing["fingerprint"]!=evidence.fingerprint:
                    conn.execute(update(attempts).where(attempts.c.id.in_((attempt_id,existing["attempt_id"])))
                        .values(state="quarantined"))
                    return _result("conflict")
                return _result("duplicate")
            previous=conn.execute(select(events.c.identity).where(events.c.attempt_id==attempt_id).limit(1)).first()
            conn.execute(insert(events).values(identity=evidence.identity,attempt_id=attempt_id,
                fingerprint=evidence.fingerprint,outcome=evidence.outcome))
            if previous or row["state"]=="quarantined":
                conn.execute(update(attempts).where(*scope).values(state="quarantined"))
                return _result("multiple_provider_identities")
            state="observed" if evidence.outcome=="unverified_success" else "review"
            conn.execute(update(attempts).where(*scope).values(state=state))
            return _result(evidence.outcome)

    def allocation_preview(self, *, merchant_id, application_id, attempt_id,
                           outstanding_minor, installment_remaining_minor):
        """Show hypothetical principal allocation only; never apply it to a loan."""
        for value in (outstanding_minor,installment_remaining_minor):
            if type(value) is not int or not 0<=value<=9999999999:
                raise ValueError("Invalid fixture balance")
        with self.engine.connect() as conn:
            row=conn.execute(select(attempts).where(*_scope(merchant_id,application_id,attempt_id))).mappings().one_or_none()
            if row is None:
                raise LookupError("Fixture attempt unavailable")
            if row["state"]!="observed":
                return _result("review_required",allocation_minor=0,
                    hypothetical_remaining_minor=outstanding_minor)
            amount=row["amount_minor"]
            if amount>min(outstanding_minor,installment_remaining_minor):
                return _result("excess_requires_review",allocation_minor=0,
                    hypothetical_remaining_minor=outstanding_minor)
            return _result("unverified_allocation_preview",allocation_minor=amount,
                hypothetical_remaining_minor=outstanding_minor-amount,
                hypothetical_settled=outstanding_minor==amount)
