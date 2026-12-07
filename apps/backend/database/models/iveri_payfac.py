"""Isolated, non-executable PayFac onboarding rehearsal records."""
from datetime import datetime
from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from database.base import Base, TimestampMixin


class IVeriPayfacProfile(Base, TimestampMixin):
    __tablename__ = "iveri_payfac_profiles"
    application_id: Mapped[str] = mapped_column(
        ForeignKey("applications.id", ondelete="RESTRICT"), primary_key=True)
    master_application_id: Mapped[str] = mapped_column(
        ForeignKey("applications.id", ondelete="RESTRICT"), nullable=False)
    master_profile_version: Mapped[int] = mapped_column(Integer, nullable=False)
    sub_id: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    city: Mapped[str] = mapped_column(String(64), nullable=False)
    region: Mapped[str] = mapped_column(String(64), nullable=False)
    postal_code: Mapped[str] = mapped_column(String(64), nullable=False)
    address: Mapped[str] = mapped_column(String(64), nullable=False)
    category_code: Mapped[str] = mapped_column(String(4), nullable=False)
    settlement_reference: Mapped[str] = mapped_column(String(36), nullable=False)
    funding_reference: Mapped[str] = mapped_column(String(36), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    proposed_by: Mapped[str] = mapped_column(String(36), nullable=False)
    reviewed_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    __table_args__ = (
        UniqueConstraint("sub_id", name="uq_iveri_payfac_sub_id"),
        UniqueConstraint("settlement_reference", name="uq_iveri_payfac_settlement_ref"),
        UniqueConstraint("funding_reference", name="uq_iveri_payfac_funding_ref"),
        CheckConstraint("application_id <> master_application_id", name="ck_iveri_payfac_distinct_app"),
        CheckConstraint("master_profile_version > 0", name="ck_iveri_payfac_master_version"),
        CheckConstraint("settlement_reference <> funding_reference", name="ck_iveri_payfac_distinct_refs"),
        CheckConstraint("state IN ('pending','reviewed','suspended')", name="ck_iveri_payfac_state"),
        CheckConstraint("(state = 'pending' AND reviewed_by IS NULL) OR "
                        "(state IN ('reviewed','suspended') AND reviewed_by IS NOT NULL "
                        "AND proposed_by <> reviewed_by)", name="ck_iveri_payfac_review"),
    )


class IVeriPayfacProfileHistory(Base, TimestampMixin):
    """Superseded company approval and immutable non-secret route descriptors."""
    __tablename__ = "iveri_payfac_profile_history"
    application_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("iveri_payfac_profiles.application_id", ondelete="RESTRICT"), primary_key=True)
    master_profile_version: Mapped[int] = mapped_column(Integer, primary_key=True)
    master_application_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("applications.id", ondelete="RESTRICT"), nullable=False)
    replacement_profile_version: Mapped[int] = mapped_column(Integer, nullable=False)
    sub_id: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    city: Mapped[str] = mapped_column(String(64), nullable=False)
    region: Mapped[str] = mapped_column(String(64), nullable=False)
    postal_code: Mapped[str] = mapped_column(String(64), nullable=False)
    address: Mapped[str] = mapped_column(String(64), nullable=False)
    category_code: Mapped[str] = mapped_column(String(4), nullable=False)
    settlement_reference: Mapped[str] = mapped_column(String(36), nullable=False)
    funding_reference: Mapped[str] = mapped_column(String(36), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    proposed_by: Mapped[str] = mapped_column(String(36), nullable=False)
    reviewed_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    superseded_by: Mapped[str] = mapped_column(String(36), nullable=False)
    original_created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    original_updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    __table_args__ = (
        CheckConstraint("application_id <> master_application_id AND settlement_reference <> funding_reference",
                        name="ck_payfac_profile_history_scope"),
        CheckConstraint("master_profile_version > 0 AND replacement_profile_version > master_profile_version",
                        name="ck_payfac_profile_history_version"),
        CheckConstraint("(state = 'pending' AND reviewed_by IS NULL) OR "
                        "(state = 'reviewed' AND reviewed_by IS NOT NULL AND proposed_by <> reviewed_by)",
                        name="ck_payfac_profile_history_review"),
    )


class IVeriPayfacRecurringMapping(Base, TimestampMixin):
    """Optional reviewed recurring role alongside the existing initial role."""
    __tablename__ = "iveri_payfac_recurring_mappings"
    application_id: Mapped[str] = mapped_column(
        ForeignKey("iveri_payfac_profiles.application_id", ondelete="RESTRICT"), primary_key=True)
    recurring_application_id: Mapped[str] = mapped_column(
        ForeignKey("applications.id", ondelete="RESTRICT"), nullable=False)
    recurring_profile_version: Mapped[int] = mapped_column(Integer, nullable=False)
    proposed_by: Mapped[str] = mapped_column(String(36), nullable=False)
    reviewed_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    __table_args__ = (
        CheckConstraint("application_id <> recurring_application_id", name="ck_payfac_recurring_distinct"),
        CheckConstraint("recurring_profile_version > 0", name="ck_payfac_recurring_version"),
        CheckConstraint("reviewed_by IS NULL OR proposed_by <> reviewed_by",
                        name="ck_payfac_recurring_review"),
    )


class IVeriPayfacRecurringMappingHistory(Base, TimestampMixin):
    """Superseded recurring role approvals: immutable, non-secret local evidence."""
    __tablename__ = "iveri_payfac_recurring_mapping_history"
    application_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("iveri_payfac_recurring_mappings.application_id", ondelete="RESTRICT"), primary_key=True)
    recurring_profile_version: Mapped[int] = mapped_column(Integer, primary_key=True)
    recurring_application_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("applications.id", ondelete="RESTRICT"), nullable=False)
    replacement_profile_version: Mapped[int] = mapped_column(Integer, nullable=False)
    proposed_by: Mapped[str] = mapped_column(String(36), nullable=False)
    reviewed_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    superseded_by: Mapped[str] = mapped_column(String(36), nullable=False)
    original_created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    original_updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    __table_args__ = (
        CheckConstraint("application_id <> recurring_application_id", name="ck_payfac_rec_history_scope"),
        CheckConstraint("recurring_profile_version > 0 AND replacement_profile_version > recurring_profile_version",
                        name="ck_payfac_rec_history_version"),
        CheckConstraint("reviewed_by IS NULL OR proposed_by <> reviewed_by", name="ck_payfac_rec_history_review"),
    )


