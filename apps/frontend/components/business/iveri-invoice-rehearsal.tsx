"use client";
import {useEffect,useState} from "react";
import {money} from "@/components/business/iveri-billing-preview";
const API=process.env.NEXT_PUBLIC_API_BASE??"/api/v1";
type Invoice={id:string;reference:string;simulated_total_minor:number;simulated_paid_minor:number;simulated_outstanding_minor:number;source:string;billable_minor:number;recognized_revenue_minor:number;invoice_issued:boolean;posting_enabled:boolean;execution_authorized:boolean};
function valid(x:unknown):x is Invoice{
 if(!x||typeof x!=="object")return false;
 const r=x as Invoice;
 return typeof r.id==="string"&&typeof r.reference==="string"&&r.source==="synthetic_rehearsal"&&r.billable_minor===0&&r.recognized_revenue_minor===0&&r.invoice_issued===false&&r.posting_enabled===false&&r.execution_authorized===false&&[r.simulated_total_minor,r.simulated_paid_minor,r.simulated_outstanding_minor].every(n=>Number.isSafeInteger(n)&&n>=0)&&r.simulated_total_minor===r.simulated_paid_minor+r.simulated_outstanding_minor;
}
export default function InvoiceRehearsal({merchant,application}:{merchant:string;application:string}){
 const [rows,setRows]=useState<Invoice[]|null>(null);
 const [amount,setAmount]=useState("");
 const [selected,setSelected]=useState("");
 const [busy,setBusy]=useState(false);
 const [notice,setNotice]=useState("");
 const [reference,setReference]=useState("");
 const [pending,setPending]=useState<{id:string;minor:number}|null>(null);
 const base=API+"/admin/iveri/merchants/"+encodeURIComponent(merchant.trim())+"/applications/"+encodeURIComponent(application.trim())+"/synthetic-invoices";
 const storageKey="ithutepay:synthetic-invoice-retry:"+merchant.trim()+":"+application.trim();
 const [ready,setReady]=useState(false);
 useEffect(()=>{
  try{
   const raw=sessionStorage.getItem(storageKey);
   if(raw){
    const p=JSON.parse(raw);
    if(typeof p.reference!=="string"||typeof p.id!=="string"||!Number.isSafeInteger(p.minor)||p.minor<=0||p.minor>999999999999)throw new Error("Invalid retry record");
    setReference(p.reference);setPending({id:p.id,minor:p.minor});setSelected(p.id);setAmount((p.minor/100).toFixed(2));
   }
   setReady(true);
  }catch{setNotice("Retry storage unavailable. Writes disabled to prevent duplicate operations.");}
 },[storageKey]);
 const minor=/^\d{1,10}(\.\d{1,2})?$/.test(amount)?Math.round(Number(amount)*100):0;
 async function run(write=false){
  if(!ready||busy||!merchant.trim()||!application.trim())return;
  setBusy(true);setNotice("");
  try{
   const cookie=document.cookie.split(";").map(x=>x.trim()).find(x=>x.startsWith("ipb_csrf="));
   const options={credentials:"include" as const,cache:"no-store" as const,headers:{"Content-Type":"application/json","X-CSRF-Token":cookie?decodeURIComponent(cookie.slice(9)):""}};
   if(write){
    if(!minor||minor>999999999999)return;
    const key=reference||crypto.randomUUID();
    sessionStorage.setItem(storageKey,JSON.stringify({reference:key,id:selected,minor}));
    setReference(key);setPending({id:selected,minor});
    const response=await fetch(base+(selected?"/"+encodeURIComponent(selected)+"/payments":""),{...options,method:"POST",body:JSON.stringify({reference:key,amount_minor:minor})});
    if(!response.ok)throw new Error("Rehearsal rejected. Retry the same request or discard it explicitly.");
    if(!valid(await response.json()))throw new Error("Unexpected rehearsal response.");
    sessionStorage.removeItem(storageKey);
    setReference("");setPending(null);setAmount("");setSelected("");setNotice("Synthetic operation recorded. No money moved.");
   }
   const response=await fetch(base,options);
   if(!response.ok)throw new Error("Unable to load scoped invoices.");
   const data:unknown=await response.json();
   if(!Array.isArray(data)||!data.every(valid))throw new Error("Invalid invoice list.");
   setRows(data);
  }catch(e){setNotice(e instanceof Error?e.message:"Request failed.");}
  finally{setBusy(false);}
 }
 const total=(key:"simulated_total_minor"|"simulated_paid_minor"|"simulated_outstanding_minor")=>rows?.reduce((sum,r)=>sum+r[key],0)??0;
 return <section className="rounded-2xl border border-border bg-card p-5 space-y-4">
 <h2 className="font-semibold">Synthetic invoice rehearsal</h2>
 <p className="text-sm">Simulation only. No real invoices, revenue recognition or payment execution. Totals cover the latest 100 records.</p>
 {rows&&<div className="grid gap-3 md:grid-cols-3">{(["simulated_total_minor","simulated_paid_minor","simulated_outstanding_minor"] as const).map((k,i)=><div key={k} className="rounded-xl border p-4"><p className="text-sm">{["Simulated invoiced","Simulated paid","Simulated outstanding"][i]}</p><p className="text-xl font-semibold">{money(total(k))}</p></div>)}</div>}
 <button type="button" className="rounded-xl border px-4 py-2 text-sm" disabled={busy||!merchant.trim()||!application.trim()} onClick={()=>void run()}>Load synthetic invoices</button>
 <div className="grid gap-3 md:grid-cols-2">
 <label className="text-sm">Operation<select className="mt-1 w-full rounded-xl border bg-background p-3" value={selected} disabled={busy||!!pending} onChange={e=>setSelected(e.target.value)}><option value="">Create synthetic invoice</option>{selected&&!rows?.some(r=>r.id===selected)&&<option value={selected}>Pending payment allocation</option>}{rows?.filter(r=>r.simulated_outstanding_minor>0||r.id===selected).map(r=><option key={r.id} value={r.id}>Allocate to {r.reference} ({money(r.simulated_outstanding_minor)})</option>)}</select></label>
 <label className="text-sm">Amount (LSL)<input className="mt-1 w-full rounded-xl border bg-background p-3" inputMode="decimal" value={amount} disabled={busy||!!pending} onChange={e=>setAmount(e.target.value)}/></label>
 </div>
 <button type="button" className="rounded-xl border px-4 py-2 text-sm" disabled={!ready||busy||!minor||minor>999999999999||!merchant.trim()||!application.trim()} onClick={()=>void run(true)}>{pending?"Retry same request":selected?"Simulate payment":"Create synthetic invoice"}</button>
 {pending&&<button type="button" className="ml-2 rounded-xl border px-4 py-2 text-sm" disabled={busy} onClick={()=>{if(window.confirm("Discard retry reference? Reload invoices to check whether the previous request succeeded.")){try{sessionStorage.removeItem(storageKey);}catch{setNotice("Unable to clear retry storage.");return;}setPending(null);setReference("");setRows(null);setSelected("");setAmount("");}}}>Discard retry</button>}
 {notice&&<p role="status" className="text-sm">{notice}</p>}
 {rows&&<div className="overflow-x-auto"><table className="w-full text-sm"><thead><tr className="text-left"><th>Reference</th><th>Invoiced</th><th>Paid</th><th>Outstanding</th><th>Status</th></tr></thead><tbody>{rows.map(r=><tr key={r.id} className="border-t"><td className="py-3">{r.reference}</td><td>{money(r.simulated_total_minor)}</td><td>{money(r.simulated_paid_minor)}</td><td>{money(r.simulated_outstanding_minor)}</td><td>{r.simulated_outstanding_minor===0?"Simulated settled":r.simulated_paid_minor?"Simulated partial":"Simulated open"}</td></tr>)}</tbody></table></div>}
 </section>;
}
