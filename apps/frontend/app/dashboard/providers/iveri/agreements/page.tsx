"use client";
import { useState, type FormEvent } from "react";
import Link from "next/link";
import { PageHeader } from "@/components/dashboard/page-header";

const API = process.env.NEXT_PUBLIC_API_BASE ?? "/api/v1";
const defaults = {card_rate:"1", recurring_rate:"1", batch_rate:"1", pos_rate:"0.75", refund_fee:"5"};
type Terms = typeof defaults;
type Agreement = Terms & {id:string; merchant_id:string; version:number; status:string; posting_enabled:false};
const labels: Record<keyof Terms,string> = {card_rate:"Card collection (%)",recurring_rate:"Recurring (%)",batch_rate:"Batch (%)",pos_rate:"POS (%)",refund_fee:"Refund fee (LSL)"};
const field = "mt-1 h-11 w-full rounded-xl border border-border bg-background px-3 text-sm";
function csrf() {
  const cookie = document.cookie.split(";").map(x=>x.trim()).find(x=>x.startsWith("ipb_csrf="));
  return cookie ? decodeURIComponent(cookie.slice(9)) : "";
}

export default function AgreementsPage(){
  const [merchant,setMerchant] = useState("");
  const [terms,setTerms] = useState<Terms>(defaults);
  const [rows,setRows] = useState<Agreement[]>([]);
  const [loaded,setLoaded] = useState(false);
  const [busy,setBusy] = useState(false);
  const [message,setMessage] = useState("");
  async function run(method:"GET"|"POST", approval?:string){
    setBusy(true);setMessage("");
    const id=merchant.trim();
    const url=API+"/admin/iveri/agreements/"+encodeURIComponent(id);
    const options={credentials:"include" as const,cache:"no-store" as const,headers:{"Content-Type":"application/json","X-CSRF-Token":csrf()}};
    try{
      if(method==="POST"){
        const result=await fetch(url+(approval?"/"+encodeURIComponent(approval)+"/approve":""),{...options,method,body:approval?undefined:JSON.stringify(terms)});
        if(!result.ok) throw new Error(result.status===409?"Agreement conflict or independent approval required.":"Agreement request rejected.");
        setMessage(approval?"Agreement approved. Financial posting remains disabled.":"New agreement proposed. A different administrator must approve it.");
      }
      const response=await fetch(url,options);
      if(!response.ok) throw new Error("Unable to load merchant agreements.");
      const data:Agreement[]=await response.json();
      if(!Array.isArray(data)||data.some(r=>r.merchant_id!==id||r.posting_enabled!==false)) throw new Error("Invalid agreement response.");
      setRows(data);setLoaded(true);
    }catch(error){setRows([]);setLoaded(false);setMessage(error instanceof Error?error.message:"Request failed.");}
    finally{setBusy(false);}
  }
  function submit(e:FormEvent<HTMLFormElement>){e.preventDefault();void run("POST");}
  return <div className="w-full space-y-5">
    <PageHeader title="iVeri commercial agreements" description="Propose and independently approve merchant-specific test rates. No financial posting."/>
    <Link href="/dashboard/providers/iveri" className="text-sm underline">Back to iVeri configuration</Link>
    <form onSubmit={submit} className="rounded-2xl border border-border bg-card p-5 space-y-4">
      <label className="text-sm font-semibold">Merchant ID<input required className={field} value={merchant} disabled={busy} onChange={e=>{setMerchant(e.target.value);setRows([]);setLoaded(false);setMessage("");}}/></label>
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {(Object.keys(defaults) as (keyof Terms)[]).map(key=><label key={key} className="text-sm font-semibold">{labels[key]}<input required type="number" min="0" max={key==="refund_fee"?"9999999999.99":"100"} step={key==="refund_fee"?"0.01":"0.0001"} className={field} value={terms[key]} disabled={busy} onChange={e=>setTerms(old=>({...old,[key]:e.target.value}))}/></label>)}
      </div>
      <p className="text-sm text-muted-foreground">Provider costs are separate. Approval never activates card processing.</p>
      <div className="flex flex-wrap gap-2">
        <button type="button" disabled={busy||!merchant.trim()} onClick={()=>void run("GET")} className="rounded-xl border px-4 py-2 text-sm">Load agreements</button>
        <button type="submit" disabled={busy} className="rounded-xl border px-4 py-2 text-sm font-semibold">Propose agreement</button>
      </div>
      {message&&<p role="status" className="text-sm">{message}</p>}
    </form>
    {loaded&&<section className="rounded-2xl border border-border bg-card p-5">
      <h2 className="font-bold">Agreement history (latest 100)</h2>
      {!rows.length?<p className="mt-3 text-sm text-muted-foreground">No agreements. Default rates apply to new test pricing.</p>:<div className="overflow-x-auto"><table className="mt-3 w-full text-left text-sm"><thead><tr>{["Version","Status","Card %","Recurring %","Batch %","POS %","Refund (LSL)","Action"].map(t=><th key={t} className="p-2">{t}</th>)}</tr></thead><tbody>{rows.map(row=><tr key={row.id} className="border-t border-border">{[row.version,row.status,row.card_rate,row.recurring_rate,row.batch_rate,row.pos_rate,row.refund_fee].map((v,i)=><td key={i} className="p-2">{v}</td>)}<td className="p-2">{row.status==="draft"&&<button disabled={busy} className="rounded-lg border px-3 py-1" onClick={()=>{if(window.confirm("Approve this version and retire the previous approved version?"))void run("POST",row.id);}}>Approve</button>}</td></tr>)}</tbody></table></div>}
    </section>}
  </div>;
}
