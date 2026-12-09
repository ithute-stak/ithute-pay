"use client";

import { useEffect, useState } from "react";
import MpesaCertificationPanel from "@/components/business/mpesa-certification-panel";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardHeader, CardTitle, CardContent } from "@/components/ui/card";

const API = process.env.NEXT_PUBLIC_API_BASE ?? "/api/v1";
const productLabels = {
  collection:"C2B collections", reversal:"Reversals / refunds", query:"Transaction status query",
  payout:"B2C disbursements", transfer:"B2B transfers", authorization:"Two-stage C2B", direct_debit:"Direct debit",
} as const;
const categoryLabels = {
  credentials:"Credentials", product_permission:"Product permission",
  certification_result:"Certification result", operational_restrictions:"Operating restrictions",
} as const;
type Category = keyof typeof categoryLabels;
type EvidenceCounts = {category:Category; current:number; pending:number; stale:number; adverse:number};
type CertificationSummary = {
  as_of:string; profile_bound:boolean;
  products:{product:Product; categories:EvidenceCounts[]}[];
  provider_authorized:false; execution_authorized:false; dispatch_enabled:false;
};
const checkLabels = {
  application_profile:"Independent application profile; no inherited conflict",
  credential_fields_present:"All credential fields present",
  shortcode_ownership_matches:"Recorded verified shortcode matches this application",
  company_and_master_accounts_ready:"Company, master and commercial account checks",
  profile_configuration_checks_passed:"Local profile configuration checks",
  direct_debit_locally_configured:"Direct debit explicitly configured",
} as const;
const credentialLabels = {
  api_key_present:"API key stored", public_key_present:"Public key stored", origin_present:"Registered origin entered",
} as const;
const statuses = {
  not_configured:"Not configured", application_profile:"Application-specific profile",
  inherited_only:"Inherited profile only", ambiguous:"Ambiguous configuration", environment_mismatch:"Environment mismatch",
} as const;
const requirements = {
  provider_confirmed_application_credentials:"Vodacom confirmation of the application's credentials and shortcode",
  provider_confirmed_products_and_direct_debit_terms:"Provider confirmation of products, direct debit terms, partial payments and retry rules",
  provider_test_and_certification_evidence:"Provider-connected test results and certification evidence",
  customer_consent_and_mandate_verification:"Verified customer consent and valid provider mandate",
  approved_operational_controls_and_separate_release:"Approved operating controls, reconciliation and a separate activation release",
} as const;

