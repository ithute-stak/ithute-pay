from decimal import Decimal
import base64
import json
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from database.base import Base
from database.models import Merchant, Application
from database.models.iveri import IVeriTransactionDraft, IVeriNotificationReceipt
from providers.iveri.draft_service import create_draft
from providers.iveri.receipt_store import record_fixture

APP = "22222222-2222-4222-8222-222222222222"
REQ = "44444444-4444-4444-8444-444444444444"


def body(code="0", status="0", amount="200000"):
    xml = (f'<V_XML Version="2.0" Direction="Response"><Transaction ApplicationID="{APP}" '
           f'Command="Debit" Mode="Test" RequestID="{REQ}"><Result Status="{status}" Code="{code}"/>'
           '<MerchantReference>ref-1</MerchantReference><MerchantTrace>attempt-1</MerchantTrace>'
           f'<Amount>{amount}</Amount><Currency>LSL</Currency><PAN>synthetic-private</PAN>'
           '</Transaction></V_XML>')
    return json.dumps({"Response":base64.b64encode(xml.encode()).decode()}).encode()


def test_persistent_receipt_deduplication():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine, tables=[Merchant.__table__, Application.__table__,
        IVeriTransactionDraft.__table__, IVeriNotificationReceipt.__table__])
    with Session(engine) as db:
        m = Merchant(name="Synthetic", slug="receipt-fixture")
        db.add(m); db.flush()
        a = Application(merchant_id=m.id, name="Test", environment="test")
        db.add(a); db.flush()
        d = create_draft(db, merchant_id=m.id, application_id=a.id, key="key-1",
                         reference="ref-1", amount=Decimal("2000"))
        args = dict(merchant_id=m.id, application_id=a.id, draft_id=d.id,
                    provider_application_id=APP, trace="attempt-1")
        assert record_fixture(db, **args, body=body()) == "recorded_unverified"
        db.commit()
    with Session(engine) as db:
        assert record_fixture(db, **args, body=body()) == "duplicate"
        assert record_fixture(db, **args, body=body("4","-1")) == "conflict"
        assert record_fixture(db, **args, body=body(amount="1")) == "correlation_mismatch"
        with pytest.raises(ValueError):
            record_fixture(db, **{**args,"merchant_id":"other"}, body=body())
        row = db.scalar(select(IVeriNotificationReceipt))
        assert row.outcome == "unverified_success" and row.conflict_count == 1
        assert db.get(IVeriTransactionDraft, args["draft_id"]).state == "draft"
        db.commit()
    engine.dispose()


def test_callback_status_review_and_identity_quarantine(tmp_path):
    from database.models.iveri import IVeriAttempt, IVeriVerificationObservation
    from providers.iveri.receipt_store import record_reserved_fixture
    from providers.iveri.callback_review import review_callback_evidence
    engine=create_engine("sqlite:///"+str(tmp_path/"callback-review.db"))
    Base.metadata.create_all(engine,tables=[Merchant.__table__,Application.__table__,
        IVeriTransactionDraft.__table__,IVeriAttempt.__table__,
        IVeriNotificationReceipt.__table__,IVeriVerificationObservation.__table__])
    with Session(engine) as db:
        m=Merchant(name="Callback fixture",slug="callback-review")
        db.add(m);db.flush()
        a=Application(merchant_id=m.id,name="Test",environment="test")
        db.add(a);db.flush()
        scope=dict(merchant_id=m.id,application_id=a.id)
        d=create_draft(db,**scope,key="review-one",reference="ref-1",amount=Decimal("2000"))
        attempt=IVeriAttempt(draft_id=d.id,provider_application_id=APP,trace="attempt-1")
        db.add(attempt);db.flush()
        args=dict(**scope,draft_id=d.id)
        attempt_id=attempt.id
        def review():
            result=review_callback_evidence(db,**args)
            assert all(result[k] is False for k in ("sender_authenticated","provider_certified",
                "payment_verified","posting_enabled","execution_authorized","retry_authorized"))
            assert REQ not in str(result) and APP not in str(result)
            return result["outcome"]
        assert review()=="awaiting_notification"
        assert record_reserved_fixture(db,**args,body=body())=="recorded_unverified"
        assert review()=="awaiting_status_verification"
        db.add(IVeriVerificationObservation(attempt_id=attempt_id,outcome="unverified_reported_approval",
            code="0",request_id=REQ))
        db.flush()
        assert review()=="consistent_unverified_evidence"
        assert record_reserved_fixture(db,**args,body=body())=="duplicate"
        assert review()=="consistent_unverified_evidence"
        changed=json.loads(body())
        xml=base64.b64decode(changed["Response"]).decode().replace(REQ,"55555555-5555-4555-8555-555555555555")
        second=json.dumps({"Response":base64.b64encode(xml.encode()).decode()}).encode()
        assert record_reserved_fixture(db,**args,body=second)=="multiple_provider_identities"
        assert review()=="quarantined"
        db.commit()
    engine.dispose()
    with Session(engine) as db:
        assert review_callback_evidence(db,**args)["outcome"]=="quarantined"
        with pytest.raises(ValueError):
            review_callback_evidence(db,**{**args,"merchant_id":"foreign"})
    engine.dispose()


