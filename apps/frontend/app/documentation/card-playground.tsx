"use client";

import { useRef, useState } from "react";
import Link from "next/link";
import { Braces, Copy, Play, ShieldCheck, Trash2 } from "lucide-react";

const base = "/api/v1";
const publicRoot = base + "/public/card-integration";
const customers = base + "/customers";
const operations = {
  catalogue: ["API catalogue", publicRoot, "Public"],
  schema: ["OpenAPI specification", publicRoot + "/openapi.json", "Public"],
  capabilities: ["Application capabilities", base + "/payments/capabilities?currency=LSL", "payments:capabilities:read"],
  customers: ["List test customers", customers, "payments:customers:test"],
  customer: ["Get one customer", customers + "/{customer_id}", "payments:customers:test"],
  status: ["Card status", customers + "/{customer_id}/card-status", "payments:customers:test"],
  methods: ["Payment methods", customers + "/{customer_id}/payment-methods", "payments:customers:test"],
} as const;
type Operation = keyof typeof operations;
type Tenant = { merchant_id: string; merchant_name: string; role: string; custody_mode: string };
type App = { id: string; name: string; status: string; environment: string; lending_binding?: unknown };
type Result = { status: number; ms: number; body: string; ids: string[] };
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const field = "mt-1.5 min-h-11 w-full min-w-0 rounded-lg border border-border bg-background px-3 text-sm font-normal text-foreground focus:outline-2 focus:outline-primary";
const errors: Record<number, string> = {
  401: "Sign in to the business portal, then reconnect.",
  403: "Check your role and the dedicated test key for this application and scope.",
  404: "No matching test record was found in this application.",
  422: "Check the request fields.",
  429: "Rate limit reached. Wait before sending another request.",
};

