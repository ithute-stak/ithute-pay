# Standalone IthutePay API completion plan

Scope: IthutePay only. LoanHub and other applications consume the completed APIs later. Preserve existing direct M-PESA contracts and runtime; do not register iVeri for live routing until certified.

## Verified route inventory
Existing payment routes: /payment-intents (create/list/get/confirm/cancel/refresh-status/settlement), /payouts (quote/create/list/get/refresh-status), /transfers (create/list/get), /transactions (list/get/refresh-status/reversals), /reversals, /funding-accounts and reconciliation.
Existing supporting routes: /mandates (create/list/get/refresh/charges/cancel), /finance (balance/accounts/trial-balance/journal/ledger/settlement-requests), /developer (events/webhook-endpoints/webhook-deliveries/replay).
Route presence does not establish provider availability or permission to execute. Existing M-PESA runtime must remain intact.

iVeri currently has non-dispatchable /iveri/drafts and administrative configuration, agreement, preparation, readiness and certification endpoints. Offline card, recurring, batch, refund, payment link, reconciliation and accounting primitives do not constitute certified payment processing.

## Priority order
1. Establish a capability contract that distinguishes existing routes, offline implementation, certified execution and merchant authorization. No unsupported payment operation may silently fall back to another provider.
2. Complete scoped test client access without activating inactive tenant applications or bypassing approved KYC, contract or credential controls. Existing tenant credentials are deliberately inert and allow only events:read and webhooks:read. Existing tenant API authorization allows only exact read routes plus restricted onboarding.
3. Establish provider-neutral collection contracts (card token and mobile money are distinct instruments), transaction identity and idempotency. Preserve existing endpoints; no new live execution path until certification.
4. Obtain provider-confirmed digest header encoding and timestamp carriage, test credentials, supported LSL acquiring profile, callback verification, costs and settlement agreement. No guessed authentication headers.
5. Complete certified tokenization, customer consent, recurring and batch collections, payment links, refund/reversal balance limits and POS contract. Card payouts/transfers are not assumed supported.
6. Complete verified provider evidence correlation, exactly-once ledger posting and signed external events, then settlement reconciliation. Separate provider-direct commission billing from any approved custody model.
7. Complete merchant dashboards, developer API documentation, PostgreSQL concurrency and failure recovery, end-to-end sandbox certification and controlled deployment.
8. Only then resume external integrations, including LoanHub.

## Commercial baseline
iVeri card/recurring/batch 1%, POS 0.75%, refund M5, provider costs passed through separately, negotiated agreements supported. Existing M-PESA commercial and routing behavior remains unchanged.

## Release gate
All CI passing is necessary but does not prove acquiring bank connectivity, money movement or settlement. Mock observations and internal certification reviews cannot authorize posting. No PAN/CVV storage, automatic live activation or simulated production success.