def test_conflicting_status_cannot_be_erased_by_later_approval():
    from database.models.iveri import IVeriAttempt, IVeriVerificationObservation
    from providers.iveri.callback_review import review_callback_evidence
    engine=create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine,tables=[Merchant.__table__,Application.__table__,
        IVeriTransactionDraft.__table__,IVeriAttempt.__table__,
        IVeriNotificationReceipt.__table__,IVeriVerificationObservation.__table__])
    with Session(engine) as db:
        m=Merchant(name="Conflict fixture",slug="conflict-fixture")
        db.add(m);db.flush()
        a=Application(merchant_id=m.id,name="Test",environment="test")
        db.add(a);db.flush()
        scope=dict(merchant_id=m.id,application_id=a.id)
        d=create_draft(db,**scope,key="key",reference="ref-1",amount=Decimal("2000"))
        attempt=IVeriAttempt(draft_id=d.id,provider_application_id=APP,trace="attempt-1")
        db.add(attempt);db.flush()
        args=dict(**scope,draft_id=d.id)
        assert record_fixture(db,**args,provider_application_id=APP,trace="attempt-1",body=body())=="recorded_unverified"
        db.add_all([
            IVeriVerificationObservation(attempt_id=attempt.id,outcome="unknown"),
            IVeriVerificationObservation(attempt_id=attempt.id,outcome="unverified_reported_approval",code="0",request_id=REQ),
        ])
        db.flush()
        assert review_callback_evidence(db,**args)["outcome"]=="quarantined"
    engine.dispose()


def test_cross_draft_identity_conflict_quarantines_both():
    from database.models.iveri import IVeriAttempt, IVeriVerificationObservation
    from providers.iveri.receipt_store import record_reserved_fixture
    from providers.iveri.callback_review import review_callback_evidence
    engine=create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine,tables=[Merchant.__table__,Application.__table__,
        IVeriTransactionDraft.__table__,IVeriAttempt.__table__,
        IVeriNotificationReceipt.__table__,IVeriVerificationObservation.__table__])
    with Session(engine) as db:
        m=Merchant(name="Identity fixture",slug="identity-fixture")
        db.add(m);db.flush()
        a=Application(merchant_id=m.id,name="Test",environment="test")
        db.add(a);db.flush()
        scope=dict(merchant_id=m.id,application_id=a.id)
        d1=create_draft(db,**scope,key="key1",reference="ref-1",amount=Decimal("2000"))
        d2=create_draft(db,**scope,key="key2",reference="ref-2",amount=Decimal("2000"))
        db.add_all([IVeriAttempt(draft_id=d1.id,provider_application_id=APP,trace="attempt-1"),
                    IVeriAttempt(draft_id=d2.id,provider_application_id=APP,trace="attempt-2")])
        db.flush()
        one=dict(**scope,draft_id=d1.id)
        two=dict(**scope,draft_id=d2.id)
        assert record_reserved_fixture(db,**one,body=body())=="recorded_unverified"
        xml=base64.b64decode(json.loads(body())["Response"]).decode().replace("ref-1","ref-2").replace("attempt-1","attempt-2")
        packet=json.dumps({"Response":base64.b64encode(xml.encode()).decode()}).encode()
        assert record_reserved_fixture(db,**two,body=packet)=="identity_scope_conflict"
        assert review_callback_evidence(db,**one)["outcome"]=="quarantined"
        assert review_callback_evidence(db,**two)["outcome"]=="quarantined"
        assert db.get(IVeriTransactionDraft,d2.id).state=="review"
        assert record_reserved_fixture(db,**one,body=body())=="duplicate"
        assert review_callback_evidence(db,**one)["outcome"]=="quarantined"
    engine.dispose()
