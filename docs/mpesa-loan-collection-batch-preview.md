# Company M-PESA loan collection batch preview (test only)

POST /api/v1/payments/collections/mpesa-batch-preview

Use a dedicated IthutePay test application's `payments:collections:test` credential.
Supply `confirm_synthetic_only: true` and 1–50 items with opaque
`loan_reference`, local `mandate_id`, `expected_snapshot_version`,
`expected_snapshot_fingerprint`, and integer `requested_minor` in LSL cents.
First submit the synthetic lender snapshot using the existing lender-snapshots API.
Only the matching current-date stored snapshot is considered. Duplicate loan,
mandate, or installment identifiers are rejected. No caller-supplied balances,
mandate permissions, shortcodes, or prior-charge states are accepted.

An active, independently enrolled company and exact sandbox application profile
with direct-debit capability are required. The mandate must be a locally seeded
synthetic fixture with `metadata_json.synthetic_loan_collection` containing true
`synthetic_only`, matching customer and loan IDs, profile ID/revision (updated_at
ISO format), shortcode, integer maximum_minor and remaining_minor, and boolean
partial_amount_allowed. Valid active monthly or once dates are required.
No fixture creation API is introduced. The existing mandate lifecycle is unchanged.

A plan is capped at the requested amount, recorded outstanding debt, installment
remainder and synthetic mandate limits. Partial plans require fixture permission.
Any existing charge on the mandate blocks planning pending reconciliation.
Results report per-item outcomes and aggregate planned cents. No funds are
reserved, no balances queried, no verified consent asserted, and no retry,
provider dispatch, payment posting or authorization occurs. This is not a
scheduler. Actual automatic collections require certified provider capabilities,
mandate terms, durable reservations, reconciliation and authorized execution.

LoanHub is not modified.
