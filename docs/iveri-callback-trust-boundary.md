# iVeri notification trust boundary

Reference: https://www.iveri.co.za/docs/enterprise-developer-guide-58,
Out of band transaction notification and TransactionStatus sections.

The published notification example decodes JSON containing Base64 VXML.
That format alone does not authenticate the sender. The example does not
specify a cryptographic callback signature contract. Do not assume that
outbound REST digest authentication also authenticates inbound messages.

The internal fixture receipt store correlates the reserved application,
reference, trace, amount and currency. Provider identity duplicates are
idempotent; conflicting payloads, multiple identities per draft and
identity collisions across drafts cause quarantine. The review service
requires consistent status evidence as well as the receipt. Fixture
evidence never grants authority to post a journal, retry or settle.

The public bank callback route remains intentionally unavailable pending
the bank-approved sender authentication contract and registered callback
destination. Required external evidence includes authentication scheme,
key lifecycle, replay/timestamp semantics, retry/acknowledgment contract,
certificate requirements and actual test notifications and status responses.
Do not use a guessed HMAC header or an arbitrary shared secret as proof of
iVeri sender identity. The existing M-Pesa callback flow is unchanged.

This change does not connect LoanHub or enable financial transport.
