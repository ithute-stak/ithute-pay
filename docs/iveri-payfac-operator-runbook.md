# IthutePay / iVeri PayFac — operator runbook

**Status: internal sandbox rehearsal. Production: NO GO.**
This runbook covers the Phase 7L baseline and the Phase 7M readiness guidance.
It does not authorize bank testing, live requests, account verification,
financial posting or production release. Bank capabilities and requirements
must be confirmed directly with Nedbank/iVeri; no specific bank approval is
assumed here.

## 1. Responsibilities and prerequisites

- Platform administrator A proposes configurations. A different authorized
  administrator B independently reviews each exact version. Do not share
  accounts, credentials or keys to simulate independence.
- IthutePay operations/engineering maintain isolated test infrastructure,
  approved access and redacted evidence. Finance reviews fee arithmetic and
  candidate settlement allocations. The lending company confirms its own
  identifiers and, through approved channels once supported, account ownership.
- Nedbank/iVeri must confirm the authorized sandbox roles, PayFac merchant
  descriptors, account verification process, card/mandate rules, settlement
  format, split capability and any separate disbursement rail.
- Use active internal test applications and synthetic UUID references only.
  Never enter real banking details, real card data or customer information
  into synthetic PayFac forms. Store actual credentials only via the
  authorized environment configuration and secret storage workflow.
- Do not modify M-PESA credentials, LoanHub, production routing or existing
  financial controls. Use a disposable test database for offline acceptance.
  Take and verify appropriate backups before any separately authorized
  deployment or migration.

## 2. Configure in dependency order

Open **iVeri → PayFac companies**. Select the specific lending company and its
active test application; changing scope discards prior dashboard evidence.
All administration below uses platform-admin access.

| Order | Screen | Local action | Required local evidence |
|---|---|---|---|
| 1 | Merchant network | Confirm the registered platform master, active company and approved local tenant contract, KYC, own-shortcode custody policy, effective dates | Current master and eligible contract; not bank approval |
| 2 | iVeri / Environment profiles | Stage the master's initial collection sandbox role and distinct recurring sandbox role under separate active internal test applications; LSL, collections and recurring respectively | Local configuration valid, staged versions recorded, execution flags false; provider application identities must be distinct |
| 3 | Company onboarding | Load company profile; if absent propose synthetic TEST-prefixed submerchant descriptors and separate synthetic settlement/funding UUIDs | A different admin reviews the exact version; local descriptor preview matches company |
| 4 | Recurring collections | Load mapping; if absent select the distinct recurring master test application, check credentials and propose displayed version | Independent review; local recurring routing preview matches selected company's descriptors; one shared recurring master role |
| 5 | Settlement and commission | Load master commission destination; if absent propose its separate synthetic UUID | Independent destination review and current initial master version |
| 6 | Existing iVeri commercial agreement workflow | Review merchant pricing/fee terms and approve independently | Current approved local agreement; Model A remains default |
| 7 | Developer integration | Load company profile and issue only needed dedicated test scopes; retain key once in approved server-side secret storage | Current scoped keys; no secret in logs, client code or handoff |
| 8 | Loan disbursements | Propose synthetic beneficiary and frozen loan instruction separately; independently review each; inspect readiness | Local synthetic match of the current reviewed route; no bank verification or transfer |
| 9 | Settlement and commission | Use a locally reserved test installment UUID; preview fee and allocation; enter independent synthetic split report evidence only if appropriate | Frozen route/fee evidence; separate Model A invoice preview and candidate split arithmetic |
| 10 | Certification readiness | Load selected company inventory and follow ordered local checks; reload after each change | Local states, historical counts, redacted handoff and eight outstanding external requirements |

Step 9 depends on an existing locally reserved installment; the dashboard is
not a live scheduler or provider transaction sender. The scoped collection APIs
and offline acceptance journey in the network guide cover synthetic reservations,
loan references, installments and reconciliation. No inference about card
balances, unauthorized retries or actual bank transfers is made by a local
preview.

The initial and recurring roles are bound to the **registered master** and
versioned; a lender's own internal application identifies its scope, not
a separate bank master credential. Each lender still has its own identity,
funding and settlement references. The synthetic UUIDs must not be treated
as account numbers or verified destinations.

## 3. Credential change and incident handling

Use **Credential renewals** for an existing identity only after staging a
newer version of the same role:

1. Initial master rotation: renew each affected company against the exact
   prior and current master versions; independently review each.
2. Renew the master commission destination against the current initial version
   if required; independently review it.
3. Recurring role rotation: after the related company is reviewed and current,
   renew each affected recurring mapping to the newer same-role version and
   independently review it. A still-current recurring version does not need
   renewal solely because the initial master rotated; recheck routing.
