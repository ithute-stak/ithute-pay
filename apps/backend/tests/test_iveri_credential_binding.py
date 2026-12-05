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
    # Always change the encoded ciphertext, even when the random character is X.
    tampered = first[:20] + ("Y" if first[20] == "X" else "X") + first[21:]
    assert tampered != first
    for bad in (tampered,encrypt_local_secret("{}")):
        with pytest.raises(ValueError):
            open_credentials(bad,**scope)
    monkeypatch.setattr(settings,"DATA_ENCRYPTION_KEY","")
    with pytest.raises(ValueError):
        open_credentials(first,**scope)


def test_credential_envelope_rejects_ambiguous_fields(monkeypatch):
    import json
    from services.crypto_service import decrypt_local_secret
    monkeypatch.setattr(settings,"DATA_ENCRYPTION_KEY","synthetic-test-encryption-key-only-12345")
    cfg=IVeriTestConfig("11111111-1111-4111-8111-111111111111","22222222-2222-4222-8222-222222222222")
    scope=dict(merchant_id="merchant-one",application_id="application-one")
    ciphertext=seal_credentials(DigestCredentials(cfg,"synthetic-secret"),**scope)
    clear=decrypt_local_secret(ciphertext)
    extra=json.dumps({**json.loads(clear),"unexpected":"private-sentinel"})
    duplicate=clear[:-1]+',"schema":1}'
    for bad in (encrypt_local_secret(extra),encrypt_local_secret(duplicate),"x"*8193,"é"):
        with pytest.raises(ValueError,match="Invalid scoped credentials"):
            open_credentials(bad,**scope)
    with pytest.raises(ValueError):
        DigestCredentials(cfg,"x"*513)
    with pytest.raises(ValueError):
        DigestCredentials(object(),"synthetic-secret")
