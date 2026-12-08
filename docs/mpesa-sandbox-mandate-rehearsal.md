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
