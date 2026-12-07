# iVeri PayFac network — first sandbox foundation

This is an additive, administrator-only rehearsal. The existing merchant registry,
iVeri credential vault, PayFac wire-field builder and existing collection APIs are
unchanged. No provider dispatch, actual bank account verification, custody,
financial posting, commission split or disbursement is enabled.

## Setup

1. Use the existing IthutePay platform master merchant and a test application.
2. Stage its sandbox iVeri environment profile with LSL and collections.
3. Register each lending company and its own active test application normally.
4. As platform administrator, POST the profile below. Each company has a unique
   TEST-prefixed submerchant identifier and two distinct synthetic UUID references
   for settlement and funding. These references are not account numbers, bank
   aliases, verified accounts or payment instructions.
5. A different platform administrator reviews the profile.
6. Preview the locally resolved MerchantSubID and documented merchant fields.
   A suspended profile or changed/revoked master credential revision cannot route.

All paths below are under /api/v1/admin/iveri/payfac/merchants/{merchant_id}/applications/{application_id}.

| Method | Suffix | Purpose |
|---|---|---|
| POST | (none) | Create immutable pending sandbox profile |
| GET | (none) | Retrieve profile status |
| POST | /review | Independent local review |
| POST | /suspend | Suspend reviewed profile |
| GET | /route-preview | Read locally constructed merchant descriptors |

POST fields: master_application_id (UUID), sub_id (TEST- plus uppercase letters,
digits, underscore or hyphen), name, city, region, postal_code, address,
category_code (four digits, not 0000), settlement_reference and funding_reference
(distinct nonzero synthetic UUIDs). Use only synthetic descriptors and references.
No credentials, PAN, actual bank details or arbitrary routing overrides are accepted.

The preview is deliberately not an executable payment request. The existing
direct settlement model remains the default; its current commission accounting
is a separate invoice rehearsal, not automatic bank splitting. All authorization,
certification, posting and dispatch flags remain false.

## Administrator console

Open the iVeri workspace and select **PayFac companies**. Register the master in
Merchant network first. The page loads that existing master and filters company
and master application options to active internal test applications. Select a
company application, load its profile, and if absent propose a synthetic profile.
The browser generates separate UUID references; do not enter real bank details.
A different platform administrator reviews the displayed descriptors. Only a
reviewed current profile can produce a local routing preview. Suspension blocks
further previews. Changing company or application clears the previous scope.
The UI rejects unexpected execution flags or mismatched application responses.

## Next integrations

- Reviewed profile revision/renewal workflow.
- Bank-approved submerchant onboarding and account ownership verification,
  separately scoped to sandbox and production.
- Bind the verified identity to the existing authorized recurring collection
  contract, including token/mandate ownership and idempotency checks.
- Bank-supported direct split settlement, commission evidence and reconciliation.
- Separate approved disbursement rail with beneficiary verification and exact
  recipient amount; never implement a payout via a refund.
- Tenant-scoped developer APIs, certification and release gates.

No change to LoanHub or to any other payment provider is required for this slice.


## Separate recurring application (Phase 3B)

The existing master application is retained as the initial authorization role.
Stage a second active **test** application belonging to the same platform master
with the recurring product and a different provider application ID. No new
credential store is used. Under the existing company path:

- POST /recurring-mapping with recurring_application_id (internal UUID) and
  expected_recurring_profile_version (positive integer).
- GET /recurring-mapping retrieves stored metadata and review state.
- POST /recurring-mapping/review requires a different platform administrator.
- GET /recurring-mapping/route-preview verifies both current credential versions,
  company review status, ownership and distinct roles before returning only
  synthetic company descriptors.

One shared recurring master application is supported; each company needs a
separately reviewed mapping. Existing company rows and initial previews remain
unchanged. A suspended company or a revoked/changed credential blocks recurring
previews. Phase 7G adds controlled renewal of the same recurring role;
actual scheduler integration remains separate follow-up work. No network calls, real token processing, or
financial execution are enabled.


## Automatic application resolution (Phase 3C)

GET /api/v1/payments/collections/payfac-recurring-route-preview uses the existing
dedicated collection rehearsal API key. The authenticated application's exact
company profile and separately reviewed recurring mapping determine the route.
There is no caller-supplied company override, master credential, token or
payment request. The response contains the caller's own synthetic submerchant
ID, settlement model and disabled execution flags. An unconfigured, suspended,
inactive or stale route is rejected, not silently redirected to another company.

The internal service shares the same resolution with the administrator preview
and composes the existing offline scheduled repayment planner. Both mandate
provider application IDs must match the reviewed initial/recurring roles. All
existing amount, customer, consent-fixture, date and prior-attempt checks remain
in force. The service accepts synthetic fixtures only; no production token
registry or schedule worker is connected yet. No data migration is required,
and the pre-existing collection endpoints are unchanged.


## Offline installment scheduler binding (Phase 3D)

Existing fixture installment reservations (single, due worker, batch, and
loan hold) use the same local reservation service. When a company application
has a PayFac profile, that service resolves its current reviewed recurring
route and records an immutable local routing snapshot in the same transaction
as the installment reservation. A pending, suspended, missing recurring
mapping or stale master role blocks the reservation; the worker rolls back
the candidate draft. Applications without PayFac registration retain their
existing behavior. Historic reservations are not backfilled or rerouted.

