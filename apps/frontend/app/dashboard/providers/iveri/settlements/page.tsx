"use client";
import {useState} from "react";
import Link from "next/link";
import {PageHeader} from "@/components/dashboard/page-header";
import SettlementTable,{isCase,type SettlementCase} from "@/components/business/iveri-settlement-table";
const API=process.env.NEXT_PUBLIC_API_BASE??"/api/v1";
const field="mt-1 h-11 w-full rounded-xl border border-border bg-background px-3 text-sm";
function csrf(){
  const cookie=document.cookie.split(";").map(x=>x.trim()).find(x=>x.startsWith("ipb_csrf="));
  return cookie?decodeURIComponent(cookie.slice(9)):"";
}
export default function SettlementsPage(){
  const [merchant,setMerchant]=useState("");
  const [application,setApplication]=useState("");
  const [rows,setRows]=useState<SettlementCase[]|null>(null);
  const [busy,setBusy]=useState(false);
  const [message,setMessage]=useState("");
  const scoped=!!merchant.trim()&&!!application.trim();
  function reset(){setRows(null);setMessage("");}
  async function run(review?:{id:string;version:number;accept:boolean}){
    if(!scoped||busy)return;
    setBusy(true);setMessage("");setRows(null);
    const url=API+"/admin/iveri/merchants/"+encodeURIComponent(merchant.trim())+
      "/applications/"+encodeURIComponent(application.trim())+"/settlement-cases";
    const options={credentials:"include" as const,cache:"no-store" as const,headers:{"Content-Type":"application/json","X-CSRF-Token":csrf()}};
    try{
      if(review){
        const response=await fetch(url+"/"+encodeURIComponent(review.id)+"/review",
          {...options,method:"POST",body:JSON.stringify({version:review.version,accept:review.accept})});
        if(!response.ok)throw new Error(response.status===409?"Review conflict: a different administrator must review open evidence at the current version.":"Review request rejected.");
        if(!isCase(await response.json()))throw new Error("Invalid review response.");
        setMessage("Internal review recorded. Settlement and financial posting remain unverified and disabled.");
      }
      const response=await fetch(url,options);
      if(!response.ok)throw new Error("Unable to load settlement cases. Verify application and administrator permissions.");
      const result:unknown=await response.json();
      if(!Array.isArray(result)||!result.every(isCase))throw new Error("Invalid settlement response.");
      setRows(result);
    }catch(error){setMessage(error instanceof Error?error.message:"Settlement request failed.");}
    finally{setBusy(false);}
  }
  return <div className="w-full space-y-5">
    <PageHeader title="iVeri settlement review" description="Internal reconciliation evidence only. Review never verifies a bank deposit or enables posting."/>
    <Link href="/dashboard/providers/iveri" className="text-sm underline">Back to iVeri configuration</Link>
    <section className="rounded-2xl border border-border bg-card p-5 space-y-4">
      <div className="grid gap-4 md:grid-cols-2">
        <label className="text-sm font-semibold">Merchant ID<input className={field} value={merchant} disabled={busy} onChange={e=>{setMerchant(e.target.value);reset();}}/></label>
        <label className="text-sm font-semibold">Internal test application ID<input className={field} value={application} disabled={busy} onChange={e=>{setApplication(e.target.value);reset();}}/></label>
      </div>
      <button type="button" className="rounded-xl border px-4 py-2 text-sm" disabled={busy||!scoped} onClick={()=>void run()}>{busy?"Working…":"Load settlement cases"}</button>
      {message&&<p role="status" className="text-sm">{message}</p>}
    </section>
    {rows&&<section className="rounded-2xl border border-border bg-card p-5 space-y-3">
      <h2 className="font-bold">Latest 50 cases</h2>
      <p className="text-sm text-muted-foreground">Review the original evidence in the approved evidence repository before recording a decision. Cases are submitted via the administrator API.</p>
      <SettlementTable rows={rows} actions={row=>row.state==="open"?<div className="flex flex-wrap gap-2">{[true,false].map(accept=><button type="button" key={String(accept)} disabled={busy} className="rounded-lg border px-3 py-2 text-sm" onClick={()=>{if(window.confirm(accept?"Confirm independent review of the original evidence? This does not authorize settlement.":"Reject this evidence record?"))void run({id:row.id,version:row.version,accept});}}>{accept?"Record review":"Reject evidence"}</button>)}</div>:null}/>
    </section>}
  </div>;
}
