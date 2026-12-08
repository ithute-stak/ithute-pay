# Direct company ↔ Ithute merchant transfers (preview only)

Each Vodacom M-PESA company is independent. Direct merchant transfers do not
require intermediate custody of loan payments or reuse of the Ithute API key.

- Commission payment: company → Ithute.
- Funding transfer: company → Ithute or Ithute → company, only for an approved
  business purpose; no pooling or automatic debit of borrower receipts.
- The sender uses its own scoped provider profile. The recipient is resolved
  from the opposite merchant's own profile.
- The selected company application determines sandbox or production; both
  merchant profiles must belong to that environment.
- A requested product is not an approved B2B capability. Match distinct
  shortcodes to verified enabled ownership, check the commercial agreement,
  account status, profile completeness and sender B2B capability.

## Read-only administrative endpoint

POST /api/v1/admin/merchant-network/tenants/{merchant_id}/mpesa-profiles/{application_id}/b2b-preview

Body: direction (company_to_master or master_to_company), purpose
(commission_payment or funding_transfer), amount_minor (positive integer LSL
cents). No caller-supplied sender/receiver shortcode, receiver merchant ID,
or provider credentials. Platform administrators only.

The UI is Merchant network → Company M-PESA profiles → select application →
Direct B2B merchant communication. The result is a proposed one-hop routing
plan, not a transfer or a settlement instruction. It never calls the provider,
decrypts credentials, creates a transfer, or posts a journal. Even a passing
local configuration check does not authorize dispatch. No actual confirmation
of available funds, commission owed or provider costs is implied. Existing
pass-through and standalone collection/disbursement engines are untouched.
Future execution must bind an approved payable or funding authorization,
durable idempotency identity and verified provider response before posting.


## Persistent proposal register (non-financial)

The b2b-requests collection under the same company/application path accepts
the preview fields plus source_reference and idempotency_key. Identical
replays return the stored proposal. A different request with the same
idempotency key or same normalized business reference for the company,
environment and purpose is rejected, even across applications. Reference
reservation remains in force after rejection. No wallet funds are reserved.

GET lists the scoped records. POST b2b-requests/{request_id}/review accepts
approve and evidence_reference. A different administrator must review; an
approval rechecks current configuration and independently owned shortcodes,
and records the current profile IDs and timestamps. A rejected or approved
plan is final for this workflow; there is no payment initiation endpoint.

A commission statement reference is a proposal for review, not recognition
of a commission liability. An approval is not verification of payable,
funding balance, provider fee or execution authority. No ledger postings,
provider requests, receipt verification or dispatch code is introduced.
Migration 0070 adds the request register without altering existing tables.
