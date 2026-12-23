import Link from "next/link";
import CardPlayground from "../../documentation/card-playground";

export default function BusinessQA() {
  return <main className="mx-auto min-h-screen max-w-6xl space-y-6 px-4 py-8">
    <Link href="/business" className="text-sm font-bold text-primary">← Business portal</Link>
    <header className="rounded-2xl border border-border bg-card p-6">
      <p className="text-xs font-bold uppercase tracking-widest text-primary">Playground Sandbox · LSL</p>
      <h1 className="my-2 text-3xl font-black">iPay QA</h1>
      <p className="max-w-3xl text-sm leading-6">Sign in with the dedicated iPay QA email and password in a new tab and open the direct iPay profile. Return here and send a request. Only synthetic customers and test methods appear here.</p>
      <a href="https://cards.pay.ithute.co.ls/cards" target="_blank" rel="noopener noreferrer" className="mt-4 inline-block rounded-xl bg-primary px-4 py-3 text-sm font-bold text-primary-foreground">Open QA sign-in ↗</a>
    </header>
    <CardPlayground qa />
  </main>;
}
