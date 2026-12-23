"""A static allowlist keeps privileged and hosted routes outside the merchant contract."""
from copy import deepcopy

from fastapi import APIRouter, Request

router = APIRouter(prefix="/public/card-integration", tags=["Card integration"])

GROUPS = {
    "capabilities:read": ("GET payments/capabilities",),
    "customers:test": (
        "GET,POST customers", "GET customers/{customer_id}", "POST customers/{customer_id}/disable",
        "GET customers/{customer_id}/card-status", "GET customers/{customer_id}/payment-methods",
        "GET customers/{customer_id}/payment-methods/{public_token}",
        "POST customers/{customer_id}/payment-methods/{public_token}/revoke"),
    "collections:test": (
        "GET,POST payments/collections", "GET payments/collections/{draft_id}",
        "POST payments/collections/{draft_id}/cancel", "POST payments/collections/loan-repayment-preview",
        "GET payments/collections/payfac-recurring-route-preview", "POST payments/collections/lender-snapshots",
        "GET payments/collections/lender-snapshots/{loan_reference}", "POST payments/collections/payfac-loan-holds",
        "GET payments/collections/payfac-loan-holds/{loan_reference}"),
    "batches:test": ("GET,POST payments/batches", "GET payments/batches/{batch_id}"),
    "requests:test": ("GET,POST payments/card-requests", "GET payments/card-requests/{request_id}",
                      "POST payments/card-requests/{request_id}/cancel"),
    "refunds:test": ("GET payments/refund-fixtures", "GET,POST payments/refund-fixtures/{original_id}/refunds",
                     "POST payments/refund-fixtures/{original_id}/refunds/{refund_id}/cancel"),
    "pos:test": ("GET payments/pos-terminals", "GET,POST payments/pos-terminals/{terminal_id}/sales",
                 "POST payments/pos-terminals/{terminal_id}/revoke"),
    "settlements:test": ("GET payments/settlement-cases", "GET payments/settlement-cases/{case_id}"),
    "disbursements:test": ("GET payments/payfac/context", "GET payments/payfac/events",
                           "GET payments/payfac/events/{event_id}/webhook-preview",
                           "GET payments/payfac/beneficiaries/{borrower_reference}",
                           "GET payments/payfac/disbursements/{loan_reference}",
                           "GET payments/payfac/disbursements/{loan_reference}/readiness"),
    "disbursements:submit:test": ("POST payments/payfac/beneficiaries/{borrower_reference}",
                                  "POST payments/payfac/disbursements/{loan_reference}"),
}

GUIDE = ("Use a dedicated server-side test bearer key for each indicated scope. "
         "For signed requests send X-IPB-Timestamp (Unix seconds), X-IPB-Nonce and X-IPB-Signature. "
         "Sign timestamp, nonce, uppercase method, path without query and SHA256 hex of exact body bytes "
         "joined with LF using HMAC-SHA256 with the bearer key. Send the hex digest. "
         "Merchant fixtures cannot authorize payments or access hosted customer cards.")


@router.get("")
def catalog():
    """Public contract metadata only. No tenant configuration or readiness claims."""
    operations = []
    for group, entries in GROUPS.items():
        for entry in entries:
            methods, path = entry.split()
            scopes = ["payments:" + group]
            if path == "payments/payfac/context":
                scopes.append("payments:disbursements:submit:test")
            for method in methods.split(","):
                operations.append(dict(method=method, path="/api/v1/" + path, any_of_scopes=scopes))
    return dict(environment="test", money_movement=False, authentication=GUIDE,
                hosted_portal="https://cards.pay.ithute.co.ls/cards",
                openapi="/api/v1/public/card-integration/openapi.json", operations=operations)


@router.get("/openapi.json")
def schema(request: Request):
    """Only include referenced request and response types from the mounted API."""
    source = request.app.openapi()
    paths, schemas = {}, {}

    def include_types(value):
        if isinstance(value, dict):
            if "$ref" in value:
                name = value["$ref"].removeprefix("#/components/schemas/")
                if name not in schemas:
                    schemas[name] = source["components"]["schemas"][name]
                    include_types(schemas[name])
            for child in value.values():
                include_types(child)
        elif isinstance(value, list):
            for child in value:
                include_types(child)

    for item in catalog()["operations"]:
        path, method = item["path"], item["method"].lower()
        operation = deepcopy(source["paths"][path][method])
        operation["security"] = [{"MerchantTestKey": []}]
        operation["x-any-of-scopes"] = item["any_of_scopes"]
        for param in operation.get("parameters", []):
            if param["in"] == "header" and param["name"].lower() == "idempotency-key":
                param["required"] = True
        include_types(operation)
        paths.setdefault(path, {})[method] = operation
    return {"openapi": source["openapi"], "paths": paths,
            "info": {"title": "iPay merchant card rehearsals", "version": "1.0.0", "description": GUIDE},
            "components": {"schemas": schemas, "securitySchemes": {
                "MerchantTestKey": {"type": "http", "scheme": "bearer"}}}}
