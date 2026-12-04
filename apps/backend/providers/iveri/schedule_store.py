"""Isolated offline schedule rehearsal store. Never use a production database.

Only opaque synthetic mandate identifiers and installment reservations are
persisted. No card tokens, credentials, real consent documents or dispatch.
"""
from datetime import date
from decimal import Decimal
import re

from sqlalchemy import (
    BigInteger, CheckConstraint, Column, Date, ForeignKey, Integer, MetaData, String, Table,
    UniqueConstraint, insert, select, update,
)
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from .cards import minor_units

metadata = MetaData()
mandates = Table(
    "iveri_rehearsal_mandates", metadata,
    Column("id", String(64), primary_key=True),
    Column("merchant_id", String(64), nullable=False),
    Column("customer_id", String(64), nullable=False),
    Column("currency", String(3), nullable=False),
    Column("maximum_minor", Integer, nullable=False),
    Column("version", Integer, nullable=False, default=0),
    Column("state", String(16), nullable=False, default="draft"),
    CheckConstraint("state IN ('draft', 'revoked')"),
)
installments = Table(
    "iveri_rehearsal_installments", metadata,
    Column("id", String(64), primary_key=True),
    Column("mandate_id", String(64), nullable=False),
    Column("due_on", Date, nullable=False),
    Column("amount_minor", Integer, nullable=False),
    Column("state", String(20), nullable=False, default="planned"),
    UniqueConstraint("mandate_id", "due_on"),
    CheckConstraint("state IN ('planned', 'reserved')"),
    CheckConstraint("amount_minor > 0"),
)


