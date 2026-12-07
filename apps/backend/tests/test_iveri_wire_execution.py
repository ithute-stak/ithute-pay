from dataclasses import replace
from datetime import datetime,timezone,timedelta
from decimal import Decimal
import hashlib
import json
import httpx
import pytest

from providers.iveri.authentication import DigestCredentials
from providers.iveri.cards import CardToken
from providers.iveri.config import IVeriTestConfig
from providers.iveri.contracts import digest_token,TRANSACTION_PATH
from providers.iveri.refunds import OriginalFixture
from providers.iveri.wire_execution import prepare_command,execute_fixture

APP="22222222-2222-4222-8222-222222222222"
REQ="44444444-4444-4444-8444-444444444444"
TOKEN="33333333-3333-4333-8333-333333333333"
CREDS=DigestCredentials(IVeriTestConfig("11111111-1111-4111-8111-111111111111",APP),"synthetic-secret")
CARD=CardToken(TOKEN,"1234........5678","1229")
NOW=datetime(2026,12,4,tzinfo=timezone.utc)
ORIGINAL=OriginalFixture("merchant-fixture",APP,TOKEN,REQ,"original-trace","LSL",Decimal("20"),"captured")

def terms(command):
    if command=="Debit":
        return dict(token=CARD,amount=Decimal("20"),reference="fixture-debit",trace="fixture-trace")
    original=replace(ORIGINAL,state="authorized") if command=="AuthorisationReversal" else ORIGINAL
    args=dict(original=original,merchant_id="merchant-fixture")
    if command=="Credit":
        args.update(amount=Decimal("5"),provider_cost=Decimal("0"),reference="fixture-refund",trace="refund-trace")
    return args

def run(command,scenario):
    args=terms(command)
    prepared=prepare_command(CREDS,command,now=NOW,**args)
    seen=[]
    def handler(request):
        seen.append(request)
        assert request.content==prepared.body
        assert request.method=="POST" and request.url.path==TRANSACTION_PATH
        assert "authenticationtoken" not in request.headers
        assert "authenticationkey" not in request.headers
        sent=json.loads(request.content)["Transaction"]
        assert sent["Mode"]=="Test" and sent["Command"]==command
        if scenario=="timeout":
            raise httpx.ReadTimeout("private-fixture")
        if scenario=="redirect":
            return httpx.Response(302,headers={"location":"https://example.invalid"})
        if scenario=="duplicate":
            return httpx.Response(200,content=b'{"Version":"2.0","Version":"2.0"}')
        if scenario=="compressed":
            return httpx.Response(200,headers={"content-encoding":"br"},stream=httpx.ByteStream(b"bad"))
        got={**sent,"RequestID":"55555555-5555-4555-8555-555555555555","Currency":"LSL",
            "Result":{"Status":"0","Code":"0"}}
        if scenario=="wrong_scope":
            got["ApplicationID"]="66666666-6666-4666-8666-666666666666"
        if scenario=="wrong_original":
            got["OriginalRequestID" if command=="Void" else "TransactionIndex"]="66666666-6666-4666-8666-666666666666"
        if scenario=="declined":
            got["Result"]={"Status":"-1","Code":"4"}
        payload={"Version":"2.0","Direction":"Response","Transaction":got}
        if scenario=="mixed_operation":
            payload["enquiry"]={}
        if scenario=="ambiguous_request_id":
            got["requestid"]=REQ
        if scenario=="ambiguous_result":
            got["Result"]["status"]="-1"
        if scenario=="duplicate_result":
            raw=json.dumps(payload).replace('"Status": "0"', '"Status": "-1", "Status": "0"')
            return httpx.Response(200,content=raw.encode())
        return httpx.Response(200,json=payload)
    result=execute_fixture(CREDS,prepared,now=NOW,transport=httpx.MockTransport(handler),**args)
    assert len(seen)==1
    assert result.source=="offline_fixture"
    assert not any((result.retry_authorized,result.payment_verified,result.provider_certified,
                    result.execution_authorized,result.posting_enabled))
    assert CREDS.secret not in repr(prepared) and TOKEN not in repr(prepared)
    return result

@pytest.mark.parametrize("command",["Debit","Credit","AuthorisationReversal","Void"])
@pytest.mark.parametrize("scenario,outcome",[
    ("approved","reported_approved"),("declined","review_required"),
    ("timeout","unknown"),("redirect","unknown"),("duplicate","unknown"),("compressed","unknown"),
    ("mixed_operation","unknown"),("ambiguous_request_id","unknown"),
    ("ambiguous_result","unknown"),("duplicate_result","unknown"),
])
def test_execution(command,scenario,outcome):
    assert run(command,scenario).outcome==outcome

@pytest.mark.parametrize("command",["Credit","AuthorisationReversal","Void"])
def test_linked_original_mismatch(command):
    assert run(command,"wrong_original").outcome=="correlation_mismatch"
    assert run(command,"wrong_scope").outcome=="correlation_mismatch"