4. For affected borrowers, renew existing beneficiaries after their company
   is current and independently reviewed. Obtain a different administrator's
   review of the exact new version. Existing frozen loan instructions are
   not rewritten or reactivated by renewal.
5. Inspect archived approvals in the renewals tab. Reload readiness, routing
   and relevant scoped records; a prior local review is not evidence of the
   newly staged version.

Suspended company/destination/beneficiary records are not eligible for
same-identity renewal. Stop new operations and escalate; do not recreate
records to bypass suspension. If a credential is stale, revoked, mismatched,
or a request returns 403/404/409, inspect the selected scope, authorization,
contract and versions. A 404 is not authorization to replace a record;
only valid scoped creation follows the appropriate missing-record workflow.
A 409 or uncertain response requires reloading state before retrying. For
suspected credential compromise, follow the authorized revocation process,
preserve audit evidence and investigate; do not disable unrelated M-PESA
or other provider services.

## 4. Offline acceptance and evidence

For an isolated container rehearsal, reuse [the staging stack](../deploy/staging/README.md).
It pins all three iVeri sandbox switches to false and prevents external provider
egress. Do not use this offline stack for bank-connected testing. Previous
release manifests must include the explicit disabled iVeri switches before
staging review.

Use the reproducible commands in
[the network guide](iveri-payfac-network.md#phase-7a--integrated-offline-acceptance)
and the repository's iVeri offline foundation workflow. The workflow runs the
full iVeri suite plus the two-company journey against migrated, disposable
PostgreSQL. Frontend browser and financial integrity workflows are separate.
The developer smoke utility supports explicitly selected isolated test
origins, not production. Avoid running the proposal mode on a shared or
production database.

Record the tested commit, workflow results, migration head, redacted scoped
readiness and synthetic test cases. The Phase 7L merge was
`423c7be81e8d1bf76d36ac61450cced8577c1949`; its PR #159 recorded
461 iVeri tests, 20 mocked frontend browser tests, 6 real browser tests,
46 financial integrity tests, migrated PayFac acceptance and Docker startup
checks passing. Those results describe that tested revision, not the
deployment state or bank readiness of any particular company.

Use the certification handoff JSON export for internal review only; it omits
company/application IDs and borrower/bank/key identifiers. Keep scope
association in controlled records, reload after changes, review before
sharing, and never attach secrets. Local counts are historical evidence,
not proof of money movement or current routing.

## 5. Remaining internal and external work

| Capability | Internally available | Before bank-enabled execution |
|---|---|---|
| Company configuration | Synthetic profile, review/suspension, current version routing and renewal/history | Bank-approved onboarding, real identifiers and bank account ownership verification; define controlled identity changes beyond same-identity rotation |
| Recurring / partial / batch collection | Existing engines, local mappings, consent/token/mandate rehearsal and frozen installment routes | Confirm approved initial/recurring applications, token/mandate chain, 3DS, amount and retry rules; implement and validate real scoped dispatch and authenticated outcome processing on the approved protocol |
| Settlement and commission | Model A direct-settlement/separate-invoice rehearsal; candidate split calculation and synthetic reconciliation | Bank confirms actual funds flow, fee arrangement, report format and authenticated reconciliation; implement real posting and any approved split adapter |
| Disbursements | Synthetic funding/beneficiary references, frozen proposals, review, readiness, renewal/history | Confirm actual outbound rail and account validation; implement approved funding controls, idempotent dispatch, outcome/reconciliation and dispute handling |
| LoanHub developer services | Scoped test credentials, local status/proposal/event tools and offline webhook fixtures | Implement approved authenticated production delivery and verified outcomes; integrate LoanHub only after certification and separate authorization |
| Operational release | Read-only readiness checks, tests, redacted handoff | Authorized sandbox configuration and controlled UAT; separately approve deployment, monitoring, incident response, migration/rollback and live activation |

Existing general card tokenization, 3DS, recurring/partial/batch collection,
payment links, refunds/reversals, reconciliation and controls are preserved.
Their existing internal tests are not proof that the new multi-company PayFac
funds flow is bank-supported. Model A remains the default and Model B is a
candidate only. Do not implement a payout through a refund or imply that
collection proves a borrower has funds available.

## 6. Release decision

- **Offline rehearsal:** currently implemented and regression-tested; inspect
  actual test configuration and all checks before rehearsing.
- **Bank-authorized sandbox:** blocked until the bank confirms credentials,
  product permissions, actual protocol and permitted test instruments. Apply
  the approved integration changes and test only within those limits.
- **Production:** NO GO until external requirements, independent review,
  implementation and certification are complete. The current dashboard
  cannot activate financial execution.

There is no benefit in inventing speculative provider calls or repeatedly
rebuilding the existing rehearsal. Use any new bank-provided specifications
to close the concrete implementation gaps above; prioritize meaningful
internal defects discovered by testing in the meantime.
