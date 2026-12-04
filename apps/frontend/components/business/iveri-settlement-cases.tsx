"use client";
import { useEffect,useState } from "react";
import SettlementTable,{isCase,type SettlementCase} from "./iveri-settlement-table";
const API=process.env.NEXT_PUBLIC_API_BASE??"/api/v1";
type Result={cases:SettlementCase[];truncated:boolean;posting_enabled:false;settlement_verified:false};
export default function IVeriSettlementCases({merchantId}:{merchantId:string}){
  const [result,setResult]=useState<Result|null>(null);
  const [error,setError]=useState("");
  const [revision,setRevision]=useState(0);
  useEffect(()=>{
    const controller=new AbortController();
    fetch(API+"/tenant-portal/merchants/"+encodeURIComponent(merchantId)+"/iveri/settlement-cases",
      {credentials:"include",cache:"no-store",signal:controller.signal})
      .then(async response=>{
        if(!response.ok)throw new Error();
        const data:Result=await response.json();
        if(data.posting_enabled!==false||data.settlement_verified!==false||typeof data.truncated!=="boolean"||!Array.isArray(data.cases)||!data.cases.every(isCase))throw new Error();
        if(!controller.signal.aborted)setResult(data);
      }).catch(()=>{if(!controller.signal.aborted)setError("Settlement reporting unavailable. An active financial reporting role and test application are required.");});
    return ()=>controller.abort();
  },[merchantId,revision]);
  return <section className="rounded-2xl border border-border bg-card p-5 md:col-span-2 space-y-3">
    <div className="flex flex-wrap items-center justify-between gap-3"><h2 className="text-lg font-bold">iVeri settlement reconciliation</h2><button type="button" className="rounded-xl border px-3 py-2 text-sm" onClick={()=>{setResult(null);setError("");setRevision(v=>v+1);}}>Refresh settlement cases</button></div>
    <p className="text-sm text-muted-foreground">Offline evidence only. No bank deposit or settlement has been verified; financial posting is disabled.</p>
    {error&&<p role="alert" className="text-sm">{error}</p>}
    {!error&&!result&&<p role="status" className="text-sm">Loading settlement cases…</p>}
    {result&&<><p className="text-sm">{result.cases.length} displayed cases{result.truncated?" (latest 100; additional records exist)":""}</p><SettlementTable rows={result.cases}/></>}
  </section>;
}
