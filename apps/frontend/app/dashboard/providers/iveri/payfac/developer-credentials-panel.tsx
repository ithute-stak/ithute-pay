"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";

const API = process.env.NEXT_PUBLIC_API_BASE ?? "/api/v1";
const button = "rounded-xl border border-border px-4 py-2 text-sm font-semibold disabled:opacity-50";
const field = "mt-1 h-11 w-full rounded-xl border border-border bg-background px-3 text-sm";
const permissions = [
  ["payments:disbursements:test", "Status, readiness & events (read only)"],
  ["payments:disbursements:submit:test", "Beneficiary & loan proposals (submit only)"],
] as const;
type Scope = typeof permissions[number][0];
type Credential = {id:string; name:string; prefix:string; last4:string; scopes:[Scope];
  revoked:boolean; expires_at:string|null; created_at:string|null; last_used_at:string|null};
type Envelope = {merchant_id:string; application_id:string; environment:"test"; source:"sandbox_rehearsal";
  dispatch_enabled:false; live_enabled:false};
type Issued = Envelope & {credential:Credential; secret:string; replaced_key_id:string|null};
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const scopeName = (scope:Scope) => permissions.find(([key])=>key===scope)?.[1] ?? scope;
const csrf = () => decodeURIComponent(document.cookie.split(";").map(s=>s.trim()).find(s=>s.startsWith("ipb_csrf="))?.slice(9) ?? "");

function validCredential(value:unknown):value is Credential {
  if (!value || typeof value !== "object") return false;
  const c = value as Credential;
  return typeof c.id==="string" && uuid.test(c.id) && typeof c.name==="string" &&
    typeof c.prefix==="string" && /^ipb_test_[A-Za-z0-9_-]{7}$/.test(c.prefix) &&
    typeof c.last4==="string" && /^[A-Za-z0-9_-]{4}$/.test(c.last4) &&
    Array.isArray(c.scopes) && c.scopes.length===1 && permissions.some(([s])=>s===c.scopes[0]) &&
    typeof c.revoked==="boolean" && [c.expires_at,c.created_at,c.last_used_at].every(d=>d===null||
      typeof d==="string"&&Number.isFinite(Date.parse(d))) && !("secret" in c) && !("secret_hash" in c);
}

