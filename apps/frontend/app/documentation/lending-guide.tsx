"use client";

import Link from "next/link";
import { useState } from "react";
import { CodeBlock } from "@/components/dashboard/code-block";

const sections = ["Company setup", "Authentication", "Request examples", "Errors & recovery", "Webhooks"];
const root = "/api/v1/payments/lending/mpesa";
const requestPath = root + "/requests";
const scopes = [
  ["Company discovery", "payments:capabilities:read"],
  ["Lender snapshots", "payments:collections:test"],
  ["Preview", "payments:lending:mpesa:test"],
  ["Requests, recovery and events", "payments:lending:mpesa:requests:test"],
];
const scenarios = [
  ["new_loan", "New loan", 50000, "Use the approved amount payable to the borrower."],
  ["top_up_cash", "Cash top-up", 25000, "Use only the extra cash payable, not the refinanced principal."],
  ["installment", "Full instalment", 50000, "Match the remaining instalment exactly."],
  ["partial_repayment", "Partial repayment", 20000, "Stay below the remaining instalment and within the outstanding balance."],
  ["early_settlement", "Early settlement", 75000, "Match the lender’s quote exactly and stay within the outstanding balance."],
] as const;
const errors = [
  ["401 · Authentication", "Check the test key, expiry, application state and signature. Never log the key."],
  ["403 · Access denied", "Check the dedicated scope, reviewed binding and active company agreement. Do not try another merchant."],
  ["404 · Not found", "Verify the application and reference. An unknown request is unresolved, not evidence that a payment failed."],
  ["409 · Conflict", "Recover the original reference. Compare the saved terms, key and loan state before taking any further action."],
  ["422 · Invalid input", "Check required fields, UUIDs, integer minor units, snapshot version and quote. Use only synthetic data."],
  ["Timeout or 5xx", "Keep the original reference and key. Recover the request before deciding what to do. Never retry automatically."],
];

function Examples() {
  const [index,setIndex] = useState(0);
  const [save,setSave] = useState(false);
  const [purpose,label,amount,rule] = scenarios[index];
  const payout = purpose === "new_loan" || purpose === "top_up_cash";
  const kind = payout ? "disbursement" : "checkout";
  const reference = "DEMO-" + purpose.toUpperCase() + "-001";
  const body = {
    customer_id:"550e8400-e29b-41d4-a716-446655440001",
    loan_reference:"550e8400-e29b-41d4-a716-446655440002",
    reference, purpose, amount_minor:amount, currency:"LSL", confirm_synthetic_only:true,
    ...(!payout && {expected_snapshot_version:1, expected_snapshot_fingerprint:"a".repeat(64)}),
    ...(purpose === "early_settlement" && {settlement_quote_reference:"550e8400-e29b-41d4-a716-446655440003",settlement_quote_amount_minor:amount}),
  };
  const response = save ? {status:"prepared",version:0,amount_minor:amount,persisted:true,money_moved:false}
    : {outcome:"offline_plan_prepared",requested_minor:amount,blockers:[],persisted:false,money_moved:false};
  return <div className="space-y-4">
    <div className="flex flex-wrap items-end gap-4">
      <label className="flex min-w-0 flex-col gap-1 font-semibold">Loan scenario
        <select aria-label="Loan scenario" className="rounded-lg border bg-background p-2" value={index} onChange={e=>{setIndex(Number(e.target.value));setSave(false);}}>
          {scenarios.map(([id,name],i)=><option key={id} value={i}>{name}</option>)}
        </select>
      </label>
      <label className="flex min-w-0 flex-col gap-1 font-semibold">Operation
        <select aria-label="Operation" className="rounded-lg border bg-background p-2" value={save?"save":"preview"} onChange={e=>setSave(e.target.value==="save")}>
          <option value="preview">Preview only</option><option value="save">Save test request</option>
        </select>
      </label>
    </div>
    <div aria-live="polite" className="space-y-2">
      <h4 className="text-lg font-bold">{label} · M{(amount/100).toFixed(2)}</h4>
      <p>{rule} Replace the example IDs with your company’s synthetic records. M1.00 = 100 minor units.</p>
      {!payout && <p>Example: M500 remaining instalment, M750 outstanding. Use today’s version and fingerprint from <code className="break-all">GET /api/v1/payments/collections/lender-snapshots/{"{loan_reference}"}</code> instead of the sample values.</p>}
      <p className="break-all font-mono font-semibold text-primary">POST {save ? requestPath+"/"+kind : root+"/"+kind+"-preview"}</p>
      <p className="break-all">Scope: <code>{scopes[save?3:2][1]}</code></p>
    </div>
    <div className="grid min-w-0 gap-4 lg:grid-cols-2">
      <CodeBlock key={purpose+String(save)} language="JSON body" code={JSON.stringify(body,null,2)}/>
      <div className="min-w-0 space-y-3">
        <CodeBlock key={String(save)+purpose} language={save?"201 · example excerpt":"200 · example excerpt"} code={JSON.stringify(response,null,2)}/>
        {save ? <p>Preview first. Store the reference and a unique, stable <code>Idempotency-Key</code> (8–80 characters) before submitting. Example: <code className="break-all">{reference}-KEY</code>. A prepared request is not proof of payment.</p>
          : <p>Inspect blockers even on HTTP 200. Stop on <code>review_required</code>. A preview reserves neither funds nor a request ID.</p>}
      </div>
    </div>
  </div>;
}

