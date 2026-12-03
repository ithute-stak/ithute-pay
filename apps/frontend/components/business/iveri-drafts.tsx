"use client";

import { useEffect, useState } from "react";
import { CreditCard } from "lucide-react";

type Draft = { id: string; reference: string; amount: string; currency: string;
  state: "draft" | "review" | "cancelled"; version: number; application_name: string };
type Result = { dispatch_enabled: false; truncated: boolean; drafts: Draft[] };
const API = process.env.NEXT_PUBLIC_API_BASE ?? "/api/v1";

export default function IVeriDrafts({ merchantId }: { merchantId: string }) {
  const [result, setResult] = useState<Result | null>(null);
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    fetch(`${API}/tenant-portal/merchants/${encodeURIComponent(merchantId)}/iveri/drafts`,
      { credentials: "include", cache: "no-store", signal: controller.signal })
      .then(async response => {
        if (!response.ok) throw new Error("Unable to load card drafts.");
        const data: Result = await response.json();
        if (data.dispatch_enabled !== false || !Array.isArray(data.drafts)) throw new Error("Unexpected card workspace response.");
        if (!controller.signal.aborted) setResult(data);
      }).catch(() => { if (!controller.signal.aborted) setError("Unable to load card drafts."); });
    return () => controller.abort();
  }, [merchantId, revision]);
  return <section className="rounded-2xl border border-border bg-card p-5 md:col-span-2">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <h2 className="flex items-center gap-2 text-lg font-bold"><CreditCard className="h-5 w-5"/>iVeri card payment drafts</h2>
      <button className="rounded-xl border border-border px-3 py-2 text-sm" onClick={() => { setResult(null); setError(""); setRevision(v => v+1); }}>Refresh card drafts</button>
    </div>
    <p className="mt-2 text-sm text-muted-foreground">Test records only. Card charging, settlement and financial posting are disabled.</p>
    {error && <p role="alert" className="mt-3 text-sm text-red-600">{error}</p>}
    {!result && !error && <p role="status" className="mt-3 text-sm">Loading card drafts…</p>}
    {result && <><p className="mt-3 text-sm font-semibold">{result.drafts.length} displayed drafts{result.truncated ? " (latest 100)" : ""}</p>
      {result.drafts.length === 0 ? <p className="mt-2 text-sm text-muted-foreground">No card drafts yet.</p> :
      <div className="mt-3 overflow-x-auto"><table className="w-full text-left text-sm">
        <thead><tr className="border-b border-border"><th className="p-2">Reference</th><th className="p-2">Application</th><th className="p-2">Amount</th><th className="p-2">State</th></tr></thead>
        <tbody>{result.drafts.map(row => <tr key={row.id} className="border-b border-border"><td className="p-2">{row.reference}</td><td className="p-2">{row.application_name}</td><td className="p-2">{row.currency} {row.amount}</td><td className="p-2 capitalize">{row.state}</td></tr>)}</tbody>
      </table></div>}</>}
  </section>;
}
