from dataclasses import replace
from datetime import date
from decimal import Decimal
from sqlalchemy import create_engine,select,func
from sqlalchemy.orm import Session
import pytest

from database.base import Base
from database.config.config import settings
from database.models import Merchant,Application,PaymentToken,PaymentIntent,JournalEntry,ProviderConfiguration
from database.models.iveri import IVeriEnvironmentProfile
from providers.iveri.environment_profiles import ProfileInput,save_profile,revoke_profile
from providers.iveri.credential_binding import credential_revision,seal_credentials
from providers.iveri.authentication import DigestCredentials
from providers.iveri.config import IVeriTestConfig
from providers.iveri.cards import CardToken
from providers.iveri.tokenization import TokenizationEvidence,config_binding,_TEST_MASK
from services.payment_customers import register_customer,disable_customer
from services.payment_tokens import resolve_fixture,register_fixture,token_payload
from services.iveri_sandbox_tokens import FIXTURE_CUSTOMER,register_sandbox_token,inspect_sandbox_token,revoke_sandbox_token
from services.collection_drafts import create_collection_draft
from services.iveri_sandbox_mandates import stage_mandate,inspect_mandate,revoke_mandate
from services.card_consents import register_consent_fixture
from services.card_due_worker import discover_due
from services.card_installments import plan_installment
from services.iveri_sandbox_installments import generate_schedule,hold_due,cancel_installment
from database.models import CardInstallment
from database.schemas.collections import CollectionRequest


