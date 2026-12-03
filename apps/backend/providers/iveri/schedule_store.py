"""Isolated offline schedule rehearsal store. Never use a production database.

Only opaque synthetic mandate identifiers and installment reservations are
persisted. No card tokens, credentials, real consent documents or dispatch.
"""
from datetime import date
from decimal import Decimal
import re

from sqlalchemy import (
    CheckConstraint, Column, Date, Integer, MetaData, String, Table,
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
