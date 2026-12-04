"use client";
export type Preview={id:string;revision:number;starts_on:string;ends_on:string;quoted_count:number;quoted_commission_minor:number;evidence_sha256:string;billable_minor:0;invoice_issued:false;posting_enabled:false};
type Reason="evidence_matched"|"history_changed"|"evidence_incomplete"|"other_discrepancy";
export type Review={state:"submitted"|"reviewed"|"rejected";version:number;decision_reason:Reason|null};
export type Detail={id:string;revision:number;supersedes_id?:string|null;evidence_sha256:string;state:"preview";frozen:true;quoted_commission_minor:number;billable_minor:0;recognized_revenue_minor:0;invoice_issued:false;posting_enabled:false;execution_authorized:false;
 statement:{starts_on:string;ends_on:string;quoted_count:number;summary:{operation:string;current_state:string;count:number;quoted_commission_minor:number;quoted_provider_cost_minor:number}[]};review?:Review|null;review_state?:"reviewed";historical_preview?:true};
export const money=(minor:number)=>"M"+(minor/100).toLocaleString("en-LS",{minimumFractionDigits:2,maximumFractionDigits:2});
const minor=(n:unknown)=>typeof n==="number"&&Number.isSafeInteger(n)&&n>=0;
const digest=(x:unknown)=>typeof x==="string"&&/^[a-f0-9]{64}$/.test(x);
export function isPreview(value:unknown):value is Preview{
 if(!value||typeof value!=="object")return false;
 const x=value as Preview;
 return typeof x.id==="string"&&minor(x.revision)&&x.revision>=1&&x.revision<=100&&typeof x.starts_on==="string"&&typeof x.ends_on==="string"&&
   minor(x.quoted_count)&&minor(x.quoted_commission_minor)&&digest(x.evidence_sha256)&&
   x.billable_minor===0&&x.invoice_issued===false&&x.posting_enabled===false;
}
export function isDetail(value:unknown):value is Detail{
 if(!value||typeof value!=="object")return false;
 const x=value as Detail;
 return typeof x.id==="string"&&minor(x.revision)&&x.revision>=1&&x.revision<=100&&digest(x.evidence_sha256)&&x.state==="preview"&&x.frozen===true&&minor(x.quoted_commission_minor)&&
 x.billable_minor===0&&x.recognized_revenue_minor===0&&x.invoice_issued===false&&x.posting_enabled===false&&x.execution_authorized===false&&
 !!x.statement&&typeof x.statement.starts_on==="string"&&typeof x.statement.ends_on==="string"&&minor(x.statement.quoted_count)&&
 Array.isArray(x.statement.summary)&&x.statement.summary.every(r=>r&&typeof r.operation==="string"&&typeof r.current_state==="string"&&
 [r.count,r.quoted_commission_minor,r.quoted_provider_cost_minor].every(minor))&&
 (x.review==null||(["submitted","reviewed","rejected"].includes(x.review.state)&&minor(x.review.version)));
}
export default function BillingPreview({detail}:{detail:Detail}){
 return <div className="rounded-xl border border-border p-4 space-y-3">
 <h3 className="font-semibold">Frozen monthly quotation preview · Revision {detail.revision}</h3>
 <p className="text-sm">{detail.statement.starts_on} to {detail.statement.ends_on} · LSL</p>
 <p className="text-sm">Historical quotation states at preparation. Not an invoice, current balance or settlement confirmation.</p>
 <div className="grid gap-3 sm:grid-cols-3">{[["Quoted commission",money(detail.quoted_commission_minor)],["Billable amount",money(0)],["Recognized revenue",money(0)]].map(([label,value])=><div key={label} className="rounded-lg border p-3"><p className="text-xs text-muted-foreground">{label}</p><p className="text-xl font-semibold">{value}</p></div>)}</div>
 <div className="overflow-x-auto"><table className="w-full text-left text-sm"><thead><tr>{["Operation","State at preparation","Count","Quoted provider cost","Quoted commission"].map(h=><th className="p-2" key={h}>{h}</th>)}</tr></thead><tbody>{detail.statement.summary.map(r=><tr className="border-t border-border" key={r.operation+"-"+r.current_state}><td className="p-2">{r.operation.replaceAll("_"," ")}</td><td className="p-2">{r.current_state.replaceAll("_"," ")}</td><td className="p-2">{r.count}</td><td className="p-2">{money(r.quoted_provider_cost_minor)}</td><td className="p-2">{money(r.quoted_commission_minor)}</td></tr>)}</tbody></table></div>
 <p className="text-sm">Review: {detail.review?.state??detail.review_state??"Not submitted"}{detail.review?.decision_reason?" · "+detail.review.decision_reason.replaceAll("_"," "):""}</p>
 {detail.supersedes_id&&<p className="text-xs break-all font-mono">Previous rejected preview: {detail.supersedes_id}</p>}
 <p className="text-xs break-all font-mono">Evidence SHA-256: {detail.evidence_sha256}</p>
 <p className="text-sm font-medium">Financial posting disabled.</p>
 </div>;
}
