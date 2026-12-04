"""Read-only platform capability discovery; not merchant execution authorization."""
from .payment_methods import payment_method_catalog, payout_provider_catalog


def payment_capabilities(db, *, currency: str, environment: str):
    # Existing public catalogs describe platform gateway configuration, not
    # application-specific routing, credentials, KYC or settlement authority.
    collection = bool(payment_method_catalog(db,currency)["methods"])
    payout = bool(payout_provider_catalog(db,currency)["providers"])
    def operation(name, path, catalog=None):
        return {"operation":name,"endpoint":path,"implementation":"existing_api",
                "platform_catalog_available":catalog,"execution_authorized":False}
    def card(name, implementation, path=None):
        return {"operation":name,"endpoint":path,"implementation":implementation,
                "platform_catalog_available":False,"execution_authorized":False}
    return {"schema_version":"1.0","currency":currency,"application_environment":environment,
            "discovery_only":True,"providers":[
        {"provider":"mpesa","payment_method":"mobile_money","operations":[
            operation("collection","/api/v1/payment-intents",collection),
            operation("payout","/api/v1/payouts",payout),
            operation("transfer","/api/v1/transfers"),
            operation("status","/api/v1/transactions/{transaction_id}/refresh-status"),
            operation("reversal","/api/v1/transactions/{transaction_id}/reversals")]},
        {"provider":"iveri","payment_method":"card","operations":[
            card("collection","offline_foundation"),
            card("draft","test_only_api","/api/v1/iveri/drafts"),
            card("tokenization","incomplete"),card("recurring","offline_foundation"),
            card("batch","offline_foundation"),card("payment_link","offline_foundation"),
            card("refund","offline_foundation"),card("reversal","offline_foundation"),
            card("pos","incomplete"),card("payout","not_supported"),
            card("transfer","not_supported"),card("status","offline_foundation")],
            "dispatch_enabled":False,"posting_enabled":False,"live_enabled":False,
            "currency_certified":False}]}