Migration 0061 adds one routing snapshot per installment and draft, including
the company's synthetic submerchant ID, internal initial/recurring application
IDs, approved profile versions, and Model A (provider_direct). The due worker
returns a minimal non-executable summary for newly reserved PayFac items.
Batch records retain their existing format; the snapshot is persisted alongside
the corresponding installment. No payment, ledger entry, token re-binding,
retry or provider network command is created. These are *local fixture*
reservations only; a tenant's existing encrypted token does not become a
master-bound token. Actual PayFac token enrollment and verified consent under
the master roles still require bank-supported capability and separate tests.


## Authenticated loan references and reconciliation (Phase 3E)

Use the existing dedicated test collection API key and lender-snapshot API.
The snapshot identifies the opaque loan UUID and the exact local installment
UUID. For a current due, unheld installment with a matching local card
collection draft, submit POST /api/v1/payments/collections/payfac-loan-holds
with loan_reference, draft_id, expected_snapshot_version,
expected_snapshot_fingerprint, expected_installment_version, and
confirm_synthetic_only=true. No company, token, routing credential, or amount
override is accepted. The authenticated application determines the company.
The stored customer, installment, draft and consent must agree. This endpoint
requires the exact asserted installment amount; it does not infer permission
to reduce it. Existing partial repayment rehearsals are unchanged.

Migration 0062 records one immutable binding from the existing loan hold to
the exact lender assertion and Phase 3D route snapshot. The whole reservation
and binding are atomic. Exact repeats return the existing historical record;
conflicting revisions cannot create a second hold. Existing generic loan holds
are not retroactively promoted to authenticated PayFac evidence.

GET /api/v1/payments/collections/payfac-loan-holds/{loan_reference} returns the
company's own historical route, loan/instalment references, original snapshot,
and existing loan lifecycle. Later lender revisions are signalled without
changing the original hold. Existing administrator review/cancellation remains
available; a cancelled or unknown outcome cannot trigger a retry, release the
loan exclusion or mark a payment or settlement as verified. Suspended company
routes remain readable as history while new reservations are blocked.
No bank report, money movement, settlement proof or accounting entry exists.


## Company settlement allocation (Phase 4A)

POST /admin/iveri/payfac/merchants/{merchant_id}/applications/{application_id}/installments/{installment_id}/settlement-preview
requires platform administrator access, an integer synthetic provider cost in
LSL minor units and confirm_synthetic_only=true. It validates the current
reviewed company route against the stored reservation and freezes or reuses
the existing installment fee quote (recurring or batch), including the
company's independently approved commercial agreement. No new fee table or
migration is needed. Conflicting costs, stale routes and cancelled reservations
are rejected; a failed preview leaves no newly frozen quote.

Model A remains provider_direct. The response shows two mutually exclusive
illustrations: current separate commission invoicing (company bank credit
equals gross minus provider cost) and candidate direct bank split (company
credit equals gross minus provider cost and commission; the master receives
commission, with no separate commission invoice). Both conserve collected
funds and yield the same company net after commission. The existing invoice,
settlement reconciliation and ledger logic is unchanged; neither illustration
creates a bill, payment, settlement confirmation, or journal.

The company destination is its synthetic settlement reference, not its
funding reference. The commission destination is a role only: no master
commission account is configured or verified. Actual bank split support,
account verification and settlement evidence are still required before
any financial execution. The endpoint never contacts the provider.


## Master commission destination and synthetic split evidence (Phase 4B)

Migration 0063 adds one immutable synthetic commission destination for the
registered master initial collection application, with independent internal
review and suspension. The platform administrator uses the existing PayFac
merchant/application path (with master IDs) plus /commission-destination
(GET, POST), /commission-destination/review and /commission-destination/suspend
(POST). Proposal requires account_reference (a nonzero synthetic UUID) and
confirm_synthetic_only=true. A company funding or settlement reference cannot
be reused as the master reference, in either registration order. A staged
sandbox collection role and current credential version are required for review.
A reviewed destination can appear in the existing Phase 4A preview, but never
authorizes bank execution. Pending, suspended or stale destinations do not
appear in new previews. Rotation is not supported in this slice.

After freezing the Phase 4A fee preview, a platform administrator may submit
POST /admin/iveri/payfac/merchants/{merchant_id}/applications/{application_id}/installments/{installment_id}/split-reconciliation
with confirm_synthetic_only=true, report_reference (unique synthetic UUID),
company_reference, commission_reference, merchant_sub_id, and exact LSL
gross_minor, provider_cost_minor, company_bank_minor, platform_bank_minor.
Reports cannot create or alter a fee quote. All amounts and destinations must
match the current reviewed route and frozen candidate split; mismatch rejects
without creating evidence. One report reference globally and one record per
installment prevent duplicates; exact current repeats are idempotent. GET on
the same path preserves historical evidence after route/destination suspension
or credential revocation for an active scoped test application.

