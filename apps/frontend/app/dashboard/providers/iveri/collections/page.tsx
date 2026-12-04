"use client";
import {useRef,useState,type FormEvent} from "react";
import Link from "next/link";
import {PageHeader} from "@/components/dashboard/page-header";

const API=process.env.NEXT_PUBLIC_API_BASE??"/api/v1";
const field="mt-1 h-11 w-full rounded-xl border border-border bg-background px-3 text-sm";
const button="rounded-xl border border-border px-3 py-2 text-sm font-medium disabled:opacity-50";
type Reason="unknown_outcome"|"conflicting_evidence"|"operator_cancelled";
type EventName="review_required"|"cancelled_offline";
type History={sequence:number;event:EventName;reason:Reason};
type Hold={id:string;draft_id:string;installment_id:string;snapshot_version:number;amount_minor:number;
 currency:"LSL";state:"held";source:"offline_fixture";lifecycle_state:"held"|EventName;
 lifecycle_version:number;history:History[];loan_hold_released:false;payment_verified:false;
 balance_verified:false;mandate_verified:false;dispatch_enabled:false;posting_enabled:false;
 execution_authorized:false;retry_authorized:false};
type Page={schema_version:1;source:"offline_fixture";items:Hold[];offset:number;limit:number;
 has_more:boolean;dispatch_enabled:false;posting_enabled:false;live_enabled:false};
