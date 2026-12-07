"use client";

import { useRef, useState } from "react";

const API = process.env.NEXT_PUBLIC_API_BASE ?? "/api/v1";
const field = "mt-1 h-11 w-full rounded-xl border border-border bg-background px-3 text-sm";
const button = "rounded-xl border border-border px-4 py-2 text-sm font-semibold disabled:opacity-50";
const section = "rounded-2xl border border-border bg-card p-5 space-y-4";
const labels = {company:"Company profile", recurring:"Recurring mapping", commission:"Commission destination", beneficiary:"Borrower beneficiary"} as const;
type Kind = keyof typeof labels;
type Data = Record<string, unknown>;
type Scope = {kind:Kind; merchant:string; application:string; master:string; borrower:string; masterApps:{id:string;name:string}[]};
type Snapshot = {row:Data; version:number; state:string; role:string; staged:number|null; company:Data|null; companyCurrent:boolean};
type History = {rows:Data[]; next:number|null};
const lockedFlags = ["dispatch_enabled","posting_enabled","execution_authorized","live_enabled"];
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
function ref(v:unknown):v is string {return typeof v==="string"&&uuid.test(v)&&v!=="00000000-0000-0000-0000-000000000000";}
function obj(v:unknown):v is Data {return !!v&&typeof v==="object"&&!Array.isArray(v);}
function version(v:unknown):v is number {return typeof v==="number"&&Number.isSafeInteger(v)&&v>0;}
function safe(v:Data, extra:string[]=[]){return v.source==="sandbox_rehearsal"&&[...lockedFlags,...extra].every(k=>v[k]===false);}
const versionKey=(kind:Kind)=>kind==="recurring"?"recurring_profile_version":"master_profile_version";
const stateKey=(kind:Kind)=>kind==="recurring"?"mapping_state":"state";
const expectedKey=(kind:Kind)=>"expected_"+versionKey(kind);
function base(m:string,a:string){return API+"/admin/iveri/payfac/merchants/"+encodeURIComponent(m)+"/applications/"+encodeURIComponent(a);}
function endpoint(s:Scope){
  return base(s.merchant,s.application)+({company:"",recurring:"/recurring-mapping",commission:"/commission-destination",beneficiary:"/beneficiaries/"+encodeURIComponent(s.borrower)}[s.kind]);
}
async function read(path:string,body?:Data):Promise<unknown>{
  const cookie=document.cookie.split(";").map(x=>x.trim()).find(x=>x.startsWith("ipb_csrf="));
  const r=await fetch(path,{method:body?"POST":"GET",credentials:"include",cache:"no-store",
    headers:{"Content-Type":"application/json","X-CSRF-Token":cookie?decodeURIComponent(cookie.slice(9)):""},
    body:body?JSON.stringify(body):undefined});
  if(!r.ok)throw new Error("Unavailable");
  return r.json();
}
function validCompany(v:unknown,s:Scope):v is Data{
  return obj(v)&&safe(v,["bank_accounts_verified","provider_certified"])&&v.application_id===s.application&&
    s.masterApps.some(a=>a.id===v.master_application_id)&&version(v.master_profile_version)&&
    ["pending","reviewed","suspended"].includes(String(v.state))&&v.settlement_model==="provider_direct"&&
    typeof v.sub_id==="string"&&/^TEST-[A-Z0-9_-]{1,59}$/.test(v.sub_id)&&
    ref(v.funding_reference)&&ref(v.settlement_reference)&&v.funding_reference!==v.settlement_reference&&
    ["name","city","region","postal_code","address","category_code"].every(k=>typeof v[k]==="string"&&String(v[k]).length>0);
}
function validRow(v:unknown,s:Scope,company:Data|null):v is Data{
  if(!obj(v)||!safe(v,["bank_accounts_verified","provider_certified"])||
      !version(v[versionKey(s.kind)])||!["pending","reviewed","suspended"].includes(String(v[stateKey(s.kind)])))return false;
  if(s.kind==="company")return validCompany(v,s);
  if(s.kind==="commission")return v.master_application_id===s.application&&ref(v.account_reference)&&v.split_approved===false;
  if(!company||v.application_id!==s.application||v.master_application_id!==company.master_application_id||
    v.sub_id!==company.sub_id||v.funding_reference!==company.funding_reference)return false;
  if(s.kind==="recurring")return validCompany(v,s)&&v.master_profile_version===company.master_profile_version&&
    v.initial_application_id===company.master_application_id&&v.initial_profile_version===company.master_profile_version&&
    v.settlement_reference===company.settlement_reference&&s.masterApps.some(a=>a.id===v.recurring_application_id)&&
    v.recurring_application_id!==v.master_application_id&&["pending","reviewed"].includes(String(v.mapping_state));
  return v.borrower_reference===s.borrower&&ref(v.account_reference)&&
    ![s.borrower,company.funding_reference,company.settlement_reference].includes(v.account_reference)&&
    v.beneficiary_verified===false;
}
function roleId(row:Data,kind:Kind){return String(row[kind==="recurring"?"recurring_application_id":"master_application_id"]);}
function sameIdentity(a:Data,b:Data,kind:Kind){
  const keys=kind==="commission"?["master_application_id","account_reference"]:
    kind==="beneficiary"?["application_id","master_application_id","borrower_reference","account_reference","funding_reference","sub_id"]:
    kind==="recurring"?["application_id","master_application_id","recurring_application_id","sub_id","settlement_reference","funding_reference"]:
    ["application_id","master_application_id","sub_id","name","city","region","postal_code","address","category_code","settlement_reference","funding_reference"];
  return keys.every(k=>a[k]===b[k]);
}
async function stagedVersion(master:string,role:string):Promise<number|null>{
  try{
    const env=await read(API+"/admin/iveri/merchants/"+encodeURIComponent(master)+"/applications/"+encodeURIComponent(role)+"/environment-profiles/sandbox");
    if(obj(env)&&env.environment==="sandbox"&&env.provider_mode==="Test"&&env.state==="staged"&&env.configuration_valid===true&&
      ["provider_certified","dispatch_enabled","posting_enabled","live_enabled"].every(k=>env[k]===false)&&version(env.version))return env.version;
  }catch{/* History remains accessible if credential status is unavailable. */}
  return null;
}
async function loadSnapshot(s:Scope):Promise<Snapshot>{
  let company:Data|null=null;
  if(s.kind==="recurring"||s.kind==="beneficiary"){
    const c=await read(base(s.merchant,s.application));
    if(!validCompany(c,s))throw new Error();
    company=c;
  }
  const row=await read(endpoint(s));
  if(!validRow(row,s,company))throw new Error();
  const role=roleId(row,s.kind);
  const staged=await stagedVersion(s.master,role);
  const companyCurrent=!company||(company.state==="reviewed"&&company.master_profile_version===
    (s.kind==="recurring"?await stagedVersion(s.master,String(company.master_application_id)):staged));
  return {row,version:Number(row[versionKey(s.kind)]),state:String(row[stateKey(s.kind)]),role,staged,company,companyCurrent};
}
async function loadHistory(s:Scope,snapshot:Snapshot,before:number|null):Promise<History>{
  const v=await read(endpoint(s)+"/history?limit=20"+(before===null?"":"&before_version="+before));
  if(!obj(v)||!safe(v)||v[s.kind==="commission"?"master_application_id":"application_id"]!==s.application||
    (s.kind==="beneficiary"&&v.borrower_reference!==s.borrower)||!Array.isArray(v.history)||v.history.length>20)throw new Error();
  let previous=before??snapshot.version;
  const rows:Data[]=[];
  for(const row of v.history){
    if(!obj(row)||!version(row[versionKey(s.kind)])||!version(row.replacement_profile_version)||
      Number(row[versionKey(s.kind)])>=previous||Number(row.replacement_profile_version)<=Number(row[versionKey(s.kind)])||
      Number(row.replacement_profile_version)!==previous||
      !["pending","reviewed"].includes(String(row[stateKey(s.kind)]))||
      !ref(row.proposed_by)||!ref(row.superseded_by)||!(row.reviewed_by===null||ref(row.reviewed_by))||
      typeof row.original_created_at!=="string"||!Number.isFinite(Date.parse(row.original_created_at))||
      typeof row.original_updated_at!=="string"||!Number.isFinite(Date.parse(row.original_updated_at)))throw new Error();
    if(s.kind==="recurring"){
      if(row.recurring_application_id!==snapshot.role)throw new Error();
    }else if(!validRow(row,s,snapshot.company)||!sameIdentity(row,snapshot.row,s.kind))throw new Error();
    previous=Number(row[versionKey(s.kind)]);rows.push(row);
  }
  if(v.next_before_version!==null&&(!version(v.next_before_version)||rows.length!==20||v.next_before_version!==previous))throw new Error();
  return {rows,next:v.next_before_version as number|null};
}
export function CredentialRenewalPanel({master,masterApps,merchant,application,disabled,onChanged}:{
  master:string;masterApps:{id:string;name:string}[];merchant:string;application:string;disabled:boolean;onChanged:()=>void;
}){
  const [kind,setKind]=useState<Kind>("company");
  const [selected,setSelected]=useState("");
  const [borrower,setBorrower]=useState("");
  const a=kind==="commission"?(masterApps.some(x=>x.id===selected)?selected:""):application;
  const m=kind==="commission"?master:merchant;
  const ready=ref(master)&&ref(m)&&ref(a)&&(kind!=="beneficiary"||ref(borrower));
  return <section aria-label="Credential renewal administration" className={section}>
    <h2 className="font-bold">Credential renewal and audit history</h2>
    <p className="text-sm text-muted-foreground">Restage an existing synthetic identity only after a newer sandbox credential has been staged. Renewal clears approval; a different administrator must review the exact replacement version. Old financial evidence is not changed.</p>
    <label className="block text-sm font-semibold">Renewal record<select className={field} value={kind} disabled={disabled} onChange={e=>{setKind(e.target.value as Kind);setSelected("");setBorrower("");}}>
      {Object.entries(labels).map(([k,label])=><option key={k} value={k}>{label}</option>)}
    </select></label>
    {kind==="commission"&&<label className="block text-sm font-semibold">Renewal master application<select className={field} value={a} disabled={disabled} onChange={e=>setSelected(e.target.value)}>
      <option value="">Choose master test application</option>{masterApps.map(x=><option key={x.id} value={x.id}>{x.name}</option>)}
    </select></label>}
    {kind==="beneficiary"&&<label className="block text-sm font-semibold">Renewal synthetic borrower UUID<input className={field} value={borrower} maxLength={36} autoComplete="off" disabled={disabled} onChange={e=>setBorrower(e.target.value.toLowerCase())}/></label>}
    {ready?<RenewalActions key={[kind,m,a,borrower,master].join(":")} scope={{kind,merchant:m,application:a,master,borrower,masterApps}} disabled={disabled} onChanged={onChanged}/>:
      <p className="text-sm">Select the applicable active test application and, for a beneficiary, its existing synthetic borrower UUID.</p>}
  </section>;
}
function RenewalActions({scope,disabled,onChanged}:{scope:Scope;disabled:boolean;onChanged:()=>void}){
  const [snapshot,setSnapshot]=useState<Snapshot|null>(null);
  const [history,setHistory]=useState<History|null>(null);
  const [message,setMessage]=useState("");
  const [busy,setBusy]=useState(false);
  const [confirmed,setConfirmed]=useState(false);
  const inFlight=useRef(false);
  const companyReady=snapshot?.companyCurrent===true;
  const canRenew=!!snapshot&&snapshot.staged!==null&&snapshot.staged>snapshot.version&&snapshot.state!=="suspended"&&companyReady;
  const canReview=!!snapshot&&snapshot.staged===snapshot.version&&snapshot.state==="pending"&&companyReady;
  async function act(action:"load"|"renew"|"review"|"older"){
    if(inFlight.current||disabled||(action==="renew"&&(!canRenew||!confirmed))||(action==="review"&&(!canReview||!confirmed)))return;
    inFlight.current=true;setBusy(true);setMessage("");setConfirmed(false);
    try{
      if(action==="older"){
        if(!snapshot||!history?.next)throw new Error();
        const older=await loadHistory(scope,snapshot,history.next);
        setHistory({rows:[...history.rows,...older.rows],next:older.next});return;
      }
      if(action!=="load"){
        if(!snapshot||snapshot.staged===null)throw new Error();
        const body:Data={[expectedKey(scope.kind)]:action==="renew"?snapshot.staged:snapshot.version};
        if(action==="renew")body.expected_previous_version=snapshot.version;
        // Invalidate all other company views even if the network outcome is uncertain.
        onChanged();
        const result=await read(endpoint(scope)+"/"+action,body);
        if(!validRow(result,scope,snapshot.company)||!sameIdentity(result,snapshot.row,scope.kind)||
          result[versionKey(scope.kind)]!==body[expectedKey(scope.kind)]||result[stateKey(scope.kind)]!==(action==="renew"?"pending":"reviewed"))throw new Error();
      }
      const latest=await loadSnapshot(scope);
      if(action!=="load"&&snapshot&&(!sameIdentity(latest.row,snapshot.row,scope.kind)||
        latest.version!==(action==="renew"?snapshot.staged:snapshot.version)||
        latest.state!==(action==="renew"?"pending":"reviewed")))throw new Error();
      const audit=await loadHistory(scope,latest,null);
      setSnapshot(latest);setHistory(audit);
      setMessage(action==="renew"?"Replacement staged. Independent review is required.":action==="review"?"Independent sandbox review recorded.":"Current record and audit history loaded.");
    }catch{
      setSnapshot(null);setHistory(null);
      setMessage("Request unavailable, changed or unsafe. Reload the record and verify current credentials, scope and independent review. No financial execution was requested.");
    }finally{inFlight.current=false;setBusy(false);}
  }
  return <div className="space-y-3">
    <button className={button} disabled={busy||disabled} onClick={()=>void act("load")}>Load renewal record</button>
    {snapshot&&history&&<>
      <div className="rounded-xl border border-border p-4 space-y-2">
        <h3 className="font-semibold">{labels[scope.kind]} · {snapshot.state}</h3>
        <p className="text-sm break-all">Credential role: {scope.masterApps.find(a=>a.id===snapshot.role)?.name} ({snapshot.role})</p>
        {typeof snapshot.row.sub_id==="string"&&<p className="text-sm break-all">Synthetic submerchant: {snapshot.row.sub_id}</p>}
        {typeof snapshot.row.account_reference==="string"&&<p className="text-sm break-all">Synthetic account reference: {snapshot.row.account_reference}</p>}
        {typeof snapshot.row.settlement_reference==="string"&&<p className="text-sm break-all">Synthetic receiving reference: {snapshot.row.settlement_reference}</p>}
        {typeof snapshot.row.funding_reference==="string"&&<p className="text-sm break-all">Synthetic funding reference: {snapshot.row.funding_reference}</p>}
        <p className="text-sm">Bound version: {snapshot.version} · Current staged version: {snapshot.staged??"Unavailable"}</p>
        {snapshot.staged===null&&<p className="text-sm">A valid staged sandbox role is required for changes.</p>}
        {snapshot.state==="suspended"&&<p className="text-sm">Suspended records cannot be renewed or reviewed.</p>}
        {!companyReady&&<p className="text-sm">Review the company against its current master credentials first.</p>}
        {(canRenew||canReview)&&<label className="flex gap-2 text-sm"><input type="checkbox" checked={confirmed} disabled={busy||disabled} onChange={e=>setConfirmed(e.target.checked)}/>Confirm the displayed synthetic identity and exact credential version. No bank verification or money movement.</label>}
        <div className="flex flex-wrap gap-2">
          <button className={button} disabled={!canRenew||!confirmed||busy||disabled} onClick={()=>void act("renew")}>Stage renewal</button>
          <button className={button} disabled={!canReview||!confirmed||busy||disabled} onClick={()=>void act("review")}>Independently review version</button>
        </div>
      </div>
      <h3 className="font-semibold">Archived credential versions</h3>
      {history.rows.length===0?<p className="text-sm">No previous versions.</p>:<div className="space-y-2">{history.rows.map(row=><article key={String(row[versionKey(scope.kind)])} className="rounded-xl border border-border p-3 text-sm space-y-1">
        <p className="font-semibold">Version {String(row[versionKey(scope.kind)])} → {String(row.replacement_profile_version)} · {String(row[stateKey(scope.kind)])}</p>
        <p className="break-all">Proposed by: {String(row.proposed_by)}</p><p className="break-all">Reviewed by: {row.reviewed_by===null?"Not reviewed":String(row.reviewed_by)}</p>
        <p className="break-all">Superseded by: {String(row.superseded_by)}</p><p>Original updated: {String(row.original_updated_at)}</p>
      </article>)}</div>}
      {history.next!==null&&<button className={button} disabled={busy||disabled} onClick={()=>void act("older")}>Load older versions</button>}
    </>}
    {message&&<p role="status" className="text-sm">{message}</p>}
  </div>;
}