These are matched synthetic reports only, NOT authenticated bank receipts.
No actual settlement can be verified, and no funds, invoice, ledger or
revenue posting is created. The existing separate-invoice default and
provider-direct settlement remain unchanged. A bank-approved split report
format and real account verification are separate integration work.


## Administration dashboard (Phase 4C)

Open iVeri > PayFac companies > Settlement and commission. The selected
registered master and active test application scope the commission destination.
A synthetic UUID is generated by the dashboard; independent review and
suspension use the existing server controls. Select and load a company
profile before entering a local reserved test installment UUID and explicit
synthetic provider cost in minor units. Model A and the candidate split
are displayed separately. Enter independent synthetic report references and
amounts to match the frozen quote, or retrieve the historical evidence by
installment UUID. A reviewed company and reviewed destination are required
for a new match; historical evidence may be retrieved after suspension.
Changing scope, destination or installment clears the prior allocation view.
The dashboard rejects mismatched or unsafe responses and never presents a
synthetic match as actual bank verification. No production data or financial
execution is enabled.


## Direct loan disbursement rehearsal foundation (Phase 5A)

Migration 0064 adds a separate synthetic loan instruction, unique by merchant
and loan UUID even if the merchant has multiple applications. It does not
reuse the incoming collection or M-PESA payout engine. No outbound bank
capability or command is assumed. The company must have an active reviewed
test profile and current registered master sandbox profile. The company
funding reference is derived server-side, never supplied by the caller.

Platform admins use the existing scoped PayFac path plus
/disbursements/{loan_reference} (POST, GET) and
/disbursements/{loan_reference}/review (POST). A proposal requires a nonzero
synthetic borrower UUID, confirm_synthetic_only=true, principal_minor,
commission_bps and provider_cost_minor. These are explicit rehearsal terms,
NOT bank-approved fees or a commercial agreement. The borrower receives the
full principal; the commission (rounded half up) and estimated provider cost
are additional lender charges. For example, 100000 minor units principal,
200 basis points and 35 minor units cost produce a 102035 minor-unit lender
total. No ledger posting or invoice is created. Model A stays unchanged.

The proposal freezes the loan, borrower, funding route, master version and
terms. Exact repeats on the current route return that record; conflicts
and duplicate loans in another application are rejected. Independent review
requires the same current route and terms. Company suspension or master
revocation blocks review and new proposals; historical GET retains the
record within the exact active test application. The synthetic borrower
reference must not equal any registered company or commission account.
The reverse registration order is also guarded: a new company funding or
settlement reference or master commission destination cannot reuse a borrower
reference from an existing instruction, or a registered beneficiary borrower
or account reference, including pending/suspended records. All checks are
serialized by the existing platform master lock. This protects local synthetic
identities only; it is not bank account ownership verification.

No actual borrower identity, bank account or balance is verified, and there
is no transfer, executable authorization, settlement or payout scheduler.
A later stage must provide independently verified beneficiary and funding
account bindings, agreed fees, bank approval and a certified outbound
interface before contemplating live operation. LoanHub is unchanged.

## Beneficiary and disbursement readiness (Phase 5B)

Migration 0065 adds an application-scoped synthetic borrower-to-beneficiary
mapping. The borrower UUID is the one in the Phase 5A instruction, and the
separate account UUID is globally unique across synthetic beneficiary
mappings. Both must differ from the registered company funding/settlement
and master commission account references. The current company route and
master credential version are frozen by the service, not caller-supplied.

Platform admins use the same merchant/application scope plus
/beneficiaries/{borrower_reference} (GET or POST), /review and /suspend
(POST). Proposal requires confirm_synthetic_only=true and account_reference.
A different admin must review the current frozen route. Exact repeats of
an active unchanged proposal are idempotent; conflicting or suspended
records cannot be overwritten. Suspension is terminal, including for
pending mappings, and remains possible after master/company suspension.

GET /disbursements/{loan_reference}/readiness checks the reviewed loan,
reviewed beneficiary in the exact application, the current company funding
route, master version, distinct references and frozen amounts. The result
includes rehearsal_ready, readiness_reason and, on a synthetic match only,
beneficiary_account_reference. A historical Phase 5A instruction can
remain reviewed without a beneficiary; readiness stays blocked until the
matching registration is reviewed. Revocation, suspension or stale
configuration blocks new readiness matches. This is not a real beneficiary
verification, funding balance check, bank receipt or authorization.
Every execution flag remains false; no provider, ledger or transfer is
called. Actual account validation and outbound capabilities await the bank.

## Disbursement dashboard (Phase 5C)

The iVeri PayFac workspace includes a Loan disbursements tab. Select the
lending company and its test application, then load its synthetic profile.
Use the same synthetic borrower UUID for beneficiary and loan instructions;
the dashboard generates a separate opaque beneficiary account reference.
Explicit confirmation is required before proposals. Independent review
remains enforced by the existing backend. Beneficiary suspension clears
the displayed readiness result and blocks subsequent positive matches.

Loan instructions use integer LSL minor units and explicitly entered
estimated provider cost. The editable 200 basis point default is
illustrative, not an approved tariff; borrower principal is preserved and
commission and cost appear separately as additional lender charges.
Readiness is a read-only rehearsal check. Response validation rejects
unexpected route, frozen amounts, account references or execution flags.
Changing the selected company/application or reloading the profile clears
local data. Historical records matching the selected frozen scope may
be inspected after company suspension; new proposals and reviews are
disabled. No real bank details, loan funds, settlement posting or
provider transfer are accepted or executed by this tab.


