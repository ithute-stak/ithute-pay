# Customer identity linking

The dedicated cards portal runs card_site:application as a single WSGI worker with in-memory, five-minute sessions. The packaged entrypoint supersedes the earlier host-mounted card_site.py and links.json. Remove that override when switching the portal image. Keep the shared merchant API's authentication settings unchanged.

## Controls

* Mount a private persistent directory at /var/lib/ipay-accounts, writable only by the card process (0700). Protect backups and include the SQLite database in recovery tests. This credential store is separate from merchant and administrator roles. Restart the worker when disabling a login to end any in-memory sessions.
* Allow GET on /, /cards, /profiles, /login, /activate and /style.css. Allow same-origin POST on /login, /activate, /onboard and /logout. Allow up to 2048 bytes for the two credentials forms. Do not log request bodies. Remove the old identity callback from the edge. The application refuses to start with live capture or a vault key.
* Only a trusted operator may issue an invitation via services.card_accounts.invite(email). New accounts get a new random subject. To migrate a pre-existing profile, verify ownership independently and supply its exact verified_subject UUID. Never match an existing customer by email. A replacement invitation invalidates the previous pending invitation. An active password cannot be overwritten this way.
* Deliver the one-time setup code privately to the approved recipient together with https://cards.pay.ithute.co.ls/activate. Never put the code in URLs, logs or tickets. The code expires after one hour. Activation requires the matching email and a new password of 14 to 128 characters. Only an Argon2id password hash is retained. Eight failed password attempts lock an account for 15 minutes.
* Apply migration 0077 before enabling routes. Keep IPAY_ONBOARDING_ROUTES empty until the deployment has restricted access to the iPay registry and the approved production profile. Storage requires DATABASE_URL and DATA_ENCRYPTION_KEY for existing encrypted profile checks. Never supply a consent signing key, token vault key or payment execution credentials.
* Configure only the direct ipay route with its merchant UUID and pinned application UUID. The company must equal the application UUID. Leave LoanHub lender bindings empty. The card host rejects lender enrollment even if a lender route is present.
* Direct enrollment verifies control of a local iPay account and requires consent. It does not confer KYC approval or authority to pay. Existing profile links, customer IDs and consent history remain intact.

## Verification and rollback

Use synthetic accounts first. Check an unlinked subject, valid consent, a second login, a mismatched tenant, declined verification, revoked membership, duplicate approval and account switching. A LoanHub outage must deny lender access. Clear a route to disable it, then restart the portal to invalidate sessions. Preserve customer links and consent history. Migration downgrade refuses to drop populated records.

## Optional direct customer sandbox

The feature defaults to off. Apply Alembic 0078 first. Grant the isolated portal role SELECT, INSERT and UPDATE on ipay_sandbox_cards only in addition to existing profile access. Allow exact GET and POST /sandbox-cards on the dedicated cards host, preserving the body limit and no query/body logging. Leave POST /cards and /save-card denied. No changes to LoanHub or merchant dispatch are required.

1. Keep only the direct iPay route. Set IPAY_CARD_SANDBOX_APPLICATION to its internal application UUID and IPAY_CARD_SANDBOX_SUBJECT to one approved test account's immutable local customer subject UUID. Do not use email as a selector.
2. Mount a new independent 32-byte random binary key read-only at /run/secrets/ipay_sandbox_card_key. Never reuse a production key. Set IPAY_CARD_SANDBOX_CERTIFICATE to the sandbox-linked certificate ID. Set IPAY_CARD_SANDBOX_TEST_ID to the bank-issued Enterprise Test Application ID and independently pin IVERI_SANDBOX_TEST_APPLICATION_ID. Keep production capture, vault and all debit switches off.
3. Only after operator approval, Legacy confirmation and acquirer approval of the adapter's exact fixed simulator instrument set IPAY_CARD_SANDBOX_APPROVED, IPAY_CARD_SANDBOX_LEGACY_CONFIRMED and IPAY_CARD_SANDBOX_FIXTURE_CONFIRMED to 1. Set IVERI_SANDBOX_TOKENIZATION_ENABLED=true and IPAY_CARD_SANDBOX=1 in the portal only. Restrict egress to required services including the existing Nedbank test adapter endpoint.
4. Sign in, open the direct profile, select Manage sandbox card and explicitly consent. Only a correlated Test PANToken result can produce a saved mask. Check the mask after another login and remove it. Removal clears the local encrypted transaction index and retains the latest state and consent timestamps. There is no provider-side revocation request. A pending attempt can be removed without waiting for the provider. Wait at least 60 seconds between attempts.
5. To stop new requests, disable IVERI_SANDBOX_TOKENIZATION_ENABLED. Viewing and removal still work. Remove any test card before turning IPAY_CARD_SANDBOX off. Keep migration 0078 when rolling the app back if consent records exist.

## Optional QA tokenized 3DS debit

This feature ships disabled. It is confined to the dedicated QA customer portal. The laboratory callback and non-3DS debit routes are independent. Keep lender bindings empty and keep live capture, live vault keys and card payment dispatch disabled. No accounting, settlement or loan records are written.

### Prerequisites

Confirm the assigned MPI, approved token fixture, LSL 1.00, Legacy, COF, JWT signature and token binding with iVeri before activation. The implementation expects the existing flat RS256 callback contract plus a signed TransactionIndex matching the test token. It requires a signed successful transaction or PARes status Y, ResultCode 0, fully authenticated ECI, protocol and directory-server ID, and authentication data. Missing or incompatible evidence stops processing. If the provider uses another contract, update the verifier against their documented test vector first.

