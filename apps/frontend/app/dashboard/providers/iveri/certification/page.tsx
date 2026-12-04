"use client";
import { useState, type FormEvent } from "react";
import Link from "next/link";
import { PageHeader } from "@/components/dashboard/page-header";

const API = process.env.NEXT_PUBLIC_API_BASE ?? "/api/v1";
const requirements = {
  acquirer_merchant_agreement:"Acquiring bank merchant agreement",
  lsl_currency_support:"LSL currency support",
  digest_header_contract:"Digest authentication header specification",
  provider_test_credentials_validity:"Provider test credential validity",
  provider_callback_authentication:"Callback authentication mechanism",
  provider_fee_schedule:"Provider fee schedule",
  sandbox_end_to_end_certification:"End-to-end sandbox certification"
};
type Requirement = keyof typeof requirements;
type Evidence = {id:string; requirement:Requirement; evidence_sha256:string; status:"submitted"|"reviewed"|"rejected"; current_revision:boolean; provider_certified:false; dispatch_enabled:false; posting_enabled:false};
type Assessment={schema_version:1;release_decision:"no_go";local_configuration_ready:boolean;local_checks:Record<string,"pass"|"blocked">;local_blockers:string[];external_blockers:{requirement:string;internal_state:string;externally_verified:false}[];provider_certified:false;test_transaction_authorized:false;dispatch_enabled:false;posting_enabled:false;live_enabled:false};
const field="mt-1 h-11 w-full rounded-xl border border-border bg-background px-3 text-sm";
function csrf(){
  const cookie=document.cookie.split(";").map(x=>x.trim()).find(x=>x.startsWith("ipb_csrf="));
  return cookie?decodeURIComponent(cookie.slice(9)):"";
}

