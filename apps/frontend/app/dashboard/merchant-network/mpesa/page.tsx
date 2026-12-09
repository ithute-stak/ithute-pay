"use client";

import Link from "next/link";
import { FormEvent, useEffect, useState } from "react";
import { CollectionScheduleMonitor } from "@/components/business/mpesa-collection-monitor";
import MpesaReadinessPanel from "@/components/business/mpesa-readiness-panel";
import { PageHeader } from "@/components/dashboard/page-header";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { useAdminApplicationsQuery, useAdminMerchantsQuery, useMeQuery } from "@/store/gateway-api";

type Tenant = { tenant_merchant_id: string; custody_mode: string; status: string };
type Profile = {
  merchant_id: string; application_id: string; environment: "sandbox" | "production";
  shortcode: string | null; origin: string | null; market: string; country: string; currency: string;
  has_api_key: boolean; has_public_key: boolean; requested_capabilities: string[];
  status: "draft" | "existing_profile" | "not_configured"; editable: boolean; live_execution_authorized: false;
};

const PRODUCTS = [
  ["collection", "C2B collections"], ["payout", "B2C disbursements"],
  ["transfer", "B2B merchant transfers"], ["direct_debit", "Authorized direct debit"],
  ["authorization", "Two-stage C2B"], ["query", "Transaction status query"], ["reversal", "Reversals / refunds"],
] as const;
const API = process.env.NEXT_PUBLIC_API_BASE ?? "/api/v1";
const selectClass = "mt-1 h-11 w-full rounded-xl border border-border bg-background px-3 text-sm";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const csrf = document.cookie.split(";").map(s => s.trim()).find(s => s.startsWith("ipb_csrf="));
  const response = await fetch(API + path, {
    ...init, credentials: "include", cache: "no-store",
    headers: { "Content-Type": "application/json", ...(csrf ? { "X-CSRF-Token": decodeURIComponent(csrf.slice("ipb_csrf=".length)) } : {}) },
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Configuration request failed");
  return data as T;
}

function ProfileEditor({ merchantId, applicationId }: { merchantId: string; applicationId: string }) {
  const path = `/admin/merchant-network/tenants/${merchantId}/mpesa-profiles/${applicationId}`;
  const [profile, setProfile] = useState<Profile | null>(null);
  const [shortcode, setShortcode] = useState("");
  const [origin, setOrigin] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [publicKey, setPublicKey] = useState("");
  const [products, setProducts] = useState<string[]>([]);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    request<Profile>(path, { signal: controller.signal }).then(data => {
      if (controller.signal.aborted) return;
      setProfile(data); setShortcode(data.shortcode ?? ""); setOrigin(data.origin ?? "");
      setProducts(data.requested_capabilities);
    }).catch(err => { if (!controller.signal.aborted) setError(err instanceof Error ? err.message : "Unable to load profile"); });
    return () => controller.abort();
  }, [path]);

  async function save(e: FormEvent) {
    e.preventDefault();
    if (!profile?.editable || saving) return;
    setSaving(true); setError(""); setMessage("");
    try {
      const data = await request<Profile>(path, {
        method: "PUT", body: JSON.stringify({
          shortcode, origin, ...(apiKey.trim() ? { api_key: apiKey } : {}),
          ...(publicKey.trim() ? { public_key: publicKey } : {}), requested_capabilities: products,
        }),
      });
      setProfile(data); setShortcode(data.shortcode ?? ""); setOrigin(data.origin ?? "");
      setProducts(data.requested_capabilities); setApiKey(""); setPublicKey("");
      setMessage("Company profile draft saved. Financial execution remains disabled.");
    } catch (err) { setError(err instanceof Error ? err.message : "Unable to save profile"); }
    finally { setSaving(false); }
  }

  return <Card>
    <CardHeader><CardTitle>Independent M-PESA configuration</CardTitle></CardHeader>
    <CardContent className="space-y-4">
      {error && <p role="alert" className="rounded-lg border border-red-300 p-3 text-sm text-red-700">{error}</p>}
      {message && <p role="status" className="rounded-lg border border-green-300 p-3 text-sm text-green-700">{message}</p>}
      {!profile ? (!error && <p role="status">Loading company profile…</p>) : <>
        <div className="grid gap-3 md:grid-cols-3">
          {[
            ["Provider environment", profile.environment], ["Market / currency", profile.market + " / " + profile.currency],
            ["Configuration", profile.status.replaceAll("_", " ")],
          ].map(([label, value]) => <div className="rounded-xl border p-3" key={label}><p className="text-xs text-muted-foreground">{label}</p><p className="mt-1 font-semibold capitalize">{value}</p></div>)}
        </div>
        {!profile.editable && <p className="rounded-lg border border-amber-300 p-3 text-sm">An existing profile is protected. This draft workflow cannot replace or disable active or legacy configurations.</p>}
        <form onSubmit={save} className="space-y-4">
          <fieldset disabled={!profile.editable || saving} className="space-y-4 disabled:opacity-70">
            <div className="grid gap-3 md:grid-cols-2">
              <label className="text-sm font-medium">Company business shortcode<Input required pattern="[0-9]{4,12}" inputMode="numeric" maxLength={12} value={shortcode} onChange={e => setShortcode(e.target.value)}/></label>
              <label className="text-sm font-medium">Registered Origin<Input required maxLength={255} value={origin} onChange={e => setOrigin(e.target.value)}/></label>
              <label className="text-sm font-medium">Company API key <span className="text-xs text-muted-foreground">({profile.has_api_key ? "stored" : "not set"})</span><Input type="password" autoComplete="new-password" maxLength={4096} placeholder={profile.has_api_key ? "Leave blank to retain" : "Enter company-issued key"} value={apiKey} onChange={e => setApiKey(e.target.value)}/></label>
              <label className="text-sm font-medium">Company public key <span className="text-xs text-muted-foreground">({profile.has_public_key ? "stored" : "not set"})</span><textarea rows={4} maxLength={16384} autoComplete="off" className="mt-1 w-full rounded-xl border border-border bg-background p-3 text-sm" value={publicKey} placeholder={profile.has_public_key ? "Leave blank to retain" : "Paste company-issued public key"} onChange={e => setPublicKey(e.target.value)}/></label>
            </div>
            <p className="text-xs text-muted-foreground">Use only credentials issued to this company and application. Stored keys are never returned to the browser. Changing a shortcode requires both replacement keys if credentials were already saved.</p>
            <div className="rounded-xl border p-4">
              <h3 className="font-semibold">Requested M-PESA products</h3>
              <p className="mt-1 text-xs text-muted-foreground">Requests only — none authorize financial execution.</p>
              <div className="mt-3 grid gap-3 sm:grid-cols-2">
                {PRODUCTS.map(([key, label]) => <label key={key} className="flex items-center gap-2 text-sm"><input type="checkbox" checked={products.includes(key)} onChange={e => setProducts(prev => e.target.checked ? [...prev, key] : prev.filter(p => p !== key))}/>{label}</label>)}
              </div>
            </div>
            <Button disabled={!profile.editable || saving || !shortcode || !origin}>{saving ? "Saving…" : "Save disabled profile draft"}</Button>
          </fieldset>
        </form>
      </>}
    </CardContent>
  </Card>;
}


