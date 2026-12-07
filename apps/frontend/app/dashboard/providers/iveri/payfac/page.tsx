"use client";

import { useEffect, useState, type FormEvent } from "react";
import Link from "next/link";
import { RecurringMappingPanel } from "./recurring-panel";
import { CredentialRenewalPanel } from "./renewal-panel";
import { CompanyCertificationPanel } from "./certification-panel";
import { DeveloperCredentialsPanel } from "./developer-credentials-panel";
import { CompanyDisbursementPanel } from "./disbursement-panel";
import { CommissionDestinationPanel, CompanySettlementPanel } from "./settlement-panels";
import { PageHeader } from "@/components/dashboard/page-header";
import { useMeQuery, useAdminMerchantsQuery, useAdminApplicationsQuery } from "@/store/gateway-api";

const API = process.env.NEXT_PUBLIC_API_BASE ?? "/api/v1";
const field = "mt-1 h-11 w-full rounded-xl border border-border bg-background px-3 text-sm";
const button = "rounded-xl border border-border px-4 py-2 text-sm font-semibold disabled:opacity-50";
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const metadata = [
  ["sub_id","Synthetic submerchant ID"], ["name","Synthetic company name"], ["city","City"],
  ["region","Region"], ["postal_code","Postal code"], ["address","Synthetic address"], ["category_code","Test merchant category code"]
] as const;
type Metadata = Record<typeof metadata[number][0], string>;
const empty: Metadata = {sub_id:"TEST-",name:"",city:"",region:"",postal_code:"",address:"",category_code:""};
type Profile = Metadata & {
  application_id:string; master_application_id:string; master_profile_version:number;
  state:"pending"|"reviewed"|"suspended"; settlement_reference:string; funding_reference:string;
  settlement_model:"provider_direct"; source:"sandbox_rehearsal";
  provider_mode?:string; merchant_fields?:Record<string,string>;
  bank_accounts_verified:false; provider_certified:false; dispatch_enabled:false;
  posting_enabled:false; execution_authorized:false; live_enabled:false;
};
const flags = ["bank_accounts_verified","provider_certified","dispatch_enabled","posting_enabled","execution_authorized","live_enabled"] as const;
const descriptorKeys = ["MerchantSubID","MerchantName","MerchantCity","MerchantRegion","MerchantPostalCode","MerchantAddress","MerchantCategoryCode"];
function validProfile(value:unknown, application:string):value is Profile {
  if (!value || typeof value!=="object") return false;
  const p=value as Profile;
  return p.application_id===application && uuid.test(p.master_application_id) &&
    Number.isSafeInteger(p.master_profile_version) && p.master_profile_version>0 &&
    ["pending","reviewed","suspended"].includes(p.state) &&
    /^TEST-[A-Z0-9_-]{1,59}$/.test(p.sub_id) && metadata.every(([k])=>typeof p[k]==="string" && p[k].length>0 && p[k].length<=64) &&
    /^\d{4}$/.test(p.category_code) && uuid.test(p.settlement_reference) && uuid.test(p.funding_reference) &&
    p.settlement_reference!==p.funding_reference && p.settlement_model==="provider_direct" && p.source==="sandbox_rehearsal" &&
    flags.every(k=>p[k]===false);
}
function csrf() {
  const cookie=document.cookie.split(";").map(x=>x.trim()).find(x=>x.startsWith("ipb_csrf="));
  return cookie?decodeURIComponent(cookie.slice(9)):"";
}
type Action = "load"|"propose"|"review"|"suspend"|"preview";
export default function PayFacCompaniesPage() {
  const {data:user}=useMeQuery();
  const allowed=user?.role==="platform_admin"||user?.role==="platform_super_admin";
  const {data:merchants=[],isError:merchantError}=useAdminMerchantsQuery(undefined,{skip:!allowed});
  const {data:applications=[],isError:appError}=useAdminApplicationsQuery(undefined,{skip:!allowed});
  const [view,setView]=useState<"companies"|"settlement"|"disbursements"|"developer"|"certification"|"renewals"|"recurring">("companies");
  const [master,setMaster]=useState("");
  const [revision,setRevision]=useState(0);
  const [masterError,setMasterError]=useState("");
  const [merchant,setMerchant]=useState("");
  const [application,setApplication]=useState("");
  const [masterApp,setMasterApp]=useState("");
  const [form,setForm]=useState<Metadata>(empty);
  const [profile,setProfile]=useState<Profile|null>(null);
  const [missing,setMissing]=useState(false);
  const [preview,setPreview]=useState<Record<string,string>|null>(null);
  const [message,setMessage]=useState("");
  const [busy,setBusy]=useState(false);
  const [confirmed,setConfirmed]=useState(false);
  useEffect(()=>{
    if(!allowed)return;
    const controller=new AbortController();
    void (async()=>{
      try {
        const res=await fetch(API+"/admin/merchant-network/master",{credentials:"include",cache:"no-store",signal:controller.signal});
        if(!res.ok)throw new Error();
        const data=await res.json();
        if(data.active!==true||typeof data.merchant_id!=="string"||!uuid.test(data.merchant_id))throw new Error();
        if(!controller.signal.aborted)setMaster(data.merchant_id);
      }catch{if(!controller.signal.aborted)setMasterError("No active platform master could be loaded. Check Merchant network registration and access.");}
    })();
    return ()=>controller.abort();
  },[allowed]);
  const activeMerchants=Array.isArray(merchants)?merchants.filter(m=>m.status==="active"&&uuid.test(m.id)):[];
  const testApps=Array.isArray(applications)?applications.filter(a=>a.status==="active"&&a.environment==="test"&&uuid.test(a.id)):[];
  const lenderApps=testApps.filter(a=>a.merchant_id===merchant);
  const masterApps=testApps.filter(a=>a.merchant_id===master);
  const scoped=Boolean(master && merchant!==master && activeMerchants.some(m=>m.id===merchant) && lenderApps.some(a=>a.id===application));
  function reset() {setProfile(null);setMissing(false);setPreview(null);setMessage("");setForm(empty);setConfirmed(false);}
  async function request(action:Action) {
    if(!scoped||busy)return;
    setBusy(true);setMessage("");setPreview(null);setConfirmed(false);setRevision(r=>r+1);
    const path=API+"/admin/iveri/payfac/merchants/"+encodeURIComponent(merchant)+"/applications/"+encodeURIComponent(application);
    try {
      const method=action==="load"||action==="preview"?"GET":"POST";
      let body: string|undefined;
      if(action==="propose"){
        if(!missing||!masterApps.some(a=>a.id===masterApp))throw new Error();
        body=JSON.stringify({...form,master_application_id:masterApp,settlement_reference:crypto.randomUUID(),funding_reference:crypto.randomUUID()});
      }
      if(action==="review"&&profile)body=JSON.stringify({expected_master_profile_version:profile.master_profile_version});
      const res=await fetch(path+(action==="preview"?"/route-preview":action==="review"?"/review":action==="suspend"?"/suspend":""),{
        method,credentials:"include",cache:"no-store",headers:{"Content-Type":"application/json","X-CSRF-Token":csrf()},body
      });
      if(action==="load"&&res.status===404){setProfile(null);setMissing(true);setMessage("No profile found. You may propose a synthetic profile for this active test application.");return;}
      if(!res.ok)throw new Error();
      const data=await res.json();
      if(!validProfile(data,application)||!masterApps.some(a=>a.id===data.master_application_id))throw new Error();
      if(action==="propose"&&data.state!=="pending"||action==="review"&&data.state!=="reviewed"||action==="suspend"&&data.state!=="suspended")throw new Error();
      if(action==="preview"){
        const descriptors=data.merchant_fields;
        if(data.state!=="reviewed"||data.provider_mode!=="Test"||!descriptors||typeof descriptors!=="object"||
          Object.keys(descriptors).length!==7||Object.keys(descriptors).some(k=>!descriptorKeys.includes(k)||typeof descriptors[k]!=="string")||
          descriptors.MerchantSubID!==data.sub_id)throw new Error();
        setPreview(descriptors);
      }
      setProfile(data);setMissing(false);
      setMessage(action==="preview"?"Local routing preview only. No request sent to the bank.":"Synthetic profile status updated. Money movement remains disabled.");
    }catch{
      setProfile(null);setMissing(false);setPreview(null);
      setMessage("Request unavailable. Reload the profile and verify master setup, current credentials, permissions and independent review. No payment was requested.");
    }finally{setBusy(false);}
  }
  function propose(e:FormEvent<HTMLFormElement>){e.preventDefault();if(confirmed)void request("propose");}
  if(!allowed)return <div className="p-5"><PageHeader title="PayFac companies" description="Platform administrators only."/></div>;
  return <div className="w-full space-y-5">
    <PageHeader title="PayFac companies" description="iVeri / Nedbank · master merchant and separate lender profiles for offline rehearsal."/>
    <div className="rounded-2xl border border-border bg-card p-5 space-y-2">
      <p className="font-bold">Sandbox only · no money movement</p>
      <p className="text-sm text-muted-foreground">No real card or bank account details. Receiving and funding references are generated synthetic identifiers, not verified destinations. Direct settlement, commission splitting and payouts require bank approval.</p>
      <Link className="text-sm underline" href="/dashboard/merchant-network">Master merchant registration</Link>{" · "}
      <Link className="text-sm underline" href="/dashboard/providers/iveri/environment-profiles">Master sandbox credentials</Link>
      <p className="text-sm">Master: {activeMerchants.find(m=>m.id===master)?.name??(masterError||"Loading registered master…")}</p>
      {(merchantError||appError)&&<p role="alert">Company or application list unavailable.</p>}
    </div>
    <div role="tablist" aria-label="PayFac management" className="flex flex-wrap gap-2 border-b border-border pb-2">
      <button type="button" role="tab" id="payfac-companies-tab" aria-controls="payfac-companies-panel" aria-selected={view==="companies"} className={button+(view==="companies"?" bg-muted":"")} onClick={()=>setView("companies")}>Company onboarding</button>
      <button type="button" role="tab" id="payfac-recurring-tab" aria-controls="payfac-recurring-panel" aria-selected={view==="recurring"} className={button+(view==="recurring"?" bg-muted":"")} onClick={()=>setView("recurring")}>Recurring collections</button>
      <button type="button" role="tab" id="payfac-settlement-tab" aria-controls="payfac-settlement-panel" aria-selected={view==="settlement"} className={button+(view==="settlement"?" bg-muted":"")} onClick={()=>setView("settlement")}>Settlement and commission</button>
      <button type="button" role="tab" id="payfac-disbursements-tab" aria-controls="payfac-disbursements-panel" aria-selected={view==="disbursements"} className={button+(view==="disbursements"?" bg-muted":"")} onClick={()=>setView("disbursements")}>Loan disbursements</button>
      <button type="button" role="tab" id="payfac-developer-tab" aria-controls="payfac-developer-panel" aria-selected={view==="developer"} className={button+(view==="developer"?" bg-muted":"")} onClick={()=>setView("developer")}>Developer integration</button>
      <button type="button" role="tab" id="payfac-renewals-tab" aria-controls="payfac-renewals-panel" aria-selected={view==="renewals"} className={button+(view==="renewals"?" bg-muted":"")} onClick={()=>setView("renewals")}>Credential renewals</button>
      <button type="button" role="tab" id="payfac-certification-tab" aria-controls="payfac-certification-panel" aria-selected={view==="certification"} className={button+(view==="certification"?" bg-muted":"")} onClick={()=>setView("certification")}>Certification readiness</button>
    </div>
    <section aria-label="Company scope" className="rounded-2xl border border-border bg-card p-5 space-y-4">
      <h2 className="font-bold">Select a lending company</h2>
      <div className="grid gap-4 md:grid-cols-2">
        <label className="text-sm font-semibold">Lending company<select aria-label="Lending company" className={field} disabled={!master||busy} value={merchant} onChange={e=>{setMerchant(e.target.value);setApplication("");setMasterApp("");reset();}}>
          <option value="">Choose company</option>{activeMerchants.filter(m=>m.id!==master).map(m=><option key={m.id} value={m.id}>{m.name}</option>)}
        </select></label>
        <label className="text-sm font-semibold">Company test application<select aria-label="Company test application" className={field} disabled={!merchant||busy} value={application} onChange={e=>{setApplication(e.target.value);setMasterApp("");reset();}}>
          <option value="">Choose test application</option>{lenderApps.map(a=><option key={a.id} value={a.id}>{a.name}</option>)}
        </select></label>
      </div>
      {view!=="certification"&&view!=="renewals"&&view!=="recurring"&&<><button className={button} disabled={!scoped||busy} onClick={()=>void request("load")}>Load company profile</button>
      {message&&<p role="status" className="text-sm">{message}</p>}</>}
    </section>
    {view==="companies"&&<div role="tabpanel" id="payfac-companies-panel" aria-labelledby="payfac-companies-tab" className="space-y-5">
    {missing&&<form onSubmit={propose} autoComplete="off" className="rounded-2xl border border-border bg-card p-5 space-y-4">
      <h2 className="font-bold">Propose synthetic company profile</h2>
      <label className="text-sm font-semibold">Master test application<select aria-label="Master test application" required className={field} value={masterApp} disabled={busy} onChange={e=>setMasterApp(e.target.value)}>
        <option value="">Choose master test application</option>{masterApps.map(a=><option key={a.id} value={a.id}>{a.name}</option>)}
      </select></label>
      <div className="grid gap-4 md:grid-cols-2">{metadata.map(([key,label])=><label key={key} className="text-sm font-semibold">{label}<input required className={field} disabled={busy} value={form[key]} maxLength={key==="category_code"?4:64}
        pattern={key==="sub_id"?"TEST-[A-Z0-9_\\-]{1,59}":key==="category_code"?"[0-9]{4}":undefined} onChange={e=>setForm({...form,[key]:e.target.value})}/></label>)}</div>
      <p className="text-sm">Separate synthetic receiving and funding references will be generated automatically. Never enter real account details.</p>
      <label className="flex gap-2 text-sm"><input type="checkbox" checked={confirmed} disabled={busy} onChange={e=>setConfirmed(e.target.checked)}/>I confirm all details are synthetic test data.</label>
      <button type="submit" className={button} disabled={!confirmed||!masterApp||busy}>Propose test profile</button>
    </form>}
    {profile&&<section aria-label="Company profile" className="rounded-2xl border border-border bg-card p-5 space-y-4">
      <h2 className="font-bold">Company profile · {profile.state}</h2>
      <dl className="grid gap-3 md:grid-cols-2 text-sm">
        {metadata.map(([k,label])=><div key={k}><dt className="text-muted-foreground">{label}</dt><dd className="break-all font-semibold">{profile[k]}</dd></div>)}
        <div><dt className="text-muted-foreground">Master credential version</dt><dd>{profile.master_profile_version}</dd></div>
        <div><dt className="text-muted-foreground">Settlement model</dt><dd>Provider direct (proposed only)</dd></div>
        <div><dt className="text-muted-foreground">Synthetic receiving reference</dt><dd className="break-all">{profile.settlement_reference}</dd></div>
        <div><dt className="text-muted-foreground">Synthetic funding reference</dt><dd className="break-all">{profile.funding_reference}</dd></div>
      </dl>
      <p className="text-sm font-semibold">Bank accounts unverified · provider uncertified · dispatch and posting locked</p>
      <div className="flex flex-wrap gap-2">
        {profile.state==="pending"&&<button className={button} disabled={busy} onClick={()=>{if(window.confirm("Confirm independent review of this synthetic company profile?"))void request("review");}}>Review test profile</button>}
        {profile.state==="reviewed"&&<><button className={button} disabled={busy} onClick={()=>void request("preview")}>Preview company route</button><button className={button} disabled={busy} onClick={()=>{if(window.confirm("Suspend this synthetic profile?"))void request("suspend");}}>Suspend test profile</button></>}
      </div>
      {profile.state==="pending"&&<p className="text-sm text-muted-foreground">A different platform administrator must review this profile.</p>}
      {preview&&<div className="rounded-xl border border-border p-4"><h3 className="font-bold">Test routing descriptors</h3><dl className="space-y-1 text-sm">{Object.entries(preview).map(([k,v])=><div key={k}><dt className="text-muted-foreground">{k}</dt><dd className="break-all">{v}</dd></div>)}</dl></div>}
    </section>}
    </div>}
    {view==="settlement"&&<div role="tabpanel" id="payfac-settlement-panel" aria-labelledby="payfac-settlement-tab" className="space-y-5">
      <CommissionDestinationPanel key={master} master={master} applications={masterApps} disabled={busy} onRefresh={()=>setRevision(r=>r+1)}/>
      {profile&&scoped?<CompanySettlementPanel key={merchant+":"+application+":"+profile.state+":"+revision}
        merchant={merchant} profile={profile} disabled={busy}/>:<section className="rounded-2xl border border-border bg-card p-5">
        <h2 className="font-bold">Company settlement rehearsal</h2>
        <p className="text-sm text-muted-foreground">Select and load a company profile above before previewing or inspecting its settlement records.</p>
      </section>}
    </div>}
    {view==="developer"&&<div role="tabpanel" id="payfac-developer-panel" aria-labelledby="payfac-developer-tab">
      {profile&&scoped?<DeveloperCredentialsPanel key={merchant+":"+application+":"+profile.state+":"+revision} merchant={merchant} application={application} reviewed={profile.state==="reviewed"} disabled={busy}/>:
        <section className="rounded-2xl border border-border bg-card p-5"><h2 className="font-bold">PayFac developer integration</h2><p className="text-sm text-muted-foreground">Select and load the company profile to manage its sandbox credentials.</p></section>}
    </div>}
    {view==="recurring"&&<div role="tabpanel" id="payfac-recurring-panel" aria-labelledby="payfac-recurring-tab">
      {scoped?<RecurringMappingPanel key={master+":"+merchant+":"+application} merchant={merchant} application={application} master={master}
        masterApps={masterApps} disabled={busy} onChanged={()=>{reset();setRevision(r=>r+1);}}/>:
        <section className="rounded-2xl border border-border bg-card p-5"><h2 className="font-bold">Recurring collections</h2><p className="text-sm text-muted-foreground">Choose an active lending company and its test application above.</p></section>}
    </div>}
    {view==="renewals"&&<div role="tabpanel" id="payfac-renewals-panel" aria-labelledby="payfac-renewals-tab">
      <CredentialRenewalPanel key={master+":"+merchant+":"+application} master={master} masterApps={masterApps}
        merchant={scoped?merchant:""} application={scoped?application:""} disabled={busy}
        onChanged={()=>{reset();setRevision(r=>r+1);}}/>
    </div>}
    {view==="certification"&&<div role="tabpanel" id="payfac-certification-panel" aria-labelledby="payfac-certification-tab">
      {scoped?<CompanyCertificationPanel key={merchant+":"+application+":"+revision} merchant={merchant} application={application} disabled={busy} onNavigate={tab=>setView(tab)}/>:
        <section className="rounded-2xl border border-border bg-card p-5"><h2 className="font-bold">Company certification readiness</h2><p className="text-sm text-muted-foreground">Select an active lending company and its test application above. Production remains locked.</p></section>}
    </div>}
    {view==="disbursements"&&<div role="tabpanel" id="payfac-disbursements-panel" aria-labelledby="payfac-disbursements-tab" className="space-y-5">
      {profile&&scoped?<CompanyDisbursementPanel key={merchant+":"+application+":"+profile.state+":"+revision}
        merchant={merchant} profile={profile} disabled={busy}/>:<section className="rounded-2xl border border-border bg-card p-5">
        <h2 className="font-bold">Company loan disbursements</h2>
        <p className="text-sm text-muted-foreground">Select and load a company profile before managing its synthetic beneficiaries and loan instructions.</p>
      </section>}
    </div>}
  </div>;
}