## LoanHub developer status API (Phase 6A)

Use an application-specific **test** API key with the single scope
`payments:disbursements:test`. Existing admin API-key issuance and inactive
tenant test-credential issuance/rotation support this scope. No wildcard,
mixed scopes or live credential is accepted. The application and merchant
must be active; any existing tenant contract must be approved, verified,
effective and unexpired under the existing tenant authorization policy.
Keep keys on the integrating server, never in the browser.

| Method | Path (relative to /api/v1) | Purpose |
|---|---|---|
| GET | /payments/payfac/disbursements/{loan_reference} | Frozen synthetic loan and amount/status information |
| GET | /payments/payfac/disbursements/{loan_reference}/readiness | Current synthetic readiness and blocked reason |
| GET | /payments/payfac/beneficiaries/{borrower_reference} | Synthetic beneficiary state |

Authenticate with `Authorization: Bearer <test-api-key>`. If request
signatures are required by platform configuration, also supply the existing
X-IPB-Timestamp, X-IPB-Nonce and X-IPB-Signature headers. Only canonical
nonzero UUID references identify the synthetic records; company and
application scope always come from the authenticated key, never caller
parameters. An unavailable or other-company record returns 404. Successful
responses are no-store. Expired/revoked keys and inactive applications
return 401; wrong scopes, live access and ineligible contracts return 403.

The status response returns the frozen principal, commission, estimated
provider cost, total lender debit, borrower credit and state in integer LSL
minor units. The readiness response adds rehearsal_ready and
readiness_reason. A true value means only a reviewed synthetic match;
all verification, certification, dispatch, posting and execution flags
remain false. Master IDs, credentials, submerchant descriptors, funding,
settlement and beneficiary account references, and reviewer identities
are not returned. A suspended beneficiary/company may be inspected
historically, but cannot produce a current readiness match. No approval,
proposal, bank transfer or other financial mutation is exposed by this
scope. Existing collection APIs and Model A are unchanged. LoanHub itself
is not modified; these endpoints are for future developer integration.


## LoanHub developer proposal API (Phase 6B)

Use a separate application-specific test key with the single scope
`payments:disbursements:submit:test`. It is **proposal-only**: it cannot
read status, approve, suspend, dispatch or access other payment APIs. The
Phase 6A read scope remains unchanged. The existing admin credential
issuance and inactive tenant test-credential issuance/rotation accept the
new scope; neither mixed scopes nor wildcards nor live keys are accepted.
Use a separate read key to poll status. The company must have an active
test application and current reviewed PayFac/master configuration, with
any existing tenant contract approved, verified, effective and unexpired.

| Method | Path (relative to /api/v1) | Purpose |
|---|---|---|
| POST | /payments/payfac/beneficiaries/{borrower_reference} | Propose a synthetic beneficiary |
| POST | /payments/payfac/disbursements/{loan_reference} | Propose a synthetic loan instruction |

Example beneficiary body (generate distinct synthetic UUIDs):

```json
{
  "confirm_synthetic_only": true,
  "account_reference": "7e5ccab1-0740-4a1b-822c-893ed4b03652"
}
```

Example disbursement body (borrower UUID is the path reference used above):

```json
{
  "confirm_synthetic_only": true,
  "borrower_reference": "f90ee526-89d4-4ab4-b5d2-e85bf0d4d7de",
  "principal_minor": 100025,
  "commission_bps": 200,
  "provider_cost_minor": 35
}
```

Use Authorization Bearer authentication and the existing request signature
headers when required. References are opaque, nonzero UUIDs; never send
actual account numbers, personal information, provider credentials or
caller-selected company/master identifiers. Amounts are integer LSL minor
units. The supplied commission basis points and estimated provider cost
are explicit synthetic inputs, not a certified tariff; the server freezes
the calculated borrower credit, commission and total lender debit.

A new accepted proposal returns HTTP 201 and state pending. Exact retries
with the same reference and frozen terms in the same current application
return HTTP 200 with the existing state, even across key rotation. The
loan reference is unique within a merchant (cannot be reused in another
application under that merchant); a beneficiary is unique by application
and borrower reference, with a globally unique synthetic account
reference. Conflicting, stale or suspended proposals return a generic
409; invalid data returns 422. There is no overwrite or duplicate audit
entry on repeat. Creation and the audit event are atomic; the API key
ID is recorded as proposer, not a client-supplied actor, and no secret is
stored in audit metadata. Responses use the Phase 6A redacted fields.

Use the existing platform-admin dashboard to independently review the
pending records. A submission credential or ordinary developer user
cannot approve them. Suspended beneficiaries cannot be reactivated by
submission. Both records must be reviewed and current for a positive
readiness rehearsal. This is still **not** a bank-verified beneficiary,
funds reservation, payout, ledger posting or real transfer. All execution
flags remain false and no new provider operation is introduced.


## LoanHub developer event integration (Phase 6C1)

