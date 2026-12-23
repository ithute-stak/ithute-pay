from datetime import datetime, timezone, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from core.access_control import get_current_active_user
from database.base import Base
from database.config.config import settings
from database.models import (ApiKey, Application, Merchant, TenantMerchantContract,
                             TenantUserMembership, User)
from database.session import get_db
from routers import card_playground as pg
from services.payment_customers import register_customer
from services.security_service import sha256_text


class Playground(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(pg, "KEYS", root))
        self.enterContext(patch.multiple(settings, API_SIGNATURE_REQUIRED_BY_DEFAULT=True, REDIS_URL=""))
        self.engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
        self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine)
        self.secret = "ipb_test_" + "x"*40
        with Session(self.engine, expire_on_commit=False) as db:
            master, merchant = Merchant(name="Master", slug="master"), Merchant(name="Demo", slug="demo")
            self.user = User(email="dev@example.org", password_hash="unused", role="merchant_user")
            db.add_all([master, merchant, self.user])
            db.flush()
            self.m = merchant.id
            app = Application(merchant_id=self.m, environment="test", name="Rehearsal")
            db.add_all([app, TenantMerchantContract(master_merchant_id=master.id, tenant_merchant_id=self.m,
                status="approved", kyc_status="verified", custody_mode="own_shortcode"),
                TenantUserMembership(merchant_id=self.m, user_id=self.user.id, role="developer")])
            db.flush()
            self.a = app.id
            (root / self.a).mkdir()
            self.file = root / self.a / "customers"
            self.file.write_text(self.secret)
            for group, secret, scope in (("customers", self.secret, "customers:test"),
                    ("capabilities", "ipb_test_"+"y"*40, "capabilities:read")):
                (root / self.a / group).write_text(secret)
                db.add(ApiKey(application_id=self.a, prefix=secret[:16], last4=secret[-4:],
                    secret_hash=sha256_text(secret), scopes=["payments:"+scope],
                    expires_at=datetime.now(timezone.utc)+timedelta(hours=1)))
            self.c = register_customer(db, merchant_id=self.m, application_id=self.a,
                                       key="demo-01", external_reference="demo-01").id
            db.commit()

        def storage():
            with Session(self.engine) as db:
                yield db

        self.app = FastAPI()
        self.app.include_router(pg.router, prefix="/api/v1")
        self.app.dependency_overrides[get_db] = storage
        self.enterContext(patch.dict(pg._sandbox.dependency_overrides, {get_db: storage}))
        self.app.dependency_overrides[get_current_active_user] = lambda: self.user
        self.client = self.enterContext(TestClient(self.app, headers={"X-IPay-Playground": "1"}))
        self.path = "/api/v1/tenant-portal/card-playground"

    def call(self, op="customers", **params):
        query = dict(merchant=self.m, application=self.a, operation=op)
        query.update(params)
        response = self.client.get(self.path, params=query)
        self.assertNotIn(self.secret, response.text)
        return response

    def test_signed_reads(self):
        result = self.call(limit=1)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertIn("no-store", result.headers["cache-control"])
        self.assertEqual(result.json()[0]["id"], self.c)
        self.assertEqual(self.call("customer", customer=self.c).json()["id"], self.c)
        self.assertEqual(self.call("status", customer=self.c).json()["payment_enabled"], False)
        self.assertEqual(self.call("methods", customer=self.c).json(), [])
        self.assertEqual(self.call("customer", customer=uuid4()).status_code, 404)
        self.assertEqual(self.call("capabilities").status_code, 200)
        with patch.object(pg, "signed_headers", return_value={"Authorization": "Bearer "+self.secret}):
            self.assertNotEqual(self.call().status_code, 200)

    def test_closed_surface(self):
        for op in ("debit", "3ds", "lenders", "live", "revoke", "https://example.org"):
            self.assertEqual(self.call(op).status_code, 422)
        for fields in (dict(limit=21), dict(customer=self.c), dict(url="/admin"), dict(operation=["a", "b"])):
            self.assertIn(self.call(**fields).status_code, [400, 422])
        self.assertEqual(self.client.post(self.path).status_code, 405)
        self.assertEqual(self.call(application=uuid4()).status_code, 403)
        self.assertEqual(self.call(merchant=uuid4()).status_code, 404)
        with patch.object(pg, "find_binding", return_value=True):
            self.assertEqual(self.call().status_code, 403)
        del self.client.headers["X-IPay-Playground"]
        self.assertEqual(self.call().status_code, 400)
        del self.app.dependency_overrides[get_current_active_user]
        self.assertIn(self.call().status_code, (401, 403))

    def test_revalidate_each_time(self):
        for value in ("ipb_live_"+"a"*40, "ipb_test_"+"y"*40, ""):
            self.file.write_text(value)
            self.assertEqual(self.call().status_code, 403)
        self.file.unlink()
        self.assertEqual(self.call().status_code, 403)
        self.file.write_text(self.secret)
        with Session(self.engine) as db:
            for model, field, value in [(ApiKey, "expires_at", datetime.now(timezone.utc)-timedelta(days=1)),
                    (ApiKey, "revoked_at", datetime.now(timezone.utc)), (Application, "environment", "live"),
                    (TenantUserMembership, "role", "viewer"), (TenantMerchantContract, "status", "pending")]:
                row = db.query(model).first()
                original = getattr(row, field)
                setattr(row, field, value)
                db.commit()
                self.assertEqual(self.call().status_code, 403, field)
                setattr(row, field, original)
                db.commit()
