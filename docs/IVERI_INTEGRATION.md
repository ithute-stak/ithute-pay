# iVeri Enterprise integration — Phase 1

Baseline: 4c95bca7c713f9156c71da40dcaccf745297d115.
Source: iVeri Enterprise Developer Guide, REST API, Tokenization / New CIT/MIT Indicators, Payment Facilitator:
https://www.iveri.co.za/docs/enterprise-developer-guide-58

## Commercial policy approved 2026-12-03

Incoming card, recurring and batch collections: 1%; POS: 0.75%; refund service fee: LSL 5. Provider costs passed through, live disabled. Quotes are pre-tax, non-posting, LSL only, with explicit provider cost and per-transaction half-up cent rounding. Refund fees are separate from refund principal. No assumption of confirmed LSL acquiring or pricing.

## Contract and scope

REST POST /api/transactions; Enterprise WebAPI version 2.0; CertificateID and ApplicationID; Mode Test with test application ID. Nedbank portal is documented, not confirmed as IthutePay's acquiring endpoint. HMAC primitive follows timestamp + resource + query string + exact payload. Full digest header encoding and interoperability require provider test vectors and confirmation.

No network transport, raw PAN, CVV, live activation, new runtime registry entry, payment API or database migration in this phase. The existing phone-based PaymentProvider protocol is not a card contract; introduce a separately typed card interface rather than overloading phone fields.

## Subsequent gates

- Confirm merchant/acquirer eligibility, currency, test and live IDs, credential mode, PCI scope and fees.
- Build explicit test-only transport with response validation and no automatic financial replay.
- Use hosted/tokenized card capture; preserve consent, tenant isolation and token chain integrity.
- Map CIT/MIT and scheduled vs unscheduled recurring indicators; confirm profile configuration and batch contracts.
- PayFac requires approved configuration, submerchant data on every supported transaction, KYC/AML and settlement controls.
- Connect non-posting pricing to versioned existing commercial agreements, reconcile actual acquiring fees, and validate ledger, chargebacks and refunds before enabling.
- Preserve direct M-PESA and existing fee rules. Production activation requires separate approval and certification.