The existing singleton `payments:disbursements:test` read key can now
consume a scoped, durable history of PayFac status changes. The proposal
key cannot read this history. These new events are **offline rehearsal
events**, not actual payment results.

| Method | Path (relative to /api/v1) | Purpose |
|---|---|---|
| GET | /payments/payfac/events?limit=50 | Latest status events, newest first |
| GET | /payments/payfac/events?before=evt_...&limit=50 | Next older page |
| GET | /payments/payfac/events/{event_id}/webhook-preview | Signed offline fixture |

The response contains `items`, `next_before` (null at the end), and
`webhook_delivery_enabled: false`. Limit is 1–100. Only events of the
authenticated merchant AND application can be read, including cursor and
preview lookup. Other-company, other-application, and unrelated event IDs
return 404. No caller-selected scope. No-store responses. The same active
test application, tenant-contract and key restrictions apply to the feed.
Historical events are not backfilled from earlier proposals.

Event types (schema version 1):

- `payfac.rehearsal.disbursement.proposed`
- `payfac.rehearsal.disbursement.reviewed`
- `payfac.rehearsal.beneficiary.proposed`
- `payfac.rehearsal.beneficiary.reviewed`
- `payfac.rehearsal.beneficiary.suspended`
- `payfac.rehearsal.beneficiary.renewed` (new pending credential version; no external delivery)

A transition by an authenticated API key or platform administrator records
one event atomically with the state change and audit record. Replays,
rejected requests and status reads do not create events. The event uses the
existing webhook envelope: stable `id`, `type`, `created_at` and `data`.
Data includes only schema version, synthetic source, application ID,
borrower UUID, loan UUID (disbursement only), state and false execution/
posting/dispatch/certification/verification flags. No account references,
bank credentials, actor IDs, provider routes or money amounts.

Poll from the latest page and walk older pages as needed, deduplicating
by event ID; cursors are for descending history, not a durable stream
checkpoint. Overlap polling windows to cope with concurrent inserts.
Use the status/readiness API to retrieve current state, never infer it
from a historical notification alone. A reviewed instruction is not a
successful payout.

### Offline webhook receiver conformance

The preview response contains `mode: offline_fixture`, exact JSON body
as a string and the existing webhook-format headers
(`X-IPB-Signature`, `X-IPB-Event`, `X-IPB-Event-ID`, etc.).
Use the body bytes exactly as returned to test a receiver locally.
No endpoint URL is accepted; no delivery is scheduled, and the existing
webhook worker refuses to send this event namespace even if erroneously
queued. The fixture uses the intentionally public secret
`payfac-offline-rehearsal-v1`. It is not a real endpoint secret and must
never be accepted by a production receiver.

Example fixture verification (standard Python, offline test only):

```python
import hashlib
import hmac
import json
import time

def verify_offline_fixture(fixture):
    if fixture["mode"] != "offline_fixture":
        raise ValueError("Not a rehearsal fixture")
    body = fixture["body"].encode("utf-8")
    headers = fixture["headers"]
    timestamp, signature = headers["X-IPB-Signature"].split(",")
    ts = int(timestamp.removeprefix("t="))
    if abs(time.time() - ts) > 300:
        raise ValueError("Stale fixture")
    expected = hmac.new(
        b"payfac-offline-rehearsal-v1",
        str(ts).encode() + b"." + body,
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(signature, "v1=" + expected):
        raise ValueError("Invalid fixture signature")
    event = json.loads(body)
    if (event["id"] != headers["X-IPB-Event-ID"]
            or event["type"] != headers["X-IPB-Event"]
            or event["data"]["execution_authorized"] is not False):
        raise ValueError("Invalid rehearsal event")
    return event
```

These events use the existing Events table; no migration, scheduled financial
task, or bank communication is introduced. Real outbound notification
delivery, approved endpoint configuration and bank certification remain
separate future work. No LoanHub code is changed.


## Phase 6C2 — Developer credentials and sandbox integration toolkit

The PayFac companies workspace now has a **Developer integration** tab.
Select and load the active test company's profile, then load credentials.
Only platform administrators may issue, rotate or revoke dedicated PayFac
credentials using these endpoints:

| Method | Path (relative to the selected /admin/iveri/payfac/merchants/{merchant_id}/applications/{application_id}) |
|---|---|
| GET | /developer-credentials |
| POST | /developer-credentials |
| POST | /developer-credentials/{key_id}/rotate |
| POST | /developer-credentials/{key_id}/revoke |

Issuance accepts a label, exactly one scope (`payments:disbursements:test`
or `payments:disbursements:submit:test`), and validity_days (1–90, default
30). Rotation replaces a nonexpired, nonrevoked key atomically, preserving
its scope and label with a 30-day lifetime. Only current independently
reviewed profiles with staged master configuration and any required
eligible tenant contract can issue or rotate. Suspended or stale
company profiles may still list and revoke their existing scoped keys
while their application is active. No unrelated keys can be modified.
Secret material is hashed at rest and returned once; list responses
contain only masked metadata. Successful lifecycle actions are audited.
No new application is activated. Existing generic admin and tenant
credential APIs retain their existing behavior; the tenant owner/developer
portal now exposes both exclusive PayFac scopes for inactive test issuance.