const uuid=(v:unknown)=>typeof v==="string"&&/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(v);
const integer=(v:unknown)=>typeof v==="number"&&Number.isSafeInteger(v)&&v>=0;
const label=(v:string)=>v.replaceAll("_"," ");
function validHold(h:Hold){
 if(!h||!uuid(h.id)||!uuid(h.draft_id)||!uuid(h.installment_id)||
    !integer(h.snapshot_version)||!integer(h.amount_minor)||h.amount_minor<1||h.amount_minor>9999999999||
    h.currency!=="LSL"||h.state!=="held"||h.source!=="offline_fixture"||
    !Array.isArray(h.history)||h.history.length>2||h.lifecycle_version!==h.history.length||
    [h.loan_hold_released,h.payment_verified,h.balance_verified,h.mandate_verified,h.dispatch_enabled,
     h.posting_enabled,h.execution_authorized,h.retry_authorized].some(v=>v!==false))return false;
 if(h.history.some((e,i)=>!e||e.sequence!==i+1||
    !((e.event==="review_required"&&i===0&&["unknown_outcome","conflicting_evidence"].includes(e.reason))||
      (e.event==="cancelled_offline"&&e.reason==="operator_cancelled"&&i===h.history.length-1))))return false;
 return h.lifecycle_state===(h.history.length?h.history[h.history.length-1].event:"held");
}
function validPage(p:Page,offset:number){
 return !!p&&p.schema_version===1&&p.source==="offline_fixture"&&p.offset===offset&&p.limit===50&&
   typeof p.has_more==="boolean"&&Array.isArray(p.items)&&p.items.length<=50&&
   p.items.every(validHold)&&new Set(p.items.map(h=>h.id)).size===p.items.length&&
   [p.dispatch_enabled,p.posting_enabled,p.live_enabled].every(v=>v===false);
}
function csrf(){
 const cookie=document.cookie.split(";").map(s=>s.trim()).find(s=>s.startsWith("ipb_csrf="));
 return cookie?decodeURIComponent(cookie.slice(9)):"";
}
const money=(minor:number)=>new Intl.NumberFormat("en-LS",{style:"currency",currency:"LSL"}).format(minor/100);
export default function LoanCollectionPage(){
 const [merchant,setMerchant]=useState("");
 const [application,setApplication]=useState("");
 const [page,setPage]=useState<Page|null>(null);
 const [selected,setSelected]=useState<string|null>(null);
 const [busy,setBusy]=useState(false);
 const [error,setError]=useState("");
 const inFlight=useRef(false);
 const root=()=>API+"/admin/iveri/merchants/"+encodeURIComponent(merchant.trim())+
  "/applications/"+encodeURIComponent(application.trim())+"/loan-holds";
 function clear(){setPage(null);setSelected(null);setError("");}
 async function load(offset=0){
  if(inFlight.current||!merchant.trim()||!application.trim())return;
  inFlight.current=true;setBusy(true);clear();
  try{
   const response=await fetch(root()+"?limit=50&offset="+offset,{credentials:"include",cache:"no-store"});
   if(!response.ok)throw Error("Unavailable");
   const data:Page=await response.json();
   if(!validPage(data,offset))throw Error("Unexpected response");
   setPage(data);
  }catch{setError("Unable to load test collection holds. Check administrator access and application scope.");}
  finally{inFlight.current=false;setBusy(false);}
 }
 async function transition(hold:Hold,event:EventName,reason:Reason){
  if(inFlight.current||!page||!page.items.some(h=>h.id===hold.id&&h.lifecycle_version===hold.lifecycle_version))return;
  if(!window.confirm(event==="cancelled_offline"?
    "Cancel the linked offline draft and installment? The loan hold will remain locked. No real payment is reversed.":
    "Record a reconciliation review? This will not verify or release the loan hold."))return;
  inFlight.current=true;setBusy(true);setError("");
  try{
   const response=await fetch(root()+"/"+encodeURIComponent(hold.id)+"/transition",{
    method:"POST",credentials:"include",cache:"no-store",
    headers:{"Content-Type":"application/json","X-CSRF-Token":csrf()},
    body:JSON.stringify({expected_version:hold.lifecycle_version,event,reason,confirm_offline_only:true})
   });
   if(!response.ok)throw Error("Conflict");
   const data:Hold=await response.json();
   if(!validHold(data)||data.id!==hold.id||data.draft_id!==hold.draft_id||
      data.installment_id!==hold.installment_id||data.amount_minor!==hold.amount_minor||
      data.snapshot_version!==hold.snapshot_version||data.lifecycle_version!==hold.lifecycle_version+1||
      data.lifecycle_state!==event||data.history[data.history.length-1]?.reason!==reason)throw Error("Invalid transition");
   setPage(previous=>previous?{...previous,items:previous.items.map(h=>h.id===data.id?data:h)}:null);
  }catch{setPage(null);setSelected(null);setError("Transition could not be confirmed. Reload the collection list before taking another action.");}
  finally{inFlight.current=false;setBusy(false);}
 }
 function submit(e:FormEvent){e.preventDefault();void load();}
 const active=page?.items.find(h=>h.id===selected);
 return <div className="w-full space-y-5">
  <PageHeader title="Collection management" description="Sandbox loan repayment holds and offline review history. No debit, refund, retry, or release actions."/>
  <div className="flex flex-wrap gap-4"><Link href="/dashboard/providers/iveri/operations" className="text-sm underline">Operations overview</Link><Link href="/dashboard/providers/iveri/environment-profiles" className="text-sm underline">Environment profiles</Link></div>
  <form onSubmit={submit} className="rounded-2xl border border-border bg-card p-4 space-y-3">
   <p className="text-sm font-semibold">Sandbox / Test only</p>
   <div className="grid gap-3 md:grid-cols-2">
    <label className="text-sm font-medium">Merchant ID<input required className={field} value={merchant} disabled={busy} onChange={e=>{setMerchant(e.target.value);clear();}}/></label>
    <label className="text-sm font-medium">Internal test application ID<input required className={field} value={application} disabled={busy} onChange={e=>{setApplication(e.target.value);clear();}}/></label>
   </div>
   <button className={button} disabled={busy||!merchant.trim()||!application.trim()}>{busy?"Working…":"Load collection holds"}</button>
  </form>
  {error&&<p role="alert" className="text-sm">{error}</p>}
  {page&&<>
   <section className="rounded-xl border border-border p-4 space-y-3">
    <h2 className="font-semibold">Stored repayment holds</h2>
    <p className="text-sm text-muted-foreground">Amounts are synthetic reservations, not collected funds. All loan exclusions remain held.</p>
    {page.items.length===0?<p className="text-sm">No holds on this page.</p>:<div className="overflow-x-auto"><table className="w-full text-sm text-left"><thead><tr className="border-b border-border"><th className="py-2 pr-3">Hold reference</th><th className="py-2 pr-3">Reserved amount</th><th className="py-2 pr-3">Lifecycle</th><th className="py-2 pr-3">Version</th><th className="py-2">Details</th></tr></thead><tbody>{page.items.map(h=><tr key={h.id} className="border-b border-border"><td className="py-3 pr-3 font-mono text-xs">{h.id}</td><td className="pr-3 whitespace-nowrap">{money(h.amount_minor)}</td><td className="pr-3 capitalize">{label(h.lifecycle_state)}</td><td className="pr-3">{h.lifecycle_version}</td><td><button type="button" className={button} disabled={busy} onClick={()=>setSelected(h.id)}>Review</button></td></tr>)}</tbody></table></div>}
    <div className="flex items-center flex-wrap gap-3"><button className={button} disabled={busy||page.offset===0} onClick={()=>void load(Math.max(0,page.offset-50))}>Previous</button><p className="text-sm">Page {page.offset/50+1}</p><button className={button} disabled={busy||!page.has_more||page.offset>=10000} onClick={()=>void load(page.offset+50)}>Next</button></div>
   </section>
   {active&&<section className="rounded-xl border border-border p-4 space-y-3">
    <h2 className="font-semibold">Hold details</h2>
    <dl className="grid gap-3 md:grid-cols-2 text-sm">
     <div><dt>Draft ID</dt><dd className="break-all font-mono text-xs">{active.draft_id}</dd></div>
     <div><dt>Installment ID</dt><dd className="break-all font-mono text-xs">{active.installment_id}</dd></div>
     <div><dt>Snapshot version</dt><dd>{active.snapshot_version}</dd></div>
     <div><dt>Loan exclusion</dt><dd>Held — cannot release</dd></div>
    </dl>
    <h3 className="font-semibold text-sm">Lifecycle history</h3>
    {active.history.length===0?<p className="text-sm">No review events recorded.</p>:<ol className="space-y-2">{active.history.map(e=><li key={e.sequence} className="text-sm capitalize">{e.sequence}. {label(e.event)} — {label(e.reason)}</li>)}</ol>}
    <div className="flex flex-wrap gap-2">
     {active.lifecycle_state==="held"&&<><button className={button} disabled={busy} onClick={()=>void transition(active,"review_required","unknown_outcome")}>Flag unknown outcome</button><button className={button} disabled={busy} onClick={()=>void transition(active,"review_required","conflicting_evidence")}>Flag conflicting evidence</button></>}
     {active.lifecycle_state!=="cancelled_offline"&&<button className={button} disabled={busy} onClick={()=>void transition(active,"cancelled_offline","operator_cancelled")}>Cancel offline records</button>}
    </div>
    <p className="text-xs text-muted-foreground">No payment verification, loan balance update or hold release is permitted here.</p>
   </section>}
  </>}
 </div>;
}