def test_exact_signed_packet_and_tampering():
    args=terms("Debit")
    prepared=prepare_command(CREDS,"Debit",now=NOW,**args)
    assert prepared.body_sha256==hashlib.sha256(prepared.body).hexdigest()
    assert prepared.digest==digest_token(CREDS.secret,prepared.timestamp,TRANSACTION_PATH,"",prepared.body)
    transport=httpx.MockTransport(lambda r:pytest.fail("Invalid packet must not be sent"))
    for changed in (replace(prepared,body=prepared.body+b" "),replace(prepared,digest="0"*64),
                    replace(prepared,body_sha256="0"*64),replace(prepared,dispatch_enabled=True),
                    replace(prepared,endpoint="https://example.invalid"),replace(prepared,command="Void")):
        with pytest.raises(ValueError):
            execute_fixture(CREDS,changed,now=NOW,transport=transport,**args)
    with pytest.raises(ValueError):
        execute_fixture(CREDS,prepared,now=NOW+timedelta(seconds=61),transport=transport,**args)
    with pytest.raises(ValueError):
        execute_fixture(CREDS,prepared,now=NOW,transport=transport,**{**args,"amount":Decimal("21")})
    with httpx.HTTPTransport() as real:
        with pytest.raises(ValueError):
            execute_fixture(CREDS,prepared,now=NOW,transport=real,**args)

def test_refund_and_invalid_command_rejected():
    with pytest.raises(ValueError):
        prepare_command(CREDS,"Credit",now=NOW,**{**terms("Credit"),"amount":Decimal("21")})
    with pytest.raises(ValueError):
        prepare_command(CREDS,"AuthorisationReversal",now=NOW,original=ORIGINAL,merchant_id="merchant-fixture")
    with pytest.raises(ValueError):
        prepare_command(CREDS,"Void",now=NOW,original=ORIGINAL,merchant_id="wrong")
    with pytest.raises(ValueError):
        prepare_command(CREDS,"Debit",now=NOW,**{**terms("Debit"),"trace":"fixture-debit"})


@pytest.mark.parametrize("failure",[None,"timeout","interrupted"])
def test_committed_command_claim(tmp_path,monkeypatch,failure):
    from sqlalchemy import create_engine,select,func
    from sqlalchemy.orm import sessionmaker
    from database.base import Base
    from database.config.config import settings
    from database.models import Merchant,Application,ProviderConfiguration,PaymentIntent,JournalEntry
    from database.models.iveri import IVeriCommandClaim
    from providers.iveri.credential_binding import seal_credentials
    from providers.iveri.draft_service import create_draft
    from providers.iveri.preparation import prepare_test_attempt
    from providers.iveri.command_claims import run_claimed_fixture,inspect_claim
    from providers.iveri.rehearsal_store import run_prepared_fixture
    monkeypatch.setattr(settings,"DATA_ENCRYPTION_KEY","synthetic-test-encryption-key-only-12345")
    engine=create_engine("sqlite:///"+str(tmp_path/"claim.db"))
    Base.metadata.create_all(engine)
    sessions=sessionmaker(bind=engine)
    with sessions.begin() as db:
        merchant=Merchant(name="Command fixture",slug="command-fixture")
        db.add(merchant);db.flush()
        app=Application(merchant_id=merchant.id,name="Test",environment="test")
        db.add(app);db.flush()
        scope=dict(merchant_id=merchant.id,application_id=app.id)
        db.add(ProviderConfiguration(**scope,provider="iveri",environment="sandbox",
            mode="disabled",enabled=False,api_key_ciphertext=seal_credentials(CREDS,**scope)))
        db.flush()
        draft=create_draft(db,**scope,key="fixture",reference="private-fixture-reference",amount=Decimal("20"))
        args=dict(**scope,draft_id=draft.id)
        prepare_test_attempt(db,**args,estimated_provider_cost=Decimal("1"))
    calls=[]
    def handler(request):
        calls.append(request)
        with sessions() as db:
            claim=inspect_claim(db,**args)
            assert claim["state"]=="claimed" and claim["outcome"]=="reconciliation_required"
        sent=json.loads(request.content)["Transaction"]
        assert sent["Mode"]=="Test" and sent["Amount"]=="2000"
        assert "private-fixture-reference" not in request.content.decode()
        if failure=="interrupted":
            raise RuntimeError("simulated process interruption")
        if failure=="timeout":
            raise httpx.ReadTimeout("simulated timeout")
        return httpx.Response(200,json={"Version":"2.0","Direction":"Response","Transaction":{
            **sent,"RequestID":REQ,"TransactionIndex":TOKEN,"Result":{"Status":"0","Code":"0"}}})
    def run():
        return run_claimed_fixture(sessions,**args,now=NOW,transport=httpx.MockTransport(handler))
    if failure=="interrupted":
        with pytest.raises(RuntimeError,match="interruption"):
            run()
        expected="reconciliation_required"
    else:
        expected="unknown" if failure=="timeout" else "reported_approved"
        assert run()["outcome"]==expected
    engine.dispose()
    result=run()
    assert result["outcome"]==expected and len(calls)==1
    assert not any(result[k] for k in ("retry_authorized","payment_verified","provider_certified",
        "execution_authorized","posting_enabled"))
    with sessions() as db:
        assert inspect_claim(db,**args)==result
        with pytest.raises(ValueError):
            inspect_claim(db,**{**args,"merchant_id":"other"})
        with pytest.raises(ValueError):
            run_prepared_fixture(db,**args,now=NOW,debit_transport=httpx.MockTransport(handler),
                status_transport=httpx.MockTransport(handler))
        assert db.scalar(select(func.count()).select_from(IVeriCommandClaim))==1
        assert db.scalar(select(func.count()).select_from(PaymentIntent))==0
        assert db.scalar(select(func.count()).select_from(JournalEntry))==0
    assert len(calls)==1
    engine.dispose()