### Run the developer smoke utility

From apps/backend, set IPB_PAYFAC_READ_KEY and (only for the optional
proposal flow) IPB_PAYFAC_SUBMIT_KEY in the integrating server's secure
environment. Never put secrets on the command line, in browser code or
in source control. Use an explicitly chosen isolated sandbox origin:

```bash
python scripts/payfac_developer_smoke.py --base-url http://127.0.0.1:8001
# Optional: create distinct new pending synthetic fixtures
python scripts/payfac_developer_smoke.py --base-url http://127.0.0.1:8001 --submit-synthetic-fixtures --expected-application "$PAYFAC_TEST_APPLICATION_ID"
```

The utility uses the same HMAC request canonicalization as IthutePay:
timestamp, nonce, uppercase HTTP method, URL path (no query), and hex
SHA-256 of the exact body, separated by newlines. Sign with the relevant
test API key. It sends fresh nonces, never follows redirects, and never
prints credentials or raw responses. HTTPS is required except for
loopback development. Both exclusive disbursement test credentials can call
`GET /api/v1/payments/payfac/context` to identify their own authenticated
merchant/application ID, exact permission, test environment and inert flags.
The submission credential still cannot read loan, beneficiary or event records.
The context endpoint is an identity check, not a routing-readiness or bank
certification decision; it uses the ordinary authenticated tenant contract
and key restrictions. The smoke utility checks both credential contexts before
any proposal, requiring distinct keys, a matching company/application and
an explicit expected application UUID copied from the isolated test dashboard.
Read-only mode may optionally pin the expected application too. It checks scoped event history and
verifies its newest offline webhook fixture if available. Explicit
proposal mode generates nonzero synthetic UUIDs, submits both records,
and verifies pending readiness. Review remains manual and independent.
The utility does not create real bank accounts or trigger financial
execution. The offline fixture verifier uses only the public fixture
secret; it is unsuitable for production webhook authentication.

## Phase 7A — integrated offline acceptance

Run from `apps/backend`:

```sh
python -m pytest -q tests/test_iveri_payfac_end_to_end.py
```

The offline CI workflow also runs this journey with the existing iVeri
regression suite. It uses the actual administrator and collection/developer
HTTP routers, two administrator JWTs and HMAC-signed test API requests, with
an isolated in-memory database. Merchant/application rows and synthetic local
card credentials, consent and installment are fixture setup; master registration,
tenant and PayFac review, pricing agreement, developer credentials, proposals,
lender snapshots, holds, settlement previews and split evidence use their APIs.
Both companies reuse a lender-local loan UUID with different principal, fee
rates, beneficiaries, token, funding and settlement references. The test checks
exact replay, rejected cross-company references, candidate split conservation,
Model A separate commission, redacted offline status events and webhook fixtures,
company suspension, credential revocation and no financial side effects.

This is **offline integration evidence only**, not a bank certification result,
production deployment, real collection, disbursement, verified consent or bank
account ownership check. No outbound network request is permitted. Local
token enrollment is not evidence of an approved master-bound token chain.
Redis nonce enforcement and PostgreSQL deployment startup are covered separately
by infrastructure checks, not by this in-memory journey.

Before any real execution, require bank-supported onboarding and settlement
account verification, approved initial/recurring token and mandate capabilities,
authenticated provider outcome and bank reconciliation reports, explicit approval
for split settlement or the existing separate-commission model, approved
disbursement rail, funding and beneficiary verification, signed webhook
integration and controlled certification/UAT. Production deployment and live
enablement remain separate explicit gates. Preserve Model A, existing payment
providers, accounting controls and LoanHub unchanged.


## Phase 7B — company certification evidence inventory

Platform administrators can GET the scoped company path
`/api/v1/admin/iveri/payfac/merchants/{merchant_id}/applications/{application_id}/certification-readiness`.
This is read-only, sandbox/test only, and returns no bank, borrower, loan,
credential or provider identifiers other than the selected internal company and
application IDs. Current setup checks distinguish pending, suspended, stale,
blocked, missing and locally reviewed/current settings. Unexpired dedicated
credential counts and historical evidence counts are not operational approval.
Historical counts remain after a company is suspended, and must never be used
as current routing or settlement proof. Missing tenant contract or inactive
scope does not count as reviewed configuration. Model A remains the default.

The release decision is always `no_go`: eight explicit external gates cover
bank onboarding, accounts, token/mandate chain, reports, commission settlement,
disbursement rail, bank certification/UAT and production approval. Local
evidence cannot change those flags. No new database migration, provider call,
financial posting or actual certification is performed. The dashboard can
consume this inventory without exposing underlying references or credentials.


## Phase 7C — certification readiness dashboard

In **PayFac companies → Certification readiness**, select a lending company
and its active test application, then load the readiness inventory. No profile
needs to be loaded first, so missing setup can be inspected. The read-only view
displays local checks, unexpired dedicated test-key counts, historical synthetic
evidence counts and all eight external release gates. Historical counts and
local review are not a certification score or a live authorization.

The panel discards prior evidence on scope changes, refresh, or tab exit;
rejects wrong-scope, malformed, unknown-schema or execution-enabled responses;
and makes no mutation requests. Refresh after configuration changes. Production
remains NO GO, with Model A as default.


