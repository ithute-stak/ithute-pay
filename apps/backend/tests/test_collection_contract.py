import pytest
from pydantic import ValidationError
from database.schemas.collections import CollectionRequest
from services.collection_contract import prepare_collection_contract

BASE={"amount":"2000.00","reference":"repayment-001","instrument":{"type":"mobile_money","phone":"+26659000000"}}
SCOPE={"merchant_id":"merchant-fixture","application_id":"application-fixture","key":"request-001"}


def test_canonical_mobile_collection():
    a=prepare_collection_contract(CollectionRequest(**BASE),**SCOPE)
    b=prepare_collection_contract(CollectionRequest(**{**BASE,"amount":"2000","provider":"mpesa"}),**SCOPE)
    assert a==b
    assert a["provider"]=="mpesa" and a["persisted"] is False
    assert a["dispatch_enabled"] is False and a["posting_enabled"] is False
    assert "+26659000000" not in str(a)
    assert prepare_collection_contract(CollectionRequest(**BASE),**{**SCOPE,"application_id":"other"})["fingerprint"]!=a["fingerprint"]


def test_card_collection():
    request=CollectionRequest(**{**BASE,"instrument":{"type":"card","customer_id":"11111111-1111-4111-8111-111111111111","payment_token":"tok_"+"a"*24}})
    result=prepare_collection_contract(request,**SCOPE)
    assert result["provider"]=="iveri"
    assert result["dispatch_enabled"] is False
    assert "tok_"+"a"*24 not in str(result)


@pytest.mark.parametrize("changes",[
    {"provider":"iveri"},{"currency":"USD"},{"amount":"0"},{"amount":"1.001"},
    {"instrument":{"type":"card","customer_id":"11111111-1111-4111-8111-111111111111","payment_token":"4111111111111111"}},
    {"instrument":{"type":"card","customer_id":"11111111-1111-4111-8111-111111111111","payment_token":"tok_"+"a"*24,"cvv":"123"}},
    {"instrument":{"type":"mobile_money","phone":"+27000000000"}},
    {"confirm":True},{"provider":"golink"},
])
def test_reject_unsupported_requests(changes):
    with pytest.raises(ValidationError):
        CollectionRequest(**{**BASE,**changes})
