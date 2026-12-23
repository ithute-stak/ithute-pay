# Customer identity linking

The dedicated cards portal runs card_site:application as a single WSGI worker with in-memory, five-minute sessions. The packaged entrypoint supersedes the earlier host-mounted card_site.py and links.json. Remove that override when switching the portal image. Keep the shared merchant API's authentication settings unchanged.

## Controls

* Use the existing ipay-customer-cards OIDC client at https://auth.ithute.co.ls with the exact callback https://cards.pay.ithute.co.ls/oidc/callback. Set ITHUTE_AUTH_ENABLED on the isolated portal only. Preserve no body or query logging, no caching, and trusted HTTPS forwarding.
* Allow GET on /, /cards, /profiles, /login, /style.css and /oidc/callback. Allow POST only on /onboard and /logout. Keep the request size cap at 512 bytes and deny /save-card. The application refuses to start if live capture or a vault key is present.
* Apply migration 0077 before enabling routes. Keep IPAY_ONBOARDING_ROUTES empty until the deployment has restricted access to the iPay registry and the approved production profile. Storage requires DATABASE_URL and DATA_ENCRYPTION_KEY for existing encrypted profile checks. Never supply a consent signing key, token vault key or payment execution credentials.
* Configure IPAY_ONBOARDING_ROUTES as a JSON object keyed by short names. Each value contains source (ipay, loanhub or batlokoa), merchant and application UUIDs, company UUID and a display label. Use the application UUID as company for direct iPay enrollment. For lenders use the exact LoanHub company UUID. Each route requires a distinct pinned live application, verified independently by the operator. Do not alias a lender to the master application's scope. Test lending bindings remain test-only.
* For lender profiles mount a dedicated 32-byte Ed25519 seed at /run/secrets/ipay_link_seed. Configure only the public key as IPAY_LINK_PUBLIC_KEY_HEX on LoanHub. IPAY_LINK_COMPANIES maps approved company UUID strings to loanhub or batlokoa. Batlokoa must also match the active borrower portal and activation company. Require the borrower activation schema in LoanHub. No change to the Batlokoa client is required.
* Review the profile names before launch. Direct enrollment proves control of an Ithute account only. It confers no KYC certification, payment authority or lender access. Require explicit consent before creating a profile. Existing customer records are never adopted through contact information. A verified external subject can open only its own selected scope.

## Verification and rollback

Use synthetic accounts first. Check an unlinked subject, valid consent, a second login, a mismatched tenant, declined verification, revoked membership, duplicate approval and account switching. A LoanHub outage must deny lender access. Clear a route to disable it, then restart the portal to invalidate sessions. Preserve customer links and consent history. Migration downgrade refuses to drop populated records.
