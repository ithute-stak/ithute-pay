from datetime import datetime, timezone
import hashlib
import hmac
import json
import pytest

from providers.iveri.authentication import DigestCredentials, prepare_signed_enquiry
from providers.iveri.config import IVeriTestConfig

CONFIG = IVeriTestConfig("11111111-1111-4111-8111-111111111111",
                         "22222222-2222-4222-8222-222222222222")
NOW = datetime(2026, 12, 3, tzinfo=timezone.utc)
SECRET = "synthetic-secret"


def test_exact_bytes_and_no_dispatch():
    credentials = DigestCredentials(CONFIG, SECRET)
    p = prepare_signed_enquiry(credentials, reference="ref-1", now=NOW)
    assert p.digest == hmac.new(SECRET.encode("ascii"),
        (p.timestamp + "/api/transactions").encode("utf-8") + p.body,
        hashlib.sha256).hexdigest()
    assert json.loads(p.body)["Enquiry"]["Mode"] == "Test"
    assert not p.dispatch_enabled
    assert SECRET not in repr(credentials)
    assert p.digest not in repr(p)
    assert p.body.decode() not in repr(p)
    assert prepare_signed_enquiry(credentials, reference="ref-2", now=NOW).digest != p.digest


@pytest.mark.parametrize("secret", ["", " ", "é", "abc\n"])
def test_bad_secret(secret):
    with pytest.raises(ValueError):
        DigestCredentials(CONFIG, secret)


def test_invalid_inputs():
    credentials = DigestCredentials(CONFIG, SECRET)
    with pytest.raises(ValueError):
        prepare_signed_enquiry(credentials, reference="ref-1", now=NOW.replace(tzinfo=None))
    with pytest.raises(ValueError):
        prepare_signed_enquiry(credentials, reference="../bad", now=NOW)
