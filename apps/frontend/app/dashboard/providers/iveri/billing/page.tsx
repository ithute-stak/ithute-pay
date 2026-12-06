"use client";
import {useState} from "react";
import Link from "next/link";
import InvoiceRehearsal from "@/components/business/iveri-invoice-rehearsal";
import {PageHeader} from "@/components/dashboard/page-header";
import BillingPreview,{isPreview,isDetail,money,type Preview,type Detail} from "@/components/business/iveri-billing-preview";
const API=process.env.NEXT_PUBLIC_API_BASE??"/api/v1";
const field="mt-1 h-11 w-full rounded-xl border border-border bg-background px-3 text-sm";
const reasons=["evidence_matched","history_changed","evidence_incomplete","other_discrepancy"] as const;
function csrf(){
 const cookie=document.cookie.split(";").map(x=>x.trim()).find(x=>x.startsWith("ipb_csrf="));
 return cookie?decodeURIComponent(cookie.slice(9)):"";
}
export default function BillingPage(){
 const [tab,setTab]=useState<"previews"|"invoices">("previews");
 const [merchant,setMerchant]=useState("");
 const [application,setApplication]=useState("");
 const [month,setMonth]=useState("");
 const [rows,setRows]=useState<Preview[]|null>(null);
 const [detail,setDetail]=useState<Detail|null>(null);
 const [busy,setBusy]=useState(false);
 const [notice,setNotice]=useState("");
 const scoped=!!merchant.trim()&&!!application.trim();
 function reset(){setRows(null);setDetail(null);setNotice("");}
 async function run(action:"list"|"prepare"|"detail"|"submit"|"review"|"correct",id?:string,reason?:typeof reasons[number]){
  if(!scoped||busy)return;
  const version=detail?.review?.version;
  const expectedDigest=detail?.evidence_sha256;
  setBusy(true);setNotice("");setDetail(null);
  const base=API+"/admin/iveri/merchants/"+encodeURIComponent(merchant.trim())+"/applications/"+encodeURIComponent(application.trim())+"/billing-previews";
  const options={credentials:"include" as const,cache:"no-store" as const,headers:{"Content-Type":"application/json","X-CSRF-Token":csrf()}};
  try{
   let selected=id;
   if(action==="prepare"||action==="submit"||action==="review"||action==="correct"){
    const suffix=action==="prepare"?"":"/"+encodeURIComponent(id??"")+"/"+action;
    const body=action==="prepare"?JSON.stringify({month:month+"-01"}):action==="review"?JSON.stringify({version,reason}):action==="correct"?JSON.stringify({expected_digest:expectedDigest}):undefined;
    const response=await fetch(base+suffix,{...options,method:"POST",body});
    if(!response.ok)throw new Error(response.status===409?"Conflict: check closed month, evidence history and independent reviewer requirements.":"Billing operation rejected.");
    const result=await response.json();
    if(action==="prepare"||action==="correct"){
     if(!isPreview(result))throw new Error("Unexpected preview response.");
     selected=result.id;
    }else if(result.preview_id!==id||result.invoice_issued!==false||result.posting_enabled!==false||result.billable_minor!==0){
     throw new Error("Unexpected review response.");
    }
    setNotice("Operation recorded. Billing and financial posting remain disabled.");
   }
   const listing=await fetch(base,options);
   if(!listing.ok)throw new Error("Unable to load scoped billing previews.");
   const result:unknown=await listing.json();
   if(!Array.isArray(result)||!result.every(isPreview))throw new Error("Invalid preview list.");
   setRows(result);
   if(selected){
    const response=await fetch(base+"/"+encodeURIComponent(selected),options);
    if(!response.ok)throw new Error("Preview unavailable.");
    const item:unknown=await response.json();
    if(!isDetail(item)||item.id!==selected)throw new Error("Invalid frozen preview.");
    setDetail(item);
   }
  }catch(e){setNotice(e instanceof Error?e.message:"Billing request failed.");}
  finally{setBusy(false);}
 }
 return <div className="w-full space-y-5">
 <PageHeader title="iVeri billing administration" description="Review non-billable monthly statements and rehearse invoice allocations."/>
 <Link href="/dashboard/providers/iveri" className="text-sm underline">Back to iVeri configuration</Link>
 <div className="flex flex-wrap gap-2" aria-label="Billing sections">{(["previews","invoices"] as const).map(t=><button key={t} type="button" aria-pressed={tab===t} disabled={busy} className={"rounded-xl border px-4 py-2 text-sm "+(tab===t?"bg-primary text-primary-foreground":"bg-card")} onClick={()=>setTab(t)}>{t==="previews"?"Billing previews":"Invoice rehearsal"}</button>)}</div>
 <section className="rounded-2xl border border-border bg-card p-5 space-y-4">
 <div className="grid gap-4 md:grid-cols-3">
 <label className="text-sm">Merchant ID<input className={field} value={merchant} disabled={busy} onChange={e=>{setMerchant(e.target.value);reset();}}/></label>
 <label className="text-sm">Internal test application ID<input className={field} value={application} disabled={busy} onChange={e=>{setApplication(e.target.value);reset();}}/></label>
 {tab==="previews"&&<label className="text-sm">Closed calendar month<input type="month" className={field} value={month} disabled={busy} onChange={e=>setMonth(e.target.value)}/></label>}
 </div>
 {tab==="previews"&&<div className="flex flex-wrap gap-2"><button type="button" disabled={!scoped||busy} className="rounded-xl border px-4 py-2 text-sm" onClick={()=>void run("list")}>Load previews</button><button type="button" disabled={!scoped||busy||!month} className="rounded-xl border px-4 py-2 text-sm" onClick={()=>void run("prepare")}>Prepare monthly preview</button></div>}
 {notice&&<p role="status" className="text-sm">{notice}</p>}
 </section>
 {tab==="invoices"&&<InvoiceRehearsal key={merchant+"|"+application} merchant={merchant} application={application}/>}
 {tab==="previews"&&rows&&<section className="rounded-2xl border border-border bg-card p-5 space-y-2"><h2 className="font-semibold">Latest 100 previews</h2>{!rows.length&&<p className="text-sm">No previews available.</p>}{rows.map(row=><div key={row.id} className="flex flex-wrap justify-between gap-2 border-t border-border py-3 text-sm"><span>{row.starts_on} to {row.ends_on} · Revision {row.revision} · {row.quoted_count} quotations · {money(row.quoted_commission_minor)} quoted</span><button type="button" className="rounded-lg border px-3 py-1" disabled={busy} onClick={()=>void run("detail",row.id)}>View frozen preview</button></div>)}</section>}
 {tab==="previews"&&detail&&<section className="space-y-3"><BillingPreview detail={detail}/>
 {detail.review?.state==="rejected"&&detail.review.decision_reason==="history_changed"&&<button type="button" disabled={busy} className="rounded-lg border px-4 py-2 text-sm" onClick={()=>{if(window.confirm("Prepare a new non-billable revision from current quotation history? The rejected original is retained and the new revision requires independent review."))void run("correct",detail.id);}}>Prepare correction revision</button>}
 {!detail.review&&<button type="button" disabled={busy} className="rounded-lg border px-4 py-2 text-sm" onClick={()=>void run("submit",detail.id)}>Submit for independent review</button>}
 {detail.review?.state==="submitted"&&<div className="flex flex-wrap gap-2">{reasons.map(reason=><button type="button" key={reason} disabled={busy} className="rounded-lg border px-3 py-2 text-sm capitalize" onClick={()=>{if(window.confirm("Record independent review: "+reason.replaceAll("_"," ")+"? This does not issue an invoice."))void run("review",detail.id,reason);}}>{reason.replaceAll("_"," ")}</button>)}</div>}
 </section>}
 </div>;
}
