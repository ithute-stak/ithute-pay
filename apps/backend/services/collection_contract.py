"""Pure collection request preparation; no persistence or dispatch."""
import hashlib
import json
import re
from database.schemas.collections import CollectionRequest


def prepare_collection_contract(request: CollectionRequest, *, merchant_id: str,
                                application_id: str, key: str):
    if not merchant_id or not application_id or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}",key):
        raise ValueError("Invalid application or idempotency identity")
    if type(request) is not CollectionRequest:
        raise ValueError("Validated collection request required")
    # Revalidate serialized data in case an internal caller mutated the model.
    request = CollectionRequest.model_validate(request.model_dump())
    data = request.model_dump(mode="json")
    data["amount"] = format(request.amount,".2f")
    payload = {"merchant_id":merchant_id,"application_id":application_id,
               "operation":"collection","idempotency_key":key,"request":data}
    fingerprint = hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    return {"provider":request.provider,"payment_method":request.instrument.type,
        "currency":request.currency,"amount":data["amount"],"reference":request.reference,
        "fingerprint":fingerprint,"state":"validated_only","dispatch_enabled":False,
        "posting_enabled":False,"persisted":False,
        "blocker":"token_ownership_and_provider_certification_required" if request.provider=="iveri"
                  else "unified_dispatch_not_enabled_use_existing_authorized_api"}
