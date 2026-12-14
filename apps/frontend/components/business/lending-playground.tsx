"use client";

import LendingExample from "./lending-example";
import { useEffect, useState, type FormEvent } from "react";

type Loan = {customer_id:string; loan_reference:string; installment_remaining_minor:number;
  outstanding_minor:number; expected_snapshot_version:number; expected_snapshot_fingerprint:string};
type Fixtures = {merchant_id:string; application_id:string; as_of:string; customers:string[]; loans:Loan[]};
type Preview = {merchant_id:string; application_id:string; requested_minor:number; estimated_commission_minor:number|null;
  blockers:string[]; configuration_and_reference_checks_passed:boolean; execution_authorized:boolean; persisted:boolean; money_moved:boolean};
type Props = {identity:{platform:string;company_id:string;merchant_id:string;application_id:string};url:string; merchant:string; application:string; request:<T>(path:string, init?:RequestInit)=>Promise<T>};
const field = "mt-1 block h-11 w-full min-w-0 rounded-xl border border-border bg-background px-3 font-normal";
const money = (minor:number) => "M"+(minor/100).toFixed(2);
const purposes = [
  ["new_loan","New loan"],["top_up_cash","Top-up cash"],["installment","Full instalment"],
  ["partial_repayment","Partial repayment"],["early_settlement","Early settlement"],
];