def _identifier(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", value):
        raise ValueError("Invalid rehearsal identifier")
    return value


class OfflineScheduleStore:
    def __init__(self, engine: Engine):
        if (engine.dialect.name != "sqlite" or
                not (engine.url.database == ":memory:" or
                     (engine.url.database or "").endswith(".iveri-rehearsal.sqlite"))):
            raise ValueError("Only isolated rehearsal SQLite databases are supported")
        self.engine = engine
        metadata.create_all(engine)

    def create_draft(self, *, mandate_id: str, merchant_id: str, customer_id: str,
                     currency: str, maximum_amount: Decimal,
                     schedule: tuple[tuple[str, date, Decimal], ...]) -> None:
        for value in (mandate_id, merchant_id, customer_id):
            _identifier(value)
        if currency not in {"LSL", "ZAR"} or not schedule:
            raise ValueError("Invalid rehearsal schedule")
        maximum = int(minor_units(maximum_amount))
        rows = []
        for installment_id, due_on, amount in schedule:
            value = int(minor_units(amount))
            if value > maximum:
                raise ValueError("Installment exceeds maximum")
            rows.append(dict(id=_identifier(installment_id), mandate_id=mandate_id,
                             due_on=due_on, amount_minor=value, state="planned"))
        with self.engine.begin() as conn:
            conn.execute(insert(mandates).values(id=mandate_id, merchant_id=merchant_id,
                customer_id=customer_id, currency=currency, maximum_minor=maximum,
                version=0, state="draft"))
            conn.execute(insert(installments), rows)

    def reserve(self, *, mandate_id: str, merchant_id: str, customer_id: str,
                installment_id: str, today: date, expected_version: int) -> bool:
        """Atomically reserve one draft installment; never execute a payment."""
        with self.engine.begin() as conn:
            # Conditional write serializes competing reservations and revocations.
            claimed = conn.execute(update(mandates).where(
                mandates.c.id == mandate_id, mandates.c.merchant_id == merchant_id,
                mandates.c.customer_id == customer_id, mandates.c.state == "draft",
                mandates.c.version == expected_version,
            ).values(version=mandates.c.version + 1))
            if claimed.rowcount != 1:
                return False
            selected = conn.execute(update(installments).where(
                installments.c.id == installment_id, installments.c.mandate_id == mandate_id,
                installments.c.due_on == today, installments.c.state == "planned",
            ).values(state="reserved"))
            if selected.rowcount != 1:
                # Undo the version increment in the same transaction.
                conn.execute(update(mandates).where(mandates.c.id == mandate_id)
                             .values(version=expected_version))
                return False
            return True

    def revoke(self, *, mandate_id: str, merchant_id: str, customer_id: str) -> bool:
        with self.engine.begin() as conn:
            result = conn.execute(update(mandates).where(
                mandates.c.id == mandate_id, mandates.c.merchant_id == merchant_id,
                mandates.c.customer_id == customer_id, mandates.c.state == "draft",
            ).values(state="revoked", version=mandates.c.version + 1))
            return result.rowcount == 1


# Separate rehearsal queue tables: existing draft reservations remain unchanged.
# Never migrate these tables into the application's production database.
queues = Table(
    "iveri_fixture_collection_queues", metadata,
    Column("id", String(64), primary_key=True),
    Column("merchant_id", String(64), nullable=False),
    Column("customer_id", String(64), nullable=False),
    Column("outstanding_minor", BigInteger, nullable=False),
    Column("allowance_minor", BigInteger, nullable=False),
    Column("maximum_minor", BigInteger, nullable=False),
    Column("partial_allowed", Integer, nullable=False),
    Column("version", Integer, nullable=False),
    Column("state", String(16), nullable=False),
    CheckConstraint("outstanding_minor >= 0 AND allowance_minor >= 0 AND maximum_minor > 0"),
    CheckConstraint("partial_allowed IN (0,1) AND version >= 0"),
    CheckConstraint("state IN ('active','settled','revoked','review')"),
)
queue_items = Table(
    "iveri_fixture_collection_items", metadata,
    Column("id", String(64), primary_key=True),
    Column("queue_id", ForeignKey(queues.c.id), nullable=False),
    Column("due_on", Date, nullable=False),
    Column("amount_minor", BigInteger, nullable=False),
    Column("reserved_minor", BigInteger, nullable=False, default=0),
    Column("settled_minor", BigInteger, nullable=False, default=0),
    Column("state", String(20), nullable=False),
    UniqueConstraint("queue_id","due_on"),
    CheckConstraint("state IN ('planned','reserved','unknown','paid','unpaid')"),
    CheckConstraint("amount_minor > 0 AND reserved_minor >= 0 AND reserved_minor <= amount_minor"),
    CheckConstraint("settled_minor >= 0 AND settled_minor <= reserved_minor"),
)


def _minor(value, *, positive=False):
    if type(value) is not int or not (1 if positive else 0)<=value<=9999999999:
        raise ValueError("Invalid synthetic minor-unit amount")
    return value


def _version(value):
    if type(value) is not int or not 0<=value<2147483647:
        raise ValueError("Invalid queue version")
    return value


class OfflineCollectionQueue(OfflineScheduleStore):
    """Persistent synthetic schedule; no network, payment worker or actual lender data."""

    def create_queue(self, *, queue_id, merchant_id, customer_id, outstanding_minor,
                     allowance_minor, maximum_minor, partial_allowed, schedule):
        for value in (queue_id,merchant_id,customer_id):
            _identifier(value)
        _minor(outstanding_minor,positive=True)
        _minor(allowance_minor,positive=True)
        _minor(maximum_minor,positive=True)
        if type(partial_allowed) is not bool or not 1<=len(schedule)<=366:
            raise ValueError("Invalid fixture schedule")
        rows=[]
        for item_id,day,amount in schedule:
            _identifier(item_id)
            if type(day) is not date or _minor(amount,positive=True)>maximum_minor:
                raise ValueError("Installment outside fixture mandate")
            rows.append(dict(id=item_id,queue_id=queue_id,due_on=day,amount_minor=amount,
                             reserved_minor=0,settled_minor=0,state="planned"))
        with self.engine.begin() as conn:
            conn.execute(insert(queues).values(id=queue_id,merchant_id=merchant_id,customer_id=customer_id,
                outstanding_minor=outstanding_minor,allowance_minor=allowance_minor,
                maximum_minor=maximum_minor,partial_allowed=int(partial_allowed),version=0,state="active"))
            conn.execute(insert(queue_items),rows)

    @staticmethod
    def _scope(queue_id,merchant_id,customer_id):
        return (queues.c.id==queue_id,queues.c.merchant_id==merchant_id,queues.c.customer_id==customer_id)

    @staticmethod
    def _claim(conn,scope,expected_version,states):
        _version(expected_version)
        result=conn.execute(update(queues).where(*scope,queues.c.version==expected_version,
            queues.c.state.in_(states)).values(version=queues.c.version+1))
        if result.rowcount!=1:
            return None
        return conn.execute(select(queues).where(*scope)).mappings().one()

    @staticmethod
    def _undo_claim(conn,scope,expected_version):
        conn.execute(update(queues).where(*scope).values(version=expected_version))

    def snapshot(self, *, queue_id, merchant_id, customer_id):
        scope=self._scope(queue_id,merchant_id,customer_id)
        with self.engine.begin() as conn:
            row=conn.execute(select(queues).where(*scope)).mappings().one_or_none()
            if row is None:
                raise LookupError("Queue unavailable")
            items=conn.execute(select(queue_items).where(queue_items.c.queue_id==queue_id)
                .order_by(queue_items.c.due_on,queue_items.c.id)).mappings().all()
            return {"source":"offline_fixture","state":row["state"],"version":row["version"],
                "outstanding_minor":row["outstanding_minor"],"allowance_minor":row["allowance_minor"],
                "items":[dict(item) for item in items],"dispatch_enabled":False,
                "posting_enabled":False,"retry_authorized":False}

    def due_candidates(self, *, queue_id, merchant_id, customer_id, today):
        """Read-only discovery; reserve_due must atomically recheck every candidate."""
        if type(today) is not date:
            raise ValueError("Invalid fixture date")
        scope=self._scope(queue_id,merchant_id,customer_id)
        # Read the queue and item in one SQL statement for a consistent eligibility hint.
        with self.engine.begin() as conn:
            unresolved=queue_items.alias("unresolved_items")
            pending=select(unresolved.c.id).where(unresolved.c.queue_id==queues.c.id,
                unresolved.c.state.in_(("reserved","unknown"))).correlate(queues).exists()
            rows=conn.execute(select(queues.c.version,queues.c.outstanding_minor,queues.c.allowance_minor,
                queues.c.maximum_minor,queues.c.partial_allowed,queue_items.c.id,queue_items.c.amount_minor)
                .select_from(queues.join(queue_items,queue_items.c.queue_id==queues.c.id))
                .where(*scope,queues.c.state=="active",~pending,queue_items.c.due_on==today,
                    queue_items.c.state=="planned")).mappings().all()
        candidates=[]
        for row in rows:
            amount=min(row["amount_minor"],row["outstanding_minor"],row["allowance_minor"],row["maximum_minor"])
            if amount and (row["partial_allowed"] or amount==row["amount_minor"]):
                candidates.append({"item_id":row["id"],"planned_minor":amount,
                    "expected_version":row["version"],"due_on":today.isoformat()})
        return {"source":"offline_fixture","candidates":candidates,"dispatch_enabled":False,
            "posting_enabled":False,"retry_authorized":False}

    def reserve_due(self, *, queue_id, merchant_id, customer_id, item_id, today, expected_version):
        if type(today) is not date:
            raise ValueError("Invalid fixture date")
        scope=self._scope(queue_id,merchant_id,customer_id)
        with self.engine.begin() as conn:
            row=self._claim(conn,scope,expected_version,("active",))
            if row is None:
                return False
            unresolved=conn.execute(select(queue_items.c.id).where(queue_items.c.queue_id==queue_id,
                queue_items.c.state.in_(("reserved","unknown"))).limit(1)).first()
            item=conn.execute(select(queue_items).where(queue_items.c.queue_id==queue_id,
                queue_items.c.id==item_id,queue_items.c.due_on==today,queue_items.c.state=="planned")).mappings().one_or_none()
            amount=min(item["amount_minor"],row["outstanding_minor"],row["allowance_minor"],
                row["maximum_minor"]) if item else 0
            if unresolved or not amount or (amount!=item["amount_minor"] and not row["partial_allowed"]):
                self._undo_claim(conn,scope,expected_version)
                return False
            conn.execute(update(queue_items).where(queue_items.c.id==item_id).values(
                state="reserved",reserved_minor=amount))
            return True

    def record_fixture_outcome(self, *, queue_id, merchant_id, customer_id, item_id,
                               expected_version, outcome, paid_minor=0):
        """Record simulated reconciliation only, not provider proof or accounting."""
        if outcome not in ("unknown","paid","unpaid"):
            raise ValueError("Invalid synthetic outcome")
        _minor(paid_minor,positive=outcome=="paid")
        if outcome!="paid" and paid_minor:
            raise ValueError("Only simulated paid outcome carries principal")
        scope=self._scope(queue_id,merchant_id,customer_id)
        with self.engine.begin() as conn:
            row=self._claim(conn,scope,expected_version,("active","review","revoked","settled"))
            if row is None:
                return False
            item=conn.execute(select(queue_items).where(queue_items.c.queue_id==queue_id,
                queue_items.c.id==item_id,queue_items.c.state.in_(("reserved","unknown")))).mappings().one_or_none()
            # A confirmed fixture payment cannot exceed the reservation or current debt/allowance.
            if item is None or (item["state"]=="unknown" and outcome=="unknown") or paid_minor>min(
                    item["reserved_minor"],row["outstanding_minor"],row["allowance_minor"]):
                self._undo_claim(conn,scope,expected_version)
                return False
            remaining=row["outstanding_minor"]-paid_minor
            allowance=row["allowance_minor"]-paid_minor
            state=row["state"]
            if state not in ("revoked","settled"):
                state="settled" if remaining==0 else ("review" if outcome!="paid" or paid_minor<item["reserved_minor"] else "active")
            conn.execute(update(queue_items).where(queue_items.c.id==item_id).values(
                state=outcome,settled_minor=paid_minor))
            conn.execute(update(queues).where(*scope).values(outstanding_minor=remaining,
                allowance_minor=allowance,state=state))
            return True

    def reduce_fixture_balance(self, *, queue_id, merchant_id, customer_id, expected_version, outstanding_minor):
        """A lender-side synthetic balance update can only reduce debt, never reopen a queue."""
        _minor(outstanding_minor)
        scope=self._scope(queue_id,merchant_id,customer_id)
        with self.engine.begin() as conn:
            row=self._claim(conn,scope,expected_version,("active","review","revoked"))
            if row is None:
                return False
            # Avoid silently double-counting an unresolved reservation and an external payment.
            unresolved=conn.execute(select(queue_items.c.id).where(queue_items.c.queue_id==queue_id,
                queue_items.c.state.in_(("reserved","unknown"))).limit(1)).first()
            if outstanding_minor>=row["outstanding_minor"] or unresolved:
                self._undo_claim(conn,scope,expected_version)
                return False
            state="settled" if outstanding_minor==0 and row["state"]!="revoked" else row["state"]
            conn.execute(update(queues).where(*scope).values(outstanding_minor=outstanding_minor,state=state))
            return True

    def revoke_queue(self, *, queue_id, merchant_id, customer_id, expected_version):
        scope=self._scope(queue_id,merchant_id,customer_id)
        with self.engine.begin() as conn:
            row=self._claim(conn,scope,expected_version,("active","review"))
            if row is None:
                return False
            conn.execute(update(queues).where(*scope).values(state="revoked"))
            return True
