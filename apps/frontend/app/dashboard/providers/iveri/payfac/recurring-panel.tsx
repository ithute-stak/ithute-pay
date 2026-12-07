"use client";

import {useEffect,useRef,useState} from "react";

const API=process.env.NEXT_PUBLIC_API_BASE??"/api/v1";
const button="rounded-xl border border-border px-4 py-2 text-sm font-semibold disabled:opacity-50";
const field="mt-1 h-11 w-full rounded-xl border border-border bg-background px-3 text-sm";
const section="rounded-2xl border border-border bg-card p-5 space-y-4";
const descriptors={MerchantSubID:"sub_id",MerchantName:"name",MerchantCity:"city",MerchantRegion:"region",MerchantPostalCode:"postal_code",MerchantAddress:"address",MerchantCategoryCode:"category_code"} as const;
const identityKeys=["application_id","master_application_id","master_profile_version","sub_id","name","city","region","postal_code","address","category_code","settlement_reference","funding_reference","settlement_model","state"] as const;
type Data=Record<string,unknown>;
type Company=Data&{application_id:string;master_application_id:string;master_profile_version:number;sub_id:string;state:"pending"|"reviewed"|"suspended"};
type Mapping=Company&{recurring_application_id:string;recurring_profile_version:number;mapping_state:"pending"|"reviewed"};
type Application={id:string;name:string};
type Candidate={id:string;version:number};
function obj(v:unknown):v is Data{return !!v&&typeof v==="object"&&!Array.isArray(v);}
function ref(v:unknown):v is string{return typeof v==="string"&&/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(v)&&v!=="00000000-0000-0000-0000-000000000000";}
function version(v:unknown):v is number{return typeof v==="number"&&Number.isSafeInteger(v)&&v>0;}
function safe(v:Data){return v.source==="sandbox_rehearsal"&&["bank_accounts_verified","provider_certified","dispatch_enabled","posting_enabled","execution_authorized","live_enabled"].every(k=>v[k]===false);}
function validCompany(v:unknown,application:string,masterApps:Application[]):v is Company{
  return obj(v)&&safe(v)&&v.application_id===application&&masterApps.some(a=>a.id===v.master_application_id)&&
    version(v.master_profile_version)&&typeof v.sub_id==="string"&&/^TEST-[A-Z0-9_-]{1,59}$/.test(v.sub_id)&&
    ["pending","reviewed","suspended"].includes(String(v.state))&&v.settlement_model==="provider_direct"&&
    ref(v.settlement_reference)&&ref(v.funding_reference)&&v.settlement_reference!==v.funding_reference&&
    Object.values(descriptors).every(k=>typeof v[k]==="string"&&String(v[k]).length>0&&String(v[k]).length<=64)&&
    /^\d{4}$/.test(String(v.category_code));
}
function validMapping(v:unknown,c:Company,apps:Application[]):v is Mapping{
  return validCompany(v,c.application_id,apps)&&identityKeys.every(k=>v[k]===c[k])&&
    v.initial_application_id===c.master_application_id&&v.initial_profile_version===c.master_profile_version&&
    ref(v.recurring_application_id)&&v.recurring_application_id!==c.master_application_id&&v.recurring_application_id!==c.application_id&&
    apps.some(a=>a.id===v.recurring_application_id)&&version(v.recurring_profile_version)&&
    ["pending","reviewed"].includes(String(v.mapping_state));
}
function sameMapping(a:Mapping,b:Mapping){return a.recurring_application_id===b.recurring_application_id&&a.recurring_profile_version===b.recurring_profile_version;}
function previewFields(v:Data,c:Company):Record<string,string>|null{
  const f=v.merchant_fields;
  if(v.provider_mode!=="Test"||!obj(f)||Object.keys(f).length!==Object.keys(descriptors).length||
    !Object.entries(descriptors).every(([k,value])=>typeof f[k]==="string"&&f[k]===c[value]))return null;
  return f as Record<string,string>;
}
function request(path:string,body?:Data){
  const cookie=document.cookie.split(";").map(x=>x.trim()).find(x=>x.startsWith("ipb_csrf="));
  return fetch(path,{method:body?"POST":"GET",credentials:"include",cache:"no-store",
    headers:{"Content-Type":"application/json","X-CSRF-Token":cookie?decodeURIComponent(cookie.slice(9)):""},
    body:body?JSON.stringify(body):undefined});
}
async function stagedVersion(master:string,app:string,product:"collections"|"recurring"):Promise<number|null>{
  try{
    const res=await request(API+"/admin/iveri/merchants/"+encodeURIComponent(master)+"/applications/"+encodeURIComponent(app)+"/environment-profiles/sandbox");
    if(!res.ok)return null;
    const data:unknown=await res.json();
    if(obj(data)&&data.environment==="sandbox"&&data.provider_mode==="Test"&&data.state==="staged"&&data.configuration_valid===true&&
      data.currency==="LSL"&&Array.isArray(data.products)&&data.products.includes(product)&&
      ["provider_certified","dispatch_enabled","posting_enabled","live_enabled"].every(k=>data[k]===false)&&version(data.version))return data.version;
  }catch{/* A missing or unsafe status cannot authorize an action. */}
  return null;
}
export function RecurringMappingPanel({merchant,application,master,masterApps,disabled,onChanged}:{
  merchant:string;application:string;master:string;masterApps:Application[];disabled:boolean;onChanged:()=>void;
}){
  const [company,setCompany]=useState<Company|null>(null);
  const [mapping,setMapping]=useState<Mapping|null>(null);
  const [missing,setMissing]=useState(false);
  const [selection,setSelection]=useState("");
  const [candidate,setCandidate]=useState<Candidate|null>(null);
  const [initialVersion,setInitialVersion]=useState<number|null>(null);
  const [recurringVersion,setRecurringVersion]=useState<number|null>(null);
  const [preview,setPreview]=useState<Record<string,string>|null>(null);
  const [confirmed,setConfirmed]=useState(false);
  const [message,setMessage]=useState("");
  const [busy,setBusy]=useState(false);
  const inFlight=useRef(false);
  const mounted=useRef(false);
  useEffect(()=>{mounted.current=true;return ()=>{mounted.current=false;};},[]);
  const base=API+"/admin/iveri/payfac/merchants/"+encodeURIComponent(merchant)+"/applications/"+encodeURIComponent(application);
  const path=base+"/recurring-mapping";
  const initialCurrent=company?.state==="reviewed"&&initialVersion===company.master_profile_version;
  const choices=masterApps.filter(a=>a.id!==company?.master_application_id&&a.id!==application&&ref(a.id));
  const canPropose=initialCurrent&&missing&&candidate!==null&&candidate.id===selection&&choices.some(a=>a.id===selection);
  const currentMapping=initialCurrent&&mapping!==null&&recurringVersion===mapping.recurring_profile_version;
  function clear(){setCompany(null);setMapping(null);setMissing(false);setSelection("");setCandidate(null);setInitialVersion(null);setRecurringVersion(null);setPreview(null);setConfirmed(false);}
  async function load(){
    clear();
    const r=await request(base);
    if(!r.ok)throw new Error();
    const c:unknown=await r.json();
    if(!validCompany(c,application,masterApps))throw new Error();
    const initial=await stagedVersion(master,c.master_application_id,"collections");
    const m=await request(path);
    if(m.status===404){setCompany(c);setInitialVersion(initial);setMissing(true);setMessage("No recurring mapping exists for this company.");return;}
    if(!m.ok)throw new Error();
    const v:unknown=await m.json();
    if(!validMapping(v,c,masterApps))throw new Error();
    const recurring=await stagedVersion(master,v.recurring_application_id,"recurring");
    setCompany(c);setInitialVersion(initial);setMapping(v);setRecurringVersion(recurring);
    setMessage("Stored recurring mapping loaded.");
  }
  async function act(action:"load"|"check"|"propose"|"review"|"preview"){
    if(inFlight.current||disabled)return;
    if(action==="check"&&(!initialCurrent||!missing||!choices.some(a=>a.id===selection)))return;
    if(action==="propose"&&(!canPropose||!confirmed))return;
    if(action==="review"&&(!currentMapping||mapping?.mapping_state!=="pending"||!confirmed))return;
    if(action==="preview"&&(!currentMapping||mapping?.mapping_state!=="reviewed"))return;
    inFlight.current=true;setBusy(true);setMessage("");setPreview(null);setConfirmed(false);
    try{
      if(action==="load"){await load();return;}
      if(!company)throw new Error();
      // Recheck both master roles immediately before every mutation or preview.
      const initial=await stagedVersion(master,company.master_application_id,"collections");
      if(initial!==company.master_profile_version)throw new Error();
      const role=action==="check"||action==="propose"?selection:mapping?.recurring_application_id;
      if(!role||!choices.some(a=>a.id===role))throw new Error();
      const current=await stagedVersion(master,role,"recurring");
      if(current===null)throw new Error();
      if(action==="check"){setCandidate({id:role,version:current});setMessage("Current sandbox recurring credentials checked.");return;}
      if(action==="propose"&&current!==candidate?.version||action!=="propose"&&current!==mapping?.recurring_profile_version)throw new Error();
      if(!mounted.current)return;
      if(action!=="preview")onChanged();
      const r=await request(path+(action==="review"?"/review":action==="preview"?"/route-preview":""),
        action==="propose"?{recurring_application_id:role,expected_recurring_profile_version:current}:
        action==="review"?{expected_recurring_profile_version:current}:undefined);
      if(!r.ok)throw new Error();
      const v:unknown=await r.json();
      if(!validMapping(v,company,masterApps)||v.recurring_application_id!==role||v.recurring_profile_version!==current||
        (action!=="propose"&&(!mapping||!sameMapping(v,mapping)))||
        v.mapping_state!==(action==="propose"?"pending":"reviewed"))throw new Error();
      if(action==="preview"){
        const f=previewFields(v,company);if(!f)throw new Error();
        setPreview(f);setMessage("Local recurring route preview only. No request sent to the bank.");
      }else{
        setMapping(v);setMissing(false);setCandidate(null);setRecurringVersion(current);
        setMessage(action==="propose"?"Mapping proposed. A different administrator must approve it.":"Independent recurring mapping review recorded.");
      }
    }catch{
      clear();setMessage("Request unavailable, changed or unsafe. Reload the selected company and verify its master roles, credential versions and independent approval.");
    }finally{inFlight.current=false;setBusy(false);}
  }
  const locked=disabled||busy;
  return <section aria-label="Recurring collection administration" className={section}>
    <h2 className="font-bold">Recurring collection mapping</h2>
    <p className="text-sm text-muted-foreground">Link this company’s reviewed initial authorization role to a separate recurring master test application. The server requires one shared recurring master role across companies. No card details, bank verification or financial execution.</p>
    <button className={button} disabled={locked} onClick={()=>void act("load")}>Load recurring mapping</button>
    {company&&<div className="rounded-xl border border-border p-4 space-y-2 text-sm">
      <p className="font-semibold">Company: {company.sub_id} · {company.state}</p>
      <p className="break-all">Initial master role: {masterApps.find(a=>a.id===company.master_application_id)?.name} ({company.master_application_id})</p>
      <p>Initial bound version: {company.master_profile_version} · Current staged version: {initialVersion??"Unavailable"}</p>
      {!initialCurrent&&<p>Review the company against current initial credentials before configuring its recurring route.</p>}
    </div>}
    {company&&missing&&initialCurrent&&<div className="space-y-3">
      <label className="block text-sm font-semibold">Recurring master test application<select className={field} value={selection} disabled={locked} onChange={e=>{setSelection(e.target.value);setCandidate(null);setConfirmed(false);setMessage("");}}>
        <option value="">Choose recurring test application</option>{choices.map(a=><option value={a.id} key={a.id}>{a.name}</option>)}
      </select></label>
      <button className={button} disabled={locked||!choices.some(a=>a.id===selection)} onClick={()=>void act("check")}>Check recurring credentials</button>
      {candidate&&<p className="text-sm">Checked recurring credential version: {candidate.version}</p>}
      {canPropose&&<label className="flex gap-2 text-sm"><input type="checkbox" checked={confirmed} disabled={locked} onChange={e=>setConfirmed(e.target.checked)}/>Confirm this synthetic recurring role and exact version.</label>}
      <button className={button} disabled={locked||!canPropose||!confirmed} onClick={()=>void act("propose")}>Propose recurring mapping</button>
    </div>}
    {mapping&&<div className="rounded-xl border border-border p-4 space-y-3">
      <h3 className="font-semibold">Recurring mapping · {mapping.mapping_state}</h3>
      <p className="text-sm break-all">Recurring master role: {masterApps.find(a=>a.id===mapping.recurring_application_id)?.name} ({mapping.recurring_application_id})</p>
      <p className="text-sm">Recurring bound version: {mapping.recurring_profile_version} · Current staged version: {recurringVersion??"Unavailable"}</p>
      {!currentMapping&&<p className="text-sm">The mapping is blocked or stale. Use Credential renewals to restage the existing identity, not replace its role.</p>}
      {mapping.mapping_state==="pending"&&<><p className="text-sm">A different platform administrator must review this mapping.</p>
        {currentMapping&&<label className="flex gap-2 text-sm"><input type="checkbox" checked={confirmed} disabled={locked} onChange={e=>setConfirmed(e.target.checked)}/>Confirm independent review of the exact recurring version.</label>}
        <button className={button} disabled={locked||!currentMapping||!confirmed} onClick={()=>void act("review")}>Review recurring mapping</button></>}
      {mapping.mapping_state==="reviewed"&&<button className={button} disabled={locked||!currentMapping} onClick={()=>void act("preview")}>Preview recurring route</button>}
      {preview&&<div className="rounded-xl border border-border p-3"><h4 className="font-semibold">Recurring test routing descriptors</h4><dl className="grid gap-2 text-sm md:grid-cols-2">{Object.entries(preview).map(([k,v])=><div key={k}><dt className="text-muted-foreground">{k}</dt><dd className="break-all">{v}</dd></div>)}</dl></div>}
    </div>}
    {message&&<p role="status" className="text-sm">{message}</p>}
  </section>;
}
