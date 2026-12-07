"use client";

import { useState } from "react";

const API = process.env.NEXT_PUBLIC_API_BASE ?? "/api/v1";
const field = "mt-1 h-11 w-full rounded-xl border border-border bg-background px-3 text-sm";
const button = "rounded-xl border border-border px-4 py-2 text-sm font-semibold disabled:opacity-50";
const section = "rounded-2xl border border-border bg-card p-5 space-y-4";
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const zero = "00000000-0000-0000-0000-000000000000";
const flags = ["bank_accounts_verified","provider_certified","dispatch_enabled","posting_enabled","execution_authorized","live_enabled"];
type Profile = {application_id:string;master_application_id:string;master_profile_version:number;
  sub_id:string;funding_reference:string;settlement_reference:string;state:"pending"|"reviewed"|"suspended"};
type Route = {application_id:string;master_application_id:string;master_profile_version:number;sub_id:string;funding_reference:string;borrower_reference:string};
type Beneficiary = Route & {account_reference:string;state:"pending"|"reviewed"|"suspended"};
type Instruction = Route & {merchant_id:string;loan_reference:string;state:"pending"|"reviewed";principal_minor:number;commission_bps:number;
  commission_minor:number;provider_cost_minor:number;lender_debit_minor:number;borrower_credit_minor:number};
type Readiness = Instruction & {rehearsal_ready:boolean;readiness_reason:string;beneficiary_account_reference:string|null};
const reasons:Record<string,string> = {
  instruction_not_reviewed:"Loan instruction requires independent review.",
  beneficiary_missing:"No beneficiary registered for this borrower.",
  beneficiary_not_reviewed:"Beneficiary is pending or suspended.",
  route_unavailable:"Current funding route or frozen terms unavailable.",
  synthetic_match:"Synthetic match only — not authorization to transfer funds."
};
function ref(v:unknown):v is string {return typeof v==="string"&&uuid.test(v)&&v!==zero;}
function object(v:unknown):v is Record<string,unknown> {return !!v&&typeof v==="object"&&!Array.isArray(v);}
function amount(v:unknown,max=9999999999):v is number {return typeof v==="number"&&Number.isSafeInteger(v)&&v>=0&&v<=max;}
function minor(v:string,max=9999999999):number|null {return /^\d{1,10}$/.test(v)&&amount(Number(v),max)?Number(v):null;}
function money(v:number){return "M"+(v/100).toFixed(2);}
function routeMatches(v:Record<string,unknown>,p:Profile,b:string){
  return ref(b)&&v.source==="sandbox_rehearsal"&&flags.every(k=>v[k]===false)&&
    v.application_id===p.application_id&&v.master_application_id===p.master_application_id&&
    v.master_profile_version===p.master_profile_version&&v.sub_id===p.sub_id&&
    v.funding_reference===p.funding_reference&&v.borrower_reference===b&&b!==p.funding_reference&&b!==p.settlement_reference;
}
function validBeneficiary(v:unknown,p:Profile,b:string):v is Beneficiary{
  return object(v)&&routeMatches(v,p,b)&&v.beneficiary_verified===false&&ref(v.account_reference)&&
    ![b,p.funding_reference,p.settlement_reference].includes(v.account_reference)&&
    (v.state==="pending"||v.state==="reviewed"||v.state==="suspended");
}
function validInstruction(v:unknown,p:Profile,m:string,b:string,l:string):v is Instruction{
  if(!object(v)||!routeMatches(v,p,b)||v.merchant_id!==m||v.loan_reference!==l||
    v.currency!=="LSL"||v.funds_flow!=="company_direct_to_borrower"||v.commission_model!=="separate_charge_candidate"||
    v.funds_verified!==false||v.bank_disbursement_approved!==false||(v.state!=="pending"&&v.state!=="reviewed")||
    !amount(v.principal_minor)||v.principal_minor===0||!amount(v.commission_bps,10000)||
    !amount(v.provider_cost_minor)||!amount(v.commission_minor)||!amount(v.lender_debit_minor,29999999997))return false;
  return v.borrower_credit_minor===v.principal_minor&&v.commission_minor===Math.floor((v.principal_minor*v.commission_bps+5000)/10000)&&
    v.lender_debit_minor===v.principal_minor+v.commission_minor+v.provider_cost_minor;
}
function sameInstruction(a:Instruction,b:Instruction){
  return a.principal_minor===b.principal_minor&&a.commission_bps===b.commission_bps&&
    a.commission_minor===b.commission_minor&&a.provider_cost_minor===b.provider_cost_minor&&a.borrower_credit_minor===b.borrower_credit_minor&&
    a.lender_debit_minor===b.lender_debit_minor;
}
function validReadiness(v:unknown,p:Profile,m:string,b:string,l:string,loan:Instruction,beneficiary:Beneficiary|null):v is Readiness{
  if(!validInstruction(v,p,m,b,l)||!sameInstruction(v,loan)||v.state!==loan.state)return false;
  const r=v as Instruction & Record<string,unknown>;
  if(r.beneficiary_verified!==false)return false;
  if(r.rehearsal_ready===true)return p.state==="reviewed"&&loan.state==="reviewed"&&beneficiary?.state==="reviewed"&&
    r.readiness_reason==="synthetic_match"&&r.beneficiary_account_reference===beneficiary.account_reference;
  return r.rehearsal_ready===false&&r.beneficiary_account_reference===null&&
    typeof r.readiness_reason==="string"&&Object.prototype.hasOwnProperty.call(reasons,r.readiness_reason)&&r.readiness_reason!=="synthetic_match";
}
async function request(path:string,method:"GET"|"POST",body?:Record<string,unknown>){
  const cookie=document.cookie.split(";").map(x=>x.trim()).find(x=>x.startsWith("ipb_csrf="));
  return fetch(path,{method,credentials:"include",cache:"no-store",headers:{"Content-Type":"application/json","X-CSRF-Token":cookie?decodeURIComponent(cookie.slice(9)):""},
    body:body===undefined?undefined:JSON.stringify(body)});
}

