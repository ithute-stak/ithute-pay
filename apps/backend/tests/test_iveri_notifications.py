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