Apply migration 0079. In a deployment using the restricted ipay_onboarding schema, run the following as the table owner after verifying that the existing card view exposes only the designated QA subject. Grant no access to the public base tables.

```sql
CREATE VIEW ipay_onboarding.ipay_sandbox_3ds WITH (security_barrier=true) AS
SELECT a.* FROM public.ipay_sandbox_3ds a
WHERE EXISTS (SELECT 1 FROM ipay_onboarding.ipay_sandbox_cards c WHERE c.link_id=a.link_id)
WITH CASCADED CHECK OPTION;
GRANT SELECT, INSERT, UPDATE ON ipay_onboarding.ipay_sandbox_3ds TO ipay_cards_portal;
```

Register https://cards.pay.ithute.co.ls/sandbox-cards/3ds-return with iVeri. Route only POST on this exact path to the portal. Allow at most 32768 bytes of form data here and retain the existing 512-byte limit elsewhere. Preserve Content-Length, HTTPS and host forwarding. Disable body, query and response logging, caching and third-party scripts. The callback never establishes a session. Run one portal worker as before.

Set these only in the isolated portal after written confirmation. Leave the bridge's debit flags unchanged.

- IPAY_SANDBOX_3DS_RETURN_URL must equal the registered URL above.
- IVERI_SANDBOX_3DS_MPI must be bankserv or cybersource as assigned by iVeri.
- IVERI_SANDBOX_JWT_ISSUER, IVERI_SANDBOX_JWT_AUDIENCE and IVERI_SANDBOX_JWT_PUBLIC_KEY must match the provider. Use their callback public PEM, never the merchant certificate or an application signing key.
- Enable IVERI_SANDBOX_JWT_CONTRACT_CONFIRMED, IVERI_SANDBOX_3DS_ENABLED, IVERI_SANDBOX_DEBIT_TEST_ENABLED and IVERI_SANDBOX_TOKEN_DEBIT_ENABLED. Keep the previous portal sandbox gates and set IPAY_SANDBOX_3DS_DEBIT_APPROVED=1 last.

### Exercise and review

From Manage sandbox card select the LSL 1.00 consent checkbox, start the test and continue to iVeri. The standard gateway form sends the masked test PAN and simulator TransactionIndex through the approved QA browser to Nedbank. Do not capture the form, network trace or JWT. The card list never displays the index. The test must complete within five minutes and before the original portal session expires. Signing out or removing the card before the callback prevents authorization.

Each test token revision supports one attempt. A verified denial consumes the attempt without submitting a debit. Only a verified success can claim submission. Unknown outcomes, including uncorrelated code 255, and interrupted submissions block another test for the profile even after re-enrollment. Use the displayed reference and stored merchant trace to reconcile with the gateway through authorized support. Do not clear the claim or retry automatically. The dashboard shows a diagnostic result only. Disable IPAY_SANDBOX_3DS_DEBIT_APPROVED and restart the portal to close testing. Retain the audit table.

## Card integration reads

Expose GET /api/v1/public/card-integration and GET /api/v1/public/card-integration/openapi.json
on the merchant API host. Both describe the test contract only. Keep merchant keys server-side.
Use GET /api/v1/payments/capabilities with its dedicated discovery key for application-specific capabilities.

On cards.pay.ithute.co.ls add only these exact GET paths to the existing portal reverse proxy allowlist.

- /api/v1/me/profile
- /api/v1/me/sandbox-cards
- /api/v1/me/sandbox-3ds

Preserve HTTPS, Host, Origin, Fetch Metadata and the session cookie. Disable shared caching,
CORS and request body logging. Do not forward a wildcard API prefix. After rollout confirm
anonymous GET returns 401, POST and requests with query parameters return 404, and only
a reverified direct session can see profile data. Both simulator routes additionally require
the dedicated QA subject and application. Neither route starts authentication or a debit.
No change to callback routing, lender configuration, enrollment or execution flags is needed.

## Developer playground

Open /documentation#playground. Public catalogue and OpenAPI requests omit cookies.
Private reads use the current business session and require an active owner, manager or
developer membership in an approved, KYC-verified, own-shortcode merchant. Select
an active unbound test application, then choose a read. List customers first to
select a synthetic customer for card status. Clear removes the result and selections.

Private execution is opt-in per test application and scope. Mount the following
individual ASCII secrets read-only in the bridge, replacing APP_UUID with the canonical
application UUID. Use expiring, dedicated test keys issued for that application only.

| Secret file | Exclusive scope | Allowed GET requests |
| --- | --- | --- |
| /run/secrets/ipay_playground/APP_UUID/capabilities | payments:capabilities:read | Capabilities in LSL |
| /run/secrets/ipay_playground/APP_UUID/customers | payments:customers:test | List or retrieve synthetic customers, card status and payment methods |

Provisioning grants the listed roles access to these reads. Omit a file to withhold that
group. Remove the file and revoke its key to withdraw access. Never paste keys into
the browser or commit them. A key with additional scopes, no expiry, the wrong
application or a live prefix fails closed. The portal signs a fixed GET and executes
the normal merchant router in process. The browser shows the target path and the
playground HTTP status. It sends no merchant secret. Customer identifiers are
synthetic UUIDs only. Keep query strings out of access logs. No payment, 3DS,
lender, card enrollment, customer creation or revocation action is available.
