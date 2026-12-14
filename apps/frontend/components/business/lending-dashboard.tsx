"use client";

import { useEffect, useState, type ReactNode } from "react";
import { FlaskConical, Activity, Cable, KeyRound, RefreshCw, Webhook } from "lucide-react";
import LendingExample from "./lending-example";
import LendingPlayground from "./lending-playground";

const tabs = [
  ["Connection", Cable], ["API keys", KeyRound], ["Webhooks", Webhook], ["Delivery history", Activity], ["Playground", FlaskConical],
] as const;
const scopes = [
  ["Company discovery", "payments:capabilities:read"],
  ["M-PESA preview", "payments:lending:mpesa:test"],
  ["Payment requests", "payments:lending:mpesa:requests:test"],
];
type Report = {
  application_id: string; merchant_id: string; platform: string; company_id: string;
  binding_status: string; reviewed: boolean; keys: Record<string,number>; checked_at: string;
  subscriptions: {id:string; state:string}[]; delivery_enabled: boolean;
  history: {id:string; type:string; created_at:string; status:string; attempts:number;
    http_status:number|null; next_attempt:string|null}[];
};
type Props = {
  base:string; merchant:string; application:string; owner:boolean; busy:boolean;
  request:<T>(path:string, init?:RequestInit)=>Promise<T>; children:ReactNode;
  hideSecret:()=>void; onScope:(scope:string)=>void;
};
const when = (stamp:string) => new Date(stamp).toLocaleString();
const button = "inline-flex items-center justify-center gap-2 rounded-lg border border-border px-3 py-2 text-sm font-semibold hover:bg-muted disabled:opacity-50";
export default function LendingDashboard({base,merchant,application,owner,busy,request,children,hideSecret,onScope}:Props) {
  const [tab,setTab] = useState(0);
  const [report,setReport] = useState<Report|null>(null);
  const [revision,reload] = useState(0);
  const [error,setError] = useState("");
  const [stopping,setStopping] = useState(false);
  const [filter,setFilter] = useState("all");
  const url = base + "/integration";
  useEffect(()=>{
    let ignore = false;
    setError(""); setReport(null);
    if(tab === 1) return;
    void request<Report>(url).then(data=>{
      if(ignore) return;
      if(data.application_id !== application || data.merchant_id !== merchant) throw new Error();
      setReport(data);
    }).catch(()=>{if(!ignore) setError("Could not load this integration. Check access and refresh.");});
    return ()=>{ignore=true;};
  },[application,merchant,request,revision,tab,url]);

  async function disable(id:string) {
    if(!window.confirm("Disable this test webhook? Platform review is required to restore delivery.")) return;
    setStopping(true); setError("");
    try {
      await request(url+"/subscriptions/"+encodeURIComponent(id)+"/disable",{method:"POST"});
      reload(v=>v+1);
    } catch {setError("Could not confirm the change. Refresh to check the subscription.");}
    finally {setStopping(false);}
  }
  const history = report?.history.filter(row=>filter==="all" || row.status===filter) ?? [];
  return <div className="mt-4 min-w-0 text-sm">
    <nav aria-label="Integration sections" className="grid grid-cols-2 gap-1 rounded-xl bg-muted p-1 lg:grid-cols-5">
      {tabs.map(([title,Icon],i)=><button key={title} type="button" aria-pressed={tab===i} disabled={busy||stopping}
        className={`flex items-center justify-center gap-2 rounded-lg px-2 py-3 font-semibold ${tab===i?"bg-primary text-primary-foreground shadow-sm":"text-muted-foreground hover:bg-background"}`}
        onClick={()=>{if(i!==tab){hideSecret();setTab(i);}}}><Icon size={16}/>{title}</button>)}
    </nav>
    {tab===1 ? children : <>
      <div className="my-4 flex flex-wrap items-center justify-between gap-2">
        <span className="text-muted-foreground">Test only · No payments{report && " · Checked "+when(report.checked_at)}</span>
        <button type="button" disabled={stopping} className={button} onClick={()=>reload(v=>v+1)}><RefreshCw size={14}/>Refresh</button>
      </div>
      {error && <p role="alert" className="mb-3 text-red-700">{error}</p>}
      {!report && !error && <p role="status">Checking integration…</p>}
      {report && tab===4 && (report.reviewed ? <LendingPlayground identity={report} url={url+"/playground"} request={request} merchant={merchant} application={application}/> : <p>Reviewed test access is required to run previews.</p>)}
      {report && tab===0 && <div className="grid gap-4 lg:grid-cols-2">
        <div className="min-w-0 rounded-xl border border-border p-4">
          <h4 className="font-bold">{report.platform==="loanhub"?"LoanHub":report.platform}</h4>
          <p className="my-2">{report.reviewed?"Reviewed for test access":"Test access unavailable · "+report.binding_status}</p>
          {[
            ["External company",report.company_id],["iPay merchant",merchant],["Application",application],
          ].map(([label,value])=><div key={label} className="mt-3"><p className="text-xs text-muted-foreground">{label}</p><code className="break-all">{value}</code></div>)}
        </div>
        <div className="rounded-xl border border-border p-4">
          <h4 className="font-bold">Unexpired test keys</h4>
          {scopes.map(([label,scope])=><div key={scope} className="flex items-center justify-between gap-2 border-b border-border py-3">
            <span>{label}</span><button type="button" className="font-semibold text-primary underline underline-offset-4"
              onClick={()=>{onScope(scope);setTab(1);}}>{report.keys[scope]||0} · Manage</button>
          </div>)}
          <p className="mt-3 text-muted-foreground">Key counts exclude revoked keys. They do not confirm provider connectivity.</p>
        </div>
      </div>}
      {report && tab===0 && <div className="mt-4">
        {!report.keys["payments:capabilities:read"] ? <p>Choose Manage beside Company discovery to create a dedicated test key. Save it on your server.</p>
          : !report.reviewed ? <p>Ask your iPay administrator to review this company binding and activate test access. Then refresh this page.</p>
          : <LendingExample identity={report}/>}
      </div>}
      {report && tab===2 && <div className="space-y-3">
        <h4 className="font-bold">{report.delivery_enabled?"Test delivery approved":"Test delivery off"}</h4>
        <p>Only prepared and cancelled requests are sent. Ask a platform administrator to register or approve a dedicated test receiver.</p>
        {!report.subscriptions.length && <p className="text-muted-foreground">No dedicated subscriptions.</p>}
        {report.subscriptions.map(s=><div key={s.id} className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-border p-3">
          <code className="break-all">{s.id}</code><span className="capitalize">{s.state}</span>
          {owner && s.state!=="disabled" && <button type="button" className={button} disabled={stopping} onClick={()=>void disable(s.id)}>Disable</button>}
        </div>)}
      </div>}
      {report && tab===3 && <>
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <h4 className="font-bold">Latest 50 test events</h4>
          <select aria-label="Delivery status" className="rounded-lg border border-border bg-background p-2" value={filter} onChange={e=>setFilter(e.target.value)}>
            {["all","not_queued","pending","retrying","delivered","failed","cancelled"].map(s=><option key={s} value={s}>{s==="all"?"All statuses":s.replace("_"," ")}</option>)}
          </select>
        </div>
        {!history.length ? <p className="text-muted-foreground">No matching events.</p> :
        <div className="overflow-x-auto"><table className="w-full text-left text-sm">
          <thead><tr>{["Event","Time","Delivery","Attempts","HTTP","Next retry"].map(h=><th key={h} className="p-2">{h}</th>)}</tr></thead>
          <tbody>{history.map(row=><tr key={row.id} className="border-t border-border">
            <td className="p-2"><strong className="capitalize">{row.type}</strong><code className="block text-xs">{row.id}</code></td>
            <td className="p-2">{when(row.created_at)}</td><td className="p-2">{row.status.replace("_"," ")}</td>
            <td className="p-2">{row.attempts}</td><td className="p-2">{row.http_status??"—"}</td><td className="p-2">{row.next_attempt?when(row.next_attempt):"—"}</td>
          </tr>)}</tbody>
        </table></div>}
      </>}
    </>}
  </div>;
}
