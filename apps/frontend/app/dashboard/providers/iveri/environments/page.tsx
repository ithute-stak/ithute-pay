"use client";
import {useState,useRef,type FormEvent} from "react";
import Link from "next/link";
import {PageHeader} from "@/components/dashboard/page-header";

const API=process.env.NEXT_PUBLIC_API_BASE??"/api/v1";
const products=["collections","recurring","batch","refunds","payment_links","pos"] as const;
type Mode="sandbox"|"production";
type Status={environment:Mode;provider_mode:"Test"|"Live";gateway:string;version:number;state:"not_configured"|"staged"|"revoked";configuration_valid:boolean;authentication:"legacy"|"digest"|null;currency:"LSL"|"ZAR"|null;products:string[];reporting_configured:boolean;callback_configured:boolean;three_ds_return_configured:boolean;limit_configured:boolean;provider_certified:false;dispatch_enabled:false;posting_enabled:false;live_enabled:false};
const field="mt-1 h-11 w-full rounded-xl border border-border bg-background px-3 text-sm";
const empty={certificate_id:"",provider_application_id:"",digest_secret:"",callback_url:"",three_ds_return_url:"",max_amount_minor:"",user_group:"",username:"",password:"",acquirer:"",merchant_usn:""};
function csrf(){const cookie=document.cookie.split(";").map(x=>x.trim()).find(x=>x.startsWith("ipb_csrf="));return cookie?decodeURIComponent(cookie.slice(9)):"";}
export default function IVeriEnvironments(){
  const [mode,setMode]=useState<Mode>("sandbox");
  const [merchant,setMerchant]=useState("");
  const [application,setApplication]=useState("");
  const [values,setValues]=useState(empty);
  const [auth,setAuth]=useState<"legacy"|"digest">("digest");
  const [currency,setCurrency]=useState<"LSL"|"ZAR">("LSL");
  const [selected,setSelected]=useState<string[]>([]);
  const [reporting,setReporting]=useState(false);
  const [status,setStatus]=useState<Status|null>(null);
  const [busy,setBusy]=useState(false);
  const [message,setMessage]=useState("");
  const active=useRef(false);
  const scoped=Boolean(merchant.trim()&&application.trim());
  function clear(){setValues({...empty});setSelected([]);setReporting(false);setAuth("digest");setCurrency("LSL");}
  function reset(){setStatus(null);setMessage("");clear();}
  function update(key:keyof typeof empty,value:string){setValues(old=>({...old,[key]:value}));}
  async function run(action:"load"|"save"|"revoke"){
    if(active.current||!scoped||(action!=="load"&&!status))return;
    if(action==="revoke"&&!window.confirm("Revoke the staged credentials for this environment?"))return;
    if(action==="save"&&mode==="production"&&!window.confirm("Store production credentials in the inactive vault? This does not enable payments."))return;
    active.current=true;setBusy(true);setMessage("");
    try{
      const url=API+"/admin/iveri/merchants/"+encodeURIComponent(merchant.trim())+"/applications/"+encodeURIComponent(application.trim())+"/environment-profiles/"+mode;
      const body=action==="save"?{expected_version:status!.version,certificate_id:values.certificate_id.trim(),provider_application_id:values.provider_application_id.trim(),
        authentication:auth,digest_secret:auth==="digest"?values.digest_secret:null,currency,products:selected,
        callback_url:values.callback_url.trim()||null,three_ds_return_url:values.three_ds_return_url.trim()||null,
        max_amount_minor:values.max_amount_minor?Number(values.max_amount_minor):null,
        reporting:reporting?{user_group:values.user_group,username:values.username,password:values.password,acquirer:values.acquirer,merchant_usn:values.merchant_usn}:null}:action==="revoke"?{expected_version:status!.version}:undefined;
      const response=await fetch(url+(action==="revoke"?"/revoke":""),{method:action==="load"?"GET":action==="save"?"PUT":"POST",credentials:"include",cache:"no-store",
        headers:{"Content-Type":"application/json","X-CSRF-Token":csrf()},body:body?JSON.stringify(body):undefined});
      if(!response.ok)throw new Error(response.status===409?"Configuration rejected. Reload the profile and check the environment, encryption and required fields.":"Request rejected. Check access and field values.");
      const data:Status=await response.json();
      if(data.environment!==mode||data.provider_mode!==(mode==="sandbox"?"Test":"Live")||data.gateway!=="https://portal.nedsecure.co.za"||!Number.isSafeInteger(data.version)||data.version<0||!["not_configured","staged","revoked"].includes(data.state)||typeof data.configuration_valid!=="boolean"||data.dispatch_enabled!==false||data.posting_enabled!==false||data.live_enabled!==false||data.provider_certified!==false)throw new Error("Invalid profile response.");
      setStatus(data);
      setMessage(action==="save"?"Encrypted profile staged. No network dispatch enabled.":action==="revoke"?"Staged credentials revoked.":"Profile status loaded.");
    }catch(error){setStatus(null);setMessage(error instanceof Error?error.message:"Request failed.");}
    finally{clear();active.current=false;setBusy(false);}
  }
  function input(key:keyof typeof empty,label:string,required=false,type="text",maxLength?:number){
    return <label className="text-sm font-semibold">{label}<input className={field} type={type} required={required} maxLength={maxLength} autoComplete="off" value={values[key]} disabled={busy} onChange={e=>update(key,e.target.value)}/></label>;
  }
  function submit(e:FormEvent<HTMLFormElement>){e.preventDefault();void run("save");}
  return <div className="w-full space-y-5">
    <PageHeader title="iVeri environment configuration" description="Securely stage separate sandbox and production profiles. Configuration is not authorization to transact."/>
    <Link href="/dashboard/providers/iveri" className="text-sm underline">Back to iVeri provider workspace</Link>
    <div className="grid grid-cols-2 gap-3">{(["sandbox","production"] as const).map(env=><button key={env} type="button" disabled={busy} aria-pressed={mode===env} onClick={()=>{if(mode!==env){setMode(env);setApplication("");reset();}}} className={"rounded-2xl border p-4 text-left "+(mode===env?"border-primary bg-card":"border-border")}><strong className="capitalize">{env}</strong><p className="text-sm text-muted-foreground">{env==="sandbox"?"Test application · Staging only":"Live application · Activation locked"}</p></button>)}</div>
    <section className="rounded-2xl border border-border bg-card p-5 space-y-4">
      <h2 className="font-bold">Application scope</h2>
      <div className="grid gap-4 md:grid-cols-2">
        <label className="text-sm font-semibold">Merchant ID<input className={field} value={merchant} disabled={busy} onChange={e=>{setMerchant(e.target.value);setApplication("");reset();}}/></label>
        <label className="text-sm font-semibold">Internal {mode==="sandbox"?"test":"live"} application ID<input className={field} value={application} disabled={busy} onChange={e=>{setApplication(e.target.value);reset();}}/></label>
      </div>
      <button type="button" disabled={busy||!scoped} onClick={()=>void run("load")} className="rounded-xl border px-4 py-2 text-sm">Load profile status</button>
      {message&&<p role="status" className="text-sm">{message}</p>}
      {status&&<div className="grid gap-3 md:grid-cols-3 text-sm"><div>State: <strong>{status.state}</strong></div><div>Version: <strong>{status.version}</strong></div><div>Configuration: <strong>{status.configuration_valid?"Locally valid":"Not validated"}</strong></div><div>Reporting: {status.reporting_configured?"Stored":"Not stored"}</div><div>Callback: {status.callback_configured?"Stored":"Not stored"}</div><div>3DS return: {status.three_ds_return_configured?"Stored":"Not stored"}</div></div>}
    </section>
    <form onSubmit={submit} autoComplete="off" className="space-y-5">
      <fieldset disabled={busy||!status} className="space-y-5">
        <section className="rounded-2xl border border-border bg-card p-5 space-y-4">
          <h2 className="font-bold">Gateway and authentication</h2>
          <div className="grid gap-4 md:grid-cols-2">
            <label className="text-sm font-semibold">Gateway<input readOnly className={field} value="https://portal.nedsecure.co.za"/></label>
            <label className="text-sm font-semibold">Provider mode<input readOnly className={field} value={mode==="sandbox"?"Test":"Live"}/></label>
            {input("certificate_id","Certificate ID",true,"password",38)}
            {input("provider_application_id",mode==="sandbox"?"Test ApplicationID":"Live ApplicationID",true,"password",38)}
            <label className="text-sm font-semibold">Authentication<select className={field} value={auth} onChange={e=>{setAuth(e.target.value as typeof auth);update("digest_secret","");}}><option value="digest">Digest authentication</option><option value="legacy">Legacy certificate-only</option></select></label>
            {auth==="digest"&&input("digest_secret","Authentication secret",true,"password",512)}
          </div>
        </section>
        <section className="rounded-2xl border border-border bg-card p-5 space-y-4">
          <h2 className="font-bold">Payment capabilities and limits</h2>
          <div className="grid gap-4 md:grid-cols-2">
            <label className="text-sm font-semibold">Requested currency<select className={field} value={currency} onChange={e=>setCurrency(e.target.value as typeof currency)}><option>LSL</option><option>ZAR</option></select></label>
            {input("max_amount_minor","Provider maximum amount (minor units)",false,"number")}
          </div>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">{products.map(product=><label key={product} className="flex items-center gap-2 text-sm capitalize"><input type="checkbox" checked={selected.includes(product)} onChange={e=>setSelected(old=>e.target.checked?[...old,product]:old.filter(x=>x!==product))}/>{product.replaceAll("_"," ")}</label>)}</div>
          <p className="text-sm text-muted-foreground">Requested capabilities only. Bank approval and certification remain required.</p>
        </section>
        <section className="rounded-2xl border border-border bg-card p-5 space-y-4">
          <h2 className="font-bold">Registered callback and 3D Secure return URLs</h2>
          <div className="grid gap-4 md:grid-cols-2">{input("callback_url","Out-of-band notification URL",false,"url",512)}{input("three_ds_return_url","3D Secure return URL",false,"url",512)}</div>
          <p className="text-sm text-muted-foreground">Registration values only. No callback receiver or authentication is enabled by saving these URLs.</p>
        </section>
        <section className="rounded-2xl border border-border bg-card p-5 space-y-4">
          <h2 className="font-bold">Backoffice reporting credentials</h2>
          <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={reporting} onChange={e=>{setReporting(e.target.checked);if(!e.target.checked)setValues(v=>({...v,user_group:"",username:"",password:"",acquirer:"",merchant_usn:""}));}}/>Stage reporting configuration</label>
          {reporting&&<div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">{input("user_group","UserGroup",true,"text",10)}{input("username","UserName",true,"password",16)}{input("password","Password",true,"password",32)}{input("acquirer","Acquirer",true,"text",32)}{input("merchant_usn","MerchantUsn",true,"text",20)}</div>}
        </section>
        <div className="flex flex-wrap gap-2"><button type="submit" className="rounded-xl border px-4 py-2 text-sm font-semibold">Save encrypted {mode} profile</button><button type="button" disabled={status?.state!=="staged"} onClick={()=>void run("revoke")} className="rounded-xl border px-4 py-2 text-sm">Revoke staged credentials</button></div>
      </fieldset>
      <p className="text-sm text-muted-foreground">Load status before editing. Saving replaces the complete staged profile, including optional settings. Secrets are never returned. The original sandbox rehearsal configuration is separate; staging does not apply or activate it.</p>
    </form>
  </div>;
}
