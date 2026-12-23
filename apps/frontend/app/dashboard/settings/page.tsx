import Link from "next/link";
import { BookOpenText, FlaskConical, KeyRound, ShieldCheck, TerminalSquare } from "lucide-react";
import { PageHeader } from "@/components/dashboard/page-header";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";


export default function Page() {
  return (
    <div className="paybridge-page">
      <PageHeader
        title="Platform settings"
        description="iPay sign-in and developer access."
        actions={
          <>
            <Button asChild variant="secondary"><Link href="/dashboard/documentation"><BookOpenText className="h-4 w-4" />Documentation</Link></Button>
            <Button asChild><Link href="/dashboard/testing"><FlaskConical className="h-4 w-4" />Sandbox test lab</Link></Button>
          </>
        }
      />

      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        {[
          [ShieldCheck, "iPay accounts", "Sign in with your iPay email and password. Access depends on your assigned roles."],
          [KeyRound, "Merchant auth", "Scoped ipb_test_ / ipb_live_ API keys remain separate from personal logins and keep machine integrations isolated."],
          [TerminalSquare, "Developer API", "OpenAPI docs remain at /docs and financial endpoints stay under /api/v1."],
        ].map(([Icon, title, text]: any) => (
          <Card key={title}>
            <CardHeader><div className="mb-3 grid h-11 w-11 place-items-center rounded-2xl bg-primary/10 text-primary"><Icon className="h-5 w-5" /></div><CardTitle>{title}</CardTitle></CardHeader>
            <CardContent className="text-sm leading-6 text-muted-foreground">{text}</CardContent>
          </Card>
        ))}
      </div>

    </div>
  );
}
