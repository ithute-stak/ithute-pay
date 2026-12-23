"use client";

import Link from "next/link";
import TenantCollectionMonitor from "@/components/business/mpesa-collection-monitor";
import TenantCredentials from "@/components/business/tenant-credentials";
import TenantReports from "@/components/business/tenant-reports";
import IVeriDrafts from "@/components/business/iveri-drafts";
import IVeriSettlementCases from "@/components/business/iveri-settlement-cases";
import CommissionReport from "@/components/business/iveri-commission-report";
import ReviewedStatements from "@/components/business/iveri-reviewed-statements";
import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { Building2, CreditCard, FileText, RefreshCw, ShieldCheck } from "lucide-react";

type Tenant = {
  merchant_id: string; merchant_name: string; role: string; custody_mode: string;
};
type Overview = {
  merchant: { id: string; name: string; slug: string };
  contract: { status: string; kyc_status: string; custody_mode: string };
  shortcodes: Array<{
    id: string; provider: string; environment: string; shortcode: string;
    ownership_status: string; enabled: boolean;
  }>;
  agreement: null | {
    version: number; currency: string; inbound_fixed_fee: string;
    inbound_percentage_fee: string; outbound_fixed_fee: string;
    outbound_percentage_fee: string; provider_cost_payer: string;
  };
  payments_enabled_by_tenant_portal: boolean;
};

const API = process.env.NEXT_PUBLIC_API_BASE ?? "/api/v1";

function csrfHeaders(): Record<string, string> {
  if (typeof document === "undefined") return {};
  const raw = document.cookie.split(";").map((p) => p.trim()).find((p) => p.startsWith("ipb_csrf="));
  return raw ? { "X-CSRF-Token": decodeURIComponent(raw.slice("ipb_csrf=".length)) } : {};
}


async function read<T>(path: string): Promise<T> {
  const response = await fetch(`${API}${path}`, { credentials: "include", cache: "no-store" });
  if (response.status === 401) throw new Error("Please sign in to iPay.");
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof payload.detail === "string" ? payload.detail : "Unable to load merchant data");
  return payload as T;
}

