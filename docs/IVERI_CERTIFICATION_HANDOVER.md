# IthutePay — Nedbank/iVeri technical certification handover

**Prepared:** 6 December 2026 (Africa/Maseru)  
**Owner:** Ithute Digital Solutions / IthutePay engineering  
**Scope:** Enterprise card collections and associated tokenization, mandates, reconciliation and settlement. Other requested products are not bank-approved merely because they have local models or UI.  
**Decision:** **Ready to request bank-assisted sandbox onboarding; not certified; NO GO for live iVeri or financial posting.**  
**Audience:** Internal engineering, operations and authorized certification participants. Section 2 is the bank-facing onboarding checklist. Do not distribute internal repository or deployment details externally without authorization.

> **December 8, 2026 update:** Sections 1–7 retain the December 6 historical Enterprise certification baseline. Section 8 records the newer deployed PayFac release and additional bank-specific requirements. Software deployment is not permission to execute financial transactions.

## 1. Frozen evidence baseline

| Item | Observed result |
|---|---|
| Deployed source revision | `aaada3736b97c00c241e6cc420904182101b01c7` ([PR 124](https://github.com/ithute-stak/ithute-pay/pull/124)) |
| Published image | `ghcr.io/ithute-stak/ithute-pay@sha256:12cfce84715deef336870fac447291941c70546653a32e82391ca3ab56697e4d` |
| Schema | `0057_sandbox_auth_evidence` (head); no migration required for this release |
| Application / API / portal | HTTP 200 after deployment; application, PostgreSQL and Redis healthy |
| Executable provider registry | M-PESA only; existing M-PESA routes and pricing remain unchanged |
| Network switches | Read-only, test tokenization and test Debit all false |
| Bank authentication / actual iVeri transactions | Not performed |
| Production activation / ledger posting | Disabled; hard financial boundary |
| External client changes | No LoanHub integration or modification |

### Automated evidence on the deployed revision

All six main-branch workflows passed:

- [Provider regression](https://github.com/ithute-stak/ithute-pay/actions/runs/47629959307)
- [Real tenant browser integration](https://github.com/ithute-stak/ithute-pay/actions/runs/47629959256)
- [Tenant portal browser checks](https://github.com/ithute-stak/ithute-pay/actions/runs/47629959193)
- [Docker production image](https://github.com/ithute-stak/ithute-pay/actions/runs/47629959368)
- [Financial integrity](https://github.com/ithute-stak/ithute-pay/actions/runs/47629959276)
- [iVeri offline foundation](https://github.com/ithute-stak/ithute-pay/actions/runs/47629959204)

The preceding PR also passed 433 offline iVeri tests, 390 financial-integrity tests, 13 tenant portal browser checks and 5 real tenant browser integration checks. These counts refer to distinct suites, not unique tests or bank certification cases.

Independent release image acceptance was executed in a disposable container with networking disabled and a fresh in-memory SQLite database: encrypted profile staging, role/tenant/environment isolation, authentication rehearsal, 11/11 offline transaction scenarios, RECON request preparation, 8/8 archive validation scenarios, synthetic accounting, settlement preview and discrepancy refusal, all three disabled network actions refused, certification readiness, zero actual financial records. The production container's installed RECON serializer and admin route were independently checked without a bank request. Production authenticated dashboard interaction was not independently exercised; the browser evidence above is CI evidence.

### Synthetic accounting and settlement evidence

| Measure | Result (LSL) |
|---|---:|
| Five synthetic lifecycle journals: total debits | M37.00 |
| Total credits | M37.00 |
| Hypothetical fee revenue | M25.00 |
| Simulated fee cash | M10.00 |
| Outstanding synthetic fee receivable | M15.00 |
| Actual merchant balance effect / recognized revenue | M0.00 |

Separate normalized settlement fixture: gross M2,000.00, provider cost M30.00, simulated deposit M1,970.00, hypothetical platform commission M20.00. A M1.00 deposit shortfall blocked the accounting preview. This is not a bank report or agreed commercial pricing.

## 2. Bank-facing onboarding checklist

IthutePay has implemented and tested the offline integration foundation and is requesting the configuration and controlled certification inputs for an authorized Nedbank/iVeri Test application. No real-money processing or bank-side certification is represented as completed.

Please confirm or provide, through an approved secure channel:

| Input / confirmation | Purpose |
|---|---|
| Test CertificateID and Test ApplicationID | Bind each request to the bank-assigned Test application; not Live IDs |
| Authorized gateway and interface versions, exact Test endpoint(s), TLS requirements and any source IP allowlisting | Validate the configured transport before any request; the implementation currently contains a fixed Nedbank portal origin and Enterprise WebAPI path |
| Authentication mode: legacy certificate or digest, and any required digest secret / signing contract | Confirm the supported authentication path. Current network certification actions are restricted to explicitly approved legacy authentication; digest is staged/rehearsed offline only |
| Approved synthetic test instrument, expiry, permitted commands, and expected outcomes | Confirm that the fixed synthetic test instrument supported in the current adapter is authorized and compatible; if not, IthutePay must validate and adapt the code before testing. No customer card or real funds |
| Test currency (LSL), amount limits, merchant/application permissions and approved M1.00 Test Debit | Confirm controlled scope. If amount/currency/permissions differ, do not run the fixed test; adjust and reverify first |
| Approved products and transaction scenarios | Request explicit support for status, PANToken, Debit, recurring, batch, refunds, payment links / POS and 3-D Secure as applicable; distinguish initial certification scope from later products |
| Consent/mandate, stored credential and recurring rules | Confirm initial/subsequent collection authorization, expiry/revocation, installment caps, permissible retry policy, insufficient-funds handling and any partial payment rules. No assumption of card balance access or permission to retry automatically |
| Callback and 3-D Secure return URL requirements, signature/verification and replay rules | Register exact approved HTTPS URLs and validate provider-origin evidence; a URL stored in IthutePay is not an accepted registration |
| Reporting user group, reporting username/password, acquirer identifier, merchant USN, cycle format | Configure reporting separately; preserve leading zeros; confirm access to Test reconciliation |
| Native authenticated reconciliation report specification and appropriately redacted sample, including field definitions and currency/gross/fees/net/settlement identifiers | Validate real row mapping. Current native archive inspection is envelope-only and extracts no rows |
| Settlement cycle, bank deposit reference mapping, reconciliation exception rules, agreed merchant commercial terms and approved settlement model | Establish authoritative posting and matching rules; internal synthetic policy is not a merchant agreement |
| Certification case matrix, acceptance criteria and named bank technical contact | Agree the test sequence, evidence format and escalation path |
| Explicit sandbox authorization and later production authorization requirements | Separate Test certification from approval to use live credentials, routing and financial posting |

A different bank-issued endpoint, authentication mode or test instrument is a change requiring validation, not a reason to bypass safeguards. Do not request or include any real cardholder PAN, CVV, PIN, customer credentials, live secret or unredacted bank report in this document, email, issue, PR, or chat. Use the bank's secure exchange method and the authorized encrypted staging workflow. This checklist is based on the implemented contract and the public [iVeri Enterprise Developer Guide](https://iveri.co.za/docs/enterprise-developer-guide-58); the bank-specific permissions, parameters and exact native reporting schema must be confirmed.

## 3. Configure safely in the existing dashboard

Management UI: [IthutePay provider environment profiles](https://pay.ithute.co.ls/dashboard/providers/iveri/environment-profiles). The partner portal is a separate consumer-facing surface and not the platform administration interface.

**Waiting for a certificate.** On the updated dashboard, open **Sandbox / Test**, choose the active merchant and its internal test application, then **Load profile status**. For an empty or revoked profile, select **Save test IDs first**. Enter the bank's Test Application ID and the User Group Number as supplied, keeping leading zeros. Check the Test designation against the approval before confirming. The server can check format, internal scope and local duplicates. Only the bank can confirm the ID's environment. Never enter a Live ID or a BackOffice password in this form.

The server encrypts this draft in the existing versioned vault. The API shows `certificate_pending`, no identifiers and no usable credentials. **Transaction tests → Run synthetic suite** remains available offline. To correct the IDs, discard the draft and start again. A draft cannot replace an existing staged profile. Once the test certificate is active, reload status and complete the profile with the approved authentication method. The server reuses the Test Application ID. If you enable reporting when completing the draft it also uses the stored group. Otherwise the group is cleared upon completion. This workflow does not submit a certificate request or enable bank access.

**Full profile setup**

1. Sign in as an authorized platform administrator. Choose the active merchant and its internal **test** application in **Sandbox / Test**. The internal IthutePay application ID is not the bank-issued ApplicationID.
2. Open **Credentials & settings**, load profile status, and use the bank-approved configuration:
   - Certificate ID and provider Application ID: nonzero UUIDs.
   - Authentication: legacy or digest as confirmed by the bank. Digest secret is required only for digest, prohibited for legacy.
   - Load profile status to see the **saved authentication** separately from the replacement form. The selector follows the saved mode on reload; an unsaved selection does not modify credentials. Certificate IDs, application IDs, secrets and reporting credentials remain hidden. Do not save or regenerate credentials just to investigate a gateway error.
   - Currency: LSL or ZAR; the fixed Debit certification path requires LSL. Select only approved products (the UI labels them requested products, not permissions).
   - Maximum amount: integer minor units (M1.00 = 100). For the fixed M1.00 test, the approved maximum must be at least 100.
   - Callback and 3DS return URLs: exact registered HTTPS URLs, no credentials, query or fragment.
   - Reporting (if approved): user group (1–10 digits), username (1–16 characters), password (1–32 characters), acquirer (3–32 alphanumeric characters), merchant USN (5–20 digits). Offline RECON serializer requires printable ASCII reporting credentials and a 5–8 digit cycle; do not strip leading zeros. Confirm any deviation with engineering.
3. Save encrypted sandbox profile. Staging requires the dedicated encryption key and binds encrypted payload to merchant, application, environment and revision. A successful save does **not** authorize network execution. The API summary does not reveal credential secrets. Revoke or rotate through the authenticated workflow if necessary. Rotations invalidate version-bound observations.
4. Keep **Production / Live** separate. A production profile is staged against an internal live application, but existing code does not make it executable. Do not populate live credentials during this sandbox procedure.
5. Keep all network switches off until the corresponding test has explicit bank approval and a change-controlled operator decision. Never enter fictitious bank credentials into production solely to make readiness look green.

## 4. Certification execution sequence (future, after authorization)

All actions below are subject to written bank test authorization and an operator decision; they are not instructions to enable any switch now. Use only the approved Test application and instrument, confirm no production scope and retain redacted evidence. Prefer an isolated deployment for external tests; evaluate global switch exposure before any temporary enablement. Standard production is not an unrestricted test runner.

| Gate | Dashboard / action | Acceptance and stop condition |
|---|---|---|
| 0 — offline baseline | Credentials & settings; Gateway diagnostics → Offline authentication rehearsal; Transaction tests → Run synthetic suite | Current encrypted profile, correct revision, offline suite 11/11; still no bank authentication |
| 1 — transport | Gateway diagnostics; confirm bank-approved endpoint and network rules before a diagnostic | HTTPS reachability only, not authentication or permission. Stop on endpoint mismatch, TLS failure or ambiguous result |
| 2 — read-only | Acquirer-approved read-only gateway enquiry | Authorized Test/legacy scope and approved reference. Require correlated response; evidence remains reported only. Disable switch after authorized session |
| 3 — PANToken | Transaction tests → Bank-approved PANToken test | Bank-approved fixed test instrument and expiry. No customer PAN entry or token disclosure. Optional retention only in encrypted synthetic vault; no payment dispatch. Stop on ambiguity, mismatch or unapproved instrument |
| 4 — controlled Debit | Transaction tests → Nedbank Debit certification | One merchant-wide M1.00 LSL Test Debit using the approved instrument, current profile and explicit confirmations. No repeat after timeout, conflict or interrupted attempt. A reported approval is not verified payment. |
| 5 — independent status | Certification reconciliation → status observations | Correlate original debit reference/trace, profile version and reported outcome. Stop and investigate mismatches; no automatic retries. Existing observation cap applies |
| 6 — mandates/schedules | Retained sandbox tokens; Sandbox mandate drafts; local installments and repayment previews | Only authorized synthetic mandate/amount/date constraints; preview cannot change a loan balance or debit a card. No live scheduling or balance probing |
| 7 — reporting | Settlement reconciliation → Prepare reporting request offline; Run offline archive checks | RECON SOAP DownloadFile prepared and discarded locally, Test only; archive reader rejects unsafe files and returns unverified envelope metadata. Native report retrieval and row mapping still require implementation/validation after bank specification |
| 8 — settlement/accounting | Preview synthetic settlement and load synthetic accounting report | Compare provider transactions with bank deposits and approved fees; synthetic 5 journals balance. Real authenticated settlement, row extraction, financial posting and recognition remain blocked |
| 9 — readiness | Readiness & validation → Refresh certification inventory | Record evidence and bank sign-off; no-go remains hard-coded until certified production evidence and posting controls are implemented and reviewed |

If any network operation is later authorized, use change control for the **one** corresponding switch: `IVERI_SANDBOX_READONLY_ENABLED`, `IVERI_SANDBOX_TOKENIZATION_ENABLED`, or `IVERI_SANDBOX_DEBIT_TEST_ENABLED`. Reconfirm the selected scope, current profile revision, network destination and bank approval; disable immediately after the session and verify all switches false. Never use an authorization checkbox as a substitute for actual bank approval. No switch enables live provider execution.

## 5. Internal API/evidence map

These are authenticated management paths, prefixed by `/api/v1` on the canonical API. For the profile endpoints use `/admin/iveri/merchants/{merchant_id}/applications/{application_id}/environment-profiles/{environment}` with the correct internal identifiers. Mutating requests require authorized user/session and CSRF protection as appropriate.

| Method / suffix | Purpose |
|---|---|
| GET / PUT profile root | Retrieve non-secret status or stage encrypted profile with expected version |
| POST /authentication-rehearsal | Local authentication rehearsal |
| POST /transaction-suite; GET /transaction-suite | Run/read synthetic suite |
| POST /gateway-enquiry | Explicit gated read-only test |
| POST /tokenization-test | Explicit gated fixed synthetic PANToken test |
| POST /debit-certification-test; GET same | One-shot controlled test / evidence summary |
| GET /accounting-rehearsal | Synthetic accounting lifecycle |
| GET /report-rehearsal | Fixed archive inspection |
| POST /report-request-rehearsal | Local request preparation with expected profile version and acquirer cycle |
| GET /certification-readiness | Current profile-bound inventory, no-go |
| POST /admin/iveri/merchants/{merchant_id}/applications/{application_id}/settlement-cases/csv-preview | Separate normalized synthetic settlement/financial posting preview (no persistence) |

For review: `apps/backend/providers/iveri/environment_profiles.py`, `authentication.py`, `sandbox_suite.py`, `report_request.py`, `report_import.py`, `accounting_lifecycle.py`, `posting_rehearsal.py`, `certification_readiness.py`, `financial_boundary.py` and `apps/backend/routers/iveri_admin.py`. Regression tests are in `apps/backend/tests/test_iveri_*.py` and `apps/frontend/e2e/tenant/iveri-workspace.spec.ts`. For offline validation use the existing iVeri offline foundation and financial-integrity CI workflows against disposable databases, not live production records.

## 6. Evidence ledger and release decisions

Record one row per authorized certification case in a restricted case record (not in this public-facing template). Keep raw provider responses and secrets out of ordinary logs, tickets, exported screenshots and source control. Use bank-approved redacted evidence, not invented outcome data.

| Case | Bank approval reference | Environment & profile version | UTC observed time | Expected / observed result | Redacted evidence ref | Reviewer decision |
|---|---|---|---|---|---|---|
| Pending genuine sandbox certification | Pending | Pending | — | Not run | — | Pending |

### External blockers and accountable decision gates

| Blocker | Evidence necessary | Decision owner |
|---|---|---|
| Approved Test instrument and application | Bank-issued Test configuration and written authorization | Nedbank / acquiring team |
| Nedbank sandbox certification | Actual agreed test cases and acceptance | Nedbank / acquiring team and IthutePay |
| Native authenticated settlement report | Confirmed schema and authenticated redacted report; validated row extraction, matching and exception handling | Bank reporting team and IthutePay |
| Approved merchant commercial terms | Documented settlement/custody model, provider fees and agreed platform charges | Merchant, acquirer and IthutePay |
| Certified financial posting | Implemented evidence-bound journal posting, idempotency, reconciliation and failure/recovery tests; independent financial integrity review | IthutePay engineering and financial approver |
| Production activation approval | Explicit live authorization, scoped production credentials, tested rollout and rollback, monitored pilot and operations approval | Nedbank and IthutePay authorized decision makers |

No self-declared "passed" outcome, synthetic case, profile save, successful HTTP response, or reported provider approval satisfies these gates. A bank-certified Test result alone does not make production safe.

## 7. Handover conclusion

The pre-credential integration foundation is deployed and verified offline. Bank-specific authentication, supported operations, native report row extraction, certified ledger integration, and production routing remain dependent on the bank's actual specification and evidence. Changes to those paths must pass normal regression, financial integrity and deployment review. M-PESA remains the only executable provider, and LoanHub remains out of scope until a separately reviewed integration after certification. The correct present disposition is **await bank sandbox inputs; no further synthetic evidence can substitute for actual certification.**

No request has been sent to Nedbank by this handover. No code, database, network switch, provider configuration, customer data or funds are changed by this documentation.

## 8. PayFac extension — current deployed baseline (8 December 2026)

**Decision: deployed software, not bank-certified. All financial execution remains disabled.**
The general Enterprise checklist in Section 2 is still required. This addendum supplements it for the proposed multi-lender PayFac arrangement. Do not infer that a general Enterprise certificate grants PayFac, split settlement, recurring or payout permissions.

### Internal release verification

| Item | Observed result |
|---|---|
| Deployed revision | `bf5d8e58f9a9f784dc70c7987c4333852969ea17` ([PR #166](https://github.com/ithute-stak/ithute-pay/pull/166)) |
| Pinned image | `ghcr.io/ithute-stak/ithute-pay@sha256:5fee09c509f07ce0f5f95d866fbc7774d74eb001195d342b649df3bbb2e14eef` |
| Migration | `0058_synthetic_invoices` to `0069_payfac_beneficiary_history`; all eleven migrations applied |
| Service checks | API and portal HTTP 200; application, PostgreSQL and Redis healthy |
| PayFac API | 39 OpenAPI paths; sampled unauthenticated developer and admin requests returned 401 |
| Financial effects | Aggregate payment intent, provider transaction, reconciliation, iVeri attempt, provider operation, transfer, payout and journal counts all remained zero |
| Execution switches | Three iVeri sandbox network switches, M-PESA execution, push dispatch, reconciliation push dispatch and background jobs verified disabled; existing direct M-PESA implementation retained |
| Recovery | Local preflight database archive independently restored and migrated in an isolated environment; offsite backup setup deferred by owner until live activation preparations |
| LoanHub | Unchanged |

All five main-branch workflows for the deployed revision completed successfully:
[provider regression](https://github.com/ithute-stak/ithute-pay/actions/runs/47977100544),
[real browser integration](https://github.com/ithute-stak/ithute-pay/actions/runs/47977100651),
[Docker build](https://github.com/ithute-stak/ithute-pay/actions/runs/47977100562),
[financial integrity](https://github.com/ithute-stak/ithute-pay/actions/runs/47977100543),
and [iVeri offline foundation](https://github.com/ithute-stak/ithute-pay/actions/runs/47977100517).
Exact PR-head pre-merge regression also passed 557 iVeri/collection tests, 59 PostgreSQL concurrency/gate tests, 26 browser tests and 448 combined financial/provider tests. Suites may overlap; do not sum these counts as distinct cases or represent them as bank tests.

### Additional PayFac bank onboarding and acceptance matrix

Request bank-confirmed specifications and explicit authorization through the approved secure exchange method. The eight gates below correspond to the external blockers in the company PayFac certification inventory. All remain outstanding.

| Gate | Bank input and acceptable evidence | IthutePay follow-up |
|---|---|---|
| Submerchant onboarding | Approved PayFac/acquirer arrangement, exact master and lender onboarding process, assigned merchant descriptors/identifiers and lifecycle rules | Validate the bank-issued contract and implement verified onboarding; synthetic TEST descriptors cannot be promoted |
| Settlement and funding accounts | Ownership/KYC checks, approved account identification fields, separate funding and collection destinations, change and suspension process | Implement verification and destination lifecycle against the bank contract; ensure no account-role collisions |
| Master token and mandate chain | Approved initial and recurring test applications, token portability and scoping, 3DS/consent evidence, partial amount and retry rules | Validate real authorized token/mandate chain, routes, currency, caps and revocation; test failure and replay behavior |
| Collection outcomes and reporting | Authenticated responses/callbacks, status queries, redacted native reports and deposit references | Implement verified outcome and reconciliation adapters, tenant/loan correlation and duplicates/unknown-outcome handling |
| Commission settlement | Confirm permitted direct settlement to each lender, responsibility for provider charges, separately billed commission and whether automatic split to IthutePay is supported | Keep Model A (company-direct settlement and separate commission billing) default; enable no split or fee posting without approved terms and verified evidence |
| Disbursement | Confirm whether authorized bank payout rail is separately offered, company funding authorization, beneficiary verification, exact recipient amount, limits, duplicate/timeout handling and settlement evidence | Implement and certify the approved outbound rail; no refund-as-payout or synthetic account movement |
| Certification and controlled UAT | Agreed test cases, expected responses, evidence requirements, acceptance and named reviewer | Run approved isolated sandbox tests with bank-issued instruments and test config; remediate failures, re-run affected regressions |
| Production activation | Written scoped Live approval, separate credentials, operations and finance acceptance, security and regulatory review, approved release/recovery plan | Complete evidence-bound posting, controlled enablement, disaster recovery preparations including deferred offsite backup, monitored pilot and stop criteria |

The bank may support a different custody, settlement, authentication or application arrangement. If so, review the specification and adapt the implementation; do not bypass current constraints or assume the proposed architecture is approved.

### Operator sequence once credentials arrive

1. Obtain only bank-issued Test configuration, approved instrument and scope, including answers to the relevant PayFac gates; enter secrets through the authorized encrypted environment-profile workflow, never email, chat, logs or source control.
2. Apply [the PayFac operator runbook](iveri-payfac-operator-runbook.md) for independent review of each company, initial and recurring roles, commission destination and borrower beneficiary. Synthetic references and reviews are not bank account verification.
3. Confirm the exact authorized endpoint, authentication mode, application roles and test parameters. Implement/verify any required adaptations in a disposable environment before bank-connected requests. Use only the narrowly authorized network switches in a controlled test session and disable them afterwards.
4. Record actual authorized bank test outcomes using Section 6, with separate bank acceptance of each approved capability. Do not treat a timeout or uncorrelated response as success or automatically retry it.
5. Implement and independently verify any remaining bank-specific routing, authenticated settlement, financial posting, payout or event delivery components; repeat relevant regression and isolation tests before asking for Live approval.
6. Keep LoanHub unchanged until the approved IthutePay capabilities and their developer contract are certified. Use the existing [PayFac network and developer integration guide](iveri-payfac-network.md) in the meantime.
7. Before live activation, complete the deferred encrypted offsite backup and restore arrangements, verify rollback and recovery, then activate only specifically approved products after explicit release authorization.

No bank credential or actual transaction evidence was received when this addendum was prepared. This update records internal evidence only; it does not modify the running deployment, execute payment requests, send a bank message, authorize any capability, or change LoanHub.

### Gateway-level PANToken errors

An HTTP 200 response is not proof of authentication. If a response contains only a top-level failed Result (no correlated Enquiry or Transaction), the sandbox PANToken adapter records an uncorrelated gateway error and its bounded numeric provider code. It never stores the raw description, authenticates a merchant, retains a token, or authorizes a payment based on that error. An ambiguous or malformed result is review-required without a provider code. Share the audit reference and code with Nedbank through the approved support channel, not credentials or raw response contents. Confirm certificate-to-Test-application assignment and the approved authentication method before repeating a network test. Offline rehearsals remain available and do not contact Nedbank.
