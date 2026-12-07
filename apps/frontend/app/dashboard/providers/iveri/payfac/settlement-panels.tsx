"use client";

import { useState } from "react";

const API = process.env.NEXT_PUBLIC_API_BASE ?? "/api/v1";
const field = "mt-1 h-11 w-full rounded-xl border border-border bg-background px-3 text-sm";
const button = "rounded-xl border border-border px-4 py-2 text-sm font-semibold disabled:opacity-50";
const section = "rounded-2xl border border-border bg-card p-5 space-y-4";
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const flags = ["bank_accounts_verified","provider_certified","split_approved","dispatch_enabled","posting_enabled","execution_authorized","live_enabled"];
function ref(v:unknown):v is string {
  return typeof v==="string"&&uuid.test(v)&&v!=="00000000-0000-0000-0000-000000000000";
}
function object(v:unknown):v is Record<string,unknown> {
  return !!v&&typeof v==="object"&&!Array.isArray(v);
}
function safe(v:Record<string,unknown>) {
  return v.source==="sandbox_rehearsal"&&flags.every(k=>v[k]===false);
}
function amount(v:unknown):v is number {
  return typeof v==="number"&&Number.isSafeInteger(v)&&v>=0&&v<=9999999999;
}
function minor(v:string):number|null {
  return /^\d{1,10}$/.test(v)&&amount(Number(v))?Number(v):null;
}
function money(v:number) {return "M"+(v/100).toFixed(2);}
function path(m:string,a:string) {
  return API+"/admin/iveri/payfac/merchants/"+encodeURIComponent(m)+"/applications/"+encodeURIComponent(a);
}
async function request(url:string,method:"GET"|"POST",body?:Record<string,unknown>) {
  const cookie=document.cookie.split(";").map(x=>x.trim()).find(x=>x.startsWith("ipb_csrf="));
  return fetch(url,{method,credentials:"include",cache:"no-store",headers:{"Content-Type":"application/json","X-CSRF-Token":cookie?decodeURIComponent(cookie.slice(9)):""},
    body:body===undefined?undefined:JSON.stringify(body)});
}
type Destination={master_application_id:string;master_profile_version:number;account_reference:string;state:"pending"|"reviewed"|"suspended"};
function validDestination(v:unknown,a:string):v is Destination {
  return object(v)&&safe(v)&&v.master_application_id===a&&ref(v.account_reference)&&
    typeof v.master_profile_version==="number"&&Number.isSafeInteger(v.master_profile_version)&&v.master_profile_version>0&&
    ["pending","reviewed","suspended"].includes(String(v.state));
}

