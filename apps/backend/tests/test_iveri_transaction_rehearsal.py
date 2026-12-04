from datetime import datetime, timezone
from decimal import Decimal
import json
import httpx
import pytest
from providers.iveri.authentication import DigestCredentials
from providers.iveri.cards import CardToken
from providers.iveri.config import IVeriTestConfig
from providers.iveri.transaction_rehearsal import rehearse_tokenized_debit, MAX_RESPONSE

APP="22222222-2222-4222-8222-222222222222"
REQ="44444444-4444-4444-8444-444444444444"
TOKEN="33333333-3333-4333-8333-333333333333"
CREDS=DigestCredentials(IVeriTestConfig("11111111-1111-4111-8111-111111111111",APP),"synthetic-secret")
CARD=CardToken(TOKEN,"1234........5678","1229")
NOW=datetime(2026,12,4,tzinfo=timezone.utc)


def scenario(debit="approved",status="approved",**overrides):
    calls=[]
    def tx(request):
        payload=json.loads(request.content)
        calls.append(payload["Transaction"]["Command"])
        assert str(request.url)=="https://portal.nedsecure.co.za/api/transactions"
        assert payload["Transaction"]["Mode"]=="Test"
        assert payload["Transaction"]["PANFormat"]=="TransactionIndex"
        assert request.headers["accept-encoding"]=="identity"
        if debit=="timeout":
            raise httpx.ReadTimeout("private-sentinel")
        if debit=="oversized":
            return httpx.Response(200,content=b"x"*(MAX_RESPONSE+1))
        if debit=="duplicate":
            return httpx.Response(200,content=b'{"Version":"2.0","Version":"2.0"}')
        if debit=="redirect":
            return httpx.Response(302,headers={"location":"https://example.invalid"})
        data={**payload["Transaction"],"RequestID":REQ,"TransactionIndex":TOKEN,
              "Result":{"Status":"0","Code":"0"}}
        if debit=="declined":
            data["Result"]={"Status":"1","Code":"5"}
        if debit=="wrong_amount":
            data["Amount"]="1"
        return httpx.Response(200,json={"Version":"2.0","Direction":"Response","Transaction":data})
    def enquiry(request):
        sent=json.loads(request.content)["Enquiry"]
        calls.append(sent["Command"])
        assert sent["Mode"]=="Test"
        if status=="timeout":
            raise httpx.ReadTimeout("private-sentinel")
        data={"ApplicationID":APP,"Command":"Debit","MerchantReference":"fixture-one",
              "MerchantTrace":"trace-one","Amount":"2000","Currency":"LSL","RequestID":REQ,
              "Result":{"Status":"0","Code":"0"}}
        if status=="wrong_request":
            data["RequestID"]="55555555-5555-4555-8555-555555555555"
        if status=="wrong_currency":
            data["Currency"]="ZAR"
        if status=="declined":
            data["Result"]={"Status":"1","Code":"5"}
        return httpx.Response(200,json={"Version":"2.0","Direction":"Response",
            "Enquiry":{**sent,"TransactionStatus":data}})
    args=dict(amount=Decimal("20"),reference="fixture-one",trace="trace-one",now=NOW,
        debit_transport=httpx.MockTransport(tx),status_transport=httpx.MockTransport(enquiry))
    result=rehearse_tokenized_debit(CREDS,CARD,**{**args,**overrides})
    assert calls==["Debit","TransactionStatus"]
    assert not result.posting_enabled and not result.execution_authorized
    assert not result.retry_authorized and not result.provider_certified
    assert result.source=="offline_fixture"
    assert all(value not in repr(result) for value in (APP,REQ,TOKEN,CARD.masked_pan,"private-sentinel"))
    return result


def test_consistent_approval_is_only_fixture():
    result=scenario()
    assert result.outcome=="consistent_fixture_approval"


@pytest.mark.parametrize("debit",["timeout","oversized","duplicate","redirect","wrong_amount"])
def test_uncertain_debit_never_repeated(debit):
    result=scenario(debit=debit)
    assert result.debit_outcome=="unknown"
    assert result.outcome=="ambiguous_debit_status_review"


@pytest.mark.parametrize("status",["timeout","wrong_request","wrong_currency","declined"])
def test_inconsistent_status_requires_review(status):
    assert scenario(status=status).outcome=="review_required"


def test_decline_then_approval_stays_unverified():
    assert scenario(debit="declined").outcome=="review_required"


@pytest.mark.parametrize("amount",[Decimal("0"),Decimal("1000.01"),Decimal("0.001"),Decimal("NaN")])
def test_invalid_amount_blocked(amount):
    with pytest.raises(ValueError):
        scenario(amount=amount)


def test_real_transport_forbidden():
    with httpx.HTTPTransport() as transport:
        with pytest.raises(ValueError):
            scenario(debit_transport=transport)