export default function LendingGuide() {
  const [tab,setTab] = useState(0);
  return <section aria-label="LoanHub integration guide" className="overflow-hidden rounded-2xl border border-border bg-card text-sm leading-6 shadow-sm">
    <div className="flex flex-wrap items-center justify-between gap-3 bg-[#062b4d] p-5 text-white">
      <div><h3 className="text-xl font-bold">LoanHub integration guide</h3>
        <p className="text-sky-100">M-PESA sandbox · Examples only. This guide sends no API requests.</p></div>
      <Link prefetch={false} href="/business" className="rounded-lg bg-white px-4 py-2 font-semibold text-[#062b4d]">Open business portal</Link>
    </div>
    <nav aria-label="LoanHub topics" className="flex flex-wrap gap-1 border-b bg-muted p-2">
      {sections.map((title,i)=><button key={title} type="button" aria-pressed={tab===i} onClick={()=>setTab(i)}
        className="rounded-lg px-3 py-2 font-semibold hover:underline aria-pressed:bg-primary aria-pressed:text-primary-foreground">{title}</button>)}
    </nav>
    <div className="space-y-4 p-5 sm:p-6">
      {tab===0 && <>
        <ol className="list-decimal space-y-3 pl-5 marker:font-bold">
          <li>In the business portal, choose the approved company with its own verified M-PESA shortcode. Under Developer applications, register a Test application for that company only.</li>
          <li>Give the iPay administrator the merchant ID, application ID and immutable LoanHub company UUID. Ask them to bind the platform <code>loanhub</code> in Merchant network. Never send a secret.</li>
          <li>Under Developer integrations, select the application and create a dedicated Company discovery key. Store it immediately in your server vault. Ask the administrator to review and activate restricted test access.</li>
          <li>Verify company identity, then create separate preview and request keys. For repayments, supply a current synthetic lender snapshot with a separate collections key.</li>
          <li>Use Playground with synthetic records. Confirm the returned company, application and amount. Never mark a LoanHub loan paid or disbursed from a sandbox result.</li>
        </ol>
        <button type="button" className="font-semibold text-primary underline" onClick={()=>setTab(1)}>Check authentication →</button>
      </>}
      {tab===1 && <>
        <p>Resolve keys from the signed-in company’s trusted server configuration. Use one expiring test key per scope. Never put credentials in client code.</p>
        <dl className="divide-y">{scopes.map(([name,scope])=><div key={scope} className="flex flex-wrap justify-between gap-1 py-2"><dt>{name}</dt><dd className="min-w-0 break-all font-mono">{scope}</dd></div>)}</dl>
        <CodeBlock language="Python · iPay SDK" code={`import os
from paybridge import IPayClient

client = IPayClient(os.environ["IPAY_DISCOVERY_KEY"],
                    os.environ["IPAY_API_BASE"], sign_requests=True)
client.verify_lending_company(
    platform="loanhub",
    external_company_id=os.environ["LOANHUB_COMPANY_ID"],
    merchant_id=os.environ["IPAY_MERCHANT_ID"],
    application_id=os.environ["IPAY_APPLICATION_ID"],
)`}/>
        <p>Set IPAY_API_BASE to your trusted HTTPS URL ending in /api/v1. The SDK signs GET /payments/capabilities and checks the active test binding. Stop on any mismatch. For company-specific Python or TypeScript, open Connection in the business portal.</p>
        <details><summary className="cursor-pointer font-semibold">HTTP signing without the SDK</summary>
          <p>Use Authorization: Bearer with the scoped key. Set X-IPB-Timestamp to Unix seconds and X-IPB-Nonce to a fresh random value. Join timestamp, nonce, uppercase method, URL path including /api/v1 without query, and lowercase SHA-256 hex of the exact body bytes with newline separators. Use empty bytes for no body. Set X-IPB-Signature to sha256= followed by the HMAC-SHA256 hex of this UTF-8 string using the API key.</p>
        </details>
      </>}
      {tab===2 && <Examples/>}
      {tab===3 && <>
        <p>For saved test requests, use the original company’s request key. Keep the original operation reference even if the response is lost.</p>
        <CodeBlock language="Recovery sequence" code={`GET ${requestPath}/recover?reference=DEMO-NEW_LOAN-001
GET ${requestPath}/{request_id}/reconciliation`}/>
        <p>Use the recovered ID for the second call. Reconciliation checks local terms and routing only. If flagged, investigate before returning to the workflow.</p>
        {errors.map(([title,detail])=><details key={title} className="border-t pt-2"><summary className="cursor-pointer font-semibold">{title}</summary><p>{detail}</p></details>)}
      </>}
      {tab===4 && <>
        <p>Delivery is off by default. Use the request key to poll events. For a receiver test, request an offline fixture by event ID. Its public sample signature is never trusted for actual delivery.</p>
        <CodeBlock language="Test events" code={`GET ${requestPath}/events?limit=50
GET ${requestPath}/webhook-preview?event_id={event_id}
GET ${requestPath}/delivery?event_id={event_id}`}/>
        <p>For approved HTTPS receivers, accept only <code className="break-all">lending.rehearsal.mpesa.prepared</code> and <code className="break-all">lending.rehearsal.mpesa.cancelled</code>.</p>
        <ol className="list-decimal space-y-2 pl-5">
          <li>Parse t and v1 from X-IPB-Signature. Reject malformed or stale timestamps (for example, more than 300 seconds from server time).</li>
          <li>Use the private endpoint secret to calculate HMAC-SHA256 over the timestamp, a period and the exact raw body bytes. Compare the hex digest to v1 in constant time before parsing JSON.</li>
          <li>Check test environment, merchant, application and event type. Deduplicate by company, application and signed event ID. Keep the highest version per request.</li>
          <li>Return 2xx after durable acceptance. Recover gaps from the event feed. Delivered means receipt of a notification, not a repayment.</li>
        </ol>
      </>}
    </div>
  </section>;
}
