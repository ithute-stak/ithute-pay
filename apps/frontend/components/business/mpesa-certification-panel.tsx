"use client";

import { useEffect, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardHeader, CardTitle, CardContent } from "@/components/ui/card";

const API = process.env.NEXT_PUBLIC_API_BASE ?? "/api/v1";
const products: Record<string,string> = {collection:"C2B collections",reversal:"Reversal / refund",query:"Status query",payout:"B2C disbursements",transfer:"B2B transfers",authorization:"Two-stage C2B",direct_debit:"Direct debit"};
const categories: Record<string,string> = {credentials:"Credential confirmation",product_permission:"Product permission",certification_result:"Certification result",operational_restrictions:"Operating restrictions"};
const states: Record<string,string> = {submitted:"Awaiting local review",accepted_for_local_review:"Accepted for local review",rejected:"Rejected",revoked:"Revoked",superseded:"Superseded"};
const reasons: Record<string,string> = {reference_checked:"Reference checked",reference_invalid:"Reference invalid",scope_mismatch:"Scope mismatch",expired:"Expired",provider_withdrawn:"Provider withdrawal reported",replaced:"Replaced",other:"Other"};
type Scope = {path:string; merchantId:string; applicationId:string; environment:"sandbox"|"production"};
type Event = {revision:number;decision:string;reason:string;reviewed_at:string;reviewed_by?:string};
type Item = {id:string;product:string;category:string;provider_reference:string;restrictions_reference:string|null;issued_on:string;expires_on:string|null;submitted_at:string;submitted_by?:string;revision:number;status:string;expired:boolean;profile_changed:boolean;current_local_review:boolean;history:Event[];provider_authorized:false;execution_authorized:false;dispatch_enabled:false};
type Report = {source:string;merchant_id:string;application_id:string;environment:string;profile_revision:string|null;items:Item[];next_cursor:string|null;can_submit:boolean;can_review:boolean;provider_authorized:false;execution_authorized:false;dispatch_enabled:false};
const owns = (obj:object, key:string) => Object.prototype.hasOwnProperty.call(obj,key);
const safe = (r:Pick<Report,"provider_authorized"|"execution_authorized"|"dispatch_enabled">) => r.provider_authorized===false&&r.execution_authorized===false&&r.dispatch_enabled===false;
const uuid = (v:unknown) => typeof v==="string"&&/^[0-9a-f-]{36}$/.test(v);
function valid(r:Report, scope:Scope) {
  return !!r&&r.source==="local_mpesa_certification_evidence"&&r.merchant_id===scope.merchantId&&r.application_id===scope.applicationId&&r.environment===scope.environment&&safe(r)&&
    (r.profile_revision===null||/^[0-9a-f]{64}$/.test(r.profile_revision))&&
    typeof r.can_submit==="boolean"&&typeof r.can_review==="boolean"&&!(r.can_submit&&r.can_review)&&
    (r.next_cursor===null||uuid(r.next_cursor))&&Array.isArray(r.items)&&r.items.length<=50&&
    r.items.every(i=>!!i&&uuid(i.id)&&owns(products,i.product)&&owns(categories,i.category)&&owns(states,i.status)&&safe(i)&&
      typeof i.provider_reference==="string"&&typeof i.issued_on==="string"&&typeof i.submitted_at==="string"&&
      typeof i.expired==="boolean"&&typeof i.profile_changed==="boolean"&&typeof i.current_local_review==="boolean"&&
      Array.isArray(i.history)&&i.history.length===i.revision&&i.revision>=0&&i.revision<=2&&i.history.every(e=>owns(states,e.decision)&&owns(reasons,e.reason)&&typeof e.reviewed_at==="string"));
}
const field="w-full rounded-lg border bg-background p-2 text-sm";
function csrfHeaders() {
  const token = document.cookie.split(";").map(s=>s.trim()).find(s=>s.startsWith("ipb_csrf="));
  return {"Content-Type":"application/json",...(token?{"X-CSRF-Token":decodeURIComponent(token.slice("ipb_csrf=".length))}:{})};
}
async function mutate(path:string, body:unknown) {
  const res=await fetch(API+path,{method:"POST",credentials:"include",cache:"no-store",headers:csrfHeaders(),body:JSON.stringify(body)});
  if(!res.ok)throw new Error("Unable to save: check your role, current profile, reference and review revision.");
  const data=await res.json();
  if(!data||!safe(data))throw new Error("Unexpected response. Refresh the evidence list.");
}
function ReviewForm({item,path,onSaved}:{item:Item;path:string;onSaved:()=>void}) {
  const decisions=item.status==="submitted"?[...(!item.expired&&!item.profile_changed?["accepted_for_local_review"]:[]),"rejected"]:item.status==="accepted_for_local_review"?["revoked","superseded"]:[];
  const [decision,setDecision]=useState(decisions[0]??"");
  const [reason,setReason]=useState("");
  const [confirmed,setConfirmed]=useState(false);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  if(!decisions.length)return null;
  const availableReasons=decision==="accepted_for_local_review"?["reference_checked"]:Object.keys(reasons).filter(r=>r!=="reference_checked");
  async function submit(e:FormEvent) {
    e.preventDefault(); if(busy||!confirmed||!availableReasons.includes(reason)||!decisions.includes(decision))return;
    setBusy(true);setError("");
    try{await mutate(path+"/"+encodeURIComponent(item.id)+"/review",{expected_revision:item.revision,decision,reason,confirm_local_review_only:true});onSaved();}
    catch(e){setError(e instanceof Error?e.message:"Review failed.");}finally{setBusy(false);}
  }
  return <form className="grid gap-2 border-t pt-3" onSubmit={submit}>
    <h4 className="font-medium">Independent local review</h4>
    <label className="text-sm">Decision<select className={field} value={decision} onChange={e=>{setDecision(e.target.value);setReason("");setConfirmed(false);}}>{decisions.map(d=><option key={d} value={d}>{states[d]}</option>)}</select></label>
    <label className="text-sm">Reason<select className={field} required value={reason} onChange={e=>setReason(e.target.value)}><option value="">Select reason</option>{availableReasons.map(r=><option key={r} value={r}>{reasons[r]}</option>)}</select></label>
    <label className="flex gap-2 text-sm"><input type="checkbox" checked={confirmed} onChange={e=>setConfirmed(e.target.checked)}/> I understand this is a local review only, not provider approval.</label>
    <Button type="submit" disabled={busy||!confirmed||!availableReasons.includes(reason)}>Record local review</Button>
    {error&&<p role="alert" className="text-sm text-destructive">{error}</p>}
  </form>;
}

