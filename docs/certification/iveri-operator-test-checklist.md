# iVeri operator certification checklist

Status: internal preparation only. No live transaction or ledger posting is authorized.

## Confirm with Nedbank/iVeri

The Enterprise developer guide (REST API / Requirements and Authentication;
Merchant Requirements) specifies an acquiring agreement, Backoffice certificate ID,
separate test application ID, Test mode, and test cards for integration.
The same transaction endpoint serves test and live. Legacy certificate-only
authentication and optional digest authentication are distinct; digest must be
arranged with iVeri support (assist@iveri.co.za).

Obtain written confirmation for this merchant and application:
- Correct acquiring gateway and TEST ApplicationID, distinct from live.
- Certificate and supported authentication method; if digest is required,
  confirm exact header syntax and canonical timestamp/resource/query/body format.
- LSL support, authorized product types, transaction limits and commercial fees.
- Provider-issued test cards or tokenized test instruments, allowed scenarios
  and expected responses; never use a real customer's card for certification.
- Callback authenticity, report schemas, settlement and reconciliation rules.
- Explicit certification and eventual production approval.

Do not send certificate IDs, application credentials, authentication secrets,
card numbers, or unredacted provider payloads through chat, tickets or source
control. Keep secrets in the approved secure provisioning workflow.

## Ordered diagnostics

1. Use a controlled test checkout of the exact reviewed revision, not the
   production checkout. From apps/backend, with its dependencies installed:
   `python -m scripts.iveri_connectivity_probe --tls`.
2. Only after the acquirer confirms legacy authentication and provides a known
   test transaction reference, run
   `python -m scripts.iveri_connectivity_probe --legacy-test-enquiry`.
   Enter TEST LEGACY and the requested values at the local terminal prompts.
   This is a status enquiry, not a Debit. Do not substitute a live reference.
3. For digest authentication, obtain the missing header contract first. Do not
   fall back automatically to legacy authentication.
4. Retain only redacted diagnostic outcomes. HTTPS reachability is transport
   evidence; a correlated test status response is not proof of settlement,
   authorization of a new debit, or validation of any live credentials.
5. Submit evidence digests for independent internal review. Evidence counts
   in readiness are scoped to the current credential revision and do not
   certify the provider. Rotation invalidates current evidence association.

## Subsequent authorized test transactions

After the prerequisites are documented, implement and independently review
a strictly test-only transaction harness with explicit provider-approved test
instruments, unique references, bounded amounts, no automatic retry of
uncertain outcomes, status correlation, redacted evidence and zero production
ledger writes. Test successful and unsuccessful responses, timeouts and
duplicate requests, and compare test reconciliation data. Do not enable live
routing or production posting based on a mock response, reachability,
internal review or an undocumented provider response.

The existing production M-PESA integration is out of scope. No production
deployment of this branch is requested by this checklist.