## Phase 7D — certification handoff and external evidence checklist

The certification readiness panel expands each outstanding gate into a suggested
responsible party and the type of evidence to request. These are proposed
handoff responsibilities, not a statement of Nedbank's actual approved process.
Confirm them with the bank before undertaking controlled UAT.

After loading a valid test inventory, an administrator can download
`ithutepay-payfac-certification-handoff.json` for internal review. It is generated
in the browser, without a new API request, from an explicit field allowlist.
It contains local states, credential/evidence counts, the eight outstanding
requirements and disabled controls. It excludes company/application IDs,
bank account references, borrower and loan data, keys, and provider references.
The timestamp is the browser's inventory-load time, not a bank certification
timestamp. Associate the file with the company in controlled internal records,
review before sharing, and reload the source inventory after configuration
changes. This file is not a signed attestation or proof that any gate passed.

No export is available after a missing/unsafe response, before load, or after
a scope change or tab exit until a new valid snapshot is loaded. Downloading
does not submit evidence to the bank, create records, change any approval
state, or enable financial execution. Model A and NO GO remain unchanged.

## Phase 7E — migrated PostgreSQL acceptance

The iVeri offline CI workflow retains its existing SQLite regression suite
and adds an independent `migrated-payfac-acceptance` job. The new job provisions
its own disposable PostgreSQL 16 service, runs the actual Alembic history, and
executes the same two-company HTTP acceptance journey against that migrated
schema. The original SQLite suite remains unchanged. The test requires both
explicit PostgreSQL settings, a local fixed database/user, current migration
heads and an empty merchant registry. It refuses a different database or
silent fallback. The generic pytest SQLite reset remains isolated; no metadata
create/drop is performed on the migrated PostgreSQL database by the journey.

This tests synthetic records, tenant separation, credential suspension and
zero financial side effects against the database engine used for deployment.
Provider HTTP calls and Python socket access remain denied; the only intended
database service is the disposable local PostgreSQL instance. No credentials,
provider certification, actual money movement or production activation are
implied by this test. This is not a substitute for authorized bank UAT.

## Phase 7F — final internal readiness audit and contract enforcement

Audit of the Phase 7E baseline found a gap: existing API-key authorization
checked tenant contracts, but administrator/internal PayFac master resolution
did not revalidate the contract. Current route resolution now checks any
enrolled company's contract against the registered master, approved status,
verified KYC, own-shortcode custody policy and effective/expiry dates.
The contract is locked through the caller's transaction. This applies to
initial and recurring preview, reservation, settlement preview, disbursement
and beneficiary preparation/review and new credential issuance. Historical
administrator reads and suspension/revocation remain available. Existing
standalone test applications without a tenant contract retain their local
rehearsal behavior; absence of a contract never counts as external approval.
No change to generic card/M-PESA paths or LoanHub.

The integrated two-company acceptance test now exercises pending, unverified,
wrong custody, future, expired, mismatched master and suspended contracts
while the company's original profile remains reviewed. It rejects new route
operations and keeps historical records and all disabled execution flags
intact, on SQLite and migrated PostgreSQL.

### Readiness boundaries and remaining implementation

| Capability | Local implementation | Outstanding before live use |
|---|---|---|
| Master and submerchant configuration | Sandbox profile, review, destinations, routing snapshots | Bank-approved identifiers, onboarding and account ownership; versioned profile renewal/reconfiguration |
| Tokenization, installments, recurring, partial and batch | Existing engines and synthetic PayFac reservations | Verified master-bound token/mandate enrollment and approved retry/product rules; actual automated PayFac dispatch and outcome processing |
| Direct settlement and commission | Model A default, separate commission preview; candidate split matching | Actual bank statement/report format, authenticated reconciliation and approved commission arrangement; financial posting |
| Disbursement | Synthetic proposals, independent beneficiary review and readiness | Approved outbound rail, funding/balance and beneficiary verification, commercial terms, execution/idempotency/outcome processing |
| Developer integration | Scoped test proposal/status/events and offline fixtures | Production scopes, verified results and authenticated delivery; LoanHub integration after certification |
| Acceptance | Existing offline regression and migrated PostgreSQL journey | Bank-authorized sandbox/UAT, operational release approvals and deployment verification |

Reviewed records must not be overwritten without preserving prior approval evidence.
Recurring mapping, same-identity company and commission destination renewal are now
supported (Phases 7G–7I); same-identity beneficiary renewal is supported in Phase 7J.
All renewal workflows must: preserve historical
route/fee/instruction evidence, require independent review of the next revision,
and never reactivate an old frozen instruction or treat rotation as bank
verification. Actual bank onboarding and financial execution must remain
disabled until approved capabilities and evidence exist. This audit is an
engineering inventory, not regulatory or bank certification or authorization
to deploy.


## Recurring credential renewal (Phase 7G)

