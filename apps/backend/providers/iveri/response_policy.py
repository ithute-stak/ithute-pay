"""Conservative offline guidance for iVeri Enterprise debit responses.

Source: https://www.iveri.co.za/docs/enterprise-developer-guide-58
Gateway Response Codes / Transaction Result Codes / Merchant Advice Codes.
This module never authorizes a retry, a debit, posting, or a balance enquiry.
Actual acquirer-specific behavior requires certification.
"""
from dataclasses import dataclass
from .cards import classify_debit


@dataclass(frozen=True)
class ResponseDecision:
    category: str
    next_action: str
    result_code: str | None = None
    reconciliation_required: bool = True
    retry_authorized: bool = False
    execution_authorized: bool = False
    posting_enabled: bool = False
    balance_known: bool = False
    provider_verified: bool = False


# Codes are interpreted only alongside the documented result status.
# A generic denial does not establish insufficient funds, and free-text
# descriptions cannot establish issuer advice or permission to retry.
FAILURES={
    "1":("timeout","reconcile_original"),
    "2":("gateway_unreachable","reconcile_original"),
    "3":("hot_card","stop_card_collection"),
    "4":("denied_reason_unconfirmed","review_with_customer"),
    "5":("issuer_contact_required","contact_acquirer"),
    "7":("authentication_invalid","review_authentication"),
    "8":("unsupported_card","request_alternative_payment"),
    "9":("processing_failure","reconcile_original"),
    "10":("card_blocked","stop_and_review_issuer_advice"),
    "11":("invalid_amount","review_request"),
    "14":("invalid_card","request_updated_payment_method"),
    "16":("invalid_expiry","request_updated_payment_method"),
    "19":("incorrect_pin","stop_card_collection"),
    "23":("token_unavailable","request_updated_payment_method"),
    "24":("recurring_account_invalid","review_mandate_and_account"),
    "255":("provider_error","reconcile_original"),
}


def interpret_debit_fixture(request: dict, response: dict | None) -> ResponseDecision:
    """Interpret correlated test evidence only; never trust a naked result code."""
    evidence=classify_debit(request,response)
    if evidence.outcome=="unknown":
        return ResponseDecision("unknown_outcome","reconcile_original")
    if evidence.outcome=="reported_approved":
        return ResponseDecision("reported_approval","verify_original",evidence.result_code)
    code=evidence.result_code
    status=response["Transaction"]["Result"]["Status"]
    if status=="1":
        # A warning can represent a successful or partially successful payment.
        # A changed amount is rejected earlier by correlation and stays unknown.
        return ResponseDecision("warning_requires_review","reconcile_original",code)
    if status!="-1" or code not in FAILURES:
        return ResponseDecision("unrecognized_result","reconcile_original",code)
    category,action=FAILURES[code]
    return ResponseDecision(category,action,code)
