"use client";
import type { ReactNode } from "react";

export type SettlementCase = {
  id:string; application_name?:string; acquirer:string; cycle:string;
  currency:"LSL"; expected_minor:number; reported_minor:number; bank_minor:number;
  bank_difference_minor:number; discrepancies:number; reasons:string[];
  state:"open"|"reviewed"|"rejected"; version:number; source:"offline_fixture";
  settlement_verified:false; posting_enabled:false; execution_authorized:false;
};
export function isCase(value:unknown):value is SettlementCase {
  if(!value||typeof value!=="object")return false;
  const r=value as SettlementCase;
  return typeof r.id==="string"&&typeof r.acquirer==="string"&&typeof r.cycle==="string"&&
    (r.application_name===undefined||typeof r.application_name==="string")&&
    r.currency==="LSL"&&r.source==="offline_fixture"&&r.settlement_verified===false&&
    r.posting_enabled===false&&r.execution_authorized===false&&
    ["open","reviewed","rejected"].includes(r.state)&&
    [r.expected_minor,r.reported_minor,r.bank_minor,r.discrepancies,r.version].every(n=>Number.isSafeInteger(n)&&n>=0)&&
    Number.isSafeInteger(r.bank_difference_minor)&&r.bank_difference_minor===r.bank_minor-r.reported_minor&&
    Array.isArray(r.reasons)&&r.reasons.every(x=>typeof x==="string");
}
const money=(minor:number)=>"M"+(minor/100).toLocaleString("en-LS",{minimumFractionDigits:2,maximumFractionDigits:2});
export default function SettlementTable({rows,actions}:{rows:SettlementCase[];actions?:(row:SettlementCase)=>ReactNode}){
  return <div className="space-y-3">
    <div className="grid gap-3 sm:grid-cols-3">{(["open","reviewed","rejected"] as const).map(state=><div key={state} className="rounded-xl border border-border p-3"><p className="text-xs capitalize text-muted-foreground">{state} displayed cases</p><p className="mt-1 text-2xl font-semibold">{rows.filter(r=>r.state===state).length}</p></div>)}</div>
    <p className="text-sm text-muted-foreground">Cases can contain overlapping evidence. Amounts are shown per case, not summed into an account balance.</p>
    {!rows.length?<p className="text-sm">No settlement cases found.</p>:<div className="overflow-x-auto"><table className="w-full text-left text-sm">
      <thead><tr>{["Case / cycle","Expected net","Provider net","Bank deposit","Difference","Findings","Review state",...(actions?["Actions"]:[])].map(h=><th className="p-3 whitespace-nowrap" key={h}>{h}</th>)}</tr></thead>
      <tbody>{rows.map(row=><tr key={row.id} className="border-t border-border align-top"><td className="p-3"><div className="font-medium">{row.acquirer} / {row.cycle}</div><div className="text-xs text-muted-foreground">{row.application_name}</div><div className="text-xs break-all font-mono">{row.id}</div></td>{[row.expected_minor,row.reported_minor,row.bank_minor,row.bank_difference_minor].map((n,i)=><td key={i} className={"p-3 whitespace-nowrap tabular-nums "+(i===3&&n!==0?"text-red-600":"")}>{money(n)}</td>)}<td className="p-3"><p>{row.discrepancies} transaction discrepancies</p>{row.reasons.map(reason=><p className="text-xs text-muted-foreground" key={reason}>{reason.replaceAll("_"," ")}</p>)}</td><td className="p-3 capitalize">{row.state}</td>{actions&&<td className="p-3">{actions(row)}</td>}</tr>)}</tbody>
    </table></div>}
  </div>;
}
