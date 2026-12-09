"use client";

import { useEffect, useState } from "react";
import MpesaMandateWorkspace from "@/components/business/mpesa-mandate-workspace";
import MpesaReadinessPanel from "@/components/business/mpesa-readiness-panel";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardHeader, CardTitle, CardContent } from "@/components/ui/card";

type ScheduleRow = {
  mandate_id: string; loan_reference?: string; installment_reference?: string;
  due_on?: string; scheduled_on: string | null; estimated_minor: number;
  outcome: string; next_action: string; retry_authorized: false;
};
type ScheduleReport = {
  source: "offline_company_collection_schedule"; as_of: string; currency: "LSL";
  horizon_days: number; scanned_count: number; next_cursor: string | null;
  items: ScheduleRow[]; due_today_count: number; future_count: number; manual_reconciliation_count: number;
  scheduled_job_created: false; provider_certified: false; mandate_verified: false;
  balance_verified: false; retry_authorized: false; idempotency_reserved: false;
  dispatch_enabled: false; posting_enabled: false; execution_authorized: false;
};
type Application = { id: string; name: string; environment: string; status: string };
const API = process.env.NEXT_PUBLIC_API_BASE ?? "/api/v1";
const selectClass = "mt-1 h-11 w-full rounded-xl border border-border bg-background px-3 text-sm";
const money = (minor: number) => "M " + (minor / 100).toLocaleString("en-LS", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const safeDate = (value: unknown) => typeof value === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value);
const opaqueId = (value: unknown) => typeof value === "string" && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value);
const label: Record<string, string> = {
  due_today: "Due today", future_revalidation_required: "Upcoming — revalidation required",
  missed_due_date: "Missed due date", mandate_unavailable: "Mandate unavailable",
  snapshot_unavailable: "Current lender snapshot unavailable", nothing_due: "Nothing due",
  outside_horizon: "Outside selected period", reconcile_original: "Previous charge — reconcile first",
  existing_card_hold_review: "Existing card collection hold", duplicate_mandate_binding: "Duplicate mandate binding",
  duplicate_installment_binding: "Duplicate installment binding", mandate_limit_reached: "Mandate limit reached",
  amount_change_requires_permission: "Partial repayment not permitted",
};
const action: Record<string, string> = {
  refresh_lender_snapshot: "Refresh lender snapshot", review_mandate: "Review mandate terms",
  manual_reconciliation: "Reconcile manually; do not retry", none: "No action",
  review_new_lender_snapshot: "Review a new lender snapshot", refresh_on_due_date: "Refresh on due date",
  refresh_and_preview_on_due_date: "Refresh and preview on due date",
};
const flags = ["scheduled_job_created", "provider_certified", "mandate_verified", "balance_verified",
  "retry_authorized", "idempotency_reserved", "dispatch_enabled", "posting_enabled", "execution_authorized"] as const;
function validReport(data: ScheduleReport, horizon: number): boolean {
  return !!data && data.source === "offline_company_collection_schedule" && data.currency === "LSL" &&
    safeDate(data.as_of) && data.horizon_days === horizon && flags.every(k => data[k] === false) &&
    (data.next_cursor === null || opaqueId(data.next_cursor)) && Array.isArray(data.items) && data.items.length <= 50 &&
    [data.scanned_count, data.due_today_count, data.future_count, data.manual_reconciliation_count]
      .every(v => Number.isSafeInteger(v) && v >= 0 && v <= 50) &&
    data.items.every(r => !!r && opaqueId(r.mandate_id) && (!r.loan_reference || opaqueId(r.loan_reference)) &&
      (!r.installment_reference || opaqueId(r.installment_reference)) && (!r.due_on || safeDate(r.due_on)) &&
      (r.scheduled_on === null || safeDate(r.scheduled_on)) &&
      Number.isSafeInteger(r.estimated_minor) && r.estimated_minor >= 0 && r.estimated_minor <= 9999999999 &&
      Object.prototype.hasOwnProperty.call(label, r.outcome) && Object.prototype.hasOwnProperty.call(action, r.next_action) && r.retry_authorized === false);
}

const FILTERS = ["All", "Due today", "Upcoming", "Review needed"] as const;
type Filter = typeof FILTERS[number];
const needsReview = (r: ScheduleRow) => ["manual_reconciliation", "review_mandate",
  "refresh_lender_snapshot", "review_new_lender_snapshot"].includes(r.next_action);

