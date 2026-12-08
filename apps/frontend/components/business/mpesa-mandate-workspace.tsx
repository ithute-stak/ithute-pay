"use client";

import { FormEvent, useEffect, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardHeader, CardTitle, CardContent } from "@/components/ui/card";

const API = process.env.NEXT_PUBLIC_API_BASE ?? "/api/v1";
const field = "mt-1 h-11 w-full rounded-xl border border-border bg-background px-3 text-sm";
const uuid = (v: unknown): v is string => typeof v === "string" && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(v);
const day = (v: unknown): v is string => typeof v === "string" && /^\d{4}-\d{2}-\d{2}$/.test(v);
const amount = (v: unknown): v is number => typeof v === "number" && Number.isSafeInteger(v) && v >= 0 && v <= 9999999999;
const money = (v: number) => "M " + (v / 100).toLocaleString("en-LS", {minimumFractionDigits:2,maximumFractionDigits:2});
const minor = (v: string) => {
  if (!/^\d{1,8}(\.\d{1,2})?$/.test(v)) return 0;
  const [whole, cents = ""] = v.split(".");
  return Number(whole) * 100 + Number(cents.padEnd(2, "0"));
};
const csrf = (): Record<string,string> => {
  const value = document.cookie.split(";").map(s=>s.trim()).find(s=>s.startsWith("ipb_csrf="));
  return value ? {"X-CSRF-Token":decodeURIComponent(value.slice("ipb_csrf=".length))} : {};
};

type Mandate = {
  mandate_id:string; loan_reference:string; status:"offline_fixture"|"offline_revoked";
  frequency:"once"|"monthly"; starts_on:string; expires_on:string; day_from:number|null; day_to:number|null;
  maximum_minor:number; total_limit_minor:number; partial_amount_allowed:boolean;
  source:"offline_mandate_fixture"; currency:"LSL";
  provider_certified:false; mandate_verified:false; dispatch_enabled:false; posting_enabled:false; execution_authorized:false;
};
type Report = {items:Mandate[]; next_cursor:string|null; can_manage:boolean; source:"offline_mandate_workspace";dispatch_enabled:false;execution_authorized:false};
type Snapshot = {
  loan_reference:string;version:number;as_of:string;due_on:string;outstanding_minor:number;installment_remaining_minor:number;
  currency:"LSL";source:"authenticated_test_application_assertion";current_business_date:true;
  debt_verified:false;consent_verified:false;execution_authorized:false;dispatch_enabled:false;
};
function validMandate(m:Mandate) {
  return !!m && uuid(m.mandate_id) && uuid(m.loan_reference) && ["offline_fixture","offline_revoked"].includes(m.status) &&
    ["once","monthly"].includes(m.frequency) && day(m.starts_on) && day(m.expires_on) &&
    amount(m.maximum_minor) && amount(m.total_limit_minor) && m.maximum_minor>0 && m.total_limit_minor>=m.maximum_minor &&
    typeof m.partial_amount_allowed==="boolean" && m.source==="offline_mandate_fixture" && m.currency==="LSL" &&
    m.provider_certified===false && m.mandate_verified===false && m.dispatch_enabled===false &&
    m.posting_enabled===false && m.execution_authorized===false &&
    (m.frequency==="once" ? m.day_from===null&&m.day_to===null : Number.isInteger(m.day_from)&&Number.isInteger(m.day_to)&&
      m.day_from!==null&&m.day_to!==null&&m.day_from>=1&&m.day_to<=31&&m.day_from<=m.day_to);
}
function validReport(r:Report) {
  return !!r && r.source==="offline_mandate_workspace" && r.dispatch_enabled===false && r.execution_authorized===false &&
    typeof r.can_manage==="boolean" && (r.next_cursor===null||uuid(r.next_cursor)) &&
    Array.isArray(r.items)&&r.items.length<=50&&r.items.every(validMandate);
}
function validSnapshot(s:Snapshot, loan:string) {
  return !!s && s.loan_reference===loan && Number.isSafeInteger(s.version)&&s.version>0 &&
    day(s.as_of)&&day(s.due_on)&&amount(s.outstanding_minor)&&amount(s.installment_remaining_minor)&&
    s.currency==="LSL"&&s.source==="authenticated_test_application_assertion"&&s.current_business_date===true&&
    s.debt_verified===false&&s.consent_verified===false&&s.execution_authorized===false&&s.dispatch_enabled===false;
}