export default function CertificationPage(){
  const [merchant,setMerchant]=useState("");
  const [application,setApplication]=useState("");
  const [requirement,setRequirement]=useState<Requirement>("acquirer_merchant_agreement");
  const [digest,setDigest]=useState("");
  const [rows,setRows]=useState<Evidence[]>([]);
  const [assessment,setAssessment]=useState<Assessment|null>(null);
  const [loaded,setLoaded]=useState(false);
  const [busy,setBusy]=useState(false);
  const [message,setMessage]=useState("");
  const scoped=!!merchant.trim()&&!!application.trim();
  function reset(){setAssessment(null);setRows([]);setLoaded(false);setDigest("");setMessage("");}
  async function run(method:"GET"|"POST", review?:{id:string;decision:"reviewed"|"rejected"}){
    if(!scoped||busy)return;
    setBusy(true);setMessage("");setRows([]);setLoaded(false);setAssessment(null);
    const url=API+"/admin/iveri/merchants/"+encodeURIComponent(merchant.trim())+
      "/applications/"+encodeURIComponent(application.trim())+"/certification";
    const options={credentials:"include" as const,cache:"no-store" as const,headers:{"Content-Type":"application/json","X-CSRF-Token":csrf()}};
    try{
      if(method==="POST"){
        const response=await fetch(url+(review?"/"+encodeURIComponent(review.id)+"/review":""),{...options,method,
          body:JSON.stringify(review?{decision:review.decision}:{requirement,evidence_sha256:digest.trim().toLowerCase()})});
        if(!response.ok)throw new Error(response.status===409?"Conflict: check current credentials, duplicate evidence and independent reviewer requirements.":"Evidence operation rejected.");
        setDigest("");setMessage(review?"Internal review recorded. Provider certification remains unverified.":"Evidence fingerprint submitted for independent review.");
      }
      const gate=await fetch(url.replace(/\/certification$/,"/release-assessment"),options);
      if(!gate.ok)throw new Error("Release assessment unavailable.");
      const gateAssessment:Assessment=await gate.json();
      if(gateAssessment.schema_version!==1||gateAssessment.release_decision!=="no_go"||gateAssessment.provider_certified!==false||gateAssessment.test_transaction_authorized!==false||gateAssessment.dispatch_enabled!==false||gateAssessment.posting_enabled!==false||gateAssessment.live_enabled!==false||typeof gateAssessment.local_configuration_ready!=="boolean"||!Array.isArray(gateAssessment.external_blockers)||gateAssessment.external_blockers.some(b=>!b||typeof b.requirement!=="string"||typeof b.internal_state!=="string"||b.externally_verified!==false)||!gateAssessment.local_checks||Object.values(gateAssessment.local_checks).some(s=>s!=="pass"&&s!=="blocked"))throw new Error("Invalid release assessment.");
      setAssessment(gateAssessment);
      const response=await fetch(url,options);
      if(response.status===409){setMessage("Release assessment loaded. Evidence history requires valid scoped test credentials.");return;}
      if(!response.ok)throw new Error("Unable to load evidence records.");
      const data:Evidence[]=await response.json();
      if(!Array.isArray(data)||data.some(r=>!r||typeof r.id!=="string"||typeof r.evidence_sha256!=="string"||!/^[a-f0-9]{64}$/.test(r.evidence_sha256)||!Object.hasOwn(requirements,r.requirement)||r.provider_certified!==false||r.dispatch_enabled!==false||r.posting_enabled!==false||typeof r.current_revision!=="boolean"||!["submitted","reviewed","rejected"].includes(r.status)))throw new Error("Invalid certification response.");
      setRows(data);setLoaded(true);
    }catch(error){setMessage(error instanceof Error?error.message:"Certification request failed.");}
    finally{setBusy(false);}
  }
  function submit(e:FormEvent<HTMLFormElement>){e.preventDefault();void run("POST");}
  return <div className="w-full space-y-5">
    <PageHeader title="iVeri certification evidence" description="Internal review records only. No provider authorization or payment activation."/>
    <Link href="/dashboard/providers/iveri" className="text-sm underline">Back to iVeri configuration</Link>
    <form onSubmit={submit} className="rounded-2xl border border-border bg-card p-5 space-y-4">
      <div className="grid gap-4 md:grid-cols-2">
        <label className="text-sm font-semibold">Merchant ID<input required value={merchant} disabled={busy} className={field} onChange={e=>{setMerchant(e.target.value);reset();}}/></label>
        <label className="text-sm font-semibold">Internal test application ID<input required value={application} disabled={busy} className={field} onChange={e=>{setApplication(e.target.value);reset();}}/></label>
        <label className="text-sm font-semibold">Certification requirement<select value={requirement} disabled={busy} className={field} onChange={e=>setRequirement(e.target.value as Requirement)}>{Object.entries(requirements).map(([key,label])=><option key={key} value={key}>{label}</option>)}</select></label>
        <label className="text-sm font-semibold">Evidence SHA-256 fingerprint<input required pattern="[a-fA-F0-9]{64}" maxLength={64} autoComplete="off" value={digest} disabled={busy} className={field} onChange={e=>setDigest(e.target.value)}/></label>
      </div>
      <p className="text-sm text-muted-foreground">Enter only a document fingerprint, not credentials or the document contents. Keep the original document in your approved evidence repository for independent review.</p>
      <div className="flex flex-wrap gap-2">
        <button type="button" disabled={busy||!scoped} onClick={()=>void run("GET")} className="rounded-xl border px-4 py-2 text-sm">Load evidence</button>
        <button type="submit" disabled={busy||!scoped} className="rounded-xl border px-4 py-2 text-sm font-semibold">Submit fingerprint</button>
      </div>
      {message&&<p role="status" className="text-sm">{message}</p>}
    </form>
    {assessment&&<section className="rounded-2xl border border-border bg-card p-5 space-y-4">
      <h2 className="font-bold">Release assessment — NO GO</h2>
      <p className="text-sm">Local configuration: {assessment.local_configuration_ready?"Ready for offline checks":"Blocked"}. This does not authorize provider transactions.</p>
      <div className="grid gap-2 md:grid-cols-2">{Object.entries(assessment.local_checks).map(([key,state])=><div key={key} className="flex justify-between gap-2 border-b border-border py-2 text-sm"><span>{key.replaceAll("_"," ")}</span><span className="font-medium capitalize">{state}</span></div>)}</div>
      <h3 className="font-semibold">External release blockers</h3>
      <div className="space-y-2">{assessment.external_blockers.map(b=><div key={b.requirement} className="flex flex-wrap justify-between gap-2 border-b border-border py-2 text-sm"><span>{b.requirement.replaceAll("_"," ")}</span><span>{b.internal_state.replaceAll("_"," ")} · Unverified externally</span></div>)}</div>
    </section>}
    {loaded&&<section className="rounded-2xl border border-border bg-card p-5 space-y-3">
      <h2 className="font-bold">Evidence history (latest 100)</h2>
      {!rows.length?<p className="text-sm text-muted-foreground">No evidence records found.</p>:<div className="overflow-x-auto"><table className="w-full text-left text-sm"><thead><tr>{["Requirement","SHA-256 fingerprint","Internal review","Credential revision","Action"].map(t=><th key={t} className="p-2">{t}</th>)}</tr></thead><tbody>{rows.map(row=><tr key={row.id} className="border-t border-border"><td className="p-2">{requirements[row.requirement]}</td><td className="p-2 max-w-xs break-all font-mono text-xs">{row.evidence_sha256}</td><td className="p-2 capitalize">{row.status}</td><td className="p-2">{row.current_revision?"Current":"Outdated"}</td><td className="p-2">{row.current_revision&&row.status==="submitted"&&<div className="flex flex-wrap gap-2">{(["reviewed","rejected"] as const).map(decision=><button key={decision} type="button" disabled={busy} className="rounded-lg border px-3 py-1" onClick={()=>{if(window.confirm(decision==="reviewed"?"Confirm independent review of the original evidence document? This does not certify or activate payments.":"Reject this evidence record?"))void run("POST",{id:row.id,decision});}}>{decision==="reviewed"?"Record review":"Reject"}</button>)}</div>}</td></tr>)}</tbody></table></div>}
      <p className="text-sm font-semibold">Provider certification unverified. Network dispatch and financial posting disabled.</p>
    </section>}
  </div>;
}