export function CollectionScheduleMonitor({ path }: { path: string }) {
  const [horizon, setHorizon] = useState(7);
  const [cursor, setCursor] = useState<string | null>(null);
  const [revision, setRevision] = useState(0);
  const [filter, setFilter] = useState<Filter>("All");
  const [report, setReport] = useState<ScheduleReport | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(true);

  useEffect(() => {
    const controller = new AbortController();
    setReport(null); setError(""); setBusy(true);
    const params = new URLSearchParams({ horizon_days: String(horizon), limit: "50" });
    if (cursor) params.set("after", cursor);
    fetch(API + path + "?" + params, { credentials: "include", cache: "no-store", signal: controller.signal })
      .then(async response => {
        if (!response.ok) throw new Error("Collection monitoring unavailable. An active test application, approved company configuration and reporting permission are required.");
        const data: ScheduleReport = await response.json();
        if (!validReport(data, horizon)) throw new Error("Unexpected collection report. No results displayed.");
        if (!controller.signal.aborted) setReport(data);
      }).catch(err => { if (!controller.signal.aborted) setError(err instanceof Error ? err.message : "Unable to load collection schedule."); })
      .finally(() => { if (!controller.signal.aborted) setBusy(false); });
    return () => controller.abort();
  }, [path, horizon, cursor, revision]);

  function changePage(next: string | null) {
    setReport(null); setError(""); setBusy(true); setCursor(next); setFilter("All");
  }
  const displayed = (report?.items ?? []).filter(r => filter === "All" ||
    (filter === "Due today" && r.outcome === "due_today") ||
    (filter === "Upcoming" && r.outcome === "future_revalidation_required") ||
    (filter === "Review needed" && needsReview(r)));
  const total = (report?.items ?? []).reduce((sum,r) => sum + r.estimated_minor,0);

  return <section aria-label="M-PESA collection monitor" className="md:col-span-2">
    <Card><CardHeader><CardTitle>M-PESA collection monitor</CardTitle></CardHeader>
      <CardContent className="space-y-4">
        <div className="flex flex-wrap items-center gap-2"><Badge className="bg-muted">Sandbox only</Badge><Badge className="border-amber-300">Live execution disabled</Badge></div>
        <p className="text-sm text-muted-foreground">Read-only dates and estimates from synthetic lender snapshots and mandate fixtures. Upcoming collections must be revalidated on the due date. No debit, balance check, retry or job is created.</p>
        <div className="flex flex-wrap items-end gap-3">
          <label className="text-sm font-medium">Collection horizon<select className={selectClass} value={horizon} onChange={e=>{setReport(null);setError("");setBusy(true);setCursor(null);setFilter("All");setHorizon(Number(e.target.value));}}><option value={0}>Today only</option><option value={7}>Next 7 days</option><option value={14}>Next 14 days</option><option value={31}>Next 31 days</option></select></label>
          <Button type="button" variant="secondary" disabled={busy} onClick={()=>{changePage(null);setRevision(v=>v+1);}}>Refresh schedule</Button>
        </div>
        {busy && <p role="status" className="text-sm">Loading collection schedule…</p>}
        {error && <p role="alert" className="rounded-xl border border-amber-300 p-3 text-sm">{error}</p>}
        {report && <>
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground"><p>Business date: {report.as_of} · Africa/Maseru</p><p>Page only · {report.scanned_count} candidates scanned</p></div>
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            {[
              ["Due today", String(report.due_today_count)],
              ["Upcoming", String(report.future_count)],
              ["Review needed", String(report.items.filter(needsReview).length)],
              ["Estimated amount", money(total)],
            ].map(([name,value])=><div key={name} className="rounded-xl border p-3"><p className="text-xs text-muted-foreground">{name}</p><p className="mt-1 text-lg font-semibold tabular-nums">{value}</p></div>)}
          </div>
          <p className="text-xs text-muted-foreground">{report.manual_reconciliation_count} require manual reconciliation. Estimates are not collected money or verified debt.</p>
          <div aria-label="Collection view" className="flex flex-wrap gap-2">{FILTERS.map(f=><Button type="button" key={f} size="sm" aria-pressed={filter===f} variant={filter===f?"default":"secondary"} onClick={()=>setFilter(f)}>{f}</Button>)}</div>
          <div className="overflow-x-auto"><table className="w-full text-left text-sm"><thead><tr className="border-b text-xs text-muted-foreground"><th className="p-2">Loan / mandate</th><th className="p-2">Due date</th><th className="p-2">Estimated (LSL)</th><th className="p-2">Status / next action</th></tr></thead><tbody>
            {displayed.map(r=><tr key={r.mandate_id} className="border-b align-top">
              <td className="p-2 break-all"><p className="font-medium">{r.loan_reference??"Loan not matched"}</p><p className="text-xs text-muted-foreground">Mandate {r.mandate_id}</p></td>
              <td className="p-2 whitespace-nowrap">{r.due_on??"—"}</td>
              <td className="p-2 whitespace-nowrap tabular-nums">{r.estimated_minor ? money(r.estimated_minor) : "—"}</td>
              <td className="p-2"><p className="font-medium">{label[r.outcome]}</p><p className="text-xs text-muted-foreground">{action[r.next_action]}</p></td>
            </tr>)}
            {!displayed.length && <tr><td colSpan={4} className="p-4 text-muted-foreground">No collections in this view.</td></tr>}
          </tbody></table></div>
          <div className="flex flex-wrap gap-2">
            <Button type="button" size="sm" variant="secondary" disabled={!cursor} onClick={()=>changePage(null)}>First page</Button>
            <Button type="button" size="sm" variant="secondary" disabled={!report.next_cursor} onClick={()=>changePage(report.next_cursor)}>Next page</Button>
          </div>
        </>}
      </CardContent>
    </Card>
  </section>;
}