type Environment = "sandbox" | "production";
type Scope = {path:string; merchantId:string; applicationId:string; environment:Environment};
type Product = keyof typeof productLabels;
type Report = {
  source:"offline_mpesa_authorization_readiness"; merchant_id:string; application_id:string;
  environment:Environment; profile_status:keyof typeof statuses; inherited_profile_present:boolean;
  credentials:Record<keyof typeof credentialLabels,boolean>;
  checks:Record<keyof typeof checkLabels,boolean>;
  capabilities:{product:Product;requested:boolean;locally_configured:boolean;provider_authorized:false}[];
  certification_summary:CertificationSummary;
  local_rehearsal_ready:boolean; credential_connectivity_verified:false; provider_authorized:false;
  customer_consent_verified:false; execution_authorized:false; dispatch_enabled:false;
  activation_requirements:(keyof typeof requirements)[];
};
const owns = (obj:object,key:string) => Object.prototype.hasOwnProperty.call(obj,key);
function validCertification(s:CertificationSummary) {
  return !!s && typeof s.profile_bound==="boolean" && typeof s.as_of==="string" &&
    /^\d{4}-\d{2}-\d{2}$/.test(s.as_of) &&
    s.provider_authorized===false && s.execution_authorized===false && s.dispatch_enabled===false &&
    Array.isArray(s.products) && s.products.length===Object.keys(productLabels).length &&
    new Set(s.products.map(p=>p?.product)).size===Object.keys(productLabels).length &&
    s.products.every(p=>!!p && owns(productLabels,p.product) &&
      Array.isArray(p.categories) && p.categories.length===Object.keys(categoryLabels).length &&
      new Set(p.categories.map(c=>c?.category)).size===Object.keys(categoryLabels).length &&
      p.categories.every(c=>!!c && owns(categoryLabels,c.category) &&
        [c.current,c.pending,c.stale,c.adverse].every(n=>Number.isSafeInteger(n)&&n>=0) &&
        (s.profile_bound || (c.current===0 && c.pending===0 && c.adverse===0))));
}
function EvidenceCell({counts}:{counts:EvidenceCounts[]}) {
  return <ul className="space-y-1 min-w-44">{counts.map(c=><li key={c.category} className="text-xs">
    <span className="font-medium">{categoryLabels[c.category]}: </span>
    <span>{c.current?c.current+" locally reviewed":"Missing current review"}</span>
    {!!c.pending&&<span className="text-muted-foreground"> · {c.pending} pending</span>}
    {!!c.stale&&<span className="text-amber-700 dark:text-amber-300"> · {c.stale} stale/expired</span>}
    {!!c.adverse&&<span className="text-amber-700 dark:text-amber-300"> · {c.adverse} rejected/withdrawn</span>}
  </li>)}</ul>;
}
function valid(data:Report, scope:Scope) {
  return !!data && data.source==="offline_mpesa_authorization_readiness" &&
    data.merchant_id===scope.merchantId && data.application_id===scope.applicationId && data.environment===scope.environment &&
    owns(statuses,data.profile_status) && typeof data.inherited_profile_present==="boolean" &&
    !!data.credentials && Object.keys(credentialLabels).every(k=>typeof data.credentials[k as keyof typeof credentialLabels]==="boolean") &&
    !!data.checks && Object.keys(checkLabels).every(k=>typeof data.checks[k as keyof typeof checkLabels]==="boolean") &&
    Array.isArray(data.capabilities)&&data.capabilities.length===Object.keys(productLabels).length&&
    new Set(data.capabilities.map(c=>c?.product)).size===Object.keys(productLabels).length&&
    data.capabilities.every(c=>!!c&&owns(productLabels,c.product)&&typeof c.requested==="boolean"&&typeof c.locally_configured==="boolean"&&c.provider_authorized===false) &&
    validCertification(data.certification_summary) &&
    typeof data.local_rehearsal_ready==="boolean" &&
    data.local_rehearsal_ready===(scope.environment==="sandbox"&&Object.keys(checkLabels).every(k=>data.checks[k as keyof typeof checkLabels])) &&
    data.credential_connectivity_verified===false&&data.provider_authorized===false&&data.customer_consent_verified===false&&
    data.execution_authorized===false&&data.dispatch_enabled===false&&
    Array.isArray(data.activation_requirements)&&data.activation_requirements.length===Object.keys(requirements).length&&
    Object.keys(requirements).every(k=>data.activation_requirements.includes(k as keyof typeof requirements));
}