class IVeriPayfacInstallmentRoute(Base, TimestampMixin):
    """Immutable local routing evidence, never a provider token binding or payment."""
    __tablename__ = "iveri_payfac_installment_routes"
    installment_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("card_installments.id", ondelete="RESTRICT"), primary_key=True)
    draft_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("collection_drafts.id", ondelete="RESTRICT"), nullable=False)
    application_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("iveri_payfac_recurring_mappings.application_id", ondelete="RESTRICT"), nullable=False)
    initial_application_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("applications.id", ondelete="RESTRICT"), nullable=False)
    recurring_application_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("applications.id", ondelete="RESTRICT"), nullable=False)
    initial_profile_version: Mapped[int] = mapped_column(Integer, nullable=False)
    recurring_profile_version: Mapped[int] = mapped_column(Integer, nullable=False)
    sub_id: Mapped[str] = mapped_column(String(64), nullable=False)
    settlement_model: Mapped[str] = mapped_column(String(24), nullable=False, default="provider_direct")
    __table_args__ = (
        UniqueConstraint("draft_id", name="uq_payfac_installment_draft"),
        CheckConstraint("application_id <> initial_application_id AND application_id <> recurring_application_id "
                        "AND initial_application_id <> recurring_application_id", name="ck_payfac_installment_roles"),
        CheckConstraint("initial_profile_version > 0 AND recurring_profile_version > 0",
                        name="ck_payfac_installment_versions"),
        CheckConstraint("sub_id LIKE 'TEST-%' AND settlement_model = 'provider_direct'",
                        name="ck_payfac_installment_rehearsal"),
    )


