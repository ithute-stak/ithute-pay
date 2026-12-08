# M-PESA company collection schedule and reconciliation monitor (offline)

GET /api/v1/payments/collections/mpesa-collection-schedule

Use an authenticated test application with the exclusive `payments:collections:test`
credential. This endpoint discovers local synthetic M-PESA mandate bindings without
requiring the client to enumerate loans. Optional query parameters: horizon_days
(0–31, default 7), limit (1–50, default 50), after (opaque UUID returned as next_cursor).
Continue until next_cursor is null. Counts are page-local, not company-wide totals.

The server uses the Africa/Maseru business date, the latest current-date lender
snapshot, active customer, current independent company profile, and synthetic mandate
terms. Today and future entries have capped estimated minor units; a future entry
must be completely revalidated on its due date. Past due installments are not advanced
or rescheduled automatically. A missing, cancelled or mismatched mandate is blocked.
A prior mandate charge, duplicate loan/mandate or installment binding, or existing
card repayment hold requires manual reconciliation. This is a deliberately conservative
policy, including historical charges/holds: this API cannot establish a reconciled
remaining authorization. The existing batch preview applies the same cross-rail checks.

No scheduled job is created; no polling, balance inquiry, provider connection, funds
reservation, retry, execution, or journal posting occurs. Estimates are not verified
debts, consent or payment authority. Callers must never treat a calendar row as an
instruction to debit. Real scheduler dispatch and retry policy remain disabled until
provider certification and durable cross-rail reservation/reconciliation are approved.
LoanHub is unchanged.
