import pytest
from database.config.config import settings
from providers.iveri.authentication import DigestCredentials
from providers.iveri.config import IVeriTestConfig
from providers.iveri.credential_binding import seal_credentials, open_credentials, credential_revision
from services.crypto_service import encrypt_local_secret


def test_scope_and_rotation(monkeypatch):
    monkeypatch.setattr(settings,"DATA_ENCRYPTION_KEY","synthetic-test-encryption-key-only-12345")
    credentials = DigestCredentials(IVeriTestConfig("11111111-1111-4111-8111-111111111111",
        "22222222-2222-4222-8222-222222222222"),"synthetic-secret")
    scope = dict(merchant_id="merchant-one",application_id="application-one")
    first = seal_credentials(credentials,**scope)
    second = seal_credentials(credentials,**scope)
    assert credential_revision(first) != credential_revision(second)
    assert open_credentials(first,**scope) == credentials
    for changed in ({"merchant_id":"merchant-two"},{"application_id":"application-two"}):
        with pytest.raises(ValueError):
            open_credentials(first,**{**scope,**changed})
    for bad in (first[:20]+"X"+first[21:],encrypt_local_secret("{}")):
        with pytest.raises(ValueError):
            open_credentials(bad,**scope)
    monkeypatch.setattr(settings,"DATA_ENCRYPTION_KEY","")
    with pytest.raises(ValueError):
        open_credentials(first,**scope)