type PreviewParty = { merchant_id: string; merchant_name: string; role: "company" | "master"; shortcode: string | null };
type B2BPreview = {
  environment: "sandbox" | "production"; sender: PreviewParty; recipient: PreviewParty;
  proposed_amount_minor: number; planned_recipient_amount_minor: number;
  sender_credential_scope: string; agreement_version: number | null;
  configuration_checks_passed: boolean; configuration_blockers: string[];
  live_execution_authorized: false; money_moved: false; dispatch_blocker: string;
};
const BLOCKERS: Record<string, string> = {
  company_profile_missing: "Company profile not configured",
  master_profile_missing: "Ithute master profile not configured",
  company_environment_mismatch: "Company profile is in the wrong environment",
  master_environment_mismatch: "Master profile is in the wrong environment",
  company_profile_not_active: "Company profile is not active",
  master_profile_not_active: "Master profile is not active",
  company_shortcode_invalid: "Company shortcode is invalid",
  master_shortcode_invalid: "Master shortcode is invalid",
  company_credentials_incomplete: "Company credentials are incomplete",
  master_credentials_incomplete: "Master credentials are incomplete",
  company_origin_invalid: "Company production Origin is invalid",
  master_origin_invalid: "Master production Origin is invalid",
  company_market_mismatch: "Company market or currency differs",
  master_market_mismatch: "Master market or currency differs",
  same_shortcode: "Company and master shortcodes must differ",
  company_shortcode_ownership_mismatch: "Company profile must match its verified shortcode",
  master_shortcode_ownership_mismatch: "Master profile must match its verified shortcode",
  verified_account_or_commercial_approval_required: "Verified merchant accounts, KYC and an effective commercial agreement required",
  sender_b2b_product_not_approved: "Sender's B2B product is not approved",
};


type B2BRecord = {
  id: string; source_reference: string; direction: string; purpose: string; amount_minor: number;
  sender_shortcode: string; recipient_shortcode: string; status: "pending_review" | "approved_plan" | "rejected";
  requested_by: string; reviewed_by: string | null; review_reference: string | null;
};
type B2BProposal = { purpose: string; direction: string; amount_minor: number };