export function CommissionDestinationPanel({master,applications,disabled=false,onRefresh}:{
  master:string;applications:{id:string;name:string}[];disabled?:boolean;onRefresh:()=>void
}) {
  const [selected,setSelected]=useState("");
  const application=applications.some(a=>a.id===selected)?selected:"";
  return <section aria-label="Master commission destination" className={section}>
    <div><h2 className="font-bold">Master commission destination</h2>
      <p className="text-sm text-muted-foreground">One synthetic IthutePay commission reference for the master collection application. Independent review is not bank verification.</p></div>
    <label className="block text-sm font-semibold">Master collection application<select className={field} disabled={!master||disabled} value={application} onChange={e=>setSelected(e.target.value)}>
      <option value="">Choose master test application</option>{applications.map(a=><option key={a.id} value={a.id}>{a.name}</option>)}
    </select></label>
    {master&&application&&<DestinationActions key={master+":"+application} merchant={master} application={application} disabled={disabled} onRefresh={onRefresh}/>}
  </section>;
}
function DestinationActions({merchant,application,disabled,onRefresh}:{merchant:string;application:string;disabled:boolean;onRefresh:()=>void}) {
  const [destination,setDestination]=useState<Destination|null>(null);
  const [missing,setMissing]=useState(false);
  const [confirmed,setConfirmed]=useState(false);
  const [busy,setBusy]=useState(false);
  const [message,setMessage]=useState("");
  async function act(action:"load"|"propose"|"review"|"suspend") {
    if(busy||disabled)return;
    setBusy(true);setMessage("");setConfirmed(false);
    try{
      const reference=action==="propose"?crypto.randomUUID():undefined;
      if(action==="propose"&&(!missing||!confirmed))throw new Error();
      const res=await request(path(merchant,application)+"/commission-destination"+
        (action==="review"?"/review":action==="suspend"?"/suspend":""),action==="load"?"GET":"POST",
        reference?{account_reference:reference,confirm_synthetic_only:true}:action==="review"&&destination?{expected_master_profile_version:destination.master_profile_version}:undefined);
      if(action==="load"&&res.status===404){setDestination(null);setMissing(true);setMessage("No destination available for this application. The server must validate any new proposal.");return;}
      if(!res.ok)throw new Error();
      const data:unknown=await res.json();
      if(!validDestination(data,application)||
        (action==="propose"&&(data.account_reference!==reference||data.state!=="pending"))||
        (action==="review"&&(data.state!=="reviewed"||data.account_reference!==destination?.account_reference))||
        (action==="suspend"&&(data.state!=="suspended"||data.account_reference!==destination?.account_reference)))throw new Error();
      setDestination(data);setMissing(false);setMessage("Synthetic destination loaded. Bank verification and split execution remain disabled.");
    }catch{setDestination(null);setMissing(false);setMessage("Destination request unavailable or inconsistent. Reload and verify the master collection role, credentials and independent approval.");}
    finally{setBusy(false);onRefresh();}
  }
  return <div className="space-y-3">
    <button className={button} disabled={busy||disabled} onClick={()=>void act("load")}>Load commission destination</button>
    {missing&&<div className="space-y-2">
      <p className="text-sm">A new synthetic UUID is generated automatically. Do not enter a bank account number.</p>
      <label className="flex gap-2 text-sm"><input type="checkbox" checked={confirmed} disabled={busy||disabled} onChange={e=>setConfirmed(e.target.checked)}/>Confirm synthetic commission reference only</label>
      <button className={button} disabled={!confirmed||busy||disabled} onClick={()=>void act("propose")}>Propose commission destination</button>
    </div>}
    {destination&&<div className="rounded-xl border border-border p-4 space-y-3">
      <h3 className="font-semibold">Commission destination · {destination.state}</h3>
      <dl className="grid gap-2 text-sm md:grid-cols-2">
        <div><dt className="text-muted-foreground">Synthetic commission reference</dt><dd className="break-all">{destination.account_reference}</dd></div>
        <div><dt className="text-muted-foreground">Master credential version</dt><dd>{destination.master_profile_version}</dd></div>
      </dl>
      <p className="text-sm">Bank account unverified · financial execution locked</p>
      {destination.state==="pending"&&<><p className="text-sm">A different platform administrator must review this destination.</p>
        <button className={button} disabled={busy||disabled} onClick={()=>{if(window.confirm("Confirm independent review of this synthetic commission reference?"))void act("review");}}>Review commission destination</button></>}
      {destination.state==="reviewed"&&<button className={button} disabled={busy||disabled} onClick={()=>{if(window.confirm("Suspend this synthetic commission destination?"))void act("suspend");}}>Suspend commission destination</button>}
    </div>}
    {message&&<p role="status" className="text-sm">{message}</p>}
  </div>;
}

type CompanyProfile={application_id:string;sub_id:string;settlement_reference:string;state:"pending"|"reviewed"|"suspended"};
type Allocation={company_bank_minor:number;provider_cost_minor:number;platform_bank_minor:number;illustrative_separate_commission_minor:number;company_net_after_commission_minor:number};
type Quote={merchant_id:string;application_id:string;installment_id:string;draft_id:string;merchant_sub_id:string;
  company_settlement_reference:string;commission_account_reference:string|null;gross_minor:number;provider_cost_minor:number;commission_minor:number;
  operation:"recurring"|"batch";default_separate_invoice:Allocation;candidate_direct_split:Allocation};
