# IthutePay iVeri offline release candidate — Phase 105

## Candidate baseline

Code baseline: a371325d5b420f9ccb977c34de369531cfed08f6 on
iveri-phase1-foundation, PR #95. This document does not tag, merge or deploy a release.

Latest fully green verified baseline: f1b2968ca35f62c3f2b861617d5f1c1acc4f312c
(Phase 102, nine workflows).

Phase 103: eight workflows succeeded; financial integrity failed at the
standalone PostgreSQL migration smoke script's database import. Corrected
in a7da0a25e0077de49e8cea0f3682194f5d3785a9.

Phase 104: certification dashboard typecheck failed due to variable
shadowing. Corrected in f7561cded10f442d24b51ae56458da022e25dfc3.
The financial integrity workflow was cancelled; image verification was
still running at the last check. The corrective baseline has queued
workflows and is NOT yet verified.

## Acceptance gates

Before accepting an offline candidate, verify all nine required workflows
for the exact candidate head (including any later source changes):
iVeri foundation, financial integrity, offline provider regression,
tenant browser, real tenant browser, VPS image, M-Pesa operations,
M-Pesa persistence and M-Pesa monitor persistence. A cancelled, skipped,
missing or pending check is not a pass.

Confirm the 0048 schema migration and restore checks; preserve existing
provider configurations and the M-Pesa registry. Check that unsupported
payment providers cannot create financial resources and that iVeri
rehearsal records never post a journal entry or authorize a retry.

The release assessment must be available to a network administrator
before credential provisioning, report missing configuration, and
remain NO GO even after internal evidence review. It must not expose
credential material or activate an executable provider.

## Explicit separation of readiness

- Offline candidate: eligible for internal acceptance only after exact-head CI.
- Acquirer test transactions: blocked pending independently confirmed
  credentials, supported authentication, test instruments, LSL and scope.
- Production: blocked pending certified transaction, settlement, ledger,
  security, regulatory and acquiring approvals.
- LoanHub integration: deferred until independent IthutePay certification.

Do not treat an offline candidate as authorization to deploy to production.
Follow the operator checklist for the next external certification step.
Do not share credentials in chat or commit them to the repository.
