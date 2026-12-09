# Offline company M-PESA mandate registration

These routes are exclusively for synthetic data and a dedicated test key with
`payments:collections:test`. They are not Vodacom direct-debit authorization
and do not call a provider or create a financial transaction.

- POST /api/v1/payments/collections/mpesa-mandate-fixtures: register immutable
  local terms using a current lender snapshot, loan reference, expected snapshot version
  and fingerprint, maximum_minor, total_limit_minor, partial_amount_allowed,
  frequency (once/monthly), starts_on, expires_on, optional day_from/day_to for
  monthly terms, and confirm_synthetic_only=true.
- GET /api/v1/payments/collections/mpesa-mandate-fixtures: scoped list (limit
  1–50, optional UUID after cursor).
- POST /api/v1/payments/collections/mpesa-mandate-fixtures/{mandate_id}/revoke:
  irreversible local cancellation, safe to repeat.

Amounts are integer LSL minor units. Registration requires approved company
sandbox configuration, active customer, current snapshot, and terms covering
the due date. One immutable registration per loan/application; identical replay
returns the original record, including revoked state; changed terms conflict.
No provider identifier, phone number, credential or token is accepted or stored.
The local fixture ID can be used in the existing batch preview and schedule.
Normal provider mandate endpoints reject fixture identifiers and reserved fixture
metadata. Revocation does not imply provider cancellation; the fixture never
represented a provider authorization. No execution or retry is authorized.

## Business portal

Under M-PESA loan collections, select an active test application and open the
Mandates tab. Owners and managers of approved, verified own-shortcode companies
can load a current synthetic lender snapshot by loan UUID, review the asserted
installment and outstanding amounts, set one-time or monthly limits, explicitly
confirm synthetic-only terms, and cancel a local record after confirmation.
Finance users can view the scoped list but cannot register or cancel records.
The list is paginated and supports status filtering. Changing company or
application clears the selected workspace. No real customer payment details
should be entered.

Browser routes use authenticated user sessions and existing CSRF controls:
GET/POST /api/v1/tenant-portal/merchants/{merchant_id}/applications/{application_id}/mpesa/mandate-fixtures,
GET the same path with /snapshot/{loan_reference}, and POST with
/{mandate_id}/revoke. The server resolves the snapshot fingerprint internally
and rejects version changes. Responses omit customer identifiers and
fingerprints and are non-cacheable. Changes generate scoped audit records.
All records are immutable local fixtures, not provider mandates; no debit,
provider registration, cancellation request, posting or background job runs.

## Provider authorization readiness

The company portal and platform administrator company-profile workspace include
a Provider readiness tab. Select an active test or live application to view
the environment-specific local assessment. Finance, manager and owner users
of approved own-shortcode tenants have read-only access; platform admins can
also assess pending own-shortcode enrollments.

GET /api/v1/tenant-portal/merchants/{merchant_id}/applications/{application_id}/mpesa/authorization-readiness
and GET /api/v1/admin/merchant-network/tenants/{merchant_id}/mpesa-profiles/{application_id}/authorization-readiness
are non-cacheable session-authenticated reports. No other merchant's
configuration or credential values are returned. A profile inherited from a
merchant-wide configuration is not independent application evidence.

The report distinguishes credential presence from connectivity, recorded
shortcode ownership from provider confirmation, requested products from explicit
local capability flags, and sandbox rehearsal readiness from live authorization.
Credential connectivity, provider authorization, customer consent, dispatch
and financial execution are always unverified or disabled in this assessment.
It never decrypts credentials, sends a network request to Vodacom, writes
configuration, or authorizes transfers or customer debits.

Before a separate live activation release, obtain provider-confirmed credentials,
product permissions and direct-debit terms (including any permitted partial
collection and retry rules), provider-connected test evidence, verified
customer consent and provider mandate, and reviewed operating and
reconciliation controls. Local checklist completion is not certification.