type Evidence={application_id:string;installment_id:string;draft_id:string;merchant_sub_id:string;report_reference:string;company_reference:string;commission_reference:string;gross_minor:number;provider_cost_minor:number;company_bank_minor:number;platform_bank_minor:number};
function validAllocation(v:unknown,g:number,c:number,k:number,split:boolean):v is Allocation {
  return object(v)&&v.company_bank_minor===g-c-(split?k:0)&&v.provider_cost_minor===c&&
    v.platform_bank_minor===(split?k:0)&&v.illustrative_separate_commission_minor===(split?0:k)&&v.company_net_after_commission_minor===g-c-k;
}
function validQuote(v:unknown,m:string,p:CompanyProfile,i:string,c:number):v is Quote {
  if(!object(v)||!safe(v)||v.invoice_authorized!==false||v.alternatives_mutually_exclusive!==true||
    v.settlement_model!=="provider_direct"||v.currency!=="LSL"||v.merchant_id!==m||v.application_id!==p.application_id||
    v.installment_id!==i||!ref(v.draft_id)||v.merchant_sub_id!==p.sub_id||v.company_settlement_reference!==p.settlement_reference||
    v.commission_destination_role!=="platform_master"||
    !(v.commission_account_reference===null||(ref(v.commission_account_reference)&&v.commission_account_reference!==p.settlement_reference))||
    !["recurring","batch"].includes(String(v.operation))||!amount(v.gross_minor)||v.gross_minor===0||
    !amount(v.commission_minor)||v.provider_cost_minor!==c||c+v.commission_minor>v.gross_minor)return false;
  return validAllocation(v.default_separate_invoice,v.gross_minor,c,v.commission_minor,false)&&
    validAllocation(v.candidate_direct_split,v.gross_minor,c,v.commission_minor,true);
}
function validEvidence(v:unknown,p:CompanyProfile,i:string):v is Evidence {
  return object(v)&&safe(v)&&v.state==="synthetic_match"&&v.currency==="LSL"&&v.settlement_model==="provider_direct"&&
    v.candidate_direct_split_only===true&&v.settlement_verified===false&&v.invoice_authorized===false&&v.separate_commission_minor===0&&
    v.application_id===p.application_id&&v.installment_id===i&&ref(v.draft_id)&&v.merchant_sub_id===p.sub_id&&
    v.company_reference===p.settlement_reference&&ref(v.commission_reference)&&v.commission_reference!==v.company_reference&&ref(v.report_reference)&&
    amount(v.gross_minor)&&v.gross_minor>0&&amount(v.provider_cost_minor)&&amount(v.company_bank_minor)&&amount(v.platform_bank_minor)&&
    v.gross_minor===v.provider_cost_minor+v.company_bank_minor+v.platform_bank_minor;
}
const reportFields=[["report_reference","Synthetic report reference"],["company_reference","Reported company reference"],
  ["commission_reference","Reported commission reference"],["gross_minor","Reported gross (minor units)"],
  ["provider_cost_minor","Reported provider cost (minor units)"],["company_bank_minor","Reported company credit (minor units)"],
  ["platform_bank_minor","Reported IthutePay credit (minor units)"]] as const;
type ReportForm=Record<typeof reportFields[number][0],string>;
const emptyReport:ReportForm={report_reference:"",company_reference:"",commission_reference:"",gross_minor:"",provider_cost_minor:"",company_bank_minor:"",platform_bank_minor:""};

