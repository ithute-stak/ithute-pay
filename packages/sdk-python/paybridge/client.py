from __future__ import annotations

import hashlib
import hmac
import json as jsonlib
import re
import secrets
import time
from typing import Any

import httpx


class IPayError(RuntimeError):
    """An HTTP error. Do not infer a declined payment from an HTTP failure."""

    def __init__(self, status_code: int):
        super().__init__(f"iPay request failed ({status_code}); reconcile the original request")
        self.status_code = status_code


def _identifier(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value):
        raise ValueError("Invalid resource identifier")
    return value


class IthutePayBridgeClient:
    """Server-side client. Instantiate separately per company, application and scope."""

    def __init__(self, api_key: str, base_url: str = "http://localhost:8001/api/v1",
                 timeout: float = 30.0, *, sign_requests: bool = False):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.sign_requests = sign_requests

    def _request(self, method: str, path: str, *, json: dict[str, Any] | None = None,
                 idempotency_key: str | None = None, params: dict | None = None) -> Any:
        headers = {"Authorization": f"Bearer {self.api_key}", "Accept": "application/json"}
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        url = f"{self.base_url}{path}"
        raw = jsonlib.dumps(json, separators=(",", ":"), ensure_ascii=False).encode("utf-8") if json is not None else b""
        if json is not None:
            headers["Content-Type"] = "application/json"
        if self.sign_requests:
            stamp = str(int(time.time()))
            nonce = secrets.token_urlsafe(18)
            canonical = f"{stamp}\n{nonce}\n{method.upper()}\n{httpx.URL(url).path}\n{hashlib.sha256(raw).hexdigest()}"
            digest = hmac.new(self.api_key.encode(), canonical.encode(), hashlib.sha256).hexdigest()
            headers.update({"X-IPB-Timestamp": stamp, "X-IPB-Nonce": nonce, "X-IPB-Signature": f"sha256={digest}"})
        # No automatic retry or fallback to another company's credentials.
        response = httpx.request(method, url, headers=headers, content=raw,
                                 params=params, timeout=self.timeout)
        if not response.is_success:
            raise IPayError(response.status_code)
        return response.json()

    def capabilities(self, currency: str = "LSL") -> dict:
        return self._request("GET", "/payments/capabilities", params={"currency": currency})

    def verify_lending_company(self, *, platform: str, external_company_id: str,
                               merchant_id: str, application_id: str) -> dict:
        """Check the discovery credential against trusted server-side company configuration."""
        result = self.capabilities()
        expected = {"platform": platform, "external_company_id": external_company_id,
                    "merchant_id": merchant_id, "application_id": application_id,
                    "environment": "test", "status": "active"}
        binding = result.get("lending_company") if isinstance(result, dict) else None
        if (not isinstance(binding, dict) or not all(expected.values())
                or any(binding.get(key) != value for key, value in expected.items())
                or result.get("merchant_id") != merchant_id
                or result.get("application_id") != application_id
                or result.get("application_environment") != "test"
                or binding.get("execution_authorized") is not False
                or binding.get("live_enabled") is not False):
            raise ValueError("iPay lending company identity mismatch")
        return binding

    def recover_payment(self, resource_type: str, idempotency_key: str) -> dict:
        """Local identity only; not proof of funds movement or authority to retry."""
        return self._request("POST", "/developer/payment-recovery",
                             json={"resource_type": resource_type, "idempotency_key": idempotency_key})

    def preview_lending_mpesa_disbursement(self, payload: dict[str, Any]) -> dict:
        """Synthetic company-funded payout planning; no dispatch or reservation."""
        return self._request("POST", "/payments/lending/mpesa/disbursement-preview", json=payload)

    def preview_lending_mpesa_checkout(self, payload: dict[str, Any]) -> dict:
        """Synthetic borrower repayment planning; no checkout URL or charge."""
        return self._request("POST", "/payments/lending/mpesa/checkout-preview", json=payload)

    def recover_lending_mpesa_plan(self, reference: str) -> dict:
        """Recover only the company's existing administrator-created local plan."""
        return self._request("GET", "/payments/lending/mpesa/disbursement-plans", params={"reference": reference})

    def get_lending_mpesa_plan(self, plan_id: str) -> dict:
        return self._request("GET", "/payments/lending/mpesa/disbursement-plans/" + _identifier(plan_id))

    def create_lending_mpesa_disbursement_request(self, payload: dict[str, Any], *, idempotency_key: str) -> dict:
        """Create a durable local test request, not a payout."""
        return self._request("POST", "/payments/lending/mpesa/requests/disbursement",
                             json=payload, idempotency_key=idempotency_key)

    def create_lending_mpesa_checkout_request(self, payload: dict[str, Any], *, idempotency_key: str) -> dict:
        """Create a durable local test request, not a checkout session."""
        return self._request("POST", "/payments/lending/mpesa/requests/checkout",
                             json=payload, idempotency_key=idempotency_key)

    def list_lending_mpesa_requests(self, *, limit: int = 50, after: str | None = None) -> dict:
        params = {"limit": limit}
        if after is not None:
            params["after"] = _identifier(after)
        return self._request("GET", "/payments/lending/mpesa/requests", params=params)

    def recover_lending_mpesa_request(self, reference: str) -> dict:
        return self._request("GET", "/payments/lending/mpesa/requests/recover", params={"reference": reference})

    def get_lending_mpesa_request(self, request_id: str) -> dict:
        return self._request("GET", "/payments/lending/mpesa/requests/" + _identifier(request_id))

    def reconcile_lending_mpesa_request(self, request_id: str) -> dict:
        return self._request("GET", "/payments/lending/mpesa/requests/" + _identifier(request_id) + "/reconciliation")

    def cancel_lending_mpesa_request(self, request_id: str, *, expected_version: int) -> dict:
        return self._request("POST", "/payments/lending/mpesa/requests/" + _identifier(request_id) + "/cancel",
                             json={"expected_version": expected_version})

    def lending_mpesa_events(self, *, limit: int = 50, before: str | None = None) -> dict:
        params = {"limit": limit}
        if before is not None:
            params["before"] = _identifier(before)
        return self._request("GET", "/payments/lending/mpesa/requests/events", params=params)

    def lending_mpesa_delivery(self, event_id: str) -> dict:
        return self._request("GET", "/payments/lending/mpesa/requests/delivery",
                             params={"event_id": _identifier(event_id)})

    def lending_mpesa_webhook_preview(self, event_id: str) -> dict:
        return self._request("GET", "/payments/lending/mpesa/requests/webhook-preview",
                             params={"event_id": _identifier(event_id)})

    def reconcile_lending_mpesa_batch(self, request_ids: list[str]) -> dict:
        return self._request("POST", "/payments/lending/mpesa/requests/reconcile-batch",
                             json={"request_ids": request_ids})

    def collection_schedule(self, *, horizon_days: int = 7, limit: int = 50,
                            after: str | None = None) -> dict:
        params = {"horizon_days": horizon_days, "limit": limit}
        if after is not None:
            params["after"] = _identifier(after)
        return self._request("GET", "/payments/collections/mpesa-collection-schedule", params=params)

    def list_mandate_fixtures(self, *, limit: int = 50, after: str | None = None) -> dict:
        params = {"limit": limit}
        if after is not None:
            params["after"] = _identifier(after)
        return self._request("GET", "/payments/collections/mpesa-mandate-fixtures", params=params)

    def list_events(self, *, limit: int = 50) -> list[dict]:
        return self._request("GET", "/developer/events", params={"limit": limit})

    def payfac_events(self, *, limit: int = 50, before: str | None = None) -> dict:
        params = {"limit": limit}
        if before is not None:
            params["before"] = _identifier(before)
        return self._request("GET", "/payments/payfac/events", params=params)

    def create_payment_intent(self, payload: dict[str, Any], *, idempotency_key: str) -> dict[str, Any]:
        return self._request("POST", "/payment-intents", json=payload, idempotency_key=idempotency_key)

    def get_payment_intent(self, payment_id: str) -> dict[str, Any]:
        return self._request("GET", f"/payment-intents/{_identifier(payment_id)}")

    def refresh_payment_intent(self, payment_id: str) -> dict[str, Any]:
        return self._request("POST", f"/payment-intents/{_identifier(payment_id)}/refresh-status")

    def cancel_payment_intent(self, payment_id: str) -> dict[str, Any]:
        return self._request("POST", f"/payment-intents/{_identifier(payment_id)}/cancel")

    def confirm_payment_intent(self, payment_id: str) -> dict[str, Any]:
        return self._request("POST", f"/payment-intents/{_identifier(payment_id)}/confirm")

    def create_checkout_session(self, payload: dict[str, Any], *, idempotency_key: str) -> dict[str, Any]:
        return self._request("POST", "/checkout-sessions", json=payload, idempotency_key=idempotency_key)

    def get_checkout_session(self, session_id: str) -> dict[str, Any]:
        return self._request("GET", f"/checkout-sessions/{_identifier(session_id)}")

    def create_payment_link(self, payload: dict[str, Any], *, idempotency_key: str) -> dict[str, Any]:
        return self._request("POST", "/payment-links", json=payload, idempotency_key=idempotency_key)

    def get_payment_link(self, link_id: str) -> dict[str, Any]:
        return self._request("GET", f"/payment-links/{_identifier(link_id)}")

    def quote_payout(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/payouts/quote", json=payload)

    def create_payout(self, payload: dict[str, Any], *, idempotency_key: str) -> dict[str, Any]:
        return self._request("POST", "/payouts", json=payload, idempotency_key=idempotency_key)

    def get_payout(self, payout_id: str) -> dict[str, Any]:
        return self._request("GET", f"/payouts/{_identifier(payout_id)}")

    def refresh_payout(self, payout_id: str) -> dict[str, Any]:
        return self._request("POST", f"/payouts/{_identifier(payout_id)}/refresh-status")

    def create_transfer(self, payload: dict[str, Any], *, idempotency_key: str) -> dict[str, Any]:
        return self._request("POST", "/transfers", json=payload, idempotency_key=idempotency_key)

    def get_transfer(self, transfer_id: str) -> dict[str, Any]:
        return self._request("GET", f"/transfers/{_identifier(transfer_id)}")

    def create_mandate(self, payload: dict[str, Any], *, idempotency_key: str) -> dict[str, Any]:
        return self._request("POST", "/mandates", json=payload, idempotency_key=idempotency_key)

    def get_mandate(self, mandate_id: str) -> dict[str, Any]:
        return self._request("GET", f"/mandates/{_identifier(mandate_id)}")

    def refresh_mandate(self, mandate_id: str) -> dict[str, Any]:
        return self._request("POST", f"/mandates/{_identifier(mandate_id)}/refresh")

    def charge_mandate(self, mandate_id: str, payload: dict[str, Any], *, idempotency_key: str) -> dict[str, Any]:
        return self._request("POST", f"/mandates/{_identifier(mandate_id)}/charges", json=payload, idempotency_key=idempotency_key)

    def cancel_mandate(self, mandate_id: str) -> dict[str, Any]:
        return self._request("POST", f"/mandates/{_identifier(mandate_id)}/cancel")

    def get_transaction(self, transaction_id: str) -> dict[str, Any]:
        return self._request("GET", f"/transactions/{_identifier(transaction_id)}")

    def refresh_transaction(self, transaction_id: str) -> dict[str, Any]:
        return self._request("POST", f"/transactions/{_identifier(transaction_id)}/refresh-status")

    def reverse_transaction(self, transaction_id: str, payload: dict[str, Any], *, idempotency_key: str) -> dict[str, Any]:
        return self._request("POST", f"/transactions/{_identifier(transaction_id)}/reversals", json=payload, idempotency_key=idempotency_key)

    def get_reversal(self, reversal_id: str) -> dict[str, Any]:
        return self._request("GET", f"/reversals/{_identifier(reversal_id)}")

    def create_customer_fixture(self, payload: dict[str, Any], *, idempotency_key: str) -> dict[str, Any]:
        return self._request("POST", "/customers", json=payload, idempotency_key=idempotency_key)

    def create_collection_draft(self, payload: dict[str, Any], *, idempotency_key: str) -> dict[str, Any]:
        return self._request("POST", "/payments/collections", json=payload, idempotency_key=idempotency_key)

    def get_collection_draft(self, draft_id: str) -> dict[str, Any]:
        return self._request("GET", f"/payments/collections/{_identifier(draft_id)}")

    def cancel_collection_draft(self, draft_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", f"/payments/collections/{_identifier(draft_id)}/cancel", json=payload)

    def preview_loan_repayment(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/payments/collections/loan-repayment-preview", json=payload)

    def submit_lender_snapshot(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/payments/collections/lender-snapshots", json=payload)

    def get_lender_snapshot(self, loan_reference: str) -> dict[str, Any]:
        return self._request("GET", f"/payments/collections/lender-snapshots/{_identifier(loan_reference)}")

    def preview_mpesa_batch(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/payments/collections/mpesa-batch-preview", json=payload)

    def register_mandate_fixture(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/payments/collections/mpesa-mandate-fixtures", json=payload)

    def revoke_mandate_fixture(self, mandate_id: str) -> dict[str, Any]:
        return self._request("POST", f"/payments/collections/mpesa-mandate-fixtures/{_identifier(mandate_id)}/revoke")

    def create_card_loan_hold(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/payments/collections/payfac-loan-holds", json=payload)

    def get_card_loan_hold(self, loan_reference: str) -> dict[str, Any]:
        return self._request("GET", f"/payments/collections/payfac-loan-holds/{_identifier(loan_reference)}")

    def submit_beneficiary_fixture(self, borrower_reference: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", f"/payments/payfac/beneficiaries/{_identifier(borrower_reference)}", json=payload)

    def submit_disbursement_fixture(self, loan_reference: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", f"/payments/payfac/disbursements/{_identifier(loan_reference)}", json=payload)

    def get_disbursement_fixture(self, loan_reference: str) -> dict[str, Any]:
        return self._request("GET", f"/payments/payfac/disbursements/{_identifier(loan_reference)}")

    def get_disbursement_readiness(self, loan_reference: str) -> dict[str, Any]:
        return self._request("GET", f"/payments/payfac/disbursements/{_identifier(loan_reference)}/readiness")

    def list_webhook_endpoints(self) -> list[dict]:
        return self._request("GET", "/developer/webhook-endpoints")

    def register_webhook(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/developer/webhook-endpoints", json=payload)

    def replay_webhook(self, delivery_id: str) -> dict[str, Any]:
        return self._request("POST", f"/developer/webhook-deliveries/{_identifier(delivery_id)}/replay")


# Existing generated examples keep working; iPay is the public brand.
IPayClient = IthutePayBridgeClient
PayBridgeClient = IthutePayBridgeClient
