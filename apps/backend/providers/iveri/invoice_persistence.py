"""Offline invoice persistence. Caller owns the transaction and authorization."""
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from database.models.iveri_invoice_rehearsal import (
    IVeriSyntheticInvoice as Invoice,
    IVeriSyntheticInvoicePayment as Payment,
)
from providers.iveri.invoice_rehearsal import _amount, _reference


def _create_invoice(session, application_id, reference, total_minor):
    _reference(reference)
    _amount(total_minor)
    with session.begin_nested():
        existing = session.scalar(select(Invoice).where(
            Invoice.application_id == application_id, Invoice.reference == reference))
        if existing is not None:
            if existing.total_minor != total_minor:
                raise ValueError("Conflicting invoice reference")
            return existing
        invoice = Invoice(application_id=application_id, reference=reference,
                          total_minor=total_minor, paid_minor=0, billable_minor=0,
                          currency="LSL")
        session.add(invoice)
        session.flush()
        return invoice


def _allocate_payment(session, application_id, invoice_id, reference, amount_minor):
    """Serialize invoice allocations; unique-reference races roll back the savepoint."""
    _reference(reference)
    _amount(amount_minor)
    with session.begin_nested():
        invoice = session.scalar(select(Invoice).where(
            Invoice.application_id == application_id, Invoice.id == invoice_id
        ).with_for_update().execution_options(populate_existing=True))
        if invoice is None:
            raise ValueError("Invoice not found")
        existing = session.scalar(select(Payment).where(
            Payment.application_id == application_id, Payment.reference == reference))
        if existing is not None:
            if existing.invoice_id != invoice_id or existing.amount_minor != amount_minor:
                raise ValueError("Conflicting payment reference")
            return existing
        result = session.execute(update(Invoice).where(
            Invoice.application_id == application_id,
            Invoice.id == invoice_id,
            Invoice.paid_minor <= Invoice.total_minor - amount_minor,
            Invoice.billable_minor == 0,
        ).values(paid_minor=Invoice.paid_minor + amount_minor))
        if result.rowcount != 1:
            raise ValueError("Overpayment or invalid invoice")
        payment = Payment(application_id=application_id, invoice_id=invoice_id,
                          reference=reference, amount_minor=amount_minor)
        session.add(payment)
        session.flush()
        session.refresh(invoice)
        return payment


def create_invoice(session, application_id, reference, total_minor):
    try:
        return _create_invoice(session, application_id, reference, total_minor)
    except IntegrityError:
        existing = session.scalar(select(Invoice).where(
            Invoice.application_id == application_id, Invoice.reference == reference))
        if existing is None:
            raise
        if existing.total_minor != total_minor:
            raise ValueError("Conflicting invoice reference")
        return existing


def allocate_payment(session, application_id, invoice_id, reference, amount_minor):
    try:
        return _allocate_payment(session, application_id, invoice_id, reference, amount_minor)
    except IntegrityError:
        existing = session.scalar(select(Payment).where(
            Payment.application_id == application_id, Payment.reference == reference))
        if existing is None:
            raise
        if existing.invoice_id != invoice_id or existing.amount_minor != amount_minor:
            raise ValueError("Conflicting payment reference")
        return existing
