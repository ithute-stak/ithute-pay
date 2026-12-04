"use client";
import {useRef,useState,type FormEvent} from "react";
import Link from "next/link";
import {PageHeader} from "@/components/dashboard/page-header";
const API=process.env.NEXT_PUBLIC_API_BASE??"/api/v1";
const field="mt-1 h-11 w-full rounded-xl border border-border bg-background px-3 text-sm";
const groups={
 drafts:["draft","review","cancelled"],
 rehearsals:["consistent_fixture_approval","ambiguous_debit_status_review","review_required"],
 notification_receipts:["unverified_success","unverified_review"],
 verification_observations:["unknown","correlation_mismatch","review_required","unverified_reported_approval"],
 settlement_cases:["open","reviewed","rejected"]
};
const single=["prepared_attempts","blocked_journal_preparations","receipts_with_conflicts"];
type Environment="sandbox"|"production";
type Snapshot={
 schema_version:1;source:"local_operational_snapshot";environment:Environment;observed_at:string;
 profile_state:"not_configured"|"staged"|"revoked";profile_version:number;configuration_valid:boolean;
 latest_transport:{outcome:string;http_status:number|null;observed_at:string}|null;
 latest_suite:{passed:number;total:number;observed_at:string}|null;
 offline_counts:Record<string,number|Record<string,number>>|null;
 live_metrics_available:false;isolated_queue_metrics_available:false;loan_balance_metrics_available:false;
 provider_certified:false;authentication_verified:false;dispatch_enabled:false;posting_enabled:false;live_enabled:false;release_decision:"no_go"
};
const count=(n:unknown)=>typeof n==="number"&&Number.isSafeInteger(n)&&n>=0;
const stamp=(s:unknown)=>typeof s==="string"&&Number.isFinite(Date.parse(s));
function valid(v:Snapshot,environment:Environment){
 if(!v||v.schema_version!==1||v.source!=="local_operational_snapshot"||v.environment!==environment||
    !stamp(v.observed_at)||!["not_configured","staged","revoked"].includes(v.profile_state)||
    !count(v.profile_version)||typeof v.configuration_valid!=="boolean"||v.release_decision!=="no_go"||
    [v.live_metrics_available,v.isolated_queue_metrics_available,v.loan_balance_metrics_available,v.provider_certified,
     v.authentication_verified,v.dispatch_enabled,v.posting_enabled,v.live_enabled].some(x=>x!==false))return false;
 const t=v.latest_transport;
 if(t!==null&&(!t||!stamp(t.observed_at)||!((t.outcome==="https_reachable"&&count(t.http_status)&&Number(t.http_status)>=200&&Number(t.http_status)<=599)||
    (["started","transport_unavailable"].includes(t.outcome)&&t.http_status===null))))return false;
 if(environment==="production")return v.offline_counts===null&&v.latest_suite===null;
 const s=v.latest_suite;
 if(s!==null&&(!s||!count(s.passed)||!count(s.total)||s.total!==11||s.passed>s.total||!stamp(s.observed_at)))return false;
 const c=v.offline_counts;
 if(!c||Object.keys(c).length!==Object.keys(groups).length+single.length)return false;
 return single.every(k=>count(c[k]))&&Object.entries(groups).every(([k,names])=>{
   const row=c[k];
   return !!row&&typeof row==="object"&&Object.keys(row).length===names.length&&names.every(n=>count(row[n]));
 });
}
function label(s:string){return s.replaceAll("_"," ");}
export default function OperationsPage(){
 const [environment,setEnvironment]=useState<Environment>("sandbox");
 const [merchant,setMerchant]=useState("");
 const [application,setApplication]=useState("");
 const [report,setReport]=useState<Snapshot|null>(null);
 const [busy,setBusy]=useState(false);
 const [error,setError]=useState("");
 const inFlight=useRef(false);
 function clear(){setReport(null);setError("");}
 async function load(event:FormEvent){
  event.preventDefault();
  if(inFlight.current||!merchant.trim()||!application.trim())return;
  inFlight.current=true;setBusy(true);clear();
  try{
   const url=API+"/admin/iveri/merchants/"+encodeURIComponent(merchant.trim())+
     "/applications/"+encodeURIComponent(application.trim())+"/environment-profiles/"+environment+"/operations";
   const response=await fetch(url,{credentials:"include",cache:"no-store"});
   if(!response.ok)throw Error("Unavailable");
   const data:Snapshot=await response.json();
   if(!valid(data,environment))throw Error("Unexpected response");
   setReport(data);
  }catch{setError("Operational snapshot unavailable. Check merchant, application and administrator access.");}
  finally{setBusy(false);inFlight.current=false;}
 }
 return <div className="w-full space-y-5">
  <PageHeader title="Nedbank / iVeri operations" description="Read-only operational evidence. No live payment monitoring or payment execution."/>
  <div className="flex flex-wrap gap-4"><Link href="/dashboard/providers/iveri/collections" className="text-sm font-semibold underline">Manage collection holds</Link><Link href="/dashboard/providers/iveri/environment-profiles" className="text-sm underline">Environment profiles</Link><Link href="/dashboard/providers/iveri/certification" className="text-sm underline">Certification evidence</Link><Link href="/dashboard/providers/iveri/settlements" className="text-sm underline">Settlement review</Link></div>
  <form onSubmit={load} className="rounded-2xl border border-border bg-card p-4 space-y-3">
   <div className="grid gap-3 md:grid-cols-3">
    <label className="text-sm font-semibold">Environment<select className={field} value={environment} disabled={busy} onChange={e=>{setEnvironment(e.target.value as Environment);setApplication("");clear();}}><option value="sandbox">Sandbox / Test</option><option value="production">Production / Live</option></select></label>
    <label className="text-sm font-semibold">Merchant ID<input className={field} required value={merchant} disabled={busy} onChange={e=>{setMerchant(e.target.value);clear();}}/></label>
    <label className="text-sm font-semibold">Internal application ID<input className={field} required value={application} disabled={busy} onChange={e=>{setApplication(e.target.value);clear();}}/></label>
   </div>
   <button disabled={busy||!merchant.trim()||!application.trim()} className="rounded-xl border border-border px-4 py-2 text-sm font-semibold disabled:opacity-50">{busy?"Loading…":"Load operational snapshot"}</button>
  </form>
  {error&&<p role="alert" className="text-sm">{error}</p>}
  {report&&<>
   <section className="rounded-xl border border-border p-4 space-y-2">
    <h2 className="font-semibold">Release decision: No go</h2>
    <p className="text-sm">Profile: {label(report.profile_state)} · Version {report.profile_version} · {report.configuration_valid?"Locally valid":"Not locally validated"}</p>
    <p className="text-sm">Bank authentication unverified. Dispatch, posting and live execution disabled.</p>
    <p className="text-xs text-muted-foreground">Snapshot: {new Date(report.observed_at).toLocaleString()}</p>
   </section>
   <div className="grid gap-3 md:grid-cols-2">
    <section className="rounded-xl border border-border p-4 space-y-2"><h2 className="font-semibold">Latest gateway diagnostic</h2>
     {report.latest_transport?<><p className="text-sm capitalize">{label(report.latest_transport.outcome)} {report.latest_transport.http_status!==null?" · HTTP "+report.latest_transport.http_status:""}</p><p className="text-xs">{new Date(report.latest_transport.observed_at).toLocaleString()}</p></>:<p className="text-sm">No recorded diagnostic.</p>}
     <p className="text-xs text-muted-foreground">Transport observation only; not bank authentication.</p>
    </section>
    <section className="rounded-xl border border-border p-4 space-y-2"><h2 className="font-semibold">Synthetic transaction suite</h2>
     {report.latest_suite?<><p className="text-lg font-semibold">{report.latest_suite.passed}/{report.latest_suite.total} local scenarios passed</p><p className="text-xs">{new Date(report.latest_suite.observed_at).toLocaleString()}</p></>:<p className="text-sm">{environment==="production"?"Not applicable to production":"No recorded suite run"}</p>}
    </section>
   </div>
   {report.offline_counts&&<section className="space-y-3">
    <h2 className="font-semibold">Stored offline evidence</h2>
    <p className="text-sm text-muted-foreground">All-time counts in the selected test application. These are not successful real repayments or settled funds.</p>
    <div className="grid gap-3 md:grid-cols-2 lg:grid-cols-3">
     {Object.entries(groups).map(([key,names])=><section key={key} className="rounded-xl border border-border p-4"><h3 className="font-semibold capitalize">{label(key)}</h3><dl className="divide-y divide-border">{names.map(name=><div key={name} className="flex justify-between gap-2 py-2 text-sm"><dt className="capitalize">{label(name)}</dt><dd>{(report.offline_counts?.[key] as Record<string,number>)[name]}</dd></div>)}</dl></section>)}
     <section className="rounded-xl border border-border p-4"><h3 className="font-semibold">Preparation and exceptions</h3><dl className="divide-y divide-border">{single.map(key=><div key={key} className="flex justify-between gap-2 py-2 text-sm"><dt className="capitalize">{label(key)}</dt><dd>{report.offline_counts?.[key] as number}</dd></div>)}</dl></section>
    </div>
   </section>}
   <section className="rounded-xl border border-border p-4 space-y-2"><h2 className="font-semibold">Unavailable metrics</h2><p className="text-sm">Real card collections, actual loan balances, live settlement and isolated synthetic queue metrics are unavailable. No zero values are inferred.</p></section>
  </>}
 </div>;
}