export default function LendingPlayground({identity,url,merchant,application,request}:Props) {
  const [fixtures,setFixtures] = useState<Fixtures|null>(null);
  const [purpose,setPurpose] = useState("new_loan");
  const [customer,setCustomer] = useState("");
  const [loanId,setLoanId] = useState("");
  const [newLoan,setNewLoan] = useState("");
  const [reference,setReference] = useState("");
  const [amount,setAmount] = useState("500.00");
  const [quote,setQuote] = useState("");
  const [confirmed,setConfirmed] = useState(false);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState("");
  const [output,setOutput] = useState<{body:object; result:Preview}|null>(null);
  useEffect(()=>{
    let cancelled=false;
    void request<Fixtures>(url).then(f=>{
      if(cancelled) return;
      if(f.application_id!==application || f.merchant_id!==merchant) throw new Error();
      setNewLoan(crypto.randomUUID()); setReference("sandbox-"+crypto.randomUUID());
      setCustomer(f.customers[0]??""); setLoanId(f.loans[0]?.loan_reference??""); setFixtures(f);
    }).catch(()=>{if(!cancelled) setError("Could not load test fixtures. Refresh to try again.");});
    return ()=>{cancelled=true;};
  },[url,merchant,application,request]);
  const loan = fixtures?.loans.find(l=>l.loan_reference===loanId);
  const payout = purpose==="new_loan" || purpose==="top_up_cash";
  const fresh = purpose==="new_loan";
  const available = fresh ? !!customer : !!loan;
  async function run(event:FormEvent) {
    event.preventDefault();
    if(!confirmed || !available || busy) return;
    const [whole,fraction=""] = amount.split(".");
    const minor = Number(whole)*100+Number(fraction.padEnd(2,"0"));
    if(!/^\d{1,8}(\.\d{1,2})?$/.test(amount) || minor<1) {
      setError("Enter a positive LSL amount with up to two decimal places."); return;
    }
    const body = {
      purpose, reference, customer_id:fresh?customer:loan?.customer_id,
      loan_reference:fresh?newLoan:loan?.loan_reference, currency:"LSL", amount_minor:minor,
      confirm_synthetic_only:true,
      ...(!payout && {expected_snapshot_version:loan?.expected_snapshot_version,
        expected_snapshot_fingerprint:loan?.expected_snapshot_fingerprint}),
      ...(purpose==="early_settlement" && {settlement_quote_reference:quote,settlement_quote_amount_minor:minor}),
    };
    setBusy(true); setOutput(null); setError("");
    try {
      const result = await request<Preview>(url,{method:"POST",body:JSON.stringify(body)});
      if(result.application_id!==application || result.merchant_id!==merchant || result.execution_authorized!==false ||
         result.persisted!==false || result.money_moved!==false) throw new Error("Unexpected preview response.");
      setOutput({body,result});
    } catch(e) {setError(e instanceof Error?e.message:"Preview failed.");}
    finally {setBusy(false);}
  }
  return <div className="grid min-w-0 gap-4 lg:grid-cols-2">
    <form onSubmit={run} onChange={()=>{setOutput(null);setError("");}} className="min-w-0">
      <fieldset disabled={busy||!fixtures} className="min-w-0 space-y-3">
        <legend className="text-base font-bold">M-PESA sandbox</legend>
        <label className="block font-semibold">Scenario
          <select className={field} value={purpose} onChange={e=>{
            const next=e.target.value; setPurpose(next); setConfirmed(false);
            if(next==="installment" && loan) setAmount((loan.installment_remaining_minor/100).toFixed(2));
            else setAmount(next==="early_settlement"?"":next==="partial_repayment"?"100.00":"500.00");
          }}>{purposes.map(([id,label])=><option key={id} value={id}>{label}</option>)}</select>
        </label>
        {fresh ? <label className="block font-semibold">Test customer
          <select className={field} value={customer} onChange={e=>setCustomer(e.target.value)}>
            {fixtures?.customers.map(id=><option key={id}>{id}</option>)}
          </select></label> : <label className="block font-semibold">Test loan · {fixtures?.as_of}
          <select className={field} value={loanId} onChange={e=>{
            setLoanId(e.target.value);
            const chosen=fixtures?.loans.find(l=>l.loan_reference===e.target.value);
            if(chosen && purpose==="installment") setAmount((chosen.installment_remaining_minor/100).toFixed(2));
            setQuote(""); setConfirmed(false);
          }}>{fixtures?.loans.map(l=><option key={l.loan_reference}>{l.loan_reference}</option>)}</select></label>}
        {!fresh && loan && <p className="text-muted-foreground">Instalment left: {money(loan.installment_remaining_minor)} · Outstanding: {money(loan.outstanding_minor)}</p>}
        {fixtures && !available && <p role="status">{fresh?"Register a synthetic customer via the customers API.":"Submit a current synthetic lender snapshot via the collections API."} Then refresh.</p>}
        <label className="block font-semibold">{purpose==="top_up_cash"?"Cash to borrower":purpose==="early_settlement"?"Lender quote amount":"Amount"} (LSL)
          <input className={field} inputMode="decimal" required value={amount} onChange={e=>setAmount(e.target.value)}/></label>
        {purpose==="early_settlement" && <label className="block font-semibold">Test quote ID (UUID)
          <input className={field} required value={quote} onChange={e=>setQuote(e.target.value)}/></label>}
        <label className="block font-semibold">Operation reference
          <input className={field} required maxLength={64} value={reference} onChange={e=>setReference(e.target.value)}/></label>
        <label className="flex items-center gap-2"><input type="checkbox" required checked={confirmed} onChange={e=>setConfirmed(e.target.checked)}/>I am using synthetic data only.</label>
        <button type="submit" disabled={!available||!confirmed||busy} className="w-full rounded-xl bg-primary px-4 py-3 font-semibold text-primary-foreground disabled:opacity-50">{busy?"Checking…":"Run preview"}</button>
      </fieldset>
      {error && <p role="alert" className="mt-3 text-red-700">{error}</p>}
    </form>
    <section aria-live="polite" className="min-w-0 space-y-3 rounded-xl border border-border bg-muted/40 p-4">
      <h4 className="font-bold">{!output?"Preview result":output.result.configuration_and_reference_checks_passed?"Local checks passed":"Review required"}</h4>
      <p>No request is saved, no provider is contacted and no money moves.</p>
      {output && <>
        <p className="text-2xl font-bold tabular-nums">{money(output.result.requested_minor)}</p>
        <p>Estimated commission: {output.result.estimated_commission_minor===null?"Unavailable":money(output.result.estimated_commission_minor)}</p>
        {output.result.blockers.map(reason=><p key={reason} className="rounded-lg border border-amber-400 p-2 capitalize">{reason.replaceAll("_"," ")}</p>)}
        <details><summary className="cursor-pointer font-semibold">Equivalent developer request</summary>
          <code className="block break-all py-2">POST /api/v1/payments/lending/mpesa/{payout?"disbursement":"checkout"}-preview</code>
          <pre className="overflow-auto rounded-lg bg-background p-3 text-xs">{JSON.stringify(output.body,null,2)}</pre>
        </details>
        <LendingExample identity={identity} preview={{body:output.body,payout}}/>
        <details><summary className="cursor-pointer font-semibold">Preview response</summary>
          <pre className="mt-2 overflow-auto rounded-lg bg-background p-3 text-xs">{JSON.stringify(output.result,null,2)}</pre>
        </details>
      </>}
    </section>
  </div>;
}
