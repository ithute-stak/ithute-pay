"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { AlertTriangle, CheckCircle2, ClipboardCheck, Download, Lock, RefreshCw } from "lucide-react";

const API = process.env.NEXT_PUBLIC_API_BASE ?? "/api/v1";
const checks = {
  tenant_contract: "Tenant contract",
  company_profile: "Company profile",
  initial_master_profile: "Initial master configuration",
  recurring_mapping: "Recurring collection mapping",
  commission_destination: "Commission destination",
  commercial_agreement: "Commercial agreement",
} as const;
const credentials = {
  "payments:collections:test": "Collection rehearsal",
  "payments:disbursements:test": "Developer status (read)",
  "payments:disbursements:submit:test": "Developer proposals (submit)",
} as const;
const evidence = {
  installment_routes: "Frozen installment routes",
  loan_bindings: "Loan repayment bindings",
  fee_quotes: "Commission fee quotes",
  synthetic_split_reports: "Synthetic split reports",
  disbursement_proposals: "Disbursement proposals",
  reviewed_disbursements: "Reviewed disbursements",
  beneficiaries: "Beneficiary proposals",
  reviewed_beneficiaries: "Reviewed beneficiaries",
  offline_events: "Offline status events",
} as const;
const blockers = {
  bank_approved_payfac_submerchant_onboarding: "Bank-approved PayFac submerchant onboarding",
  verified_company_settlement_and_funding_accounts: "Verified company settlement and funding accounts",
  bank_approved_master_token_and_mandate_chain: "Bank-approved master token and mandate chain",
  authenticated_collection_outcomes_and_settlement_reports: "Authenticated collection outcomes and settlement reports",
  bank_approved_commission_settlement_arrangement: "Approved commission settlement arrangement",
  bank_approved_disbursement_rail_and_beneficiary_verification: "Approved disbursement rail and beneficiary verification",
  bank_certification_and_controlled_uat: "Bank certification and controlled user acceptance testing",
  production_activation_approval: "Production activation approval",
} as const;
// Evidence requests, not proof of completion or approval.
const handoff: Record<keyof typeof blockers, {owner: string; requestedEvidence: string}> = {
  bank_approved_payfac_submerchant_onboarding: {
    owner: "Nedbank / iVeri and IthutePay onboarding",
    requestedEvidence: "Approved master and submerchant registration process, identifiers and application scope.",
  },
  verified_company_settlement_and_funding_accounts: {
    owner: "Nedbank and lending company",
    requestedEvidence: "Bank-confirmed ownership and approved collection and funding account roles.",
  },
  bank_approved_master_token_and_mandate_chain: {
    owner: "Nedbank / iVeri and IthutePay engineering",
    requestedEvidence: "Approved token scope, mandate and consent requirements, recurring and retry rules.",
  },
  authenticated_collection_outcomes_and_settlement_reports: {
    owner: "Nedbank / iVeri and IthutePay reconciliation",
    requestedEvidence: "Authenticated transaction, reversal and settlement evidence with reconciliation identifiers.",
  },
  bank_approved_commission_settlement_arrangement: {
    owner: "Nedbank and IthutePay finance",
    requestedEvidence: "Written approval of Model A separate commission or an explicitly approved alternative.",
  },
  bank_approved_disbursement_rail_and_beneficiary_verification: {
    owner: "Nedbank and IthutePay risk / engineering",
    requestedEvidence: "Approved transfer rail, funding controls, beneficiary verification and outcome evidence.",
  },
  bank_certification_and_controlled_uat: {
    owner: "Nedbank / iVeri and IthutePay QA",
    requestedEvidence: "Agreed test cases, authorized sandbox instruments and independent certification results.",
  },
  production_activation_approval: {
    owner: "Nedbank and authorized IthutePay release owners",
    requestedEvidence: "Explicit activation approval, release scope, rollback and operational sign-off.",
  },
};
const flags = [
  "bank_accounts_verified", "provider_certified", "payment_verified", "settlement_verified",
  "split_approved", "bank_disbursement_approved", "execution_authorized", "dispatch_enabled",
  "posting_enabled", "live_enabled",
] as const;
const states = {
  not_recorded: "Not recorded",
  pending_review: "Pending review",
  local_reviewed: "Locally reviewed",
  local_current: "Locally current",
  suspended: "Suspended",
  stale_or_unbound: "Stale or unbound",
  blocked: "Blocked",
} as const;
type CheckState = keyof typeof states;
type Inventory = {
  checks: Record<keyof typeof checks, CheckState>;
  unexpired_test_credentials: Record<keyof typeof credentials, number>;
  historical_evidence: Record<keyof typeof evidence, number>;
};
function record(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}
function exactKeys(value: unknown, keys: readonly string[]): value is Record<string, unknown> {
  return record(value) && Object.keys(value).length === keys.length &&
    keys.every(key => Object.prototype.hasOwnProperty.call(value, key));
}
function counts(value: unknown, keys: string[]): boolean {
  return exactKeys(value, keys) && keys.every(key => {
    const n = value[key];
    return typeof n === "number" && Number.isSafeInteger(n) && n >= 0;
  });
}
function validInventory(value: unknown, merchant: string, application: string): value is Inventory {
  if (!exactKeys(value, [
    "schema_version", "source", "merchant_id", "application_id", "environment", "settlement_model",
    "release_decision", "checks", "unexpired_test_credentials", "historical_evidence", "external_blockers", ...flags,
  ])) return false;
  if (value.schema_version !== 1 || value.source !== "internal_payfac_evidence_inventory" ||
      value.merchant_id !== merchant || value.application_id !== application || value.environment !== "test" ||
      value.settlement_model !== "provider_direct" || value.release_decision !== "no_go" ||
      !flags.every(key => value[key] === false)) return false;
  const local = value.checks, external = value.external_blockers;
  if (!exactKeys(local, Object.keys(checks)) || !Object.keys(checks).every(key =>
    typeof local[key] === "string" && Object.prototype.hasOwnProperty.call(states, local[key]))) return false;
  if (!counts(value.unexpired_test_credentials, Object.keys(credentials)) ||
      !counts(value.historical_evidence, Object.keys(evidence))) return false;
  if (!Array.isArray(external) || external.length !== Object.keys(blockers).length ||
      !Object.keys(blockers).every(key => external.includes(key))) return false;
  const history = value.historical_evidence as Inventory["historical_evidence"];
  return history.reviewed_disbursements <= history.disbursement_proposals &&
    history.reviewed_beneficiaries <= history.beneficiaries;
}
// Reconstruct from a validated, current inventory. Never serialize the raw API response.
function handoffReport(inventory: Inventory, loadedAt: Date) {
  return {
    schema_version: 1,
    source: "ithutepay_internal_certification_handoff",
    snapshot_loaded_at: loadedAt.toISOString(),
    environment: "test",
    settlement_model: "provider_direct",
    release_decision: "no_go",
    notice: "Internal sandbox inventory only. Not bank certification, payment evidence or execution authorization. Review before sharing; company and application identifiers intentionally omitted.",
    checks: Object.fromEntries(Object.keys(checks).map(key => [key, inventory.checks[key as keyof typeof checks]])),
    unexpired_test_credentials: Object.fromEntries(Object.keys(credentials).map(key => [key, inventory.unexpired_test_credentials[key as keyof typeof credentials]])),
    historical_evidence: Object.fromEntries(Object.keys(evidence).map(key => [key, inventory.historical_evidence[key as keyof typeof evidence]])),
    external_requirements: (Object.keys(blockers) as (keyof typeof blockers)[]).map(key => ({
      id: key, status: "outstanding", owner: handoff[key].owner, requested_evidence: handoff[key].requestedEvidence,
    })),
    controls: Object.fromEntries(flags.map(key => [key, false])),
  };
}
function localComplete(state: CheckState) {
  return state === "local_reviewed" || state === "local_current";
}
type SetupTab = "companies" | "recurring" | "settlement" | "renewals";
type SetupAction = {description: string; tab?: SetupTab; href?: string; label?: string};
const setupOrder: (keyof typeof checks)[] = ["tenant_contract", "initial_master_profile", "company_profile", "recurring_mapping", "commission_destination", "commercial_agreement"];
// Instructions only; the API remains the authoritative source of state.
function setupAction(key: keyof typeof checks, state: CheckState): SetupAction {
  if (localComplete(state)) return {description: "Local evidence recorded. Revalidate after any scope or credential change."};
  switch (key) {
    case "tenant_contract":
      return {description: "Verify the registered master, company contract, local KYC review, custody policy and effective dates in Merchant network. Independent review is required.", href: "/dashboard/merchant-network", label: "Open Merchant network"};
    case "initial_master_profile":
      if (state === "stale_or_unbound") return {description: "The bound initial version is stale. Verify the newer staged sandbox credential, then renew the same company identity and obtain independent review.", tab: "renewals", label: "Open Credential renewals"};
      if (state === "not_recorded") return {description: "Stage the registered master's initial sandbox application with LSL and collections, then bind it through Company onboarding.", href: "/dashboard/providers/iveri/environment-profiles", label: "Open Environment profiles"};
      return {description: "Inspect the initial sandbox profile, registered master, eligible contract, and local credential validation. Do not change the company identity to bypass a block.", href: "/dashboard/providers/iveri/environment-profiles", label: "Open Environment profiles"};
    case "company_profile":
      if (state === "suspended") return {description: "Stop new company operations. Investigate suspension and escalate to the authorized administrator; renewal cannot reactivate this company."};
      return {description: state === "pending_review" ? "A different administrator must review the existing synthetic company profile at its current bound version." : "Load the company profile and, if absent, propose a synthetic profile with distinct funding and settlement references. Obtain independent review.", tab: "companies", label: "Open Company onboarding"};
    case "recurring_mapping":
      return {description: state === "blocked" || state === "stale_or_unbound" ? "Check the reviewed company and both master credentials. If the same recurring role has a newer staged version, renew it in Credential renewals before independent review." : "Select the distinct recurring sandbox role, verify the staged version, propose the mapping and obtain independent review. Preview routing locally.", tab: "recurring", label: "Open Recurring collections"};
    case "commission_destination":
      return {description: "Load the master commission destination. Propose or independently review if appropriate; use Credential renewals for a newer version of the same identity. Never enter real bank details.", tab: "settlement", label: "Open Settlement and commission"};
    case "commercial_agreement":
      return {description: "Use the existing iVeri commercial agreement workflow for the selected merchant. Verify the proposed terms, Model A and independent approval before preparing fee evidence."};
  }
}
function SetupRoadmap({inventory, disabled, onNavigate}: {inventory: Inventory; disabled: boolean; onNavigate: (tab: SetupTab) => void}) {
  const first = setupOrder.find(key => !localComplete(inventory.checks[key]));
  return <section aria-label="Operational setup sequence" className="rounded-2xl border border-border bg-card p-5 space-y-3">
    <h3 className="font-bold">Operational setup sequence</h3>
    <p className="text-sm text-muted-foreground">Resolve prerequisites in order. This is local sandbox guidance only; no action here grants approval or enables execution.</p>
    <p className="rounded-xl border border-border p-3 text-sm font-semibold">{first ? "Recommended next check: " + checks[first] : "All six local checks are recorded. Continue with controlled offline evidence and external handoff; production remains NO GO."}</p>
    <ol className="space-y-2">{setupOrder.map((key, index) => {
      const state = inventory.checks[key], action = setupAction(key, state);
      return <li key={key} className="rounded-xl border border-border p-3 space-y-2 text-sm">
        <div className="flex flex-wrap items-center justify-between gap-2"><p className="font-semibold">{index + 1}. {checks[key]}</p><span className="text-xs text-muted-foreground">Status: {states[state]}</span></div>
        <p className="text-muted-foreground">{action.description}</p>
        {action.tab && <button type="button" disabled={disabled} onClick={()=>onNavigate(action.tab!)} className="rounded-lg border border-border px-3 py-1.5 text-xs font-semibold disabled:opacity-50">{action.label}</button>}
        {action.href && !disabled && <Link href={action.href} className="inline-block text-xs font-semibold underline">{action.label}</Link>}
      </li>;
    })}</ol>
    <p className="text-xs text-muted-foreground">Reload readiness after changes. Historical counts and redacted handoff files are not proof of current routing or bank approval.</p>
  </section>;
}
function CountGrid({labels, values}: {labels: Record<string, string>; values: Record<string, number>}) {
  return <dl className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3">
    {Object.entries(labels).map(([key, label]) => <div key={key} className="min-w-0 rounded-xl border border-border p-4">
      <dt className="text-sm text-muted-foreground">{label}</dt>
      <dd className="mt-1 text-2xl font-bold tabular-nums">{values[key].toLocaleString()}</dd>
    </div>)}
  </dl>;
}
export function CompanyCertificationPanel({merchant, application, disabled, onNavigate}: {
  merchant: string; application: string; disabled: boolean; onNavigate: (tab: SetupTab) => void;
}) {
  const [inventory, setInventory] = useState<Inventory | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const [loadedAt, setLoadedAt] = useState<Date | null>(null);
  const [exportError, setExportError] = useState(false);
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);
  async function load() {
    if (disabled || busy) return;
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setInventory(null); setLoadedAt(null); setError(false); setExportError(false); setBusy(true);
    try {
      const path = API + "/admin/iveri/payfac/merchants/" + encodeURIComponent(merchant) +
        "/applications/" + encodeURIComponent(application) + "/certification-readiness";
      const res = await fetch(path, {method: "GET", credentials: "include", cache: "no-store", signal: controller.signal});
      if (!res.ok) throw new Error();
      const data: unknown = await res.json();
      if (!validInventory(data, merchant, application)) throw new Error();
      if (!controller.signal.aborted) {
        setInventory(data); setLoadedAt(new Date());
      }
    } catch {
      if (!controller.signal.aborted) setError(true);
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }
  function downloadHandoff() {
    if (!inventory || !loadedAt || disabled || busy) return;
    setExportError(false);
    let url: string | undefined;
    let link: HTMLAnchorElement | undefined;
    try {
      const report = handoffReport(inventory, loadedAt);
      url = URL.createObjectURL(new Blob([JSON.stringify(report, null, 2) + "\n"], {type: "application/json"}));
      link = document.createElement("a");
      link.href = url;
      link.download = "ithutepay-payfac-certification-handoff.json";
      document.body.appendChild(link);
      link.click();
    } catch {
      setExportError(true);
    } finally {
      link?.remove();
      // Allow the browser to resolve the download before releasing the object URL.
      if (url) setTimeout(() => URL.revokeObjectURL(url!), 1000);
    }
  }
  return <section aria-label="PayFac certification readiness" className="space-y-4">
    <div className="rounded-2xl border border-border bg-card p-5 space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="flex items-center gap-2 font-bold text-lg"><ClipboardCheck className="h-5 w-5 shrink-0" aria-hidden/>Company certification readiness</h2>
          <p className="mt-1 text-sm text-muted-foreground">Read-only inventory for the selected test company and application.</p>
        </div>
        <button type="button" onClick={()=>void load()} disabled={disabled||busy} className="inline-flex items-center gap-2 rounded-xl border border-border px-4 py-2 text-sm font-semibold disabled:opacity-50">
          <RefreshCw className="h-4 w-4" aria-hidden/>{busy?"Loading inventory…":"Load readiness inventory"}
        </button>
      </div>
      <div className="rounded-xl border border-border bg-muted/50 p-4 flex items-start gap-3">
        <Lock className="mt-0.5 h-5 w-5 shrink-0" aria-hidden/>
        <div><p className="font-bold">NO GO · Production locked</p>
          <p className="text-sm text-muted-foreground">Bank approval, account verification, dispatch, posting, settlement confirmation and disbursement execution are not enabled. Model A — direct settlement with separate commission — remains the default.</p>
        </div>
      </div>
      {busy&&<p role="status" className="text-sm">Loading current scope…</p>}
      {error&&<p role="alert" className="text-sm font-semibold text-destructive">Readiness inventory unavailable or unsafe. No evidence shown. Check access and retry.</p>}
      {loadedAt&&<p role="status" className="text-xs text-muted-foreground">Loaded at {loadedAt.toLocaleTimeString()} · snapshot only; reload after configuration changes.</p>}
      {!inventory&&!busy&&!error&&<p className="text-sm text-muted-foreground">Load the inventory to inspect local setup and historical evidence. No company profile is required to view missing setup.</p>}
    </div>
    {inventory&&<>
      <section aria-label="Local configuration checks" className="rounded-2xl border border-border bg-card p-5 space-y-3">
        <h3 className="font-bold">Local configuration checks</h3>
        <p className="text-sm text-muted-foreground">Local review is not bank approval. Missing, suspended, blocked or stale items need attention.</p>
        <dl className="grid gap-2 sm:grid-cols-2">
          {(Object.keys(checks) as (keyof typeof checks)[]).map(key=>{
            const state=inventory.checks[key], complete=localComplete(state);
            return <div key={key} className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-border p-3">
              <dt className="text-sm font-medium">{checks[key]}</dt>
              <dd className="flex items-center gap-1.5 text-xs font-semibold">{complete?<CheckCircle2 className="h-4 w-4 text-emerald-600" aria-hidden/>:<AlertTriangle className="h-4 w-4 text-amber-600" aria-hidden/>}{states[state]}</dd>
            </div>;
          })}
        </dl>
      </section>
      <SetupRoadmap inventory={inventory} disabled={disabled||busy} onNavigate={onNavigate}/>
      <section aria-label="Unexpired test API credentials" className="rounded-2xl border border-border bg-card p-5 space-y-3">
        <h3 className="font-bold">Unexpired test API credentials</h3>
        <p className="text-sm text-muted-foreground">Counts only; not a grant of current access or transaction authorization.</p>
        <CountGrid labels={credentials} values={inventory.unexpired_test_credentials}/>
      </section>
      <section aria-label="Historical sandbox evidence" className="rounded-2xl border border-border bg-card p-5 space-y-3">
        <h3 className="font-bold">Historical sandbox evidence</h3>
        <p className="text-sm text-muted-foreground">Synthetic records may be superseded or suspended. Counts are not completed payments, verified settlements or currently valid instructions.</p>
        <CountGrid labels={evidence} values={inventory.historical_evidence}/>
      </section>
      <section aria-label="Certification handoff" className="rounded-2xl border border-border bg-card p-5 space-y-3">
        <h3 className="font-bold">Certification handoff</h3>
        <p className="text-sm text-muted-foreground">Prepare a redacted internal snapshot of the selected test scope for operator review. No company, application, borrower, bank account or API key identifiers are included. Review before sharing; the download does not contact the bank or record approval.</p>
        <button type="button" onClick={downloadHandoff} disabled={disabled||busy||!loadedAt} className="inline-flex items-center gap-2 rounded-xl border border-border px-4 py-2 text-sm font-semibold disabled:opacity-50">
          <Download className="h-4 w-4" aria-hidden/>Download redacted handoff JSON
        </button>
        {exportError&&<p role="alert" className="text-sm text-destructive">Could not prepare the handoff. Retry the download.</p>}
        <p className="text-xs text-muted-foreground">Snapshot time records when the dashboard loaded the inventory, not the time of bank validation. Keep the company association in your controlled internal records.</p>
      </section>
      <section aria-label="Outstanding external requirements" className="rounded-2xl border border-border bg-card p-5 space-y-3">
        <h3 className="font-bold">Outstanding external requirements</h3>
        <p className="text-sm text-muted-foreground">All eight gates require external evidence or explicit approval. This screen cannot change them.</p>
        <ul className="grid gap-2 sm:grid-cols-2">
          {(Object.keys(blockers) as (keyof typeof blockers)[]).map(key=><li key={key} className="rounded-xl border border-border p-3 text-sm space-y-2">
            <div className="flex items-start gap-2"><Lock className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" aria-hidden/><span className="flex-1 font-medium">{blockers[key]}</span><span className="text-xs font-semibold text-muted-foreground">Outstanding</span></div>
            <p className="text-xs text-muted-foreground">Suggested owner: {handoff[key].owner}</p>
            <p className="text-xs text-muted-foreground">Evidence requested: {handoff[key].requestedEvidence}</p>
          </li>)}
        </ul>
      </section>
    </>}
  </section>;
}