export default function MpesaMandateWorkspace({path}:{path:string}) {
  const [report,setReport]=useState<Report|null>(null);
  const [cursor,setCursor]=useState<string|null>(null);
  const [revision,setRevision]=useState(0);
  const [loading,setLoading]=useState(true);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [notice,setNotice]=useState("");
  const [loan,setLoan]=useState("");
  const [snapshot,setSnapshot]=useState<Snapshot|null>(null);
  const [maximum,setMaximum]=useState("");
  const [total,setTotal]=useState("");
  const [frequency,setFrequency]=useState<"once"|"monthly">("once");
  const [start,setStart]=useState("");
  const [end,setEnd]=useState("");
  const [from,setFrom]=useState("1");
  const [to,setTo]=useState("31");
  const [partial,setPartial]=useState(false);
  const [confirmed,setConfirmed]=useState(false);
  const [revoke,setRevoke]=useState<string|null>(null);
  const [showRegistration,setShowRegistration]=useState(false);
  const [filter,setFilter]=useState<"all"|"offline_fixture"|"offline_revoked">("all");

  useEffect(()=>{
    const ctrl=new AbortController();
    setLoading(true);setReport(null);setError("");setRevoke(null);
    const query=new URLSearchParams({limit:"50"});
    if(cursor)query.set("after",cursor);
    fetch(API+path+"?"+query,{credentials:"include",cache:"no-store",signal:ctrl.signal})
      .then(async r=>{
        if(!r.ok)throw new Error("Test mandate records unavailable. Check your company scope and permissions.");
        const data:Report=await r.json();
        if(!validReport(data))throw new Error("Unexpected mandate records. Nothing displayed.");
        if(!ctrl.signal.aborted)setReport(data);
      }).catch(e=>{if(!ctrl.signal.aborted)setError(e instanceof Error?e.message:"Unable to load mandates.");})
      .finally(()=>{if(!ctrl.signal.aborted)setLoading(false);});
    return ()=>ctrl.abort();
  },[path,cursor,revision]);

  function refresh(){setReport(null);setLoading(true);setCursor(null);setRevision(v=>v+1);}
  function changeLoan(v:string){setLoan(v);setSnapshot(null);setConfirmed(false);setNotice("");}
  async function lookup(){
    const id=loan.trim().toLowerCase();
    if(!uuid(id)||busy||!report?.can_manage)return;
    setBusy(true);setError("");setNotice("");setSnapshot(null);setConfirmed(false);
    try{
      const r=await fetch(API+path+"/snapshot/"+encodeURIComponent(id),{credentials:"include",cache:"no-store"});
      if(!r.ok)throw new Error("Current synthetic lender snapshot unavailable for this application.");
      const data:Snapshot=await r.json();
      if(!validSnapshot(data,id))throw new Error("Unexpected snapshot. Registration blocked.");
      setSnapshot(data);setMaximum((data.installment_remaining_minor/100).toFixed(2));setTotal((data.outstanding_minor/100).toFixed(2));
      setStart(data.due_on);setEnd(data.due_on);setFrequency("once");setFrom("1");setTo("31");setPartial(false);
    }catch(e){setError(e instanceof Error?e.message:"Unable to retrieve snapshot.");}
    finally{setBusy(false);}
  }
  const maxMinor=minor(maximum),totalMinor=minor(total);
  const ready=!!snapshot&&snapshot.loan_reference===loan.trim().toLowerCase()&&maxMinor>0&&totalMinor>=maxMinor&&
    totalMinor<=snapshot.outstanding_minor&&day(start)&&day(end)&&start>=snapshot.as_of&&end>=start&&
    start<=snapshot.due_on&&end>=snapshot.due_on&&
    (frequency==="once"?start===end:Number.isInteger(Number(from))&&Number.isInteger(Number(to))&&Number(from)>=1&&Number(to)<=31&&Number(from)<=Number(to))&&confirmed;
  async function register(e:FormEvent<HTMLFormElement>){
    e.preventDefault();
    if(!ready||!snapshot||!report?.can_manage||busy)return;
    setBusy(true);setError("");setNotice("");
    try{
      const r=await fetch(API+path,{method:"POST",credentials:"include",headers:{"Content-Type":"application/json",...csrf()},
        body:JSON.stringify({loan_reference:snapshot.loan_reference,expected_snapshot_version:snapshot.version,
          maximum_minor:maxMinor,total_limit_minor:totalMinor,partial_amount_allowed:partial,frequency,
          starts_on:start,expires_on:end,day_from:frequency==="monthly"?Number(from):null,
          day_to:frequency==="monthly"?Number(to):null,confirm_synthetic_only:true})});
      if(!r.ok)throw new Error("Registration unavailable or conflicting. Refresh the lender snapshot and check the terms.");
      const result:Mandate=await r.json();
      if(!validMandate(result)||result.loan_reference!==snapshot.loan_reference)throw new Error("Unexpected registration response. Refresh the list.");
      setNotice(result.status==="offline_revoked"?"This immutable test record was previously cancelled.":"Test mandate recorded. No real authorization or debit was created.");
      setSnapshot(null);setLoan("");setConfirmed(false);setShowRegistration(false);refresh();
    }catch(e){setError(e instanceof Error?e.message:"Unable to register test mandate.");}
    finally{setBusy(false);}
  }
  async function cancel(id:string){
    if(!report?.can_manage||revoke!==id||busy)return;
    setBusy(true);setError("");setNotice("");
    try{
      const r=await fetch(API+path+"/"+encodeURIComponent(id)+"/revoke",{method:"POST",credentials:"include",headers:csrf()});
      if(!r.ok)throw new Error("Cancellation unavailable. Refresh the list.");
      const result:Mandate=await r.json();
      if(!validMandate(result)||result.mandate_id!==id||result.status!=="offline_revoked")throw new Error("Unexpected cancellation response. Refresh the list.");
      setNotice("Test mandate cancelled. No provider cancellation or debit was sent.");setRevoke(null);refresh();
    }catch(e){setError(e instanceof Error?e.message:"Unable to cancel test mandate.");}
    finally{setBusy(false);}
  }

  return <section aria-label="M-PESA mandate workspace" className="space-y-4">
    <Card><CardHeader><CardTitle>Mandate management</CardTitle></CardHeader><CardContent className="space-y-4">
      <div className="flex flex-wrap gap-2"><Badge className="bg-muted">Sandbox only</Badge><Badge className="border-amber-300">Live execution disabled</Badge></div>
      <p className="text-sm text-muted-foreground">Manage synthetic collection terms linked to the selected test application. These records are not customer consent or Vodacom debit mandates. Never enter real customer payment details.</p>
      {error&&<p role="alert" className="rounded-xl border border-amber-300 p-3 text-sm">{error}</p>}
      {notice&&<p role="status" className="rounded-xl border p-3 text-sm">{notice}</p>}
      {loading&&<p role="status" className="text-sm">Loading test mandates…</p>}
      <div className="flex flex-wrap gap-2">
        <Button type="button" variant="secondary" disabled={busy||loading} onClick={refresh}>Refresh mandates</Button>
        {report?.can_manage&&<Button type="button" disabled={busy} onClick={()=>{setShowRegistration(v=>!v);setRevoke(null);}}>{showRegistration?"Close registration":"Register test mandate"}</Button>}
      </div>
      {report&&!report.can_manage&&<p className="text-sm text-muted-foreground">Read-only access. Owners and managers can register or cancel test mandates.</p>}
      {report?.can_manage&&showRegistration&&<form onSubmit={register} className="space-y-4 rounded-xl border p-4">
        <h3 className="font-semibold">Register synthetic mandate</h3>
        <div className="flex flex-wrap items-end gap-2"><label className="min-w-0 flex-1 text-sm">Synthetic loan reference (UUID)<input className={field} value={loan} onChange={e=>changeLoan(e.target.value)} disabled={busy} required maxLength={36}/></label>
        <Button type="button" variant="secondary" disabled={busy||!uuid(loan.trim())} onClick={lookup}>Load lender snapshot</Button></div>
        {snapshot&&<>
          <div className="rounded-xl bg-muted p-3 text-sm"><p>Test snapshot version {snapshot.version} · As of {snapshot.as_of}</p><p>Installment due {snapshot.due_on} · {money(snapshot.installment_remaining_minor)}</p><p>Reported outstanding {money(snapshot.outstanding_minor)} (not verified debt)</p></div>
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="text-sm">Maximum per collection (LSL)<input className={field} inputMode="decimal" value={maximum} onChange={e=>{setMaximum(e.target.value);setConfirmed(false);}} disabled={busy} required/></label>
            <label className="text-sm">Total limit (LSL)<input className={field} inputMode="decimal" value={total} onChange={e=>{setTotal(e.target.value);setConfirmed(false);}} disabled={busy} required/></label>
            <label className="text-sm">Frequency<select className={field} value={frequency} onChange={e=>{setFrequency(e.target.value as "once"|"monthly");setConfirmed(false);if(e.target.value==="once")setEnd(start);}} disabled={busy}><option value="once">One time</option><option value="monthly">Monthly</option></select></label>
            <label className="text-sm">Start date<input type="date" className={field} value={start} min={snapshot.as_of} onChange={e=>{setStart(e.target.value);if(frequency==="once")setEnd(e.target.value);setConfirmed(false);}} disabled={busy} required/></label>
            <label className="text-sm">Expiry date<input type="date" className={field} value={end} min={start} onChange={e=>{setEnd(e.target.value);setConfirmed(false);}} disabled={busy||frequency==="once"} required/></label>
            {frequency==="monthly"&&<><label className="text-sm">Collection day from<input type="number" min={1} max={31} className={field} value={from} onChange={e=>{setFrom(e.target.value);setConfirmed(false);}} disabled={busy}/></label><label className="text-sm">Collection day to<input type="number" min={1} max={31} className={field} value={to} onChange={e=>{setTo(e.target.value);setConfirmed(false);}} disabled={busy}/></label></>}
          </div>
          <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={partial} onChange={e=>{setPartial(e.target.checked);setConfirmed(false);}} disabled={busy}/>Allow partial amounts in rehearsal</label>
          <label className="flex items-start gap-2 text-sm"><input type="checkbox" checked={confirmed} onChange={e=>setConfirmed(e.target.checked)} disabled={busy}/>I confirm this is synthetic test data only and creates no real authorization.</label>
          <Button type="submit" disabled={!ready||busy}>Save synthetic mandate</Button>
        </>}
      </form>}
      {report&&<>
        <div className="flex flex-wrap gap-2" aria-label="Mandate status filter">
          {([["all","All"],["offline_fixture","Test records"],["offline_revoked","Cancelled"]] as const).map(([v,label])=><Button type="button" size="sm" key={v} variant={filter===v?"default":"secondary"} aria-pressed={filter===v} onClick={()=>setFilter(v)}>{label}</Button>)}
        </div>
        <div className="overflow-x-auto"><table className="w-full text-left text-sm"><thead><tr className="border-b text-xs text-muted-foreground"><th className="p-2">Loan / status</th><th className="p-2">Collection limits</th><th className="p-2">Schedule</th><th className="p-2">Action</th></tr></thead><tbody>
          {report.items.filter(m=>filter==="all"||m.status===filter).map(m=><tr key={m.mandate_id} className="border-b align-top"><td className="p-2 break-all"><p className="font-medium">{m.loan_reference}</p><p>{m.status==="offline_revoked"?"Cancelled":"Test record"}</p></td><td className="p-2 whitespace-nowrap"><p>{money(m.maximum_minor)} per collection</p><p>{money(m.total_limit_minor)} total</p><p className="text-xs">{m.partial_amount_allowed?"Partial allowed":"Full amount only"}</p></td><td className="p-2 whitespace-nowrap"><p>{m.frequency==="once"?"One time":"Monthly · days "+m.day_from+"–"+m.day_to}</p><p>{m.starts_on} — {m.expires_on}</p></td><td className="p-2">{report.can_manage&&m.status==="offline_fixture"?(revoke===m.mandate_id?<div className="space-y-2"><p className="text-xs">Cancel this test record permanently?</p><Button type="button" size="sm" variant="destructive" disabled={busy} onClick={()=>cancel(m.mandate_id)}>Confirm cancellation</Button><Button type="button" size="sm" variant="secondary" disabled={busy} onClick={()=>setRevoke(null)}>Keep record</Button></div>:<Button type="button" size="sm" variant="secondary" disabled={busy} onClick={()=>setRevoke(m.mandate_id)}>Cancel test mandate</Button>):"—"}</td></tr>)}
          {!report.items.some(m=>filter==="all"||m.status===filter)&&<tr><td colSpan={4} className="p-4 text-muted-foreground">No test mandates in this view.</td></tr>}
        </tbody></table></div>
        <div className="flex gap-2"><Button type="button" size="sm" variant="secondary" disabled={!cursor||busy} onClick={()=>{setReport(null);setLoading(true);setCursor(null);}}>First page</Button><Button type="button" size="sm" variant="secondary" disabled={!report.next_cursor||busy} onClick={()=>{setReport(null);setLoading(true);setCursor(report.next_cursor);}}>Next page</Button></div>
      </>}
    </CardContent></Card>
  </section>;
}