export function DeveloperCredentialsPanel({merchant,application,reviewed,disabled}:{
  merchant:string; application:string; reviewed:boolean; disabled:boolean;
}) {
  const [keys,setKeys]=useState<Credential[]>([]);
  const [loaded,setLoaded]=useState(false);
  const [name,setName]=useState("LoanHub status rehearsal");
  const [scope,setScope]=useState<Scope>(permissions[0][0]);
  const [days,setDays]=useState(30);
  const [secret,setSecret]=useState("");
  const [busy,setBusy]=useState(false);
  const [notice,setNotice]=useState("");
  const [error,setError]=useState("");
  const alive=useRef(false);
  useEffect(()=>{alive.current=true;return()=>{alive.current=false;};},[]);
  const path=API+"/admin/iveri/payfac/merchants/"+encodeURIComponent(merchant)+
    "/applications/"+encodeURIComponent(application)+"/developer-credentials";
  function envelope(data:unknown):data is Envelope {
    if(!data||typeof data!=="object")return false;
    const item=data as Envelope;
    return item.merchant_id===merchant&&item.application_id===application&&item.environment==="test"&&
      item.source==="sandbox_rehearsal"&&item.dispatch_enabled===false&&item.live_enabled===false;
  }
  async function request(suffix:string,method:"GET"|"POST",body?:object) {
    const response=await fetch(path+suffix,{method,credentials:"include",cache:"no-store",
      headers:{"Content-Type":"application/json","X-CSRF-Token":csrf()},
      body:body?JSON.stringify(body):undefined});
    if(!response.ok)throw new Error("Credential operation unavailable");
    const data:unknown=await response.json();
    if(!envelope(data))throw new Error("Mismatched credential scope");
    return data;
  }
  async function refresh() {
    const data=await request("","GET") as Envelope & {credentials:unknown};
    if(!Array.isArray(data.credentials)||!data.credentials.every(validCredential))throw new Error("Invalid credential list");
    if(alive.current){setKeys(data.credentials);setLoaded(true);}
  }
  async function execute(action:"load"|"issue"|"rotate"|"revoke",key?:Credential) {
    if(disabled||busy||!alive.current)return;
    if((action==="issue"||action==="rotate")&&!reviewed)return;
    setBusy(true);setSecret("");setError("");setNotice("");
    try {
      if(action==="load"){await refresh();return;}
      const body=action==="issue"?{name:name.trim(),scope,validity_days:days}:undefined;
      const suffix=key?"/"+encodeURIComponent(key.id)+"/"+action:"";
      const data=await request(suffix,"POST",body) as Issued;
      if(!alive.current)return;
      if(!validCredential(data.credential))throw new Error("Invalid credential result");
      if(action==="revoke"){
        if(data.credential.id!==key?.id||!data.credential.revoked||"secret" in data)throw new Error("Invalid revocation");
        setNotice("Credential revoked.");
      }else{
        const issued=data.credential;
        if(issued.revoked||issued.scopes[0]!== (key?key.scopes[0]:scope)||
          data.replaced_key_id!==(key?.id??null)||typeof data.secret!=="string"||
          !/^ipb_test_[A-Za-z0-9_-]{43}$/.test(data.secret)||
          !data.secret.startsWith(issued.prefix)||!data.secret.endsWith(issued.last4))throw new Error("Invalid one-time secret");
        setSecret(data.secret);
        setNotice(action==="rotate"?"Previous credential revoked; replacement issued.":"Sandbox credential issued.");
      }
      await refresh();
    }catch{if(alive.current){setLoaded(false);setKeys([]);setError("Credential operation unavailable or response could not be verified. Reload the list before retrying.");}}
    finally{if(alive.current)setBusy(false);}
  }
  function issue(event:FormEvent<HTMLFormElement>){event.preventDefault();if(name.trim().length>=2)void execute("issue");}
  return <section aria-label="PayFac developer credentials" className="rounded-2xl border border-border bg-card p-5 space-y-4">
    <h2 className="font-bold">PayFac developer credentials</h2>
    <p className="text-sm text-muted-foreground">Test keys are scoped to this company and application. Use a separate server-side key for each permission. No live credentials, bank transfer or webhook delivery can be enabled here.</p>
    <button type="button" className={button} disabled={disabled||busy} onClick={()=>void execute("load")}>Load developer credentials</button>
    {reviewed?<form onSubmit={issue} autoComplete="off" className="grid gap-3 md:grid-cols-3">
      <label className="text-sm font-semibold">Developer key label<input className={field} required minLength={2} maxLength={120} value={name} onChange={e=>setName(e.target.value)} disabled={busy||disabled}/></label>
      <label className="text-sm font-semibold">Developer permission<select className={field} value={scope} onChange={e=>setScope(e.target.value as Scope)} disabled={busy||disabled}>
        {permissions.map(([value,label])=><option key={value} value={value}>{label}</option>)}
      </select></label>
      <label className="text-sm font-semibold">Credential validity<select className={field} value={days} onChange={e=>setDays(Number(e.target.value))} disabled={busy||disabled}>
        {[7,30,90].map(d=><option key={d} value={d}>{d} days</option>)}
      </select></label>
      <button className={button+" md:col-span-3"} type="submit" disabled={!loaded||disabled||busy||name.trim().length<2}>Issue PayFac test credential</button>
    </form>:<p className="text-sm">New issuance and rotation require a current independently reviewed company profile. Existing credentials can still be revoked.</p>}
    {secret&&<div role="status" className="rounded-xl border border-amber-300 bg-amber-50 p-4 text-amber-950">
      <p className="font-bold">One-time secret — save in your server-side vault</p>
      <p className="text-sm">This secret cannot be retrieved later. Do not put it in LoanHub browser code, logs or screenshots. Switching company or tab hides it.</p>
      <code className="block break-all py-3 text-sm">{secret}</code>
      <button className={button} type="button" onClick={()=>setSecret("")}>Hide developer secret</button>
    </div>}
    {notice&&<p role="status" className="text-sm">{notice}</p>}
    {error&&<p role="alert" className="text-sm text-red-700">{error}</p>}
    {loaded&&<div className="space-y-2">
      {keys.length===0&&<p className="text-sm text-muted-foreground">No scoped PayFac credentials.</p>}
      {keys.map(key=>{
        const expired=key.expires_at!==null&&Date.parse(key.expires_at)<=Date.now();
        return <div key={key.id} className="flex flex-col gap-3 rounded-xl border border-border p-3 md:flex-row md:items-center md:justify-between">
          <div className="min-w-0 text-sm"><p className="font-semibold">{key.name}</p>
            <p className="break-all">{key.prefix}…{key.last4} · {scopeName(key.scopes[0])}</p>
            <p className="text-muted-foreground">{key.revoked?"Revoked":expired?"Expired":"Not revoked"} · Expires: {key.expires_at??"No expiry"}</p>
          </div>
          {!key.revoked&&<div className="flex flex-wrap gap-2">
            <button className={button} disabled={!reviewed||expired||busy||disabled} type="button"
              onClick={()=>{if(window.confirm("Rotate this test credential? The previous key will be revoked immediately."))void execute("rotate",key);}}>Rotate {key.name}</button>
            <button className={button} disabled={busy||disabled} type="button"
              onClick={()=>{if(window.confirm("Revoke this test credential?"))void execute("revoke",key);}}>Revoke {key.name}</button>
          </div>}
        </div>;
      })}
    </div>}
    <div className="rounded-xl border border-border p-4 text-sm space-y-2">
      <h3 className="font-semibold">Integration checklist</h3>
      <ol className="list-decimal space-y-1 pl-5">
        <li>Issue one status key and one proposal key, then store them separately on the integrating server.</li>
        <li>Submit only synthetic beneficiary and loan UUIDs; use independent administrator review.</li>
        <li>Poll GET /api/v1/payments/payfac/events with the status key. Verify signed offline fixtures locally.</li>
      </ol>
      <p className="font-semibold">External webhook delivery disabled. The public fixture secret is not a real webhook credential.</p>
      <a className="underline" href="/dashboard/documentation">Integration documentation</a>
    </div>
  </section>;
}