export function CompanyDisbursementPanel({merchant,profile,disabled=false}:{merchant:string;profile:Profile;disabled?:boolean}){
  const [borrower,setBorrower]=useState("");
  const [loanRef,setLoanRef]=useState("");
  const [account,setAccount]=useState("");
  const [beneficiary,setBeneficiary]=useState<Beneficiary|null>(null);
  const [loan,setLoan]=useState<Instruction|null>(null);
  const [readiness,setReadiness]=useState<Readiness|null>(null);
  const [missingBeneficiary,setMissingBeneficiary]=useState(false);
  const [missingLoan,setMissingLoan]=useState(false);
  const [confirmBeneficiary,setConfirmBeneficiary]=useState(false);
  const [confirmLoan,setConfirmLoan]=useState(false);
  const [principal,setPrincipal]=useState("");
  const [bps,setBps]=useState("200");
  const [cost,setCost]=useState("");
  const [busy,setBusy]=useState(false);
  const [beneficiaryMessage,setBeneficiaryMessage]=useState("");
  const [loanMessage,setLoanMessage]=useState("");
  const locked=busy||disabled;
  const reviewed=profile.state==="reviewed";
  const borrowerValid=ref(borrower)&&borrower!==profile.funding_reference&&borrower!==profile.settlement_reference;
  const loanValid=borrowerValid&&ref(loanRef);
  const p=minor(principal),k=minor(bps,10000),c=minor(cost);
  const validTerms=p!==null&&p>0&&k!==null&&c!==null;
  const base=API+"/admin/iveri/payfac/merchants/"+encodeURIComponent(merchant)+"/applications/"+encodeURIComponent(profile.application_id);
  function resetLoan(){setLoan(null);setReadiness(null);setMissingLoan(false);setConfirmLoan(false);setLoanMessage("");}
  function changeBorrower(value:string){
    setBorrower(value.toLowerCase());setBeneficiary(null);setMissingBeneficiary(false);setAccount("");setConfirmBeneficiary(false);
    setBeneficiaryMessage("");resetLoan();
  }
  function changeLoan(value:string){setLoanRef(value.toLowerCase());resetLoan();}
  async function beneficiaryAction(action:"load"|"propose"|"review"|"suspend"){
    if(locked||!borrowerValid)return;
    if(action==="propose"&&(!reviewed||!missingBeneficiary||!confirmBeneficiary||!ref(account)))return;
    if(action==="review"&&(!reviewed||beneficiary?.state!=="pending"))return;
    if(action==="suspend"&&(!beneficiary||beneficiary.state==="suspended"))return;
    setBusy(true);setReadiness(null);setConfirmBeneficiary(false);setBeneficiaryMessage("");
    try{
      const res=await request(base+"/beneficiaries/"+borrower+(action==="review"?"/review":action==="suspend"?"/suspend":""),
        action==="load"?"GET":"POST",action==="propose"?{account_reference:account,confirm_synthetic_only:true}:action==="review"&&beneficiary?{expected_master_profile_version:beneficiary.master_profile_version}:undefined);
      if(action==="load"&&res.status===404){
        setBeneficiary(null);setMissingBeneficiary(true);setAccount(crypto.randomUUID());
        setBeneficiaryMessage("No synthetic beneficiary found.");return;
      }
      if(!res.ok)throw new Error();
      const data:unknown=await res.json();
      if(!validBeneficiary(data,profile,borrower)||
        (action==="propose"&&(data.account_reference!==account||data.state!=="pending"))||
        (action==="review"&&(data.account_reference!==beneficiary?.account_reference||data.state!=="reviewed"))||
        (action==="suspend"&&(data.account_reference!==beneficiary?.account_reference||data.state!=="suspended")))throw new Error();
      setBeneficiary(data);setMissingBeneficiary(false);setAccount(data.account_reference);
      setBeneficiaryMessage("Synthetic beneficiary status updated. No bank verification performed.");
    }catch{
      setBeneficiary(null);setMissingBeneficiary(false);setAccount("");
      setBeneficiaryMessage("Beneficiary request unavailable, mismatched or unsafe. Reload and verify scope and independent review.");
    }finally{setBusy(false);}
  }
  async function loanAction(action:"load"|"propose"|"review"|"readiness"){
    if(locked||!loanValid)return;
    if(action==="propose"&&(!reviewed||!missingLoan||!confirmLoan||!validTerms))return;
    if(action==="review"&&(!reviewed||loan?.state!=="pending"))return;
    if(action==="readiness"&&!loan)return;
    setBusy(true);setReadiness(null);setConfirmLoan(false);setLoanMessage("");
    try{
      const res=await request(base+"/disbursements/"+loanRef+(action==="review"?"/review":action==="readiness"?"/readiness":""),
        action==="load"||action==="readiness"?"GET":"POST",action==="propose"?{
          borrower_reference:borrower,principal_minor:p,commission_bps:k,provider_cost_minor:c,confirm_synthetic_only:true}:undefined);
      if(action==="load"&&res.status===404){setLoan(null);setMissingLoan(true);setLoanMessage("No synthetic loan instruction found.");return;}
      if(!res.ok)throw new Error();
      const data:unknown=await res.json();
      if(action==="readiness"){
        if(!loan||!validReadiness(data,profile,merchant,borrower,loanRef,loan,beneficiary))throw new Error();
        setReadiness(data);return;
      }
      if(!validInstruction(data,profile,merchant,borrower,loanRef)||
        (action==="propose"&&(data.state!=="pending"||data.principal_minor!==p||data.commission_bps!==k||data.provider_cost_minor!==c))||
        (action==="review"&&(!loan||data.state!=="reviewed"||!sameInstruction(data,loan))))throw new Error();
      setLoan(data);setMissingLoan(false);
      setLoanMessage("Synthetic loan instruction loaded. Money movement remains disabled.");
    }catch{
      setLoan(null);setMissingLoan(false);
      setLoanMessage("Disbursement request unavailable, mismatched or unsafe. Reload the instruction and verify scope and independent review.");
    }finally{setBusy(false);}
  }
  return <div className="space-y-5">
    <section aria-label="Synthetic borrower scope" className={section}>
      <h2 className="font-bold">Borrower scope</h2>
      <p className="text-sm text-muted-foreground">Use synthetic UUIDs only. These records do not identify or verify a real borrower. Company funding is resolved by the server.</p>
      <label className="block text-sm font-semibold">Synthetic borrower UUID<input className={field} value={borrower} disabled={locked} maxLength={36} onChange={e=>changeBorrower(e.target.value)}/></label>
      <button className={button} disabled={locked} onClick={()=>changeBorrower(crypto.randomUUID())}>Generate borrower UUID</button>
      <dl className="text-sm"><dt className="text-muted-foreground">Company funding reference</dt><dd className="break-all">{profile.funding_reference}</dd></dl>
      {!reviewed&&<p className="text-sm font-semibold">Company profile is not reviewed. Only historical inspection and beneficiary suspension are available.</p>}
    </section>
    <section aria-label="Synthetic beneficiary" className={section}>
      <h2 className="font-bold">Beneficiary management</h2>
      <button className={button} disabled={locked||!borrowerValid} onClick={()=>void beneficiaryAction("load")}>Load beneficiary</button>
      {missingBeneficiary&&reviewed&&<div className="space-y-3">
        <p className="text-sm">Generated synthetic account reference: <span className="break-all">{account}</span></p>
        <label className="flex gap-2 text-sm"><input type="checkbox" checked={confirmBeneficiary} disabled={locked} onChange={e=>setConfirmBeneficiary(e.target.checked)}/>Confirm synthetic beneficiary only</label>
        <button className={button} disabled={locked||!confirmBeneficiary} onClick={()=>void beneficiaryAction("propose")}>Propose beneficiary</button>
      </div>}
      {beneficiary&&<div className="rounded-xl border border-border p-4 space-y-3">
        <h3 className="font-semibold">Beneficiary · {beneficiary.state}</h3>
        <p className="break-all text-sm">Synthetic account: {beneficiary.account_reference}</p>
        <p className="text-sm">Bank account ownership unverified. Review must be done by a different administrator.</p>
        <div className="flex flex-wrap gap-2">
          {beneficiary.state==="pending"&&<button className={button} disabled={locked||!reviewed} onClick={()=>{if(window.confirm("Independently review this synthetic beneficiary?"))void beneficiaryAction("review");}}>Review beneficiary</button>}
          {beneficiary.state!=="suspended"&&<button className={button} disabled={locked} onClick={()=>{if(window.confirm("Permanently suspend this synthetic beneficiary?"))void beneficiaryAction("suspend");}}>Suspend beneficiary</button>}
        </div>
      </div>}
      {beneficiaryMessage&&<p role="status" className="text-sm">{beneficiaryMessage}</p>}
    </section>
    <section aria-label="Loan disbursement rehearsal" className={section}>
      <h2 className="font-bold">Loan disbursement rehearsal</h2>
      <p className="text-sm text-muted-foreground">Full principal goes to the prospective borrower; commission and estimated provider cost are additional lender charges. These are rehearsal terms, not a bank-approved tariff.</p>
      <label className="block text-sm font-semibold">Synthetic loan UUID<input className={field} value={loanRef} disabled={locked} maxLength={36} onChange={e=>changeLoan(e.target.value)}/></label>
      <div className="flex flex-wrap gap-2">
        <button className={button} disabled={locked} onClick={()=>changeLoan(crypto.randomUUID())}>Generate loan UUID</button>
        <button className={button} disabled={locked||!loanValid} onClick={()=>void loanAction("load")}>Load loan instruction</button>
      </div>
      {missingLoan&&reviewed&&<div className="space-y-3">
        <div className="grid gap-4 md:grid-cols-3">
          <label className="text-sm font-semibold">Principal (minor units)<input inputMode="numeric" className={field} value={principal} maxLength={10} disabled={locked} onChange={e=>{setPrincipal(e.target.value);setConfirmLoan(false);}}/></label>
          <label className="text-sm font-semibold">Commission (basis points)<input inputMode="numeric" className={field} value={bps} maxLength={5} disabled={locked} onChange={e=>{setBps(e.target.value);setConfirmLoan(false);}}/></label>
          <label className="text-sm font-semibold">Provider cost (minor units)<input inputMode="numeric" className={field} value={cost} maxLength={10} disabled={locked} onChange={e=>{setCost(e.target.value);setConfirmLoan(false);}}/></label>
        </div>
        <p className="text-sm text-muted-foreground">100 minor units = M1.00; 200 basis points = 2% (illustrative and editable).</p>
        <label className="flex gap-2 text-sm"><input type="checkbox" disabled={locked} checked={confirmLoan} onChange={e=>setConfirmLoan(e.target.checked)}/>Confirm synthetic loan instruction and fees only</label>
        <button className={button} disabled={locked||!validTerms||!confirmLoan} onClick={()=>void loanAction("propose")}>Propose loan instruction</button>
      </div>}
      {loan&&<div className="rounded-xl border border-border p-4 space-y-3">
        <h3 className="font-semibold">Loan instruction · {loan.state}</h3>
        <dl className="grid gap-3 text-sm md:grid-cols-2">
          {[["Borrower principal",loan.borrower_credit_minor],["IthutePay commission",loan.commission_minor],["Estimated provider cost",loan.provider_cost_minor],["Total lender debit",loan.lender_debit_minor]].map(([label,value])=><div key={label}><dt className="text-muted-foreground">{label}</dt><dd className="font-bold">{money(Number(value))}</dd></div>)}
        </dl>
        <p className="text-sm">No actual funds reserved, transferred or posted.</p>
        <div className="flex flex-wrap gap-2">
          {loan.state==="pending"&&<button className={button} disabled={locked||!reviewed} onClick={()=>{if(window.confirm("Independently review this frozen synthetic loan instruction?"))void loanAction("review");}}>Review loan instruction</button>}
          <button className={button} disabled={locked} onClick={()=>void loanAction("readiness")}>Check disbursement readiness</button>
        </div>
        <p className="text-sm text-muted-foreground">Load the matching beneficiary before checking a positive synthetic match.</p>
      </div>}
      {readiness&&<div className="rounded-xl border border-border p-4 space-y-2">
        <h3 className="font-semibold">{readiness.rehearsal_ready?"Synthetic readiness match":"Rehearsal blocked"}</h3>
        <p className="text-sm">{reasons[readiness.readiness_reason]}</p>
        {readiness.beneficiary_account_reference&&<p className="text-sm break-all">Synthetic borrower destination: {readiness.beneficiary_account_reference}</p>}
        <p className="text-sm font-semibold">Bank approval, verification and live execution disabled.</p>
      </div>}
      {loanMessage&&<p role="status" className="text-sm">{loanMessage}</p>}
    </section>
  </div>;
}