class IVeriPayfacLoanBinding(Base, TimestampMixin):
    """Historical linkage to one exact lender assertion and local route; not payment proof."""
    __tablename__ = "iveri_payfac_loan_bindings"
    hold_id: Mapped[str] = mapped_column(String(36),
        ForeignKey("loan_repayment_holds.id", ondelete="RESTRICT"), primary_key=True)
    snapshot_id: Mapped[str] = mapped_column(String(36),
        ForeignKey("lender_repayment_snapshots.id", ondelete="RESTRICT"), nullable=False)
    route_installment_id: Mapped[str] = mapped_column(String(36),
        ForeignKey("iveri_payfac_installment_routes.installment_id", ondelete="RESTRICT"), nullable=False)
    reserved_from_version: Mapped[int] = mapped_column(Integer, nullable=False)
    __table_args__ = (
        UniqueConstraint("snapshot_id", name="uq_payfac_loan_snapshot"),
        UniqueConstraint("route_installment_id", name="uq_payfac_loan_route"),
        CheckConstraint("reserved_from_version BETWEEN 0 AND 2147483646", name="ck_payfac_loan_version"),
    )


class IVeriPayfacCommissionDestination(Base, TimestampMixin):
    """One immutable synthetic master destination; review is not bank verification."""
    __tablename__ = "iveri_payfac_commission_destinations"
    master_application_id: Mapped[str] = mapped_column(String(36),
        ForeignKey("applications.id", ondelete="RESTRICT"), primary_key=True)
    singleton_key: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    master_profile_version: Mapped[int] = mapped_column(Integer, nullable=False)
    account_reference: Mapped[str] = mapped_column(String(36), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    proposed_by: Mapped[str] = mapped_column(String(36), nullable=False)
    reviewed_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    __table_args__ = (
        UniqueConstraint("singleton_key", name="uq_payfac_commission_singleton"),
        UniqueConstraint("account_reference", name="uq_payfac_commission_ref"),
        CheckConstraint("singleton_key = 1 AND master_profile_version > 0", name="ck_payfac_commission_scope"),
        CheckConstraint("(state = 'pending' AND reviewed_by IS NULL) OR "
                        "(state IN ('reviewed','suspended') AND reviewed_by IS NOT NULL "
                        "AND proposed_by <> reviewed_by)", name="ck_payfac_commission_review"),
    )


class IVeriPayfacCommissionDestinationHistory(Base, TimestampMixin):
    """Superseded synthetic commission destination approvals, never bank evidence."""
    __tablename__ = "iveri_payfac_commission_history"
    master_application_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("iveri_payfac_commission_destinations.master_application_id", ondelete="RESTRICT"),
        primary_key=True)
    master_profile_version: Mapped[int] = mapped_column(Integer, primary_key=True)
    replacement_profile_version: Mapped[int] = mapped_column(Integer, nullable=False)
    account_reference: Mapped[str] = mapped_column(String(36), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    proposed_by: Mapped[str] = mapped_column(String(36), nullable=False)
    reviewed_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    superseded_by: Mapped[str] = mapped_column(String(36), nullable=False)
    original_created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    original_updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    __table_args__ = (
        CheckConstraint("master_profile_version > 0 AND replacement_profile_version > master_profile_version",
                        name="ck_payfac_comm_history_version"),
        CheckConstraint("(state = 'pending' AND reviewed_by IS NULL) OR "
                        "(state = 'reviewed' AND reviewed_by IS NOT NULL AND proposed_by <> reviewed_by)",
                        name="ck_payfac_comm_history_review"),
    )


class IVeriPayfacSplitEvidence(Base, TimestampMixin):
    """One matched synthetic report per installment; never a bank receipt or posting."""
    __tablename__ = "iveri_payfac_split_evidence"
    installment_id: Mapped[str] = mapped_column(String(36),
        ForeignKey("iveri_payfac_installment_routes.installment_id", ondelete="RESTRICT"), primary_key=True)
    fee_installment_id: Mapped[str] = mapped_column(String(36),
        ForeignKey("card_installment_fee_snapshots.installment_id", ondelete="RESTRICT"), nullable=False)
    master_application_id: Mapped[str] = mapped_column(String(36),
        ForeignKey("iveri_payfac_commission_destinations.master_application_id", ondelete="RESTRICT"), nullable=False)
    report_reference: Mapped[str] = mapped_column(String(36), nullable=False)
    company_reference: Mapped[str] = mapped_column(String(36), nullable=False)
    commission_reference: Mapped[str] = mapped_column(String(36), nullable=False)
    gross_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    provider_cost_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    company_bank_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    platform_bank_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    reported_by: Mapped[str] = mapped_column(String(36), nullable=False)
    __table_args__ = (
        UniqueConstraint("report_reference", name="uq_payfac_split_report"),
        CheckConstraint("installment_id = fee_installment_id AND company_reference <> commission_reference",
                        name="ck_payfac_split_scope"),
        CheckConstraint("gross_minor BETWEEN 1 AND 9999999999 AND provider_cost_minor >= 0 AND "
                        "company_bank_minor >= 0 AND platform_bank_minor >= 0 AND "
                        "gross_minor = provider_cost_minor + company_bank_minor + platform_bank_minor",
                        name="ck_payfac_split_amounts"),
    )


class IVeriPayfacDisbursement(Base, TimestampMixin):
    """Immutable synthetic loan instruction; never an executable payout."""
    __tablename__ = "iveri_payfac_disbursements"
    merchant_id: Mapped[str] = mapped_column(String(36),
        ForeignKey("merchants.id", ondelete="RESTRICT"), primary_key=True)
    loan_reference: Mapped[str] = mapped_column(String(36), primary_key=True)
    application_id: Mapped[str] = mapped_column(String(36),
        ForeignKey("iveri_payfac_profiles.application_id", ondelete="RESTRICT"), nullable=False)
    master_application_id: Mapped[str] = mapped_column(String(36),
        ForeignKey("applications.id", ondelete="RESTRICT"), nullable=False)
    master_profile_version: Mapped[int] = mapped_column(Integer, nullable=False)
    sub_id: Mapped[str] = mapped_column(String(64), nullable=False)
    funding_reference: Mapped[str] = mapped_column(String(36), nullable=False)
    borrower_reference: Mapped[str] = mapped_column(String(36), nullable=False)
    principal_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    commission_bps: Mapped[int] = mapped_column(Integer, nullable=False)
    commission_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    provider_cost_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    lender_debit_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    proposed_by: Mapped[str] = mapped_column(String(36), nullable=False)
    reviewed_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    __table_args__ = (
        CheckConstraint("application_id <> master_application_id AND master_profile_version > 0 "
                        "AND sub_id LIKE 'TEST-%' AND funding_reference <> borrower_reference",
                        name="ck_payfac_disbursement_route"),
        CheckConstraint("principal_minor BETWEEN 1 AND 9999999999 "
                        "AND commission_bps BETWEEN 0 AND 10000 "
                        "AND commission_minor BETWEEN 0 AND principal_minor "
                        "AND commission_minor = (principal_minor * commission_bps + 5000) / 10000 "
                        "AND provider_cost_minor BETWEEN 0 AND 9999999999 "
                        "AND lender_debit_minor = principal_minor + commission_minor + provider_cost_minor",
                        name="ck_payfac_disbursement_amounts"),
        CheckConstraint("(state = 'pending' AND reviewed_by IS NULL) OR "
                        "(state = 'reviewed' AND reviewed_by IS NOT NULL AND proposed_by <> reviewed_by)",
                        name="ck_payfac_disbursement_review"),
    )


class IVeriPayfacBeneficiary(Base, TimestampMixin):
    """Reviewed synthetic beneficiary mapping; not proof of bank account ownership."""
    __tablename__ = "iveri_payfac_beneficiaries"
    application_id: Mapped[str] = mapped_column(String(36),
        ForeignKey("iveri_payfac_profiles.application_id", ondelete="RESTRICT"), primary_key=True)
    borrower_reference: Mapped[str] = mapped_column(String(36), primary_key=True)
    account_reference: Mapped[str] = mapped_column(String(36), nullable=False)
    master_application_id: Mapped[str] = mapped_column(String(36),
        ForeignKey("applications.id", ondelete="RESTRICT"), nullable=False)
    master_profile_version: Mapped[int] = mapped_column(Integer, nullable=False)
    sub_id: Mapped[str] = mapped_column(String(64), nullable=False)
    funding_reference: Mapped[str] = mapped_column(String(36), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    proposed_by: Mapped[str] = mapped_column(String(36), nullable=False)
    reviewed_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    suspended_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    __table_args__ = (
        UniqueConstraint("account_reference", name="uq_payfac_beneficiary_account"),
        CheckConstraint("application_id <> master_application_id AND master_profile_version > 0 "
                        "AND sub_id LIKE 'TEST-%' AND borrower_reference <> account_reference "
                        "AND funding_reference <> account_reference AND funding_reference <> borrower_reference",
                        name="ck_payfac_beneficiary_route"),
        CheckConstraint("(state = 'pending' AND reviewed_by IS NULL AND suspended_by IS NULL) OR "
                        "(state = 'reviewed' AND reviewed_by IS NOT NULL AND proposed_by <> reviewed_by "
                        "AND suspended_by IS NULL) OR (state = 'suspended' AND suspended_by IS NOT NULL "
                        "AND (reviewed_by IS NULL OR proposed_by <> reviewed_by))",
                        name="ck_payfac_beneficiary_review"),
    )


class IVeriPayfacBeneficiaryHistory(Base, TimestampMixin):
    """Archived synthetic beneficiary approvals; never a bank ownership assertion."""
    __tablename__ = "iveri_payfac_beneficiary_history"
    application_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    borrower_reference: Mapped[str] = mapped_column(String(36), primary_key=True)
    master_profile_version: Mapped[int] = mapped_column(Integer, primary_key=True)
    replacement_profile_version: Mapped[int] = mapped_column(Integer, nullable=False)
    account_reference: Mapped[str] = mapped_column(String(36), nullable=False)
    master_application_id: Mapped[str] = mapped_column(String(36),
        ForeignKey("applications.id", ondelete="RESTRICT"), nullable=False)
    sub_id: Mapped[str] = mapped_column(String(64), nullable=False)
    funding_reference: Mapped[str] = mapped_column(String(36), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    proposed_by: Mapped[str] = mapped_column(String(36), nullable=False)
    reviewed_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    superseded_by: Mapped[str] = mapped_column(String(36), nullable=False)
    original_created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    original_updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(["application_id", "borrower_reference"],
            ["iveri_payfac_beneficiaries.application_id", "iveri_payfac_beneficiaries.borrower_reference"],
            ondelete="RESTRICT", name="fk_payfac_ben_history_beneficiary"),
        CheckConstraint("application_id <> master_application_id AND sub_id LIKE 'TEST-%' "
                        "AND borrower_reference <> account_reference AND funding_reference <> account_reference "
                        "AND funding_reference <> borrower_reference", name="ck_payfac_ben_history_scope"),
        CheckConstraint("master_profile_version > 0 AND replacement_profile_version > master_profile_version",
                        name="ck_payfac_ben_history_version"),
        CheckConstraint("(state = 'pending' AND reviewed_by IS NULL) OR "
                        "(state = 'reviewed' AND reviewed_by IS NOT NULL AND proposed_by <> reviewed_by)",
                        name="ck_payfac_ben_history_review"),
    )
