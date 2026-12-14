"use client";

import { useState } from "react";

type Identity = {platform:string; company_id:string; merchant_id:string; application_id:string};
type Preview = {body:object; payout:boolean};

function example(id:Identity, python:boolean, preview?:Preview) {
  const quote = JSON.stringify;
  const payload = quote(preview?.body ?? {}, null, 2);
  if (python) return `import os
from paybridge import IPayClient

base = os.environ["IPAY_API_BASE"]
discovery = IPayClient(os.environ["IPAY_DISCOVERY_KEY"], base, sign_requests=True)
discovery.verify_lending_company(
    platform=${quote(id.platform)},
    external_company_id=${quote(id.company_id)},
    merchant_id=${quote(id.merchant_id)},
    application_id=${quote(id.application_id)},
)
print("Test company verified")` + (preview ? `

import json
client = IPayClient(os.environ["IPAY_PREVIEW_KEY"], base, sign_requests=True)
payload = json.loads(${quote(payload)})
result = client.preview_lending_mpesa_${preview.payout?"disbursement":"checkout"}(payload)
if (result["merchant_id"] != ${quote(id.merchant_id)}
        or result["application_id"] != ${quote(id.application_id)}
        or result["money_moved"] is not False):
    raise ValueError("Unexpected preview response")
print(result["blockers"])` : "");

  return `import { IPayClient } from "@ithute/pay-bridge-sdk";

function client(key: string) {
  const apiKey = process.env[key];
  const baseUrl = process.env.IPAY_API_BASE;
  if (!apiKey || !baseUrl) throw new Error("Missing iPay configuration");
  return new IPayClient({ apiKey, baseUrl, signRequests: true });
}

const company = await client("IPAY_DISCOVERY_KEY").verifyLendingCompany({
  platform: ${quote(id.platform)},
  externalCompanyId: ${quote(id.company_id)},
  merchantId: ${quote(id.merchant_id)},
  applicationId: ${quote(id.application_id)},
});
console.log("Test company verified");` + (preview ? `

const payload = ${payload};
const result = await client("IPAY_PREVIEW_KEY").previewLendingMpesa${preview.payout?"Disbursement":"Checkout"}(payload);
if (result.merchant_id !== company.merchant_id ||
    result.application_id !== company.application_id || result.money_moved !== false) {
  throw new Error("Unexpected preview response");
}
console.log(result.blockers);` : "");
}

export default function LendingExample({identity,preview}:{identity:Identity;preview?:Preview}) {
  const [python,setPython] = useState(true);
  const [notice,setNotice] = useState("");
  const code = example(identity,python,preview);
  async function copy() {
    try { await navigator.clipboard.writeText(code); setNotice("Copied"); }
    catch { setNotice("Select and copy the code below."); }
  }
  return <details className="min-w-0 rounded-xl border border-border p-4">
    <summary className="cursor-pointer font-semibold">{preview?"Run this preview with the SDK":"Verify your company with the SDK"}</summary>
    <p className="my-3">Use the iPay {python?"Python":"TypeScript (Node.js, ESM)"} SDK on your server. Check these IDs against your company records before running.</p>
    <p className="break-words text-muted-foreground">Set IPAY_API_BASE to your trusted HTTPS API URL ending in /api/v1. Store a company discovery key in IPAY_DISCOVERY_KEY.{preview && " Set IPAY_PREVIEW_KEY to a separate M-PESA preview key for this application."}</p>
    <div className="my-3 flex flex-wrap items-center gap-2">
      {["Python","TypeScript"].map(lang=><button type="button" key={lang} aria-pressed={python===(lang==="Python")}
        onClick={()=>{setPython(lang==="Python");setNotice("");}}
        className="rounded-lg border border-border px-3 py-2 font-semibold aria-pressed:bg-primary aria-pressed:text-primary-foreground">{lang}</button>)}
      <button type="button" onClick={copy} className="ml-auto rounded-lg border border-border px-3 py-2 font-semibold">Copy code</button>
      <span role="status">{notice}</span>
    </div>
    <pre className="overflow-x-auto rounded-lg bg-slate-950 p-4 text-xs leading-5 text-slate-100"><code>{code}</code></pre>
  </details>;
}
