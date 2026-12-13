"""Immutable external lending company identity, separate from public payment routing."""
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from database.base import Base, TimestampMixin, uuid_str


class LendingCompanyBinding(Base, TimestampMixin):
    __tablename__ = "lending_company_bindings"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    platform: Mapped[str] = mapped_column(String(40), nullable=False)
    external_company_id: Mapped[str] = mapped_column(String(36), nullable=False)
    merchant_id: Mapped[str] = mapped_column(
        ForeignKey("merchants.id", ondelete="RESTRICT"), nullable=False, unique=True)
    application_id: Mapped[str] = mapped_column(
        ForeignKey("applications.id", ondelete="RESTRICT"), nullable=False, unique=True)
    contract_id: Mapped[str] = mapped_column(
        ForeignKey("tenant_merchant_contracts.id", ondelete="RESTRICT"), nullable=False, unique=True)
    environment: Mapped[str] = mapped_column(String(10), nullable=False, default="test")
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="pending")
    created_by: Mapped[str] = mapped_column(String(36), nullable=False)
    activated_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("platform", "external_company_id", "environment", name="uq_lending_company_identity"),
        CheckConstraint("environment = 'test'", name="ck_lending_company_test_only"),
        CheckConstraint("status IN ('pending', 'active', 'disabled')", name="ck_lending_company_status"),
        CheckConstraint("status <> 'active' OR (activated_by IS NOT NULL AND activated_at IS NOT NULL)",
                        name="ck_lending_company_reviewed"),
    )
