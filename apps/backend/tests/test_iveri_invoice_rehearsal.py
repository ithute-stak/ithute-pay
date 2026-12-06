import pytest
from providers.iveri.invoice_rehearsal import SyntheticInvoice

INVOICE = "00000000-0000-4000-8000-000000000001"
PAYMENT = "00000000-0000-4000-8000-000000000002"
SECOND = "00000000-0000-4000-8000-000000000003"


def test_lifecycle():
    invoice = SyntheticInvoice(INVOICE, 2000)
    assert invoice.summary()["simulated_state"] == "unpaid"
    partial = invoice.record(PAYMENT, 750)
    assert partial.outstanding_minor == 1250
    assert partial.summary()["simulated_state"] == "partial"
    assert partial.record(PAYMENT, 750) is partial
    paid = partial.record(SECOND, 1250)
    assert paid.summary()["simulated_state"] == "paid"
    assert paid.outstanding_minor == 0
    assert invoice.paid_minor == 0
    for key in ("invoice_issued", "posting_enabled", "execution_authorized"):
        assert paid.summary()[key] is False
    assert paid.summary()["recognized_revenue_minor"] == 0
    assert paid.summary()["billable_minor"] == 0


@pytest.mark.parametrize("amount", [0, -1, True, 1.5, 2001])
def test_invalid_payment(amount):
    with pytest.raises(ValueError):
        SyntheticInvoice(INVOICE, 2000).record(PAYMENT, amount)


def test_conflict_and_overpayment():
    invoice = SyntheticInvoice(INVOICE, 2000).record(PAYMENT, 750)
    with pytest.raises(ValueError):
        invoice.record(PAYMENT, 751)
    with pytest.raises(ValueError):
        invoice.record(SECOND, 1251)