export function CompanySettlementPanel({merchant,profile,disabled=false}:{merchant:string;profile:CompanyProfile;disabled?:boolean}) {
  const [installment,setInstallment]=useState("");
  const [cost,setCost]=useState("");
  const [confirmQuote,setConfirmQuote]=useState(false);
  const [confirmReport,setConfirmReport]=useState(false);
  const [quote,setQuote]=useState<Quote|null>(null);
  const [evidence,setEvidence]=useState<Evidence|null>(null);
  const [report,setReport]=useState<ReportForm>(emptyReport);
  const [busy,setBusy]=useState(false);
  const [message,setMessage]=useState("");
  const costMinor=minor(cost);
  const canPreview=profile.state==="reviewed"&&ref(installment)&&costMinor!==null&&confirmQuote;
  const reportValid=reportFields.every(([key])=>key.endsWith("_reference")?ref(report[key]):minor(report[key])!==null);
  const canMatch=profile.state==="reviewed"&&Boolean(quote?.commission_account_reference)&&confirmReport&&reportValid;
  function clear() {setQuote(null);setEvidence(null);setReport(emptyReport);setConfirmQuote(false);setConfirmReport(false);setMessage("");}
  async function act(action:"preview"|"match"|"history") {
    if(busy||disabled||!ref(installment)||(action==="preview"&&!canPreview)||(action==="match"&&!canMatch))return;
    setBusy(true);setMessage("");setEvidence(null);setConfirmQuote(false);setConfirmReport(false);
    if(action==="preview"){setQuote(null);setReport(emptyReport);}
    const suffix=path(merchant,profile.application_id)+"/installments/"+encodeURIComponent(installment);
    try{
      if(action==="preview"){
        const res=await request(suffix+"/settlement-preview","POST",{provider_cost_minor:costMinor,confirm_synthetic_only:true});
        if(!res.ok)throw new Error();
        const data:unknown=await res.json();
        if(costMinor===null||!validQuote(data,merchant,profile,installment,costMinor))throw new Error();
        setQuote(data);setMessage("Frozen fee preview loaded. Both allocations are illustrative and mutually exclusive.");return;
      }
      const payload=action==="match"?{report_reference:report.report_reference,company_reference:report.company_reference,
        commission_reference:report.commission_reference,merchant_sub_id:profile.sub_id,gross_minor:minor(report.gross_minor),
        provider_cost_minor:minor(report.provider_cost_minor),company_bank_minor:minor(report.company_bank_minor),
        platform_bank_minor:minor(report.platform_bank_minor),confirm_synthetic_only:true}:undefined;
      const res=await request(suffix+"/split-reconciliation",action==="match"?"POST":"GET",payload);
      if(action==="history"&&res.status===404){setMessage("No historical synthetic split evidence found for this installment.");return;}
      if(!res.ok)throw new Error();
      const data:unknown=await res.json();
      if(!validEvidence(data,profile,installment))throw new Error();
      if(payload&&(!quote||data.draft_id!==quote.draft_id||data.report_reference!==payload.report_reference||
        data.company_reference!==payload.company_reference||data.commission_reference!==payload.commission_reference||
        data.gross_minor!==payload.gross_minor||data.provider_cost_minor!==payload.provider_cost_minor||
        data.company_bank_minor!==payload.company_bank_minor||data.platform_bank_minor!==payload.platform_bank_minor||
        data.commission_reference!==quote.commission_account_reference||data.gross_minor!==quote.gross_minor||
        data.provider_cost_minor!==quote.provider_cost_minor||data.company_bank_minor!==quote.candidate_direct_split.company_bank_minor||
        data.platform_bank_minor!==quote.commission_minor))throw new Error();
      setEvidence(data);setMessage("Synthetic split evidence matched. Not an authenticated bank receipt or actual settlement.");
    }catch{
      setQuote(null);setEvidence(null);setMessage("Settlement request unavailable, mismatched or unsafe. Reload the company, review the destination and use the current frozen fee. No funds were transferred.");
    }finally{setBusy(false);}
  }
  return <section aria-label="Company settlement rehearsal" className={section}>
    <h2 className="font-bold">Company settlement rehearsal · {profile.sub_id}</h2>
    <p className="text-sm text-muted-foreground">Use a local reserved test installment UUID from collection rehearsal records. No live transaction or bank details. Amounts are LSL minor units (100 = M1.00).</p>
    <div className="grid gap-4 md:grid-cols-2">
      <label className="text-sm font-semibold">Test installment UUID<input className={field} value={installment} disabled={busy||disabled} maxLength={36} onChange={e=>{setInstallment(e.target.value.toLowerCase());clear();}}/></label>
      <label className="text-sm font-semibold">Synthetic provider cost (minor units)<input className={field} inputMode="numeric" value={cost} disabled={busy||disabled||profile.state!=="reviewed"} maxLength={10} onChange={e=>{setCost(e.target.value);clear();}}/></label>
    </div>
    {profile.state!=="reviewed"?<p className="text-sm">New previews require a reviewed company. Historical evidence remains available.</p>:
      <label className="flex gap-2 text-sm"><input type="checkbox" disabled={busy||disabled} checked={confirmQuote} onChange={e=>setConfirmQuote(e.target.checked)}/>Confirm synthetic fee preview only</label>}
    <div className="flex flex-wrap gap-2">
      <button className={button} disabled={!canPreview||busy||disabled} onClick={()=>void act("preview")}>Preview settlement allocation</button>
      <button className={button} disabled={!ref(installment)||busy||disabled} onClick={()=>void act("history")}>Load historical split evidence</button>
    </div>
    {quote&&<div className="rounded-xl border border-border p-4 space-y-3">
      <h3 className="font-semibold">Settlement allocation comparison</h3>
      <p className="text-sm">Gross {money(quote.gross_minor)} · {quote.operation} · frozen commission {money(quote.commission_minor)}</p>
      <p className="text-sm break-all">Company reference: {quote.company_settlement_reference}</p>
      <p className="text-sm break-all">Commission reference: {quote.commission_account_reference??"No reviewed destination available"}</p>
      <div className="grid gap-3 md:grid-cols-2">
        {([["Model A · separate commission (default)",quote.default_separate_invoice],["Candidate direct split · not approved",quote.candidate_direct_split]] as const).map(([label,allocation])=>
          <div key={label} className="rounded-xl border border-border p-3 space-y-1 text-sm">
            <h4 className="font-semibold">{label}</h4>
            {([["Company bank credit",allocation.company_bank_minor],["Provider cost",allocation.provider_cost_minor],
              ["IthutePay bank credit",allocation.platform_bank_minor],["Separate commission",allocation.illustrative_separate_commission_minor],
              ["Company net after commission",allocation.company_net_after_commission_minor]] as const).map(([name,value])=>
                <div key={name} className="flex justify-between gap-2"><span>{name}</span><span className="font-semibold tabular-nums">{money(value)}</span></div>)}
          </div>)}
      </div>
    </div>}
    {quote?.commission_account_reference&&<div className="rounded-xl border border-border p-4 space-y-3">
      <h3 className="font-semibold">Match a synthetic split report</h3>
      <p className="text-sm text-muted-foreground">Enter independently supplied synthetic report values. A match is rehearsal evidence only, not bank confirmation. Do not paste real statements or account numbers.</p>
      <div className="grid gap-3 md:grid-cols-2">{reportFields.map(([key,label])=><label key={key} className="text-sm font-semibold">{label}
        <input className={field} disabled={busy||disabled} value={report[key]} maxLength={key.endsWith("_reference")?36:10}
          inputMode={key.endsWith("_reference")?"text":"numeric"} onChange={e=>{setReport({...report,[key]:key.endsWith("_reference")?e.target.value.toLowerCase():e.target.value});setEvidence(null);setConfirmReport(false);}}/>
      </label>)}</div>
      <button className={button} disabled={busy||disabled} onClick={()=>{setReport({...report,report_reference:crypto.randomUUID()});setConfirmReport(false);setEvidence(null);}}>Generate synthetic report reference</button>
      <label className="flex gap-2 text-sm"><input type="checkbox" disabled={busy||disabled} checked={confirmReport} onChange={e=>setConfirmReport(e.target.checked)}/>Confirm synthetic test report only</label>
      <button className={button} disabled={!canMatch||busy||disabled} onClick={()=>void act("match")}>Match synthetic split report</button>
    </div>}
    {evidence&&<div className="rounded-xl border border-border p-4 space-y-2">
      <h3 className="font-semibold">Historical synthetic split match</h3>
      <p className="text-sm break-all">Report reference: {evidence.report_reference}</p>
      <p className="text-sm">Company {money(evidence.company_bank_minor)} · IthutePay {money(evidence.platform_bank_minor)} · provider {money(evidence.provider_cost_minor)}</p>
      <p className="text-sm font-semibold">Bank settlement unverified · invoice and posting disabled</p>
    </div>}
    {message&&<p role="status" className="text-sm">{message}</p>}
  </section>;
}
