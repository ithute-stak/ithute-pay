from dataclasses import replace
from datetime import datetime, timezone, timedelta
import pytest
from providers.iveri.authentication import DigestCredentials, prepare_signed_enquiry
from providers.iveri.config import IVeriTestConfig
from providers.iveri.outbound_guard import validate_test_enquiry

CREDENTIALS = DigestCredentials(IVeriTestConfig("11111111-1111-4111-8111-111111111111",
    "22222222-2222-4222-8222-222222222222"), "synthetic-secret")
NOW = datetime(2026,12,4,tzinfo=timezone.utc)


def test_exact_enquiry_only():
    plan = prepare_signed_enquiry(CREDENTIALS,reference="ref-1",now=NOW)
    result = validate_test_enquiry(CREDENTIALS,plan,reference="ref-1",now=NOW)
    assert len(result.body_fingerprint)==64 and result.dispatch_enabled is False
    for changed in (
        replace(plan,endpoint="https://example.com/api/transactions"),
        replace(plan,endpoint=plan.endpoint+"?other=1"),
        replace(plan,body=plan.body.replace(b'"Test"',b'"Live"')),
        replace(plan,body=plan.body.replace(b'"TransactionStatus"',b'"Debit"')),
        replace(plan,body=plan.body+b" "),
        replace(plan,digest="0"*64),
        replace(plan,dispatch_enabled=True),
    ):
        with pytest.raises(ValueError):
            validate_test_enquiry(CREDENTIALS,changed,reference="ref-1",now=NOW)
    with pytest.raises(ValueError):
        validate_test_enquiry(CREDENTIALS,plan,reference="ref-2",now=NOW)
    with pytest.raises(ValueError):
        validate_test_enquiry(CREDENTIALS,plan,reference="ref-1",now=NOW+timedelta(seconds=61))
    with pytest.raises(ValueError):
        validate_test_enquiry(CREDENTIALS,plan,reference="ref-1",now=NOW-timedelta(seconds=6))
