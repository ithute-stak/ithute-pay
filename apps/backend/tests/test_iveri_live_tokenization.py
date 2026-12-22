import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as Obj
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from providers import iveri
from providers.iveri import live_tokenization as live


class LiveTokenTests(TestCase):
    def setUp(self):
        self.db = object()
        self.key = AESGCM.generate_key(bit_length=256)
        self.provider, self.request, self.index = uuid4(), uuid4(), uuid4()
        self.profile = Obj(provider_application_id=self.provider, currency="LSL", products=["collections"])
        self.row = Obj(version=3)
        self.customer = Obj(state="active")
        self.profiles, self.tokens = Mock(), Mock()
        self.profiles.scope.return_value = self.row
        self.tokens._customer.return_value = self.customer
        self.snapshot = Mock(return_value=(self.profile, "revision"))
        for p in (patch.object(iveri, "environment_profiles", self.profiles, create=True),
                  patch.dict("sys.modules", {"services.payment_tokens": self.tokens}),
                  patch.object(live, "_snapshot", self.snapshot)):
            p.start()
            self.addCleanup(p.stop)
        self.e = live.begin_enrollment(self.db, merchant=uuid4(), application=uuid4(),
                                       customer=uuid4(), consent=uuid4())
        self.expiry = "12" + str(datetime.now(timezone.utc).year + 1)
        self.q = dict(ApplicationID=str(self.provider), RequestID=str(self.request),
                      TransactionIndex=str(self.index), Command="PANToken", Mode="Live",
                      PAN="1234........5678", ExpiryDate=self.expiry,
                      Result=dict(Status="0", Code="0", Description="discard"))
        self.raw = json.dumps(dict(Version="2.0", Direction="Response", Enquiry=self.q)).encode()

    def seal(self, **changes):
        args = dict(enrollment=self.e, request_id=self.request, http_status=200,
                    vault_key=self.key, raw=self.raw)
        return live.quarantine(self.db, **dict(args, **changes))

    def reject(self, **changes):
        with self.assertRaisesRegex(ValueError, "^Tokenization requires review$") as ctx:
            self.seal(**changes)
        self.assertIsNone(ctx.exception.__context__)

    def test_only_sealed_fields(self):
        token = self.seal()
        self.assertFalse(token.payment_authorized)
        self.assertNotIn(str(self.index), repr(token))
        self.assertNotEqual(token.envelope, self.seal().envelope)
        self.assertNotIn(str(self.index).encode(), token.envelope)
        self.profiles.scope.assert_called_with(self.db, str(self.e.merchant),
                                              str(self.e.application), "production")
        self.tokens._customer.assert_called_with(self.db, str(self.e.merchant),
                                                str(self.e.application), str(self.e.customer))
        nonce, sealed = token.envelope[:12], token.envelope[12:]
        cipher = AESGCM(self.key)
        aad = live._binding(self.e, self.request)
        self.assertEqual(json.loads(cipher.decrypt(nonce, sealed, aad)),
                         [str(self.index), self.q["PAN"], "12" + self.expiry[-2:]])
        for attr in ("merchant", "application", "customer", "consent", "enrollment", "provider"):
            other = replace(self.e, **{attr: uuid4()})
            with self.assertRaises(InvalidTag):
                cipher.decrypt(nonce, sealed, live._binding(other, self.request))
        with self.assertRaises(InvalidTag):
            cipher.decrypt(nonce, sealed[:-1] + bytes([sealed[-1] ^ 1]), aad)

    def test_untrusted_or_unsuccessful_enquiry(self):
        for change in [dict(Mode="Test"), dict(Command="Debit"), dict(ApplicationID=str(uuid4())),
                       dict(RequestID=str(uuid4())), dict(TransactionIndex=str(self.request)),
                       dict(TransactionIndex="invalid"), dict(PAN="0" * 16), dict(CVV="redacted"),
                       dict(ExpiryDate="012000"), dict(ExpiryDate="132030"),
                       dict(Result=dict(Status="-1", Code="255")), dict(Result=dict(Status=False, Code="0")),
                       dict(Result=dict(Status="0", Code="1"))]:
            with self.subTest(field=list(change)):
                packet = json.loads(self.raw)
                packet["Enquiry"].update(change)
                self.reject(raw=json.dumps(packet).encode())

    def test_ambiguous_or_unusable_inputs(self):
        for raw in (b"{", b"x" * 131073, self.raw.replace(b'"Mode"', b'"mode":"Test","Mode"'),
                    self.raw.replace(b'"Version"', b'"Transaction":{},"Version"')):
            self.reject(raw=raw)
        self.reject(http_status=500)
        self.reject(vault_key=b"")
        self.reject(request_id=uuid4())

    def test_expired_or_changed_scope(self):
        for delta in (-5, 5):
            self.reject(enrollment=replace(self.e, started=self.e.started + timedelta(minutes=delta)))
        self.row.version += 1
        self.reject()
        self.row.version -= 1
        self.snapshot.return_value = self.profile, "rotated"
        self.reject()
        self.snapshot.return_value = self.profile, "revision"
        self.customer.state = "suspended"
        self.reject()
        self.customer.state = "active"
        self.profile.products = []
        self.reject()
