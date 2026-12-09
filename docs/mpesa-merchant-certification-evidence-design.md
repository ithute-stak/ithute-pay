# M-PESA merchant certification evidence — implementation design

Status: implemented local reference registry; not provider certification. The existing authorization-readiness assessment stays read-only and remains independent of provider approval.

## Scope and trust boundaries

- Evidence belongs to exactly one merchant, one application, one M-PESA profile revision, one environment and one product (from the current M-PESA capability contract).
- An administrator can assess a pending own-shortcode onboarding, but tenant access remains restricted to existing approved own-shortcode applications. Resolve company, application and environment using existing route authorization helpers, never from a claimed merchant identifier in a request body.
- Merchant-wide fallback credentials, master credentials, another merchant's evidence, synthetic mandate fixtures, and sandbox approvals are not evidence for a production company profile.
- Evidence recorded inside IthutePay is not independently authenticated by Vodacom. A local review must not be described as provider authorization, customer consent, successful connectivity, or authorization to debit or transfer money.

## Evidence record and lifecycle

Implement an append-only event history with a scoped current view. A submission references a provider-issued case/reference number, evidence category (credentials, product permission, connectivity/certification result, or operational restrictions), capability, issuer, issued date, expiry (when applicable), permitted scope and restrictions. Use a bounded text identifier for the reference; do not accept secrets, API keys, PINs, tokens, customer payment data, free-form raw provider responses, or arbitrary URL/attachments in the initial version. Sensitive documentary material remains in the company's approved document repository; record a non-sensitive reference only.

Record the exact non-secret configuration revision marker with each entry. If the profile or credential binding changes, or evidence expires, the previous review becomes stale; it is retained for audit but cannot satisfy the current profile checklist. If no dependable revision marker can be established, fail closed and label the evidence unbound rather than inferring a match.

Proposed states: submitted, accepted_for_local_review, rejected, superseded, revoked; derived flags: expired, profile_changed, scope_mismatch. No local transition proves provider approval. Use distinct actors for submission and acceptance; reviewer must be an authorized platform operator. Review decisions have an actor, timestamp, bounded reason and expected previous revision. No hard deletion; duplicate submissions are idempotent within their exact scope and differing payloads using the same idempotency key conflict. Concurrency protection must prevent double acceptance and stale reviews.

## Interfaces

- Platform workspace: evidence queue, scoped active profile selection, current/stale evidence, local reviewer decision, history and blockers.
- Company portal: scoped list and evidence submission for eligible owners/managers; read-only view for finance roles. Tenant users cannot locally accept their own evidence.
- Reuse existing authenticated portal sessions, CSRF guards, non-cacheable responses, paginated bounded results, audit infrastructure, and exact application/environment authorization.
- Responses omit credentials, customer identifiers and raw evidence documents. No provider communications, uploads, URL fetching, scheduler or transaction writes.

## Release gates

1. Both sandbox and production scopes remain isolated; application/profile revisions invalidate prior readiness evidence.
2. Role checks, cross-company access rejection, CSRF, pagination, invalid product and malformed input tested.
3. Duplicate submissions, concurrent review, expiry/revocation, review audit visibility and stale profile changes tested.
4. Review records never change provider configuration, capability flags, credential verification, payment execution, customer mandate, payment state, retry or dispatch permissions.
5. Existing M-PESA, iVeri and financial integrity suites pass. LoanHub remains outside the release.
6. Any live activation requires a separate explicitly authorized release with provider confirmation and verified operational controls. No automatic activation upon completing the checklist.

The initial implementation uses immutable submission and review tables, structured reason codes and document references only. It derives the issuer label as reported Vodacom, and binds the permitted scope to the selected application/product. Restriction details remain in the referenced document. Exact duplicate request keys replay only unchanged payloads; a new key for an existing reference conflicts. Only owners/managers submit, only platform admins review, finance is read-only. The admin list includes actor IDs; the company list omits reviewer identifiers. The initial review may accept or reject; accepted records may subsequently be revoked or superseded. An expired reference remains visible but cannot be accepted. It does not assert any particular Vodacom product permission, provider API contract, or merchant certification result.

## Browser API

GET /api/v1/tenant-portal/merchants/{merchant_id}/applications/{application_id}/mpesa/certification-evidence
and GET /api/v1/admin/merchant-network/tenants/{merchant_id}/mpesa-profiles/{application_id}/certification-evidence
provide the scoped paginated evidence history (limit 1–50, optional UUID after cursor).
POST the tenant path to submit a reference with the server-issued profile revision,
UUID request key, product, category, non-secret provider reference, optional restriction
reference, issue/expiry dates, and explicit reference-only confirmation.
POST the admin path with /{evidence_id}/review, expected revision, decision, structured
reason, and explicit local-review-only confirmation.
The browser uses the existing session/CSRF mechanism and displays the records under
Provider readiness → Certification evidence. All responses explicitly disable
authorization, execution and dispatch. There is no provider call or financial write.


## Consolidated readiness checklist

Both existing GET authorization-readiness endpoints include a certification_summary
object with the Lesotho business date, exact profile binding availability, and a
fixed matrix of seven products by four reference categories. Counters are
current (accepted, unexpired, exact current binding), pending (current reference
awaiting review), stale (expired, future-issued, unbound or changed profile),
and adverse (current rejected, revoked or superseded reference). Stale status
takes precedence over review status. Zero current entries mean the local review
is missing, not that a particular Vodacom requirement has been proven mandatory.
All scoped references are aggregated in the database independently of evidence
history pagination. Only aggregate integers are exposed; no identifiers, document
references or secret binding values are returned. Provider authorization,
execution and dispatch remain false. No new database migration or write endpoint
is introduced. Returning from the evidence tab refreshes the checklist.
