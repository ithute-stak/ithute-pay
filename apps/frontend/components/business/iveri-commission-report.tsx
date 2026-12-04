"use client";
import {useState} from "react";
const API=process.env.NEXT_PUBLIC_API_BASE??"/api/v1";
type Application={id:string;name:string;environment:string;status:string};
type Bucket={operation:string;current_state:string;count:number;quoted_provider_cost_minor:number;quoted_commission_minor:number};
type Report={starts_on:string;ends_on:string;currency:"LSL";source:"offline_fixture";quoted_count:number;summary:Bucket[];billable_minor:0;recognized_revenue_minor:0;invoice_issued:false;posting_enabled:false;execution_authorized:false};
const money=(n:number)=>"M"+(n/100).toLocaleString("en-LS",{minimumFractionDigits:2,maximumFractionDigits:2});
const field="mt-1 h-11 w-full rounded-xl border border-border bg-background px-3 text-sm";
export default function CommissionReport({merchantId,applications}:{merchantId:string;applications:Application[]}){
  const [application,setApplication]=useState("");
  const [start,setStart]=useState("");
  const [end,setEnd]=useState("");
  const [report,setReport]=useState<Report|null>(null);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const eligible=applications.filter(a=>a.environment==="test"&&a.status==="active");
  const ready=eligible.some(a=>a.id===application)&&!!start&&!!end&&start<=end;
  function reset(){setReport(null);setError("");}
  async function run(download=false){
    if(!ready||busy)return;
    setBusy(true);setError("");if(!download)setReport(null);
    const query=new URLSearchParams({starts_on:start,ends_on:end,output:download?"csv":"json"});
    try{
      const response=await fetch(API+"/tenant-portal/merchants/"+encodeURIComponent(merchantId)+
        "/applications/"+encodeURIComponent(application)+"/iveri/commission-statement?"+query,
        {credentials:"include",cache:"no-store"});
      if(!response.ok)throw new Error("Report unavailable. Select an active test application and a period of at most 93 days.");
      if(download){
        if(!response.headers.get("content-type")?.startsWith("text/csv"))throw new Error("Unexpected export format.");
        const blob=await response.blob();
        const url=URL.createObjectURL(blob);
        const link=document.createElement("a");link.href=url;link.download="iveri-quotation-preview.csv";
        document.body.appendChild(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
      }else{
        const data:Report=await response.json();
        if(data.currency!=="LSL"||data.source!=="offline_fixture"||data.starts_on!==start||data.ends_on!==end||
           data.billable_minor!==0||data.recognized_revenue_minor!==0||data.invoice_issued!==false||
           data.posting_enabled!==false||data.execution_authorized!==false||
           !Number.isSafeInteger(data.quoted_count)||data.quoted_count<0||!Array.isArray(data.summary)||
           data.summary.some(r=>typeof r.operation!=="string"||typeof r.current_state!=="string"||
             ![r.count,r.quoted_provider_cost_minor,r.quoted_commission_minor].every(n=>Number.isSafeInteger(n)&&n>=0)))
          throw new Error("Unexpected quotation report.");
        setReport(data);
      }
    }catch(e){setError(e instanceof Error?e.message:"Report unavailable.");}
    finally{setBusy(false);}
  }
  return <section className="rounded-2xl border border-border bg-card p-5 md:col-span-2 space-y-4">
    <h2 className="text-lg font-bold">iVeri commission quotation statements</h2>
    <p className="text-sm text-muted-foreground">Offline previews only. Not earned revenue, invoices or amounts due. Dates refer to quotation creation in Africa/Maseru; lifecycle states are current.</p>
    <div className="grid gap-3 md:grid-cols-3">
      <label className="text-sm">Test application<select className={field} value={application} disabled={busy} onChange={e=>{setApplication(e.target.value);reset();}}><option value="">Select application</option>{eligible.map(a=><option value={a.id} key={a.id}>{a.name}</option>)}</select></label>
      <label className="text-sm">From date<input type="date" className={field} value={start} disabled={busy} onChange={e=>{setStart(e.target.value);reset();}}/></label>
      <label className="text-sm">To date<input type="date" className={field} value={end} disabled={busy} onChange={e=>{setEnd(e.target.value);reset();}}/></label>
    </div>
    {!eligible.length&&<p className="text-sm">No active test applications available.</p>}
    <div className="flex flex-wrap gap-2"><button type="button" disabled={!ready||busy} className="rounded-xl border px-4 py-2 text-sm" onClick={()=>void run()}>Load quotation statement</button><button type="button" disabled={!ready||busy} className="rounded-xl border px-4 py-2 text-sm" onClick={()=>void run(true)}>Download CSV preview</button></div>
    {error&&<p role="alert" className="text-sm">{error}</p>}
    {report&&<><div className="grid gap-3 sm:grid-cols-3">{[["Quoted records",String(report.quoted_count)],["Billable amount",money(0)],["Recognized revenue",money(0)]].map(([label,value])=><div key={label} className="rounded-xl border p-3"><p className="text-xs text-muted-foreground">{label}</p><p className="text-xl font-semibold">{value}</p></div>)}</div>
      {!report.summary.length?<p className="text-sm">No quotations in this period.</p>:<div className="overflow-x-auto"><table className="w-full text-left text-sm"><thead><tr>{["Service","Current state","Count","Quoted provider fees","Quoted commission"].map(h=><th key={h} className="p-2">{h}</th>)}</tr></thead><tbody>{report.summary.map(r=><tr key={r.operation+"-"+r.current_state} className="border-t border-border"><td className="p-2 capitalize">{r.operation.replaceAll("_"," ")}</td><td className="p-2 capitalize">{r.current_state.replaceAll("_"," ")}</td><td className="p-2">{r.count}</td><td className="p-2">{money(r.quoted_provider_cost_minor)}</td><td className="p-2">{money(r.quoted_commission_minor)}</td></tr>)}</tbody></table></div>}</>}
  </section>;
}