export default function TenantPortalPage() {
  const [tenants, setTenants] = useState<Tenant[]>([]);
  const [merchantId, setMerchantId] = useState("");
  // A stable selection ref prevents the initial load effect from rerunning
  // whenever a user switches merchants (and racing with the selected tenant).
  const selectedMerchantId = useRef("");
  const [overview, setOverview] = useState<Overview | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [shortcode, setShortcode] = useState("");
  const [environment, setEnvironment] = useState<"sandbox" | "production">("production");
  const [submitting, setSubmitting] = useState(false);
  const [notice, setNotice] = useState("");
  const [applications, setApplications] = useState<Array<{id: string; name: string; environment: string; status: string}>>([]);
  const [appName, setAppName] = useState("");
  const [appEnvironment, setAppEnvironment] = useState<"test" | "live">("test");
  const [appBusy, setAppBusy] = useState(false);

  async function refreshApplications(id: string) {
    const rows = await read<Array<{id: string; name: string; environment: string; status: string}>>(
      `/tenant-portal/merchants/${encodeURIComponent(id)}/applications`);
    if (selectedMerchantId.current === id) setApplications(rows);
  }

  async function createApplication(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!merchantId || appName.trim().length < 2) return;
    setAppBusy(true); setError(""); setNotice("");
    try {
      const response = await fetch(`${API}/tenant-portal/merchants/${encodeURIComponent(merchantId)}/applications`, {
        method: "POST", credentials: "include",
        headers: { "Content-Type": "application/json", ...csrfHeaders() },
        body: JSON.stringify({ name: appName.trim(), environment: appEnvironment }),
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(typeof payload.detail === "string" ? payload.detail : "Unable to register POS.");
      setAppName("");
      setNotice("Application registered as inactive. Payment credentials are not issued.");
      await refreshApplications(merchantId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to register POS.");
    } finally { setAppBusy(false); }
  }

  async function disableApplication(applicationId: string) {
    if (!merchantId) return;
    setAppBusy(true); setError(""); setNotice("");
    try {
      const response = await fetch(`${API}/tenant-portal/merchants/${encodeURIComponent(merchantId)}/applications/${encodeURIComponent(applicationId)}/disable`, {
        method: "POST", credentials: "include",
        headers: csrfHeaders(),
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(typeof payload.detail === "string" ? payload.detail : "Unable to disable POS.");
      setNotice("Application disabled and active credentials revoked.");
      await refreshApplications(merchantId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to disable POS.");
    } finally { setAppBusy(false); }
  }


  async function submitShortcode(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!merchantId || !/^[0-9]{4,12}$/.test(shortcode)) {
      setError("Shortcode must contain 4 to 12 digits.");
      return;
    }
    setSubmitting(true); setError(""); setNotice("");
    try {
      const response = await fetch(`${API}/tenant-portal/merchants/${encodeURIComponent(merchantId)}/shortcode-requests`, {
        method: "POST", credentials: "include",
        headers: { "Content-Type": "application/json", ...csrfHeaders() },
        body: JSON.stringify({ provider: "mpesa", environment, shortcode }),
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(typeof payload.detail === "string" ? payload.detail : "Could not submit shortcode.");
      setNotice("Shortcode request submitted for Ithute verification. Routing remains disabled.");
      setShortcode("");
      setOverview(await read<Overview>(`/tenant-portal/merchants/${encodeURIComponent(merchantId)}/overview`));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not submit shortcode.");
    } finally { setSubmitting(false); }
  }


  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const list = await read<Tenant[]>("/tenant-portal/merchants");
      setTenants(list);
      const previous = selectedMerchantId.current;
      const id = list.some((t) => t.merchant_id === previous) ? previous : list[0]?.merchant_id;
      selectedMerchantId.current = id ?? "";
      setMerchantId(id ?? "");
      const account = id ? await read<Overview>(`/tenant-portal/merchants/${encodeURIComponent(id)}/overview`) : null;
      if (selectedMerchantId.current !== (id ?? "")) return;
      setOverview(account);
      if (id) await refreshApplications(id); else setApplications([]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load merchant data");
      setOverview(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  async function selectTenant(id: string) {
    // Clear all previous tenant data *before* new merchant data loads.
    // In particular, never display previous tenant's role-bound controls.
    selectedMerchantId.current = id;
    setMerchantId(id);
    setOverview(null);
    setApplications([]);
    setError("");
    setLoading(true);
    try {
      const account = await read<Overview>(`/tenant-portal/merchants/${encodeURIComponent(id)}/overview`);
      if (selectedMerchantId.current !== id) return;
      setOverview(account);
      await refreshApplications(id);
    } catch (err) {
      if (selectedMerchantId.current === id) {
        setOverview(null);
        setError(err instanceof Error ? err.message : "Could not open merchant");
      }
    } finally {
      if (selectedMerchantId.current === id) setLoading(false);
    }
  }

  return <main className="min-h-screen bg-background p-4 text-foreground md:p-8">
    <div className="mx-auto max-w-6xl space-y-6">
      <header className="flex flex-col justify-between gap-4 rounded-2xl border border-border bg-card p-5 sm:flex-row sm:items-center">
        <div className="flex items-center gap-3">
          <img src="/brand/ipay-icon.svg" alt="iPay" className="h-12 w-12 rounded-xl bg-white p-1" />
          <div><h1 className="text-2xl font-bold">Business merchant portal</h1>
            <p className="text-sm text-muted-foreground">Your merchant identity, verified shortcode and agreed iPay rates.</p>
          </div>
        </div>
        <div className="flex gap-2"><Link className="rounded-xl border px-4 py-2 text-sm font-semibold" href="/dashboard">Platform dashboard</Link>
          <button className="rounded-xl border px-4 py-2 text-sm font-semibold" onClick={() => void load()}><RefreshCw className="mr-2 inline h-4 w-4" />Refresh</button></div>
      </header>
      <Link href="/business/qa" prefetch={false} className="block rounded-2xl border border-primary/30 bg-primary/5 p-5"><strong>Open iPay QA playground →</strong><p className="mt-1 text-sm">Use the dedicated iPay QA login to inspect synthetic records. No production merchant assignment is needed.</p></Link>
      {notice && <div role="status" className="rounded-xl border border-border bg-card p-4 text-sm">{notice}</div>}
      {error && <div role="alert" className="rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-800">{error} <Link className="underline" href="/login?view=business">Sign in</Link></div>}
      <div className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-950">Business owners and managers can request verification of their own shortcode. Only owners and developers can generate test keys. Secrets are shown once. Master-shortcode payment custody remains disabled.</div>
      <section className="rounded-2xl border border-border bg-card p-5">
        <label className="mb-2 block text-sm font-bold" htmlFor="tenant-selector">Your approved business</label>
        <select id="tenant-selector" className="h-11 w-full max-w-lg rounded-xl border border-border bg-background px-3 text-sm" value={merchantId} disabled={loading || !tenants.length} onChange={(event) => void selectTenant(event.target.value)}>
          {!tenants.length && <option value="">No approved business assignments</option>}
          {tenants.map((t) => <option key={t.merchant_id} value={t.merchant_id}>{t.merchant_name} · {t.role}</option>)}
        </select>
        {!loading && !tenants.length && <p className="mt-3 text-sm text-muted-foreground">An Ithute administrator must link your account to an approved business before you can access its records.</p>}
      </section>
      {overview && <div className="grid gap-5 md:grid-cols-2">
        <section className="rounded-2xl border border-border bg-card p-5">
          <h2 className="mb-3 flex items-center gap-2 text-lg font-bold"><Building2 className="h-5 w-5"/>Business account</h2>
          <p className="font-semibold">{overview.merchant.name}</p>
          <p className="text-sm text-muted-foreground">Merchant: {overview.merchant.slug}</p>
          <p className="mt-3 text-sm">Operating model: {overview.contract.custody_mode.replaceAll("_"," ")}</p>
          <p className="text-sm">Status: {overview.contract.status} · KYC: {overview.contract.kyc_status}</p>
        </section>
        <section className="rounded-2xl border border-border bg-card p-5">
          <h2 className="mb-3 flex items-center gap-2 text-lg font-bold"><ShieldCheck className="h-5 w-5"/>M-PESA shortcode</h2>
          {!overview.shortcodes.length && <p className="text-sm text-muted-foreground">No shortcode request has been submitted yet.</p>}
          {tenants.find((t) => t.merchant_id === merchantId && (t.role === "owner" || t.role === "manager")) && overview.contract.custody_mode === "own_shortcode" &&
            <form className="mb-4 flex flex-col gap-2" onSubmit={(event) => void submitShortcode(event)}>
              <label className="text-sm font-semibold" htmlFor="shortcode-input">Request shortcode verification</label>
              <input id="shortcode-input" value={shortcode} onChange={(event) => setShortcode(event.target.value)}
                inputMode="numeric" pattern="[0-9]{4,12}" minLength={4} maxLength={12} required
                placeholder="4–12 digit shortcode" className="h-11 rounded-xl border border-border bg-background px-3" />
              <label className="text-sm font-semibold" htmlFor="shortcode-environment">Environment</label>
              <select id="shortcode-environment" value={environment}
                onChange={(event) => setEnvironment(event.target.value as "sandbox" | "production")}
                className="h-11 rounded-xl border border-border bg-background px-3">
                <option value="production">Production</option><option value="sandbox">Sandbox</option>
              </select>
              <button type="submit" disabled={submitting} className="rounded-xl border border-border px-4 py-2 text-sm font-semibold disabled:opacity-50">
                {submitting ? "Submitting…" : "Submit for verification"}
              </button>
            </form>}
          {overview.shortcodes.map((s) => <div key={s.id} className="mb-2 rounded-xl border border-border p-3 text-sm">
            <p className="font-semibold">{s.shortcode} · {s.provider.toUpperCase()}</p>
            <p className="text-muted-foreground">{s.environment} · {s.ownership_status} · routing {s.enabled ? "enabled" : "disabled"}</p>
          </div>)}
        </section>
        <section className="rounded-2xl border border-border bg-card p-5 md:col-span-2">
          <h2 className="mb-3 flex items-center gap-2 text-lg font-bold"><FileText className="h-5 w-5"/>Agreed transaction fees</h2>
          {!overview.agreement ? <p className="text-sm text-muted-foreground">No approved commercial agreement yet.</p> : <div className="grid gap-3 sm:grid-cols-3">
            <div className="rounded-xl bg-muted/50 p-4"><p className="text-xs text-muted-foreground">Incoming payment fee</p><p className="mt-1 font-semibold">{overview.agreement.currency} {overview.agreement.inbound_fixed_fee} + {overview.agreement.inbound_percentage_fee}%</p></div>
            <div className="rounded-xl bg-muted/50 p-4"><p className="text-xs text-muted-foreground">Outgoing payment fee</p><p className="mt-1 font-semibold">{overview.agreement.currency} {overview.agreement.outbound_fixed_fee} + {overview.agreement.outbound_percentage_fee}%</p></div>
            <div className="rounded-xl bg-muted/50 p-4"><p className="text-xs text-muted-foreground">Agreement</p><p className="mt-1 font-semibold">Version {overview.agreement.version}</p><p className="text-xs">Provider charges: {overview.agreement.provider_cost_payer}</p></div>
          </div>}
        </section>
        <IVeriDrafts key={`iveri-${merchantId}`} merchantId={merchantId} />
        <IVeriSettlementCases key={`iveri-settlement-${merchantId}`} merchantId={merchantId} />
        {tenants.some(t=>t.merchant_id===merchantId&&["owner","manager","finance"].includes(t.role))&&overview.contract.custody_mode==="own_shortcode"&&<><CommissionReport key={`iveri-commissions-${merchantId}`} merchantId={merchantId} applications={applications}/><ReviewedStatements key={`iveri-reviewed-${merchantId}`} merchantId={merchantId} applications={applications}/><TenantCollectionMonitor key={`mpesa-collections-${merchantId}`} merchantId={merchantId} applications={applications}/></> }
        <TenantReports key={`report-${merchantId}`} merchantId={merchantId}
          role={tenants.find((t) => t.merchant_id === merchantId)?.role ?? "viewer"} />
        <section className="rounded-2xl border border-border bg-card p-5 md:col-span-2">
          <h2 className="mb-2 flex items-center gap-2 text-lg font-bold"><CreditCard className="h-5 w-5"/>Developer applications</h2>
          <p className="text-sm text-muted-foreground">Register a separate test application for each business. For LoanHub, select Test and ask an iPay administrator to link the application to your LoanHub company ID.</p>
          {tenants.some((t) => t.merchant_id === merchantId && ["owner", "manager", "developer"].includes(t.role)) && overview.contract.custody_mode === "own_shortcode" &&
            <form onSubmit={(event) => void createApplication(event)} className="mt-4 grid gap-3 sm:grid-cols-3">
              <label className="text-sm font-semibold">Application name
                <input className="mt-1 h-11 w-full rounded-xl border border-border bg-background px-3" required minLength={2} maxLength={120} value={appName} onChange={(event) => setAppName(event.target.value)} placeholder="LoanHub sandbox or Shop POS" />
              </label>
              <label className="text-sm font-semibold">Environment
                <select className="mt-1 h-11 w-full rounded-xl border border-border bg-background px-3" value={appEnvironment} onChange={(event) => setAppEnvironment(event.target.value as "test" | "live")}>
                  <option value="test">Test</option><option value="live">Live (inactive)</option>
                </select>
              </label>
              <button disabled={appBusy} className="self-end rounded-xl border border-border px-4 py-3 text-sm font-semibold disabled:opacity-50" type="submit">Register application</button>
            </form>}
          <div className="mt-4 space-y-2">{applications.map((app) =>
            <div key={app.id} className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-border p-3 text-sm">
              <div><p className="font-semibold">{app.name}</p><p className="text-muted-foreground">{app.environment} · {app.status}</p></div>
              {app.status === "active" && tenants.some((t) => t.merchant_id === merchantId && ["owner", "manager", "developer"].includes(t.role)) &&
                <button type="button" disabled={appBusy} onClick={() => void disableApplication(app.id)} className="rounded-xl border border-border px-3 py-2 disabled:opacity-50">Disable and revoke keys</button>}
            </div>
          )}</div>
          <TenantCredentials key={merchantId} merchantId={merchantId}
            role={tenants.find((t) => t.merchant_id === merchantId)?.role ?? "viewer"}
            applications={applications} />
          <Link className="mt-3 inline-block text-sm font-semibold underline" href="/documentation#lending">Read the lending integration guide</Link>
        </section>
      </div>}
    </div>
  </main>;
}