export default function MpesaReadinessPanel({path,merchantId,applicationId,environment}:Scope) {
  const [view,setView]=useState<"readiness"|"evidence">("readiness");
  const [report,setReport]=useState<Report|null>(null);
  const [busy,setBusy]=useState(true);
  const [error,setError]=useState("");
  const [revision,setRevision]=useState(0);
  useEffect(()=>{
    const controller=new AbortController();
    setReport(null);setBusy(true);setError("");
    fetch(API+path,{credentials:"include",cache:"no-store",signal:controller.signal})
      .then(async response=>{
        if(!response.ok)throw new Error("Readiness unavailable for the selected company and application.");
        const data:Report=await response.json();
        if(!valid(data,{path,merchantId,applicationId,environment}))throw new Error("Unexpected readiness response; nothing displayed.");
        if(!controller.signal.aborted)setReport(data);
      })
      .catch(()=>{if(!controller.signal.aborted)setError("Unable to verify the local assessment. Check scope and refresh.");})
      .finally(()=>{if(!controller.signal.aborted)setBusy(false);});
    return ()=>controller.abort();
  },[path,merchantId,applicationId,environment,revision]);
  return <section aria-label="M-PESA provider readiness" className="md:col-span-2 space-y-3">
    <div className="flex flex-wrap gap-2" aria-label="Provider readiness sections">
      <Button type="button" variant={view==="readiness"?"default":"secondary"} aria-pressed={view==="readiness"} onClick={()=>{if(view!=="readiness"){setReport(null);setBusy(true);setRevision(v=>v+1);}setView("readiness");}}>Readiness checklist</Button>
      <Button type="button" variant={view==="evidence"?"default":"secondary"} aria-pressed={view==="evidence"} onClick={()=>setView("evidence")}>Certification evidence</Button>
    </div>
    {view==="evidence"?<MpesaCertificationPanel key={path} path={path} merchantId={merchantId} applicationId={applicationId} environment={environment}/>:<Card><CardHeader><CardTitle>Provider authorization readiness</CardTitle></CardHeader>
      <CardContent className="space-y-4">
        <div className="flex flex-wrap gap-2"><Badge className="bg-muted">{environment==="sandbox"?"Sandbox":"Production configuration"}</Badge><Badge className="border-amber-300">Live execution disabled</Badge></div>
        <p className="text-sm text-muted-foreground">Read-only local assessment for this application. Stored credentials, requested products and configuration flags are not proof of connection to Vodacom or authorization to collect money.</p>
        <Button type="button" variant="secondary" disabled={busy} onClick={()=>{setReport(null);setBusy(true);setRevision(v=>v+1);}}>Refresh readiness</Button>
        {busy&&<p role="status" className="text-sm">Loading readiness…</p>}
        {error&&<p role="alert" className="rounded-xl border border-amber-300 p-3 text-sm">{error}</p>}
        {report&&<>
          <div className="grid gap-3 sm:grid-cols-3">
            <div className="rounded-xl border p-3"><p className="text-xs text-muted-foreground">Profile</p><p className="mt-1 font-semibold">{statuses[report.profile_status]}</p></div>
            <div className="rounded-xl border p-3"><p className="text-xs text-muted-foreground">Offline rehearsal</p><p className="mt-1 font-semibold">{report.local_rehearsal_ready?"Local checks passed":environment==="production"?"Sandbox only":"Checks outstanding"}</p></div>
            <div className="rounded-xl border p-3"><p className="text-xs text-muted-foreground">Provider authorization</p><p className="mt-1 font-semibold">Not verified</p></div>
          </div>
          <div className="rounded-xl border p-3 space-y-2"><h3 className="font-medium">Credential fields</h3>
            {Object.entries(credentialLabels).map(([key,label])=><div key={key} className="flex flex-wrap justify-between gap-2 text-sm"><span>{label}</span><span className="font-medium">{report.credentials[key as keyof typeof credentialLabels]?"Present":"Missing"}</span></div>)}
            <p className="text-xs text-muted-foreground">Credential connectivity: not verified. Secret values are never returned.</p>
          </div>
          <div className="rounded-xl border p-3 space-y-2"><h3 className="font-medium">Local configuration checks</h3>
            {Object.entries(checkLabels).map(([key,label])=><div key={key} className="flex flex-wrap justify-between gap-2 border-b border-border/60 pb-2 text-sm"><span>{label}</span><span className="font-medium">{report.checks[key as keyof typeof checkLabels]?"Passed locally":"Review required"}</span></div>)}
            {report.inherited_profile_present&&<p className="text-sm text-muted-foreground">An enabled inherited merchant profile exists; independent application configuration needs review.</p>}
          </div>
          <h3 className="font-medium">Product capability assessment</h3>
          <p className="text-sm text-muted-foreground">Certification checklist as of {report.certification_summary.as_of}. Each category shows all references for this application and environment, including outstanding and historical entries. Current local reviews are documentary milestones only; they do not establish provider authorization.</p>
          {!report.certification_summary.profile_bound&&<p className="rounded-xl border border-amber-300 p-3 text-sm">An exact current profile is required before any reference can count as a current local review.</p>}
          <div className="overflow-x-auto"><table className="w-full text-left text-sm"><thead><tr className="border-b text-xs text-muted-foreground"><th scope="col" className="p-2">Product</th><th scope="col" className="p-2">Requested</th><th scope="col" className="p-2">Local flag</th><th scope="col" className="p-2">Certification checklist</th><th scope="col" className="p-2">Provider verified</th></tr></thead><tbody>
            {report.capabilities.map(c=><tr key={c.product} className="border-b"><td className="p-2 font-medium">{productLabels[c.product]}</td><td className="p-2">{c.requested?"Yes":"No"}</td><td className="p-2">{c.locally_configured?"Explicitly set":"Not set"}</td><td className="p-2"><EvidenceCell counts={report.certification_summary.products.find(p=>p.product===c.product)!.categories}/></td><td className="p-2">Pending</td></tr>)}
          </tbody></table></div>
          <div className="rounded-xl border border-amber-300 p-3 space-y-2 text-sm"><h3 className="font-medium">Required before live activation</h3>
            <ul className="list-disc space-y-1 pl-5">{report.activation_requirements.map(k=><li key={k}>{requirements[k]}</li>)}</ul>
            <p className="font-medium">No authorization, mandate registration, debit, retry or posting is performed here.</p>
          </div>
        </>}
      </CardContent>
    </Card>}
  </section>;
}