export default function MpesaCertificationPanel(scope:Scope) {
  const {path,merchantId,applicationId,environment}=scope;
  const evidencePath=path.replace(/authorization-readiness$/,"certification-evidence");
  const [report,setReport]=useState<Report|null>(null);
  const [after,setAfter]=useState<string|null>(null);
  const [refresh,setRefresh]=useState(0);
  const [busy,setBusy]=useState(true);
  const [saving,setSaving]=useState(false);
  const [error,setError]=useState("");
  const [notice,setNotice]=useState("");
  const [product,setProduct]=useState("direct_debit");
  const [category,setCategory]=useState("product_permission");
  const [reference,setReference]=useState("");
  const [restrictions,setRestrictions]=useState("");
  const [issued,setIssued]=useState("");
  const [expires,setExpires]=useState("");
  const [confirmed,setConfirmed]=useState(false);
  const [requestKey,setRequestKey]=useState<string|null>(null);
  useEffect(()=>{
    const controller=new AbortController();
    setReport(null);setBusy(true);setError("");
    fetch(API+evidencePath+(after?"?after="+encodeURIComponent(after):""),{credentials:"include",cache:"no-store",signal:controller.signal})
      .then(async res=>{if(!res.ok)throw new Error();const data:Report=await res.json();if(!valid(data,{path,merchantId,applicationId,environment}))throw new Error();if(!controller.signal.aborted)setReport(data);})
      .catch(()=>{if(!controller.signal.aborted)setError("Unable to load certification evidence for this application.");})
      .finally(()=>{if(!controller.signal.aborted)setBusy(false);});
    return ()=>controller.abort();
  },[evidencePath,path,merchantId,applicationId,environment,after,refresh]);
  function reload(){setReport(null);setBusy(true);setRefresh(v=>v+1);}
  async function submit(e:FormEvent){
    e.preventDefault();if(saving||busy||!report?.can_submit||!report.profile_revision||!confirmed)return;
    setSaving(true);setError("");setNotice("");
    try{
      const key=requestKey??crypto.randomUUID();setRequestKey(key);
      await mutate(evidencePath,{request_key:key,expected_profile_revision:report.profile_revision,product,category,provider_reference:reference,restrictions_reference:restrictions||null,issued_on:issued,expires_on:expires||null,confirm_reference_only:true});
      setReference("");setRestrictions("");setIssued("");setExpires("");setConfirmed(false);setRequestKey(null);
      setNotice("Reference submitted for independent local review.");setAfter(null);reload();
    }catch(e){setError(e instanceof Error?e.message:"Submission failed.");}
    finally{setSaving(false);}
  }
  function changed(){setRequestKey(null);setConfirmed(false);}
  return <Card><CardHeader><CardTitle>Merchant certification evidence</CardTitle></CardHeader><CardContent className="space-y-4">
    <p className="text-sm text-muted-foreground">Record case or document references for the selected {environment==="sandbox"?"sandbox":"production"} application only. No secrets, payment details or provider documents. Local review never enables payments or proves Vodacom approval.</p>
    <Button type="button" variant="secondary" disabled={busy||saving} onClick={reload}>Refresh evidence</Button>
    {busy&&<p role="status" className="text-sm">Loading evidence…</p>}
    {error&&<p role="alert" className="text-sm text-destructive">{error}</p>}
    {notice&&<p role="status" className="text-sm">{notice}</p>}
    {report&&<>
      {!report.profile_revision&&<p className="rounded-lg border border-amber-300 p-3 text-sm">An unambiguous exact application profile is required before registering or accepting evidence.</p>}
      {report.can_submit&&report.profile_revision&&<form className="space-y-3 rounded-xl border p-4" onSubmit={submit}>
        <h3 className="font-medium">Submit provider reference</h3>
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="text-sm">Product<select className={field} value={product} onChange={e=>{setProduct(e.target.value);changed();}}>{Object.entries(products).map(([v,l])=><option key={v} value={v}>{l}</option>)}</select></label>
          <label className="text-sm">Evidence category<select className={field} value={category} onChange={e=>{setCategory(e.target.value);changed();}}>{Object.entries(categories).map(([v,l])=><option key={v} value={v}>{l}</option>)}</select></label>
          <label className="text-sm">Provider case / document reference<input className={field} required minLength={3} maxLength={100} value={reference} onChange={e=>{setReference(e.target.value);changed();}} placeholder="VOD-CASE-123"/></label>
          <label className="text-sm">Restrictions document reference (optional)<input className={field} maxLength={100} value={restrictions} onChange={e=>{setRestrictions(e.target.value);changed();}}/></label>
          <label className="text-sm">Issued on<input type="date" className={field} required value={issued} onChange={e=>{setIssued(e.target.value);changed();}}/></label>
          <label className="text-sm">Expires on (optional)<input type="date" className={field} value={expires} min={issued||undefined} onChange={e=>{setExpires(e.target.value);changed();}}/></label>
        </div>
        <label className="flex gap-2 text-sm"><input type="checkbox" checked={confirmed} onChange={e=>setConfirmed(e.target.checked)}/> I am submitting a non-sensitive reference only, not a secret, customer identifier or provider credential.</label>
        <Button type="submit" disabled={saving||!confirmed||!reference||!issued}>Submit for local review</Button>
      </form>}
      <h3 className="font-medium">Scoped reference history</h3>
      {report.items.length===0&&<p className="text-sm text-muted-foreground">No certification evidence on this page.</p>}
      {report.items.map(item=><div className="rounded-xl border p-3 space-y-2" key={item.id+":"+item.revision}>
        <div className="flex flex-wrap justify-between gap-2"><h4 className="font-medium break-all">{item.provider_reference}</h4><span className="text-sm font-medium">{states[item.status]}</span></div>
        <p className="text-sm">{products[item.product]} · {categories[item.category]}</p>
        <p className="text-xs text-muted-foreground">Issued {item.issued_on} · Expires {item.expires_on??"Not reported"}</p>
        {item.restrictions_reference&&<p className="text-sm break-all">Restrictions reference: {item.restrictions_reference}</p>}
        {(item.expired||item.profile_changed)&&<p className="text-sm text-amber-700 dark:text-amber-300">{item.expired?"Expired. ":""}{item.profile_changed?"Profile changed or unavailable. ":""}Not current local evidence.</p>}
        {item.current_local_review&&<p className="text-sm">Current local review only; provider authorization not verified.</p>}
        <details><summary className="cursor-pointer text-sm">Audit history</summary><p className="mt-2 text-sm">Submitted {item.submitted_at}{item.submitted_by?" · "+item.submitted_by:""}</p>{item.history.map(event=><p key={event.revision} className="mt-1 text-sm">{states[event.decision]} · {reasons[event.reason]} · {event.reviewed_at}{event.reviewed_by?" · "+event.reviewed_by:""}</p>)}</details>
        {report.can_review&&<ReviewForm item={item} path={evidencePath} onSaved={()=>{setNotice("Local review recorded; payment execution remains disabled.");reload();}}/>}
      </div>)}
      <div className="flex flex-wrap gap-2">{after&&<Button variant="secondary" type="button" onClick={()=>{setAfter(null);setReport(null);setBusy(true);}}>First page</Button>}{report.next_cursor&&<Button variant="secondary" type="button" onClick={()=>{setAfter(report.next_cursor);setReport(null);setBusy(true);}}>Next page</Button>}</div>
    </>}
  </CardContent></Card>;
}