export default function CardPlayground({ qa = false }: { qa?: boolean }) {
  const [op, setOp] = useState<Operation>(qa ? "customers" : "catalogue");
  const [tenants, setTenants] = useState<Tenant[]>([]);
  const [apps, setApps] = useState<App[]>([]);
  const [merchant, setMerchant] = useState("");
  const [application, setApplication] = useState("");
  const [customer, setCustomer] = useState("");
  const [limit, setLimit] = useState("5");
  const [result, setResult] = useState<Result>();
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const pending = useRef<AbortController | null>(null);
  const [, template, scope] = operations[op];
  const privateRead = scope !== "Public";
  const needsId = template.includes("{customer_id}");
  const list = op === "customers" || op === "methods";
  const path = template.replace("{customer_id}", uuid.test(customer) ? customer : "{customer_id}") + (list ? "?limit=" + limit : "");
  const qaRead = qa && privateRead;
  const ready = !privateRead || ((qa || (uuid.test(merchant) && uuid.test(application))) && (!needsId || uuid.test(customer)));

  function clear() {
    pending.current?.abort();
    pending.current = null;
    setBusy(false);
    setResult(undefined);
    setNote("");
  }

  function reset() {
    clear();
    setTenants([]); setApps([]); setMerchant(""); setApplication(""); setCustomer(""); setLimit("5");
    setOp(qa ? "customers" : "catalogue");
  }

  async function request(kind: "connect" | "apps" | "run", selected = "") {
    clear();
    const controller = new AbortController();
    pending.current = controller;
    setBusy(true);
    const timeout = window.setTimeout(() => controller.abort(), 12000);
    const start = performance.now();
    try {
      const query = new URLSearchParams({ operation: op });
      if (!qa) { query.set("merchant", merchant); query.set("application", application); }
      if (needsId) query.set("customer", customer);
      if (list) query.set("limit", limit);
      const portal = base + "/tenant-portal";
      const url = qaRead ? "https://cards.pay.ithute.co.ls/api/v1/business-qa?" + query.toString()
        : kind === "connect" ? portal + "/merchants"
        : kind === "apps" ? portal + "/merchants/" + selected + "/applications"
        : privateRead ? portal + "/card-playground?" + query.toString() : path;
      const res = await fetch(url, {
        credentials: qaRead ? "include" : kind === "run" && !privateRead ? "omit" : "same-origin",
        cache: "no-store", mode: qaRead ? "cors" : "same-origin", redirect: "error", referrerPolicy: "no-referrer",
        signal: controller.signal, headers: !qa && kind === "run" && privateRead ? { "X-IPay-Playground": "1" } : {},
      });
      const data = res.ok ? await res.json() : null;
      if (pending.current !== controller) return;
      const error = qaRead && [401, 403].includes(res.status) ? "Open QA sign-in, select your direct iPay profile and try again." : errors[res.status] || "Request unavailable. Check the sandbox configuration.";
      if (kind === "run") {
        const ids = op === "customers" && Array.isArray(data) ? data.map(row => row.id).filter(id => uuid.test(id)) : [];
        setResult({ status: res.status, ms: Math.round(performance.now() - start), ids,
          body: res.ok ? JSON.stringify(data, null, 2) : error });
      } else if (!res.ok) {
        setNote(error);
      } else if (kind === "connect") {
        const rows = (data as Tenant[]).filter(t => uuid.test(t.merchant_id) && t.custody_mode === "own_shortcode" && ["owner", "manager", "developer"].includes(t.role));
        setTenants(rows);
        if (!rows.length) setNote("No eligible merchant memberships found.");
      } else {
        const rows = (data as App[]).filter(a => uuid.test(a.id) && a.environment === "test" && a.status === "active" && !a.lending_binding);
        setApps(rows);
        if (!rows.length) setNote("No eligible test applications found.");
      }
    } catch {
      if (pending.current === controller) setNote("The request did not finish. No automatic retry was sent.");
    } finally {
      window.clearTimeout(timeout);
      if (pending.current === controller) { pending.current = null; setBusy(false); }
    }
  }

  return (
    <section id="playground" aria-labelledby="play-title" className="mb-12 scroll-mt-28 overflow-hidden rounded-3xl border border-border bg-card shadow-sm">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border p-5 sm:p-7">
        <div>
          <h2 id="play-title" className="text-2xl font-black tracking-tight">API playground</h2>
          <p className="mt-1 text-sm text-muted-foreground">{qa ? "Start with List test customers, then select a customer to inspect card status." : "Inspect a public contract or run a signed read against your test application."}</p>
        </div>
        <span className="inline-flex items-center gap-2 rounded-full bg-primary/10 px-3 py-2 text-xs font-bold text-primary"><ShieldCheck size={16}/> Sandbox · Read only</span>
      </div>
      <div className="grid min-w-0 lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
        <div className="min-w-0 space-y-4 p-5 sm:p-7">
          <label className="block text-sm font-bold">Operation
            <select aria-label="Operation" className={field} value={op} onChange={e => { clear(); setCustomer(""); setOp(e.target.value as Operation); }}>
              {["Public", "Merchant sandbox"].map(group => <optgroup key={group} label={group}>
                {(Object.keys(operations) as Operation[]).filter(k => (operations[k][2] === "Public") === (group === "Public")).map(k =>
                  <option key={k} value={k}>{operations[k][0]}</option>)}
              </optgroup>)}
            </select>
          </label>
          {privateRead && <>
            {qa ? <p className="text-sm font-bold">iPay QA · Playground Sandbox</p> : <>
            <p className="break-words text-xs leading-5 text-muted-foreground">Requires <code>{scope}</code>. <Link className="font-bold text-primary underline" href="/business" prefetch={false}>Sign in</Link> as an owner, manager or developer. Your operator must provision the test key on the server.</p>
            {!tenants.length ? <button type="button" className="rounded-lg border border-border px-4 py-2 text-sm font-bold" disabled={busy} onClick={() => request("connect")}>Load my merchants</button> :
              <label className="block text-sm font-bold">Merchant
                <select aria-label="Merchant" className={field} value={merchant} onChange={e => {
                  const id = e.target.value;
                  clear(); setApps([]); setApplication(""); setCustomer(""); setMerchant(id);
                  if (uuid.test(id)) void request("apps", id);
                }}>
                  <option value="">Select merchant</option>
                  {tenants.map(t => <option key={t.merchant_id} value={t.merchant_id}>{t.merchant_name}</option>)}
                </select>
              </label>}
            {!!apps.length && <label className="block text-sm font-bold">Test application
              <select aria-label="Test application" className={field} value={application} onChange={e => { clear(); setApplication(e.target.value); setCustomer(""); }}>
                <option value="">Select application</option>
                {apps.map(a => <option key={a.id} value={a.id}>{a.name}</option>)}
              </select>
            </label>}
            </>}
            {needsId && <label className="block text-sm font-bold">Test customer ID
              <input className={field} maxLength={36} autoComplete="off" placeholder="UUID from List test customers" value={customer} onChange={e => { clear(); setCustomer(e.target.value.trim()); }}/>
            </label>}
            {list && <label className="block text-sm font-bold">Maximum records
              <select className={field} value={limit} onChange={e => { clear(); setLimit(e.target.value); }}>
                {[1, 5, 10, 20].map(n => <option key={n}>{n}</option>)}
              </select>
            </label>}
          </>}
          <div className="rounded-xl bg-muted p-3 text-xs leading-5"><strong className="mr-2 text-primary">GET</strong><code className="break-all">{path}</code></div>
          <div className="flex flex-wrap gap-3">
            <button type="button" disabled={!ready || busy} onClick={() => request("run")} className="inline-flex min-h-11 items-center gap-2 rounded-lg bg-primary px-4 text-sm font-bold text-primary-foreground disabled:opacity-50"><Play size={16}/>{busy ? "Loading…" : "Send request"}</button>
            <button type="button" onClick={reset} className="inline-flex items-center gap-2 px-2 text-sm font-bold"><Trash2 size={16}/>Clear</button>
          </div>
          <p role="status" className="text-sm text-muted-foreground">{note}</p>
        </div>
        <div className="min-w-0 bg-[#06243b] p-5 text-slate-100 sm:p-7">
          <div className="flex flex-wrap items-center gap-3 border-b border-white/15 pb-4 text-sm font-bold">
            <Braces size={18}/>Response
            <span role="status" className={result?.status === 200 ? "text-emerald-300" : "text-amber-300"}>{result && (result.status + " · " + result.ms + " ms")}</span>
            {result?.status === 200 && <button type="button" className="ml-auto inline-flex items-center gap-2" onClick={async () => {
              try { await navigator.clipboard.writeText(result.body); setNote("Response copied."); }
              catch { setNote("Select the response to copy it manually."); }
            }}><Copy size={14}/>Copy JSON</button>}
          </div>
          {!!result?.ids.length && <label className="mt-4 block text-xs">Inspect card status
            <select aria-label="Inspect card status" className={field} value="" onChange={e => { if (e.target.value) { clear(); setCustomer(e.target.value); setOp("status"); } }}>
              <option value="">Choose a test customer</option>
              {result.ids.map(id => <option key={id}>{id}</option>)}
            </select>
          </label>}
          {result ? <pre tabIndex={0} className="mt-4 max-h-[30rem] overflow-auto whitespace-pre-wrap break-all font-mono text-xs leading-6">{result.body}</pre> :
            <p className="mt-6 text-sm leading-6 text-slate-300">Start with the API catalogue to explore methods and scopes without signing in. Only the reads in the operation menu can run here.</p>}
        </div>
      </div>
    </section>
  );
}
