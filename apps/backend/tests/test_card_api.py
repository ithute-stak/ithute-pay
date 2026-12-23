from unittest import TestCase
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from api.v1.router import api_router
from database.base import Base
from database.config.config import settings
from database.models import ApiKey, Application, Merchant, PaymentToken
from database.session import get_db
from services.payment_customers import register_customer
from services.security_service import sha256_text


class MerchantCardAPI(TestCase):
    def setUp(self):
        self.app = FastAPI()
        self.app.include_router(api_router, prefix="/api/v1")
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)

    def test_contract_matches_mounted_routes(self):
        root = "/api/v1/public/card-integration"
        catalog = self.client.get(root).json()
        spec = self.client.get(root + "/openapi.json").json()
        self.assertFalse(catalog["money_movement"])
        self.assertEqual(len(catalog["operations"]), 44)
        for item in catalog["operations"]:
            path = item["path"]
            operation = spec["paths"][path][item["method"].lower()]
            self.assertEqual(operation["security"], [{"MerchantTestKey": []}])
            self.assertEqual(operation["x-any-of-scopes"], item["any_of_scopes"])
            self.assertTrue(path.startswith(("/api/v1/customers", "/api/v1/payments/")))
            self.assertNotIn("sandbox", path)
        self.assertEqual(len(spec["paths"]), 36)
        self.assertNotIn("admin", str(spec).lower())
        self.assertNotIn("MerchantTestKey", str(self.app.openapi()))

    def test_customer_scope_and_ownership(self):
        self.enterContext(patch.object(settings, "API_SIGNATURE_REQUIRED_BY_DEFAULT", False))
        engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)

        def storage():
            with Session(engine) as db:
                yield db

        self.app.dependency_overrides[get_db] = storage
        alias = "tok_" + "x"*32
        with Session(engine) as db:
            m = Merchant(name="Store", slug="store")
            db.add(m)
            db.flush()
            customers = []
            for name in ("one", "two"):
                a = Application(merchant_id=m.id, name=name, environment="test")
                db.add(a)
                db.flush()
                customers.append(register_customer(db, merchant_id=m.id, application_id=a.id,
                    key="key-001", external_reference="fixture").id)
                if name == "one":
                    db.add(PaymentToken(application_id=a.id, customer_id=customers[0], public_token=alias,
                                        provider="iveri", credential_revision="a"*64,
                                        provider_fingerprint="b"*64, ciphertext="private"))
                    for prefix, scope in (("ipb_test_", "customers:test"), ("ipb_live_", "customers:test"),
                                          ("ipb_test_", "collections:test")):
                        key = prefix + scope
                        db.add(ApiKey(application_id=a.id, prefix=key[:16], secret_hash=sha256_text(key),
                                      last4=key[-4:], scopes=["payments:"+scope]))
            db.commit()
        root = "/api/v1/customers/" + customers[0]
        status = root + "/card-status"
        self.assertEqual(self.client.get(status).status_code, 401)
        for key in ("ipb_live_customers:test", "ipb_test_collections:test"):
            self.client.headers["Authorization"] = "Bearer " + key
            self.assertEqual(self.client.get(status).status_code, 403)
        self.client.headers["Authorization"] = "Bearer ipb_test_customers:test"
        self.assertEqual(self.client.get(status).json(), dict(customer_id=customers[0], customer_state="active",
                         fixtures=1, revoked=0, payment_enabled=False))
        method = root + "/payment-methods/" + alias
        result = self.client.get(method)
        self.assertEqual(result.json()["payment_token"], alias)
        self.assertNotIn("private", result.text)
        self.assertEqual(self.client.get(method+"x").status_code, 404)
        for path in (method, status):
            self.assertEqual(self.client.get(path.replace(*customers)).status_code, 404)
        with patch.object(settings, "API_SIGNATURE_REQUIRED_BY_DEFAULT", True):
            self.assertEqual(self.client.get(status).status_code, 401)
