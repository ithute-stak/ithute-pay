"use client";

import { useState, type FormEvent } from "react";
import Link from "next/link";
import { PageHeader } from "@/components/dashboard/page-header";

const API = process.env.NEXT_PUBLIC_API_BASE ?? "/api/v1";
type Status = { configured: boolean; has_credentials: boolean; dispatch_enabled: false; live_enabled: false };
type Readiness = { checks: Record<string, string>; external_requirements: Record<string, string>; local_ready: boolean; network_ready: false; dispatch_enabled: false; posting_enabled: false; live_enabled: false };
const fields = "mt-1 h-11 w-full rounded-xl border border-border bg-background px-3 text-sm";
function csrf() {
  const cookie = document.cookie.split(";").map(x => x.trim()).find(x => x.startsWith("ipb_csrf="));
  return cookie ? decodeURIComponent(cookie.slice(9)) : "";
}
export default function IVeriConfigurationPage() {
  const [merchant, setMerchant] = useState("");
  const [application, setApplication] = useState("");
  const [certificate, setCertificate] = useState("");
  const [providerApplication, setProviderApplication] = useState("");
  const [secret, setSecret] = useState("");
  const [status, setStatus] = useState<Status | null>(null);
  const [readiness, setReadiness] = useState<Readiness | null>(null);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  async function request(method: "GET" | "PUT" | "DELETE") {
    setBusy(true); setMessage(""); setStatus(null); setReadiness(null);
    try {
      const response = await fetch(API + "/admin/iveri/merchants/" + encodeURIComponent(merchant.trim()) +
        "/applications/" + encodeURIComponent(application.trim()), {
        method, credentials:"include", cache:"no-store",
        headers: {"Content-Type":"application/json", "X-CSRF-Token":csrf()},
        body: method === "PUT" ? JSON.stringify({certificate_id:certificate.trim(),
          test_application_id:providerApplication.trim(), digest_secret:secret}) : undefined
      });
      if (!response.ok) throw new Error("Configuration request failed. Check permissions, test application and encryption setup.");
      const data: Status = await response.json();
      if (data.dispatch_enabled !== false || data.live_enabled !== false) throw new Error("Unexpected configuration status.");
      setStatus(data);
      setMessage(method === "PUT" ? "Encrypted test credentials saved. Dispatch remains disabled." : method === "DELETE" ? "Stored credentials revoked." : "Configuration status loaded.");
    } catch { setMessage("Configuration request failed. Check permissions, test application and encryption setup."); }
    finally { setSecret(""); setCertificate(""); setProviderApplication(""); setBusy(false); }
  }
  async function checkReadiness() {
    setBusy(true); setReadiness(null); setMessage("");
    try {
      const response = await fetch(API + "/admin/iveri/merchants/" + encodeURIComponent(merchant.trim()) +
        "/applications/" + encodeURIComponent(application.trim()) + "/readiness", {credentials:"include", cache:"no-store"});
      if (!response.ok) throw new Error("Readiness unavailable");
      const data: Readiness = await response.json();
      if (data.network_ready !== false || data.dispatch_enabled !== false ||
          data.posting_enabled !== false || data.live_enabled !== false ||
          typeof data.local_ready !== "boolean" || !data.checks || !data.external_requirements) throw new Error("Invalid readiness response");
      setReadiness(data);
    } catch { setMessage("Readiness check failed. Verify merchant, application and administrator permissions."); }
    finally { setBusy(false); }
  }
  function submit(event: FormEvent<HTMLFormElement>) { event.preventDefault(); void request("PUT"); }
  return <div className="w-full space-y-5">
    <PageHeader title="iVeri test configuration" description="Administrator-only credential setup. No live or test network dispatch is enabled." />
    <div className="flex flex-wrap gap-4"><Link href="/dashboard/providers/iveri/environment-profiles" className="text-sm font-semibold underline">Configure sandbox and production profiles</Link><Link href="/dashboard/providers" className="text-sm underline">Back to provider setup</Link><Link href="/dashboard/providers/iveri/environments" className="text-sm underline font-semibold">Sandbox and production configuration</Link><Link href="/dashboard/providers/iveri/agreements" className="text-sm underline">Manage commercial agreements</Link><Link href="/dashboard/providers/iveri/certification" className="text-sm underline">Manage certification evidence</Link><Link href="/dashboard/providers/iveri/settlements" className="text-sm underline">Review settlement cases</Link><Link href="/dashboard/providers/iveri/billing" className="text-sm underline">Billing administration</Link></div>
    <form onSubmit={submit} className="space-y-4 rounded-2xl border border-border bg-card p-5" autoComplete="off">
      <div className="grid gap-4 md:grid-cols-2">
        <label className="text-sm font-semibold">Merchant ID<input className={fields} required value={merchant} disabled={busy} onChange={e=>{setMerchant(e.target.value);setStatus(null);setReadiness(null);setMessage("");}} /></label>
        <label className="text-sm font-semibold">Internal test application ID<input className={fields} required value={application} disabled={busy} onChange={e=>{setApplication(e.target.value);setStatus(null);setReadiness(null);setMessage("");}} /></label>
        <label className="text-sm font-semibold">Certificate ID<input className={fields} required value={certificate} disabled={busy} onChange={e=>setCertificate(e.target.value)} /></label>
        <label className="text-sm font-semibold">iVeri test Application ID<input className={fields} required value={providerApplication} disabled={busy} onChange={e=>setProviderApplication(e.target.value)} /></label>
        <label className="text-sm font-semibold md:col-span-2">Digest secret<input className={fields} required type="password" autoComplete="new-password" value={secret} disabled={busy} onChange={e=>setSecret(e.target.value)} /></label>
      </div>
      <p className="text-sm text-muted-foreground">Nedbank gateway · Test only · Existing credentials are never displayed.</p>
      <div className="flex flex-wrap gap-2">
        <button type="submit" disabled={busy} className="rounded-xl border px-4 py-2 text-sm font-semibold">Save test credentials</button>
        <button type="button" disabled={busy || !merchant.trim() || !application.trim()} onClick={()=>void request("GET")} className="rounded-xl border px-4 py-2 text-sm">Check status</button>
        <button type="button" disabled={busy || !merchant.trim() || !application.trim()} onClick={()=>void checkReadiness()} className="rounded-xl border px-4 py-2 text-sm">Check sandbox readiness</button>
        <button type="button" disabled={busy || !merchant.trim() || !application.trim()} onClick={()=>{if(window.confirm("Revoke stored iVeri test credentials for this application?")) void request("DELETE");}} className="rounded-xl border px-4 py-2 text-sm">Revoke credentials</button>
      </div>
      {message && <p role="status" className="text-sm">{message}</p>}
      {status && <p className="text-sm font-semibold">{status.has_credentials ? "Credentials stored" : "No credentials stored"} · Dispatch disabled</p>}
    </form>
    {readiness && <section className="rounded-2xl border border-border bg-card p-5 space-y-4" aria-label="Sandbox readiness">
      <h2 className="font-bold">Sandbox readiness</h2>
      <p role="status" className="text-sm">{readiness.local_ready ? "Local configuration checks passed." : "Local configuration requires attention."} Provider connectivity is not certified.</p>
      <div className="grid gap-4 md:grid-cols-2">
        {[{title:"Local configuration",rows:readiness.checks},{title:"External certification requirements",rows:readiness.external_requirements}].map(group=><div key={group.title} className="space-y-2">
          <h3 className="text-sm font-semibold">{group.title}</h3>
          <dl className="divide-y divide-border">{Object.entries(group.rows).map(([key,value])=><div key={key} className="flex items-start justify-between gap-3 py-2 text-sm"><dt className="capitalize">{key.replaceAll("_"," ")}</dt><dd className="font-medium">{value === "pass" ? "Passed" : value === "blocked" ? "Blocked" : "Unverified"}</dd></div>)}</dl>
        </div>)}
      </div>
      <p className="text-sm font-semibold">Network dispatch, financial posting and live processing remain disabled.</p>
    </section>}
  </div>;
}