export default function TenantCollectionMonitor({ merchantId, applications }: { merchantId: string; applications: Application[] }) {
  const [application, setApplication] = useState("");
  const [view, setView] = useState<"collections" | "readiness">("collections");
  const [readinessApp, setReadinessApp] = useState("");
  const readinessApps = applications.filter(a => ["test","live"].includes(a.environment) && a.status === "active");
  const selectedReadiness = readinessApps.find(a => a.id === readinessApp);
  const [tab, setTab] = useState<"schedule" | "mandates">("schedule");
  const eligible = applications.filter(a => a.environment === "test" && a.status === "active");
  return <section className="md:col-span-2 space-y-3">
    <div role="tablist" aria-label="M-PESA business workspace" className="flex flex-wrap gap-2">
      <Button type="button" role="tab" aria-selected={view==="collections"} variant={view==="collections"?"default":"secondary"} onClick={()=>setView("collections")}>Loan collections</Button>
      <Button type="button" role="tab" aria-selected={view==="readiness"} variant={view==="readiness"?"default":"secondary"} onClick={()=>setView("readiness")}>Provider readiness</Button>
    </div>
    {view==="readiness" ? <>
      <div className="rounded-2xl border border-border bg-card p-4">
        <label className="block text-sm font-medium">Readiness application<select className={selectClass} value={readinessApp} onChange={e=>setReadinessApp(e.target.value)}>
          <option value="">Select active application</option>
          {readinessApps.map(a=><option key={a.id} value={a.id}>{a.name} ({a.environment==="test"?"Sandbox":"Production"})</option>)}
        </select></label>
      </div>
      {selectedReadiness&&<MpesaReadinessPanel key={merchantId+":"+readinessApp} merchantId={merchantId} applicationId={readinessApp}
        environment={selectedReadiness.environment==="test"?"sandbox":"production"}
        path={`/tenant-portal/merchants/${encodeURIComponent(merchantId)}/applications/${encodeURIComponent(readinessApp)}/mpesa/authorization-readiness`}/>}
    </> : <>
    <div className="rounded-2xl border border-border bg-card p-4">
      <h2 className="text-lg font-bold">M-PESA loan collections</h2>
      <label className="mt-2 block text-sm font-medium">Collection test application<select className={selectClass} value={application} onChange={e=>{setApplication(e.target.value);setTab("schedule");}}><option value="">Select active test application</option>{eligible.map(a=><option key={a.id} value={a.id}>{a.name}</option>)}</select></label>
      {!eligible.length && <p className="mt-2 text-sm text-muted-foreground">No active test applications available.</p>}
    </div>
    {eligible.some(a=>a.id===application) && <>
      <div role="tablist" aria-label="M-PESA collection workspace" className="flex flex-wrap gap-2">
        <Button type="button" role="tab" aria-selected={tab==="schedule"} variant={tab==="schedule"?"default":"secondary"} onClick={()=>setTab("schedule")}>Schedule</Button>
        <Button type="button" role="tab" aria-selected={tab==="mandates"} variant={tab==="mandates"?"default":"secondary"} onClick={()=>setTab("mandates")}>Mandates</Button>
      </div>
      {tab==="schedule" ? <CollectionScheduleMonitor key={merchantId+":"+application} path={`/tenant-portal/merchants/${encodeURIComponent(merchantId)}/applications/${encodeURIComponent(application)}/mpesa/collection-schedule`}/> :
        <MpesaMandateWorkspace key={merchantId+":"+application} path={`/tenant-portal/merchants/${encodeURIComponent(merchantId)}/applications/${encodeURIComponent(application)}/mpesa/mandate-fixtures`}/>}
    </>}
    </>}
  </section>;
}
