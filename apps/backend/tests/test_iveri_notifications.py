import base64
import json
from decimal import Decimal
import pytest

from providers.iveri.notifications import ExpectedNotification, inspect_notification, compare_notification

APP = "22222222-2222-4222-8222-222222222222"
REQ = "44444444-4444-4444-8444-444444444444"
EXPECTED = ExpectedNotification(APP, "order-1", "attempt-1", Decimal("2000"))
XML = (f'<V_XML Version="2.0" Direction="Response"><Transaction ApplicationID="{APP}" '
       f'Command="Debit" Mode="Test" RequestID="{REQ}"><Result Status="0" Code="0"/>'
       '<MerchantReference>order-1</MerchantReference><MerchantTrace>attempt-1</MerchantTrace>'
       '<Amount>200000</Amount><Currency>LSL</Currency><PAN>synthetic-sensitive</PAN>'
       '</Transaction></V_XML>')


def body(xml=XML):
    return json.dumps({"Response": base64.b64encode(xml.encode()).decode()}).encode()


def test_success_never_posts():
    result = inspect_notification(body(), EXPECTED)
    assert result.outcome == "unverified_success"
    assert not result.posting_enabled
    assert "synthetic-sensitive" not in repr(result)


@pytest.mark.parametrize("original,changed", [
    ("200000", "100"), ("LSL", "ZAR"), ("order-1", "other"),
    ("attempt-1", "other"), ('Mode="Test"', 'Mode="Live"'),
    (APP, REQ),
])
def test_correlation(original, changed):
    assert inspect_notification(body(XML.replace(original, changed)), EXPECTED).outcome == "correlation_mismatch"


@pytest.mark.parametrize("payload", [
    b'{}', b'{"Response":"!"}', b'{"Response":"a","Response":"b"}',
    b'x' * 131073, body('<!DOCTYPE x [<!ENTITY x "x">]>' + XML),
    body(XML.replace('<Amount>200000</Amount>', '<Amount>200000</Amount><Amount>1</Amount>')),
])
def test_invalid(payload):
    assert inspect_notification(payload, EXPECTED).outcome == "invalid"


def test_duplicate_and_conflict():
    first = inspect_notification(body(), EXPECTED)
    assert compare_notification(first, inspect_notification(body(), EXPECTED)) == "duplicate"
    changed = inspect_notification(body(XML.replace('Status="0" Code="0"', 'Status="-1" Code="4"')), EXPECTED)
    assert changed.outcome == "unverified_review"
    assert compare_notification(first, changed) == "conflict"


def reconciliation_store(tmp_path):
    from sqlalchemy import create_engine
    from providers.iveri.loan_reconciliation import OfflineLoanReconciliation
    engine=create_engine("sqlite:///"+str(tmp_path/"loan.iveri-rehearsal.sqlite"))
    store=OfflineLoanReconciliation(engine)
    store.register_attempt(merchant_id="merchant",application_id=APP,attempt_id="a1",
        loan_reference="fixture-loan",installment_reference="fixture-installment",
        reference="order-1",trace="attempt-1",amount_minor=200000)
    return engine,store


LOAN_SCOPE=dict(merchant_id="merchant",application_id=APP,attempt_id="a1")


def test_durable_notification_and_allocation_preview(tmp_path):
    from providers.iveri.loan_reconciliation import OfflineLoanReconciliation
    engine,store=reconciliation_store(tmp_path)
    def preview(**changes):
        return store.allocation_preview(**LOAN_SCOPE,**{"outstanding_minor":250000,
            "installment_remaining_minor":200000,**changes})
    assert preview()["allocation_minor"]==0
    assert store.observe(**LOAN_SCOPE,body=body(XML.replace("200000","100")))["outcome"]=="correlation_mismatch"
    assert store.observe(**LOAN_SCOPE,body=body())["outcome"]=="unverified_success"
    engine.dispose()
    store=OfflineLoanReconciliation(engine)
    assert store.observe(**LOAN_SCOPE,body=body())["outcome"]=="duplicate"
    result=preview()
    assert result["allocation_minor"]==200000 and result["hypothetical_remaining_minor"]==50000
    assert not result["hypothetical_settled"]
    assert not any(result[k] for k in ("provider_authenticated","payment_verified",
        "loan_update_authorized","posting_enabled","dispatch_enabled","retry_authorized"))
    assert preview(outstanding_minor=200000)["hypothetical_settled"]
    assert preview(outstanding_minor=199999)["outcome"]=="excess_requires_review"
    assert preview(installment_remaining_minor=199999)["allocation_minor"]==0
    assert "synthetic-sensitive" not in str(result)
    changed=body(XML.replace('Status="0" Code="0"','Status="-1" Code="4"'))
    assert store.observe(**LOAN_SCOPE,body=changed)["outcome"]=="conflict"
    assert preview()["allocation_minor"]==0
    assert store.observe(**LOAN_SCOPE,body=body())["outcome"]=="duplicate"
    assert preview()["allocation_minor"]==0
    engine.dispose()


def test_concurrent_duplicates_only_one_observation(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    engine,store=reconciliation_store(tmp_path)
    with ThreadPoolExecutor(max_workers=2) as pool:
        result=list(pool.map(lambda _:store.observe(**LOAN_SCOPE,body=body())["outcome"],range(2)))
    assert sorted(result)==["duplicate","unverified_success"]
    engine.dispose()


def test_scope_and_multiple_provider_identities(tmp_path):
    engine,store=reconciliation_store(tmp_path)
    with pytest.raises(LookupError):
        store.observe(**{**LOAN_SCOPE,"merchant_id":"other"},body=body())
    assert store.observe(**LOAN_SCOPE,body=body())["outcome"]=="unverified_success"
    assert store.observe(**LOAN_SCOPE,body=body(XML.replace(REQ,"55555555-5555-4555-8555-555555555555")))["outcome"]=="multiple_provider_identities"
    assert store.allocation_preview(**LOAN_SCOPE,outstanding_minor=200000,installment_remaining_minor=200000)["allocation_minor"]==0
    engine.dispose()


def test_cross_attempt_provider_identity_quarantine(tmp_path):
    engine,store=reconciliation_store(tmp_path)
    store.register_attempt(merchant_id="merchant",application_id=APP,attempt_id="a2",
        loan_reference="fixture-loan",installment_reference="fixture-installment-2",
        reference="order-2",trace="attempt-2",amount_minor=200000)
    assert store.observe(**LOAN_SCOPE,body=body())["outcome"]=="unverified_success"
    other={**LOAN_SCOPE,"attempt_id":"a2"}
    assert store.observe(**other,body=body(XML.replace("order-1","order-2").replace("attempt-1","attempt-2")))["outcome"]=="conflict"
    for scope in (LOAN_SCOPE,other):
        assert store.allocation_preview(**scope,outstanding_minor=200000,installment_remaining_minor=200000)["allocation_minor"]==0
    engine.dispose()
