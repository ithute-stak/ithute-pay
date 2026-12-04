"use client";
import {useState} from "react";
import BillingPreview,{isPreview,isDetail,money,type Preview,type Detail} from "./iveri-billing-preview";
const API=process.env.NEXT_PUBLIC_API_BASE??"/api/v1";
type Application={id:string;name:string;environment:string;status:string};
export default function ReviewedStatements({merchantId,applications}:{merchantId:string;applications:Application[]}){
 const [application,setApplication]=useState("");
 const [rows,setRows]=useState<Preview[]|null>(null);
 const [detail,setDetail]=useState<Detail|null>(null);
 const [busy,setBusy]=useState(false);
 const [error,setError]=useState("");
 const eligible=applications.filter(a=>a.environment==="test"&&a.status==="active");
 const ready=eligible.some(a=>a.id===application);
 async function load(id?:string){
  if(!ready||busy)return;
  setBusy(true);setError("");setDetail(null);if(!id)setRows(null);
  const url=API+"/tenant-portal/merchants/"+encodeURIComponent(merchantId)+"/applications/"+encodeURIComponent(application)+"/iveri/billing-previews";
  try{
   const response=await fetch(url+(id?"/"+encodeURIComponent(id):""),{credentials:"include",cache:"no-store"});
   if(!response.ok)throw new Error("Reviewed statement unavailable.");
   const data=await response.json();
   if(id){
    if(!isDetail(data)||data.id!==id||data.review_state!=="reviewed"||data.historical_preview!==true)throw new Error("Invalid reviewed preview.");
    setDetail(data);
   }else{
    if(!Array.isArray(data)||!data.every(x=>x?.review_state==="reviewed"&&x?.historical_preview===true&&isPreview(x)))throw new Error("Invalid reviewed statement list.");
    setRows(data);
   }
  }catch(e){setError(e instanceof Error?e.message:"Unable to load reviewed statements.");}
  finally{setBusy(false);}
 }
 return <section className="rounded-2xl border border-border bg-card p-5 md:col-span-2 space-y-3">
 <h2 className="text-lg font-bold">iVeri reviewed monthly statements</h2>
 <p className="text-sm text-muted-foreground">Historical, independently reviewed quotation previews only. Review does not confirm settlement, current balances or payment obligations.</p>
 <div className="flex flex-wrap items-end gap-3">
 <label className="text-sm">Test application<select className="mt-1 block h-11 rounded-xl border border-border bg-background px-3" value={application} disabled={busy} onChange={e=>{setApplication(e.target.value);setRows(null);setDetail(null);setError("");}}><option value="">Select application</option>{eligible.map(a=><option key={a.id} value={a.id}>{a.name}</option>)}</select></label>
 <button type="button" className="rounded-xl border px-4 py-2 text-sm" disabled={!ready||busy} onClick={()=>void load()}>Load reviewed statements</button>
 </div>
 {error&&<p role="alert" className="text-sm">{error}</p>}
 {rows&&<div className="space-y-2"><p className="text-sm">{rows.length} displayed previews (latest 100)</p>{!rows.length&&<p className="text-sm">No reviewed statements available.</p>}{rows.map(row=><div key={row.id} className="flex flex-wrap items-center justify-between gap-2 border-t border-border py-3 text-sm"><span>{row.starts_on} to {row.ends_on} · Revision {row.revision} · {money(row.quoted_commission_minor)} quoted</span><button type="button" disabled={busy} className="rounded-lg border px-3 py-1" onClick={()=>void load(row.id)}>View reviewed preview</button></div>)}</div>}
 {detail&&<BillingPreview detail={detail}/>}
 </section>;
}