def test_scoped_sandbox_token_lifecycle(monkeypatch,tmp_path):
    monkeypatch.setattr(settings,"DATA_ENCRYPTION_KEY","synthetic-test-encryption-key-only-12345")
    monkeypatch.setattr(settings,"IVERI_SANDBOX_TOKENIZATION_ENABLED",True)
    engine=create_engine("sqlite:///"+str(tmp_path/"sandbox-token.sqlite"))
    Base.metadata.create_all(engine)
    cfg=IVeriTestConfig("11111111-1111-4111-8111-111111111111","22222222-2222-4222-8222-222222222222")
    token=CardToken("33333333-3333-4333-8333-333333333333",_TEST_MASK,"1229")
    request_id="44444444-4444-4444-8444-444444444444"
    evidence=TokenizationEvidence("reported_test_token",200,"0",token,request_id,config_binding(cfg))
    today=date(2026,12,5)
    with Session(engine) as db:
        merchant=Merchant(name="Fixture",slug="sandbox-token-vault")
        db.add(merchant);db.flush()
        app=Application(merchant_id=merchant.id,name="Test",environment="test")
        db.add(app);db.flush()
        scope=dict(merchant_id=merchant.id,application_id=app.id)
        customer=register_customer(db,**scope,key=FIXTURE_CUSTOMER,external_reference=FIXTURE_CUSTOMER)
        other=register_customer(db,**scope,key="other-fixture",external_reference="other-fixture")
        profile=ProfileInput(expected_version=0,certificate_id=cfg.certificate_id,
            provider_application_id=cfg.test_application_id,authentication="legacy",products=["recurring"],max_amount_minor=5000)
        save_profile(db,**scope,environment="sandbox",data=profile)
        revision=credential_revision(db.get(IVeriEnvironmentProfile,app.id).ciphertext)
        terms=dict(**scope,customer_id=customer.id,expected_version=1,expected_revision=revision,today=today,
                   evidence=evidence,confirm_test_retention=True)
        for changed in (dict(confirm_test_retention=False),dict(customer_id=other.id),
                        dict(expected_version=2),dict(expected_revision="0"*64),
                        dict(today=date(2030,1,1)),dict(evidence=replace(evidence,config_binding="0"*64)),
                        dict(evidence=replace(evidence,outcome="transport_unavailable")),
                        dict(evidence=replace(evidence,payment_authorized=True))):
            with pytest.raises(ValueError):
                register_sandbox_token(db,**{**terms,**changed})
        with monkeypatch.context() as patch:
            patch.setattr(settings,"IVERI_SANDBOX_TOKENIZATION_ENABLED",False)
            with pytest.raises(ValueError):
                register_sandbox_token(db,**terms)
        assert db.scalar(select(func.count()).select_from(PaymentToken))==0
        row=register_sandbox_token(db,**terms)
        assert row.state=="sandbox_test"
        assert register_sandbox_token(db,**terms).id==row.id
        with pytest.raises(ValueError):
            register_sandbox_token(db,**{**terms,"evidence":replace(evidence,request_id=cfg.certificate_id)})
        assert all(secret not in row.ciphertext for secret in (token.transaction_index,token.masked_pan,request_id))
        assert token_payload(row)["payment_enabled"] is False
        lookup=dict(**scope,customer_id=customer.id,public_token=row.public_token)
        inspection=dict(**lookup,expected_version=1,expected_revision=revision,today=today)
        report=inspect_sandbox_token(db,**inspection)
        assert report["local_binding_valid"] is True and report["payment_enabled"] is False
        assert all(secret not in str(report) for secret in (token.transaction_index,token.masked_pan,request_id))
        mandate_terms=dict(**scope,token_id=row.id,expected_profile_version=1,expected_token_version=0,
            reference="synthetic-mandate",evidence_sha256="a"*64,maximum_minor=5000,
            starts_on=today,ends_on=date(2027,12,5),frequency="monthly",today=today,confirm_synthetic_only=True)
        for changed in (dict(maximum_minor=5001),dict(expected_token_version=1),
                        dict(expected_profile_version=2),dict(confirm_synthetic_only=False),
                        dict(frequency="once"),dict(ends_on=date(2030,1,1)),dict(evidence_sha256="0"*64)):
            with pytest.raises(ValueError):
                stage_mandate(db,**{**mandate_terms,**changed})
        mandate=stage_mandate(db,**mandate_terms)
        assert mandate["state"]=="sandbox_test" and not mandate["consent_verified"]
        assert stage_mandate(db,**mandate_terms)==mandate
        with pytest.raises(ValueError):
            stage_mandate(db,**{**mandate_terms,"maximum_minor":4000})
        mandate_check=dict(**scope,mandate_id=mandate["id"],expected_profile_version=1,
            expected_mandate_version=0,amount_minor=5000,due_on=today,today=today)
        assessed=inspect_mandate(db,**mandate_check)
        assert assessed["local_terms_match"] is True
        assert all(assessed[k] is False for k in ("payment_enabled","consent_verified","execution_authorized",
            "balance_verified","retry_authorized","schedule_verified","posting_enabled"))
        for changed in (dict(amount_minor=5001),dict(expected_mandate_version=1),
                        dict(merchant_id="wrong"),dict(due_on=date(2026,12,6)),
                        dict(due_on=date(2027,1,6),today=date(2027,1,6))):
            with pytest.raises((ValueError,LookupError)):
                inspect_mandate(db,**{**mandate_check,**changed})
        assert inspect_mandate(db,**{**mandate_check,"today":date(2027,1,5),"due_on":date(2027,1,5)})["local_terms_match"]
        schedule_args=dict(**scope,mandate_id=mandate["id"],expected_profile_version=1,
            expected_mandate_version=0,amount_minor=5000,today=today,confirm_synthetic_only=True)
        for change in (dict(amount_minor=5001),dict(expected_mandate_version=1),
                       dict(expected_profile_version=2),dict(confirm_synthetic_only=False),
                       dict(merchant_id="other")):
            with pytest.raises((ValueError,LookupError)):
                generate_schedule(db,**{**schedule_args,**change})
        assert db.scalar(select(func.count()).select_from(CardInstallment))==0
        schedule=generate_schedule(db,**schedule_args)
        assert len(schedule)==13
        assert schedule[0]["due_on"]=="2026-12-05" and schedule[-1]["due_on"]=="2027-12-05"
        assert all(i["state"]=="sandbox_planned" and i["amount_minor"]==5000 for i in schedule)
        assert generate_schedule(db,**schedule_args)==schedule
        with pytest.raises(ValueError):
            generate_schedule(db,**{**schedule_args,"amount_minor":4500})
        assert db.scalar(select(func.count()).select_from(CardInstallment))==13
        hold_args=dict(**scope,mandate_id=mandate["id"],installment_id=schedule[0]["id"],
            expected_profile_version=1,expected_mandate_version=0,expected_version=0,today=today)
        for change in (dict(installment_id=schedule[1]["id"]),dict(expected_version=1),
                       dict(expected_profile_version=2),dict(expected_mandate_version=1)):
            with pytest.raises(ValueError):
                hold_due(db,**{**hold_args,**change})
        held=hold_due(db,**hold_args)
        assert held["state"]=="sandbox_held" and held["version"]==1
        assert all(held[k] is False for k in ("consent_verified","balance_verified","execution_authorized",
            "dispatch_enabled","posting_enabled","retry_authorized"))
        with pytest.raises(ValueError):
            hold_due(db,**hold_args)
        assert generate_schedule(db,**schedule_args)[0]==held
        cancel_args=dict(**scope,mandate_id=mandate["id"],installment_id=schedule[1]["id"],expected_version=0)
        assert cancel_installment(db,**cancel_args)["state"]=="sandbox_cancel"
        with pytest.raises(ValueError):
            hold_due(db,**{**hold_args,"installment_id":schedule[1]["id"],"today":date(2027,1,5),"expected_version":1})
        assert discover_due(db,**scope,today=today)==[]
        original=row.ciphertext
        row.ciphertext="invalid";db.flush()
        with pytest.raises(ValueError):
            inspect_sandbox_token(db,**inspection)
        row.ciphertext=original;db.flush()
        # Even a valid legacy fixture credential binding cannot make this token executable.
        db.add(ProviderConfiguration(**scope,provider="iveri",environment="sandbox",mode="disabled",enabled=False,
            api_key_ciphertext=seal_credentials(DigestCredentials(cfg,"fixture-secret"),**scope)))
        db.flush()
        with pytest.raises(ValueError):
            resolve_fixture(db,**lookup)
        with pytest.raises(ValueError):
            register_fixture(db,**scope,customer_id=customer.id,token=token)
        with pytest.raises(ValueError):
            create_collection_draft(db,**scope,key="sandbox-debit",request=CollectionRequest.model_validate({
                "amount":"20.00","reference":"sandbox-debit","instrument":{"type":"card",
                    "customer_id":customer.id,"payment_token":row.public_token}}))
        with pytest.raises(ValueError):
            plan_installment(db,**scope,customer_id=customer.id,consent_id=mandate["id"],
                due_on=today,amount_minor=5000)
        with pytest.raises(ValueError):
            register_consent_fixture(db,**lookup,reference="old-fixture-consent",evidence_sha256="a"*64,
                maximum_minor=5000,starts_on=today,ends_on=today,frequency="once")
        db.commit()
        token_id=row.id
    engine.dispose()
    with Session(engine) as db:
        assert inspect_sandbox_token(db,**inspection)["id"]==token_id
        assert inspect_mandate(db,**mandate_check)["local_terms_match"]
        assert db.get(CardInstallment,held["id"]).state=="sandbox_held"
        assert generate_schedule(db,**schedule_args)[1]["state"]=="sandbox_cancel"
        revoke_profile(db,**scope,environment="sandbox",expected_version=1)
        with pytest.raises(ValueError):
            inspect_mandate(db,**mandate_check)
        with pytest.raises(ValueError):
            inspect_sandbox_token(db,**inspection)
        assert disable_customer(db,**scope,customer_id=lookup["customer_id"],expected_version=0)
        db.get(Application,scope["application_id"]).status="inactive"
        db.flush()
        monkeypatch.setattr(settings,"DATA_ENCRYPTION_KEY","")
        monkeypatch.setattr(settings,"IVERI_SANDBOX_TOKENIZATION_ENABLED",False)
        result=revoke_sandbox_token(db,**lookup,expected_version=0)
        assert result["state"]=="revoked" and result["version"]==1
        assert db.get(PaymentToken,token_id).ciphertext is None
        assert revoke_mandate(db,**scope,mandate_id=mandate["id"],expected_version=0)["state"]=="revoked"
        items=db.scalars(select(CardInstallment)).all()
        assert len(items)==13 and all(i.state=="sandbox_cancel" and i.draft_id is None for i in items)
        assert db.get(CardInstallment,held["id"]).version==2
        with pytest.raises((ValueError,LookupError)):
            hold_due(db,**{**hold_args,"expected_version":2})
        with pytest.raises(ValueError):
            revoke_mandate(db,**scope,mandate_id=mandate["id"],expected_version=0)
        with pytest.raises(ValueError):
            revoke_sandbox_token(db,**lookup,expected_version=0)
        assert db.scalar(select(func.count()).select_from(PaymentIntent))==0
        assert db.scalar(select(func.count()).select_from(JournalEntry))==0
        db.commit()
    engine.dispose()


def test_exact_calendar_days_without_rollover():
    from types import SimpleNamespace
    from services.iveri_sandbox_installments import _dates
    row=SimpleNamespace(frequency="monthly",starts_on=date(2027,1,31),ends_on=date(2027,5,31))
    assert _dates(row,date(2027,1,1))==[date(2027,1,31),date(2027,3,31),date(2027,5,31)]
    assert _dates(row,date(2027,2,1))==[date(2027,3,31),date(2027,5,31)]
    once=SimpleNamespace(frequency="once",starts_on=date(2027,1,31),ends_on=date(2027,1,31))
    assert _dates(once,date(2027,1,1))==[date(2027,1,31)]
    assert _dates(once,date(2027,2,1))==[]