function DirectB2BRecords({ merchantId, applicationId, proposal }: { merchantId: string; applicationId: string; proposal: B2BProposal | null }) {
  const path = `/admin/merchant-network/tenants/${merchantId}/mpesa-profiles/${applicationId}/b2b-requests`;
  const { data: user } = useMeQuery();
  const [records, setRecords] = useState<B2BRecord[]>([]);
  const [source, setSource] = useState("");
  const [retryKey, setRetryKey] = useState("");
  const [reviewId, setReviewId] = useState("");
  const [evidence, setEvidence] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const proposalKey = proposal ? JSON.stringify(proposal) : "";
  useEffect(() => { setSource(""); setRetryKey(""); }, [proposalKey]);
  useEffect(() => {
    const controller = new AbortController();
    request<B2BRecord[]>(path, { signal: controller.signal }).then(data => {
      if (!controller.signal.aborted) setRecords(data);
    }).catch(err => { if (!controller.signal.aborted) setError(err instanceof Error ? err.message : "Unable to load requests"); });
    return () => controller.abort();
  }, [path]);
  async function save(e: FormEvent) {
    e.preventDefault();
    if (!proposal || busy) return;
    if (!/^[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,99}$/.test(source.trim())) { setError("Enter a valid commission statement or funding authorization reference."); return; }
    const key = retryKey || crypto.randomUUID();
    setRetryKey(key); setBusy(true); setError(""); setMessage("");
    try {
      const saved = await request<B2BRecord>(path, { method: "POST", body: JSON.stringify({
        ...proposal, source_reference: source.trim(), idempotency_key: key,
      }) });
      setRecords(prev => [saved, ...prev.filter(r => r.id !== saved.id)].slice(0, 100));
      setSource(""); setRetryKey(""); setMessage("B2B request recorded for independent review. No funds moved.");
    } catch (err) { setError(err instanceof Error ? err.message : "Unable to record request"); }
    finally { setBusy(false); }
  }
  async function review(approve: boolean) {
    if (!reviewId || !evidence || busy) return;
    setBusy(true); setError(""); setMessage("");
    try {
      const saved = await request<B2BRecord>(path + "/" + reviewId + "/review", {
        method: "POST", body: JSON.stringify({ approve, evidence_reference: evidence.trim() }),
      });
      setRecords(prev => prev.map(r => r.id === saved.id ? saved : r));
      setReviewId(""); setEvidence("");
      setMessage(approve ? "Plan independently approved. Financial execution remains disabled." : "Request rejected; the reference remains reserved.");
    } catch (err) { setError(err instanceof Error ? err.message : "Unable to review request"); }
    finally { setBusy(false); }
  }
  return <div className="space-y-4 border-t pt-4">
    <h3 className="font-semibold">B2B request register</h3>
    <p className="text-sm text-muted-foreground">Record the proposed commission or funding request and its business reference for an independent administrator to review. This register does not verify commission owed, reserve funds or authorize payments.</p>
    {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
    {message && <p role="status" className="text-sm text-green-700">{message}</p>}
    {proposal ? <form onSubmit={save} className="space-y-2">
      <label className="block text-sm font-medium">Commission statement / funding authorization reference<Input required maxLength={100} value={source} disabled={busy} onChange={e => { setSource(e.target.value); setRetryKey(""); }}/></label>
      <Button disabled={busy || !source.trim()}>Record request for review</Button>
    </form> : <p className="text-sm text-muted-foreground">Preview a route with two distinct configured shortcodes to record a request.</p>}
    <div className="overflow-x-auto"><table className="w-full text-sm"><thead><tr className="border-b text-left"><th className="p-2">Business reference</th><th className="p-2">Purpose / route</th><th className="p-2">Amount</th><th className="p-2">Status</th><th className="p-2">Review</th></tr></thead><tbody>
      {records.map(row => <tr key={row.id} className="border-b">
        <td className="p-2 font-medium">{row.source_reference}</td><td className="p-2">{row.purpose.replaceAll("_", " ")}<p className="text-xs text-muted-foreground">{row.sender_shortcode} → {row.recipient_shortcode}</p></td>
        <td className="p-2 tabular-nums">M{(row.amount_minor / 100).toFixed(2)}</td><td className="p-2 capitalize">{row.status.replaceAll("_", " ")}</td>
        <td className="p-2">{row.status === "pending_review" && <Button type="button" size="sm" variant="secondary" disabled={busy || user?.id === row.requested_by} onClick={() => { setReviewId(row.id); setEvidence(""); }}>{user?.id === row.requested_by ? "Independent reviewer needed" : "Review plan"}</Button>}</td>
      </tr>)}
      {!records.length && <tr><td colSpan={5} className="p-3 text-muted-foreground">No B2B requests recorded for this application.</td></tr>}
    </tbody></table></div>
    {reviewId && <div className="space-y-3 rounded-xl border p-3">
      <label className="block text-sm font-medium">Review evidence reference<Input maxLength={100} disabled={busy} value={evidence} onChange={e => setEvidence(e.target.value)}/></label>
      <div className="flex flex-wrap gap-2">
        <Button type="button" disabled={busy || !evidence.trim()} onClick={() => void review(true)}>Approve plan only</Button>
        <Button type="button" variant="secondary" disabled={busy || !evidence.trim()} onClick={() => void review(false)}>Reject request</Button>
        <Button type="button" variant="secondary" disabled={busy} onClick={() => { setReviewId(""); setEvidence(""); }}>Cancel review</Button>
      </div>
    </div>}
  </div>;
}

function DirectB2BPreview({ merchantId, applicationId }: { merchantId: string; applicationId: string }) {
  const [purpose, setPurpose] = useState<"commission_payment" | "funding_transfer">("commission_payment");
  const [direction, setDirection] = useState<"company_to_master" | "master_to_company">("company_to_master");
  const [amount, setAmount] = useState("");
  const [result, setResult] = useState<B2BPreview | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function preview(e: FormEvent) {
    e.preventDefault(); setError(""); setResult(null);
    const match = /^(\d{1,10})(?:\.(\d{1,2}))?$/.exec(amount.trim());
    const minor = match ? Number(match[1]) * 100 + Number((match[2] ?? "").padEnd(2, "0")) : 0;
    if (!Number.isSafeInteger(minor) || minor < 1 || minor > 100_000_000_000) {
      setError("Enter a positive LSL amount with at most two decimal places."); return;
    }
    setBusy(true);
    try {
      setResult(await request<B2BPreview>(`/admin/merchant-network/tenants/${merchantId}/mpesa-profiles/${applicationId}/b2b-preview`, {
        method: "POST", body: JSON.stringify({ purpose, direction, amount_minor: minor }),
      }));
    } catch (err) { setError(err instanceof Error ? err.message : "Unable to preview B2B transfer"); }
    finally { setBusy(false); }
  }
  return <Card>
    <CardHeader><CardTitle>Direct B2B merchant communication</CardTitle></CardHeader>
    <CardContent className="space-y-4">
      <p className="text-sm text-muted-foreground">Preview a proposed direct transfer using the sending merchant's own credentials. No shared custody, wallet check, fee approval, provider call or movement of funds.</p>
      <form onSubmit={preview}>
        <fieldset disabled={busy} className="space-y-3">
          <div className="grid gap-3 md:grid-cols-3">
            <label className="text-sm font-medium">Transfer purpose<select className={selectClass} value={purpose} onChange={e => { const next = e.target.value as typeof purpose; setPurpose(next); if (next === "commission_payment") setDirection("company_to_master"); setResult(null); }}>
              <option value="commission_payment">Commission payment (company to Ithute)</option><option value="funding_transfer">Funding transfer</option>
            </select></label>
            <label className="text-sm font-medium">Transfer direction<select className={selectClass} value={direction} disabled={purpose === "commission_payment"} onChange={e => { setDirection(e.target.value as typeof direction); setResult(null); }}>
              <option value="company_to_master">Company → Ithute</option><option value="master_to_company">Ithute → company</option>
            </select></label>
            <label className="text-sm font-medium">Proposed amount (LSL)<Input required inputMode="decimal" value={amount} onChange={e => { setAmount(e.target.value); setResult(null); }}/></label>
          </div>
          <Button variant="secondary" disabled={busy || !amount}>{busy ? "Checking…" : "Preview direct B2B route"}</Button>
        </fieldset>
      </form>
      {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
      {result && <div className="space-y-3 rounded-xl border p-4">
        <div className="grid gap-3 md:grid-cols-2">
          {[["Sender", result.sender], ["Recipient", result.recipient]].map(([label, raw]) => {
            const party = raw as PreviewParty;
            return <div key={String(label)} className="rounded-xl border p-3"><p className="text-xs text-muted-foreground">{String(label)}</p><p className="font-semibold">{party.merchant_name}</p><p className="text-sm">Shortcode: {party.shortcode ?? "Not available"}</p></div>;
          })}
        </div>
        <p className="text-sm">Proposed recipient amount: <strong>M{(result.planned_recipient_amount_minor / 100).toFixed(2)}</strong> ({result.environment})</p>
        <p className="text-sm">{result.configuration_checks_passed ? "Local configuration checks passed." : "Configuration requirements outstanding:"}</p>
        {result.configuration_blockers.length > 0 && <ul className="list-disc space-y-1 pl-5 text-sm">{result.configuration_blockers.map(blocker => <li key={blocker}>{BLOCKERS[blocker] ?? blocker}</li>)}</ul>}
        <p className="rounded-lg border border-amber-300 p-3 text-sm">Financial execution disabled. {result.dispatch_blocker}. Proposed amount is not evidence of a verified payable or available funds.</p>
      </div>}
      <DirectB2BRecords merchantId={merchantId} applicationId={applicationId}
        proposal={result?.sender.shortcode && result.recipient.shortcode && result.sender.shortcode !== result.recipient.shortcode
          ? { purpose, direction, amount_minor: result.proposed_amount_minor } : null}/>
    </CardContent>
  </Card>;
}


type CommissionQuote = { principal_minor: number; commission_minor: number; agreement_version: number; provider_cost_payer: string };
type CommissionReport = {
  rows: { payment_id: string; gross_minor: number; posted_fee_minor: number | null; posted_fee_refund_minor: number; net_recorded_minor: number | null; issues: string[] }[];
  review_count: number; matched_gross_minor: number; matched_fee_minor: number; matched_refund_minor: number;
  matched_net_recorded_minor: number; scope_note: string;
  instruction_draft: { amount_minor: number; source_reference: string } | null;
};
const commissionMoney = (minor: number | null) => minor === null ? "Needs review" : "M " + (minor / 100).toFixed(2);

function CommissionPanel({ merchantId, applicationId }: { merchantId: string; applicationId: string }) {
  const path = `/admin/merchant-network/tenants/${merchantId}/mpesa-profiles/${applicationId}`;
  const [direction, setDirection] = useState("incoming");
  const [amount, setAmount] = useState("");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [quote, setQuote] = useState<CommissionQuote | null>(null);
  const [report, setReport] = useState<CommissionReport | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function estimate(event: FormEvent) {
    event.preventDefault(); setQuote(null); setError("");
    const match = /^(\d{1,10})(?:\.(\d{1,2}))?$/.exec(amount.trim());
    const minor = match ? Number(match[1]) * 100 + Number((match[2] || "").padEnd(2, "0")) : 0;
    if (minor < 1 || minor > 100_000_000_000) { setError("Enter a positive LSL amount with up to two decimals."); return; }
    setBusy(true);
    try {
      setQuote(await request<CommissionQuote>(path + "/commission-quote", {
        method: "POST", body: JSON.stringify({direction, amount_minor: minor}),
      }));
    } catch (err) { setError(err instanceof Error ? err.message : "Unable to estimate commission."); }
    finally { setBusy(false); }
  }

  async function reconcile(event: FormEvent) {
    event.preventDefault(); setReport(null); setError(""); setBusy(true);
    try {
      const params = new URLSearchParams({start_date: start, end_date: end});
      setReport(await request<CommissionReport>(path + "/commission-reconciliation?" + params.toString()));
    } catch (err) { setError(err instanceof Error ? err.message : "Unable to reconcile commissions."); }
    finally { setBusy(false); }
  }

  return <Card><CardHeader><CardTitle>Direct M-PESA commissions</CardTitle></CardHeader><CardContent className="space-y-5">
    <p className="text-sm text-muted-foreground">Read-only commercial estimates and local collection fee records. Provider charges, outstanding payables and wallet balances are not verified. No payment is initiated.</p>
    {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
    <form className="space-y-3" onSubmit={estimate}>
      <h3 className="font-medium">Estimate commission using approved agreement</h3>
      <label className="block text-sm">Transaction type<select disabled={busy} className={selectClass} value={direction} onChange={e => {setDirection(e.target.value); setQuote(null);}}>
        <option value="incoming">C2B collection</option><option value="outgoing">B2C disbursement</option>
      </select></label>
      <label className="block text-sm">Principal (LSL)<Input disabled={busy} value={amount} inputMode="decimal" required onChange={e => {setAmount(e.target.value); setQuote(null);}} /></label>
      <Button type="submit" disabled={busy}>Calculate estimate</Button>
    </form>
    {quote && <div className="rounded-xl border p-3 space-y-1 text-sm">
      <p>Principal: {commissionMoney(quote.principal_minor)}</p>
      <p className="font-medium">Estimated IthutePay commission: {commissionMoney(quote.commission_minor)}</p>
      <p>Agreement version {quote.agreement_version}. Provider cost payer: {quote.provider_cost_payer}. Actual provider cost unknown.</p>
    </div>}
    <form className="space-y-3 border-t pt-4" onSubmit={reconcile}>
      <h3 className="font-medium">Reconcile posted direct C2B collection fees</h3>
      <p className="text-sm text-muted-foreground">Up to 31 days and 500 confirmed collections; dates use Maseru time. Current reversal records are included, even if recorded later.</p>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="text-sm">From<Input disabled={busy} type="date" required value={start} onChange={e => {setStart(e.target.value); setReport(null);}} /></label>
        <label className="text-sm">Through<Input disabled={busy} type="date" required value={end} onChange={e => {setEnd(e.target.value); setReport(null);}} /></label>
      </div>
      <Button type="submit" disabled={busy}>Reconcile local journals</Button>
    </form>
    {report && <div className="space-y-3 text-sm">
      <p>{report.scope_note}</p>
      <dl className="grid gap-2 sm:grid-cols-2 rounded-xl border p-3">
        <div><dt>Matched principal</dt><dd>{commissionMoney(report.matched_gross_minor)}</dd></div>
        <div><dt>Posted commissions</dt><dd>{commissionMoney(report.matched_fee_minor)}</dd></div>
        <div><dt>Posted fee refunds</dt><dd>{commissionMoney(report.matched_refund_minor)}</dd></div>
        <div><dt>Net matched accrual</dt><dd className="font-medium">{commissionMoney(report.matched_net_recorded_minor)}</dd></div>
      </dl>
      <p>{report.rows.length} collections; {report.review_count} need review. Totals exclude flagged records.</p>
      {report.rows.length > 0 && <div className="overflow-x-auto"><table className="w-full text-left text-sm"><thead><tr><th>Payment</th><th>Principal</th><th>Net recorded</th><th>Review</th></tr></thead><tbody>
        {report.rows.map((r, i) => <tr key={r.payment_id + ":" + i} className="border-t"><td className="py-2 pr-3">{r.payment_id}</td><td className="pr-3">{commissionMoney(r.gross_minor)}</td><td className="pr-3">{commissionMoney(r.net_recorded_minor)}</td><td>{r.issues.length ? r.issues.join(", ").replace(/_/g, " ") : "Local journal matched"}</td></tr>)}
      </tbody></table></div>}
      {report.instruction_draft && <div className="rounded-xl border border-amber-300 p-3 space-y-1"><p className="font-medium">Company-to-Ithute commission instruction draft (unverified)</p>
        <p>{commissionMoney(report.instruction_draft.amount_minor)}</p><p className="break-all">Reference: {report.instruction_draft.source_reference}</p>
        <p>Not a payable or transfer authorization. Confirm external payments, non-overlapping period and remaining balance before independently requesting B2B review.</p>
      </div>}
    </div>}
  </CardContent></Card>;
}


type B2CPreview = {
  sender_shortcode: string | null; sender_credential_scope: string;
  principal_minor: number; planned_borrower_amount_minor: number;
  estimated_commission_minor: number | null; agreement_version: number | null;
  configuration_checks_passed: boolean; configuration_blockers: string[];
};
type B2CPlan = {
  id: string; source_reference: string; beneficiary_reference: string; sender_shortcode: string;
  amount_minor: number; status: string; requested_by: string; request_snapshot: B2CPreview;
};
function DirectDisbursementPanel({merchantId, applicationId}: {merchantId: string; applicationId: string}) {
  const path = `/admin/merchant-network/tenants/${merchantId}/mpesa-profiles/${applicationId}/disbursement-`;
  const {data: user} = useMeQuery();
  const [amount, setAmount] = useState("");
  const [source, setSource] = useState("");
  const [beneficiary, setBeneficiary] = useState("");
  const [preview, setPreview] = useState<B2CPreview | null>(null);
  const [records, setRecords] = useState<B2CPlan[]>([]);
  const [key, setKey] = useState("");
  const [reviewId, setReviewId] = useState("");
  const [evidence, setEvidence] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    request<B2CPlan[]>(path+"plans", {signal:controller.signal}).then(data => {
      if (!controller.signal.aborted) setRecords(data);
    }).catch(err => {if (!controller.signal.aborted) setError(err instanceof Error ? err.message : "Unable to load plans");});
    return () => controller.abort();
  }, [path]);
  function invalidate() { setPreview(null); setKey(""); setMessage(""); }
  async function submit(save: boolean) {
    if (busy) return;
    const match = /^(\d{1,10})(?:\.(\d{1,2}))?$/.exec(amount.trim());
    const minor = match ? Number(match[1])*100 + Number((match[2] || "").padEnd(2,"0")) : 0;
    const validReference = /^[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,99}$/;
    if (minor < 1 || minor > 100_000_000_000 || !validReference.test(source.trim()) || !validReference.test(beneficiary.trim())) {
      setError("Enter an LSL amount and valid opaque disbursement and beneficiary references."); return;
    }
    setBusy(true); setError(""); setMessage("");
    const payload = {amount_minor:minor, source_reference:source.trim(), beneficiary_reference:beneficiary.trim()};
    try {
      if (save) {
        const retry = key || crypto.randomUUID(); setKey(retry);
        const row = await request<B2CPlan>(path+"plans", {method:"POST",body:JSON.stringify({...payload,idempotency_key:retry})});
        setRecords(prev => [row,...prev.filter(r => r.id !== row.id)].slice(0,100));
        setMessage("Plan recorded for independent review. No payout was created.");
        setPreview(null); setKey(""); setSource(""); setBeneficiary(""); setAmount("");
      } else {
        setPreview(null);
        setPreview(await request<B2CPreview>(path+"preview", {method:"POST",body:JSON.stringify(payload)}));
      }
    } catch(err) {setError(err instanceof Error ? err.message : "Unable to process plan");}
    finally {setBusy(false);}
  }
  async function review(approve: boolean) {
    if (busy || !reviewId || !evidence.trim()) return;
    setBusy(true); setError(""); setMessage("");
    try {
      const row = await request<B2CPlan>(path+"plans/"+reviewId+"/review", {method:"POST",body:JSON.stringify({approve,evidence_reference:evidence.trim()})});
      setRecords(prev => prev.map(r => r.id === row.id ? row : r));
      setReviewId(""); setEvidence("");
      setMessage(approve ? "Plan approved only; funding and borrower verification still required." : "Plan rejected; reference remains reserved.");
    } catch(err) {setError(err instanceof Error ? err.message : "Unable to review plan");}
    finally {setBusy(false);}
  }
  return <Card><CardHeader><CardTitle>Direct B2C loan disbursement plans</CardTitle></CardHeader><CardContent className="space-y-4">
    <p className="text-sm text-muted-foreground">Company wallet to borrower, using company credentials. Planning only: no wallet check, beneficiary verification, provider requests, journal posting or transfer.</p>
    {error && <p role="alert" className="text-sm text-red-700">{error}</p>}{message && <p role="status" className="text-sm">{message}</p>}
    <form className="space-y-3" onSubmit={e => {e.preventDefault(); void submit(false);}}>
      <fieldset disabled={busy} className="space-y-3">
        <label className="block text-sm">Unique loan disbursement reference<Input required maxLength={100} value={source} onChange={e => {setSource(e.target.value); invalidate();}}/></label>
        <label className="block text-sm">Opaque beneficiary reference (not a phone number or name)<Input required maxLength={100} value={beneficiary} onChange={e => {setBeneficiary(e.target.value); invalidate();}}/></label>
        <label className="block text-sm">Loan principal (LSL)<Input required inputMode="decimal" value={amount} onChange={e => {setAmount(e.target.value); invalidate();}}/></label>
        <Button type="submit" variant="secondary" disabled={busy}>Preview company disbursement</Button>
      </fieldset>
    </form>
    {preview && <div className="space-y-2 rounded-xl border p-3 text-sm">
      <p>Company funding shortcode: {preview.sender_shortcode || "Not configured"}</p>
      <p>Proposed borrower principal: <strong>{commissionMoney(preview.planned_borrower_amount_minor)}</strong></p>
      <p>Separate estimated Ithute commission: {commissionMoney(preview.estimated_commission_minor)} (agreement version {preview.agreement_version ?? "unavailable"})</p>
      <p>Provider charges and available wallet funds unknown. No principal passes through Ithute.</p>
      <p>{preview.configuration_checks_passed ? "Local configuration checks passed." : "Configuration checks outstanding:"}</p>
      {preview.configuration_blockers.map(b => <p key={b} className="text-xs">{b.replaceAll("_"," ")}</p>)}
      {preview.configuration_checks_passed && <Button type="button" disabled={busy} onClick={() => void submit(true)}>Record non-executing plan</Button>}
    </div>}
    <h3 className="font-medium">Disbursement register</h3>
    <div className="overflow-x-auto"><table className="w-full text-sm text-left"><thead><tr><th>Reference</th><th>Principal</th><th>Commission estimate</th><th>Status</th><th>Review</th></tr></thead><tbody>
      {records.map(row => <tr key={row.id} className="border-t"><td className="py-2 pr-2">{row.source_reference}</td><td>{commissionMoney(row.amount_minor)}</td><td>{commissionMoney(row.request_snapshot.estimated_commission_minor)}</td><td>{row.status.replaceAll("_"," ")}</td><td>{row.status==="pending_review" && <Button variant="secondary" size="sm" type="button" disabled={busy || user?.id===row.requested_by} onClick={() => {setReviewId(row.id);setEvidence("");}}>{user?.id===row.requested_by ? "Independent reviewer needed" : "Review plan"}</Button>}</td></tr>)}
      {!records.length && <tr><td colSpan={5} className="py-3 text-muted-foreground">No disbursement plans recorded.</td></tr>}
    </tbody></table></div>
    {reviewId && <div className="rounded-xl border p-3 space-y-2">
      <p className="text-sm">Review the selected plan only. Financial execution remains disabled.</p>
      <label className="block text-sm">Review evidence reference<Input disabled={busy} maxLength={100} value={evidence} onChange={e => setEvidence(e.target.value)}/></label>
      <div className="flex flex-wrap gap-2"><Button disabled={busy || !evidence.trim()} onClick={() => void review(true)}>Approve plan only</Button><Button variant="secondary" disabled={busy || !evidence.trim()} onClick={() => void review(false)}>Reject</Button><Button variant="secondary" disabled={busy} onClick={() => setReviewId("")}>Cancel</Button></div>
    </div>}
  </CardContent></Card>;
}


type CompanyMonitor = {
  transaction_count: number; locally_matched_count: number; manual_review_count: number;
  local_matched_gross: Record<string,string>; scope_note: string;
  wallet_accounts: {shortcode:string; ownership_status:string; enabled:boolean; provider_balance:null}[];
  commission: {matched_accrual_minor:number; matched_refund_minor:number; net_recorded_minor:number; review_count:number; outstanding_payable_minor:null};
  rows: {transaction_id:string; resource_public_id:string|null; resource_type:string; local_status:string; amount:string; currency:string; local_statement_matched:boolean; findings:string[]; recommended_action:string}[];
};
function CompanyReconciliationMonitor({merchantId,applicationId}:{merchantId:string;applicationId:string}) {
  const path = `/admin/merchant-network/tenants/${merchantId}/mpesa-profiles/${applicationId}/reconciliation-monitor`;
  const [start,setStart]=useState("");
  const [end,setEnd]=useState("");
  const [report,setReport]=useState<CompanyMonitor|null>(null);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [exceptions,setExceptions]=useState(true);
  async function loadReport(event:FormEvent) {
    event.preventDefault();setBusy(true);setError("");setReport(null);
    try {
      setReport(await request<CompanyMonitor>(path+"?"+new URLSearchParams({start_date:start,end_date:end})));
    } catch(err) {setError(err instanceof Error?err.message:"Unable to load reconciliation report");}
    finally {setBusy(false);}
  }
  return <Card><CardHeader><CardTitle>Company reconciliation and recovery monitor</CardTitle></CardHeader><CardContent className="space-y-4">
    <p className="text-sm text-muted-foreground">Assess recorded C2B, B2C and B2B transactions and local statements. Existing transactions may include legacy routes; this is not an external wallet statement or provider attestation. No automatic retry or posting.</p>
    <form className="space-y-3" onSubmit={loadReport}>
      <div className="grid sm:grid-cols-2 gap-3">
        <label className="text-sm">From (Maseru time)<Input type="date" required disabled={busy} value={start} onChange={e=>{setStart(e.target.value);setReport(null);}}/></label>
        <label className="text-sm">Through<Input type="date" required disabled={busy} value={end} onChange={e=>{setEnd(e.target.value);setReport(null);}}/></label>
      </div>
      <Button type="submit" disabled={busy}>Assess recorded reconciliation</Button>
    </form>
    {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
    {report && <div className="space-y-4 text-sm">
      <p>{report.scope_note}</p>
      <div className="grid gap-3 sm:grid-cols-3">
        {[["Transactions",report.transaction_count],["Local matches only",report.locally_matched_count],["Review needed",report.manual_review_count]].map(([label,value])=><div key={label} className="rounded-xl border p-3"><p className="text-muted-foreground">{label}</p><p className="text-xl font-semibold">{value}</p></div>)}
      </div>
      <div className="rounded-xl border p-3 space-y-1"><p className="font-medium">Gross transaction amounts with matching local statements</p>
        <p>C2B: M {report.local_matched_gross.payment_intent}</p><p>B2C: M {report.local_matched_gross.payout}</p><p>B2B: M {report.local_matched_gross.transfer}</p><p className="text-muted-foreground">Not net settlement amounts or externally verified funds.</p>
      </div>
      <div className="rounded-xl border p-3 space-y-1"><p className="font-medium">Company wallet records</p>
        {report.wallet_accounts.map(a=><p key={a.shortcode}>Shortcode {a.shortcode} — {a.ownership_status}, {a.enabled?"enabled":"disabled"}</p>)}
        {!report.wallet_accounts.length && <p>No configured wallet records.</p>}
        <p className="text-amber-700">Wallet balance: not verified. Provider statement required.</p>
      </div>
      <div className="rounded-xl border p-3 space-y-1"><p className="font-medium">Direct C2B commission records</p>
        <p>Matched accrual: {commissionMoney(report.commission.matched_accrual_minor)}</p><p>Fee refunds: {commissionMoney(report.commission.matched_refund_minor)}</p>
        <p>Net recorded accrual: {commissionMoney(report.commission.net_recorded_minor)}</p><p>{report.commission.review_count} fee journal exceptions. Outstanding payable: not verified.</p>
      </div>
      <div className="flex flex-wrap items-center gap-3"><h3 className="font-medium">Transaction review queue</h3>
        <Button variant={exceptions?"default":"secondary"} size="sm" type="button" onClick={()=>setExceptions(true)}>Exceptions</Button>
        <Button variant={!exceptions?"default":"secondary"} size="sm" type="button" onClick={()=>setExceptions(false)}>All records</Button>
      </div>
      <div className="overflow-x-auto"><table className="w-full text-left"><thead><tr><th>Transaction / type</th><th>Local status</th><th>Amount</th><th>Findings / recommended action</th></tr></thead><tbody>
        {report.rows.filter(r=>!exceptions||!r.local_statement_matched).map(r=><tr className="border-t" key={r.transaction_id}>
          <td className="py-2 pr-3 break-all">{r.resource_public_id||r.transaction_id}<p className="text-xs text-muted-foreground">{r.resource_type.replaceAll("_"," ")}</p></td>
          <td className="pr-3">{r.local_status}</td><td className="pr-3">{r.currency} {r.amount}</td>
          <td>{r.local_statement_matched?"Local statement matched (unverified)":r.findings.join(", ").replaceAll("_"," ")}<p className="text-xs text-muted-foreground">{r.recommended_action.replaceAll("_"," ")}</p></td>
        </tr>)}
        {report.rows.filter(r=>!exceptions||!r.local_statement_matched).length===0 && <tr><td colSpan={4} className="py-3 text-muted-foreground">No records in this view.</td></tr>}
      </tbody></table></div>
    </div>}
  </CardContent></Card>;
}

export default function CompanyMpesaProfilesPage() {
  const { data: user, isLoading: userLoading } = useMeQuery();
  const allowed = user?.role === "platform_super_admin" || user?.role === "platform_admin";
  const merchants = useAdminMerchantsQuery(undefined, { skip: !allowed });
  const applications = useAdminApplicationsQuery(undefined, { skip: !allowed });
  const [tenants, setTenants] = useState<Tenant[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState("");
  const [merchantId, setMerchantId] = useState("");
  const [environment, setEnvironment] = useState<"sandbox" | "production">("sandbox");
  const [applicationId, setApplicationId] = useState("");
  const [workspace, setWorkspace] = useState<"operations"|"readiness">("operations");
  useEffect(() => {
    if (!allowed) return;
    const controller = new AbortController();
    request<Tenant[]>("/admin/merchant-network/tenants", { signal: controller.signal }).then(data => {
      if (!controller.signal.aborted) { setTenants(data); setLoaded(true); }
    }).catch(err => { if (!controller.signal.aborted) setError(err instanceof Error ? err.message : "Unable to load companies"); });
    return () => controller.abort();
  }, [allowed]);
  const eligible = tenants.filter(t => t.custody_mode === "own_shortcode" && ["pending", "approved"].includes(t.status));
  const companies = (merchants.data ?? []).filter(m => eligible.some(t => t.tenant_merchant_id === m.id) && m.status === "active");
  const apps = (applications.data ?? []).filter(a => a.merchant_id === merchantId && a.environment === (environment === "sandbox" ? "test" : "live") && a.status === "active");
  if (userLoading) return <p role="status">Loading access…</p>;
  if (!allowed) return <PageHeader title="Company M-PESA profiles" description="Restricted to platform administrators."/>;
  return <div className="paybridge-page space-y-5">
    <PageHeader title="Company M-PESA profiles" description="Separate Vodacom credentials and requested capabilities for each company. Ithute master configuration remains separate." actions={<Button asChild variant="secondary"><Link href="/dashboard/merchant-network">Merchant network</Link></Button>}/>
    <Card><CardHeader><CardTitle>Select company and environment</CardTitle></CardHeader>
      <CardContent className="space-y-4">
        <div className="rounded-xl border border-amber-300 p-3 text-sm">Draft configuration only. No provider calls, payment activation or money movement.</div>
        {(error || merchants.isError || applications.isError) && <p role="alert" className="text-sm text-red-700">{error || "Unable to load company applications."}</p>}
        <label className="block text-sm font-medium">Company<select className={selectClass} value={merchantId} onChange={e => { setMerchantId(e.target.value); setApplicationId(""); }}>
          <option value="">Select an enrolled company</option>{companies.map(m => <option key={m.id} value={m.id}>{m.name}</option>)}
        </select></label>
        {loaded && !companies.length && <p className="text-sm text-muted-foreground">Enroll an own-shortcode company in Merchant network first.</p>}
        <div aria-label="Provider environment" className="flex flex-wrap gap-2">
          {(["sandbox", "production"] as const).map(env => <Button key={env} type="button" variant={environment === env ? "default" : "secondary"} aria-pressed={environment === env} onClick={() => { setEnvironment(env); setApplicationId(""); }}>{env === "sandbox" ? "Sandbox" : "Production"}</Button>)}
        </div>
        <label className="block text-sm font-medium">Company application<select className={selectClass} value={applicationId} disabled={!merchantId} onChange={e => setApplicationId(e.target.value)}>
          <option value="">Select application</option>{apps.map(app => <option key={app.id} value={app.id}>{app.name}</option>)}
        </select></label>
        {merchantId && !apps.length && !applications.isFetching && <p className="text-sm text-muted-foreground">No active application for this environment. Create the corresponding company application first.</p>}
      </CardContent>
    </Card>
    {merchantId && apps.some(app => app.id === applicationId) && <>
      <div role="tablist" aria-label="Company M-PESA workspace" className="flex flex-wrap gap-2">
        <Button role="tab" type="button" aria-selected={workspace==="operations"} variant={workspace==="operations"?"default":"secondary"} onClick={()=>setWorkspace("operations")}>Configuration and operations</Button>
        <Button role="tab" type="button" aria-selected={workspace==="readiness"} variant={workspace==="readiness"?"default":"secondary"} onClick={()=>setWorkspace("readiness")}>Provider readiness</Button>
      </div>
      {workspace==="readiness"?<MpesaReadinessPanel key={merchantId+":"+applicationId} merchantId={merchantId} applicationId={applicationId} environment={environment}
        path={`/admin/merchant-network/tenants/${encodeURIComponent(merchantId)}/mpesa-profiles/${encodeURIComponent(applicationId)}/authorization-readiness`}/>:<><ProfileEditor key={merchantId + ":" + applicationId} merchantId={merchantId} applicationId={applicationId}/><DirectB2BPreview key={"b2b:" + merchantId + ":" + applicationId} merchantId={merchantId} applicationId={applicationId}/><CommissionPanel key={"commission:" + merchantId + ":" + applicationId} merchantId={merchantId} applicationId={applicationId}/><DirectDisbursementPanel key={"disbursement:" + merchantId + ":" + applicationId} merchantId={merchantId} applicationId={applicationId}/><CompanyReconciliationMonitor key={"reconciliation:" + merchantId + ":" + applicationId} merchantId={merchantId} applicationId={applicationId}/>{environment === "sandbox" && <CollectionScheduleMonitor key={"collections:" + merchantId + ":" + applicationId} path={`/admin/merchant-network/tenants/${encodeURIComponent(merchantId)}/mpesa-profiles/${encodeURIComponent(applicationId)}/collection-schedule`}/>}</>}
    </>}
  </div>;
}