After staging a higher recurring credential version on the same registered
master application, the old route fails closed. A platform administrator can
POST `/recurring-mapping/renew` with
`expected_previous_version` and `expected_recurring_profile_version`.
The caller cannot change the recurring application, submerchant or account
references. Renewal records the superseded proposal/review actors and original
timestamps in a separate history table; the current mapping returns to pending.
An independent administrator must POST `/recurring-mapping/review` with the
exact new `expected_recurring_profile_version`. Existing first-time mapping
review remains compatible with the no-body request.

GET `/recurring-mapping/history` provides tenant-scoped, paginated administrator
history (optional `before_version`, `limit` 1–100). No provider secrets are
returned. Prior installment, hold, fee and split records remain unchanged;
existing immutably routed reservations cannot be reinterpreted as using the
new credentials. Reviewed new routes remain sandbox-only. Suspended or expired
company contracts, stale credentials and self-review fail closed. This covers
recurring role version renewal only; company renewal after initial master rotation
is described in Phase 7H below; commission renewal is described in Phase 7I.
Beneficiary renewal is described in Phase 7J; bank authorization remains separate work.


## Initial master credential and company profile renewal (Phase 7H)

Stage a higher sandbox credential version on the **same** registered initial
master application using the existing environment-profile API. Every company
bound to the prior version fails closed until individually renewed and reviewed.
A platform administrator can POST the company profile path + `/renew` with
`expected_previous_version` and `expected_master_profile_version`. No changes
to the master application, company descriptors, submerchant, settlement or
funding references are permitted. A suspended company cannot be renewed by
this endpoint, and existing tenant-contract eligibility remains mandatory
for enrolled companies.

Renewal atomically records the old approval and full non-secret descriptors
in the company history table and returns the current profile to pending.
A different platform administrator must POST `/review` with the exact new
`expected_master_profile_version`. Initial first-time review still accepts
the legacy no-body request. GET `/history` provides tenant-scoped administrator
history (optional `before_version` and `limit` 1–100) with no provider secrets.

After review, local initial routing can resume; recurring routing also requires
its separately reviewed, current, distinct recurring role. Existing frozen
installment routes, holds, commission quotes, split evidence, disbursements,
and beneficiaries retain their prior versions. Stale evidence cannot be used
as a new transaction or silently rebound to revised credentials. The commission
destination remains blocked until its own renewal workflow; historic records
remain readable. This is a sandbox-only same-identity credential lifecycle task,
not bank account changes, verification, certification, or permission to move funds.

## Master commission destination renewal (Phase 7I)

After staging a higher sandbox collection credential version on the same
registered master application, each company must renew its own approval
(Phase 7H). The platform commission destination also fails closed until
separately renewed and reviewed. A platform administrator can POST the
master PayFac path + `/commission-destination/renew` with
`expected_previous_version` and `expected_master_profile_version`.
Only the exact current higher staged version can be used; changing account
references or master identity is not supported, and suspended destinations
cannot be renewed.

Migration 0068 preserves each prior approval, synthetic reference, actors and
original timestamps in a separate history table. The new approval is pending
until an independent platform administrator POSTs `/commission-destination/review`
with the exact new `expected_master_profile_version`. First-time review remains
compatible with no-body requests. GET `/commission-destination/history` provides
master-scoped administrator history with optional `before_version` and `limit`
(1–100). It contains no real bank details or credentials.

The existing Model A direct settlement engine is unchanged. Historical
installment routes, commission calculations, and matched split evidence
remain readable and cannot be repriced or rebound to new credentials.
Local review is not bank verification or certification, and actual financial
execution remains disabled.

## Borrower beneficiary renewal (Phase 7J)

After master collection credentials rotate and the same company profile is
independently reviewed at the new version, a platform administrator may POST
the company's `/beneficiaries/{borrower_reference}/renew` with
`expected_previous_version` and `expected_master_profile_version`. The borrower,
synthetic account, company, master application, submerchant and funding
reference cannot change. Suspended beneficiaries and stale or suspended
company routes cannot renew.

Migration 0069 preserves the prior exact version, descriptors, approval actors
and timestamps. The current beneficiary returns to pending. An independent
administrator must POST `/review` with the exact new
`expected_master_profile_version`; initial review retains no-body compatibility.
GET `/history` returns paginated administrator-only, application- and borrower-
scoped approval history (optional `before_version` and `limit` 1–100). Developer
credentials cannot renew, review or access this administrative history.

The existing offline event feed records a redacted `beneficiary.renewed` event
with the new master profile version and no real bank details; delivery stays
disabled. Old disbursement instructions remain frozen and cannot become ready
again merely because a beneficiary was renewed. Only a separately reviewed
new instruction on the current route can produce a local synthetic match.
No bank verification, money movement, financial posting or production activation
is performed. Model A and the existing M-Pesa integration remain unchanged.

## Phase 7K–7M — operator configuration and readiness

Phase 7K added the **Credential renewals** tab for company, recurring mapping,
commission and borrower beneficiary versions, independent review and archived
approval history. Phase 7L added **Recurring collections** for initial recurring
mapping, version validation, independent review and local descriptor previews.
Phase 7M adds ordered setup guidance to the read-only certification readiness
panel. See the [operator runbook](iveri-payfac-operator-runbook.md) for the
current configuration sequence, evidence requirements, failure handling and
the explicit boundary between internal rehearsal and bank-approved execution.
