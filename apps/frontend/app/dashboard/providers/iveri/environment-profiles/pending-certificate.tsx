"use client";

import type { FormEvent } from "react";

type Props = {
  busy: boolean;
  encryptionReady: boolean;
  onSubmit: (data: FormData) => void;
  onCancel: () => void;
};

const input = "mt-1.5 h-11 w-full rounded-xl border border-border bg-background px-3 font-mono text-sm";

export function PendingCertificateForm({busy, encryptionReady, onSubmit, onCancel}: Props) {
  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || !encryptionReady) return;
    const data = new FormData(event.currentTarget);
    event.currentTarget.reset();
    onSubmit(data);
  }

  return (
    <form aria-label="Save sandbox identifiers" autoComplete="off" onSubmit={save}
      className="space-y-4 rounded-xl border border-border bg-card p-4 md:p-5">
      <div className="space-y-1">
        <h3 className="text-base font-semibold">Save test details now</h3>
        <p className="text-sm text-muted-foreground">
          Both values stay encrypted. You can add the certificate later without entering the IDs again.
          No bank request will be sent.
        </p>
      </div>
      {!encryptionReady && <p role="alert" className="rounded-lg border border-border p-3 text-sm">
        The encryption key is unavailable. Restore it and reload the profile before entering IDs.
      </p>}
      <fieldset disabled={busy || !encryptionReady} className="space-y-4">
        <div className="grid gap-4 md:grid-cols-2">
          <label className="text-sm font-medium">iVeri Test Application ID
            <input className={input} aria-label="iVeri Test Application ID" name="testApplication" type="password" autoComplete="new-password"
              required maxLength={38} spellCheck={false} aria-describedby="test-id-hint"/>
            <span id="test-id-hint" className="mt-1 block text-xs text-muted-foreground">Use the Test ID from your Enterprise approval.</span>
          </label>
          <label className="text-sm font-medium">User Group Number
            <input className={input} aria-label="User Group Number" name="testUserGroup" type="password" inputMode="numeric"
              autoComplete="new-password" required maxLength={10} pattern="[0-9]{1,10}" />
            <span className="mt-1 block text-xs text-muted-foreground">Keep any leading zeros.</span>
          </label>
        </div>
        <label className="flex items-start gap-2 text-sm">
          <input type="checkbox" className="mt-1" name="confirmedTest" required />
          I checked that this is the Test Application ID for the selected merchant.
        </label>
      </fieldset>
      <div className="flex flex-wrap gap-3">
        <button type="submit" disabled={busy || !encryptionReady}
          className="rounded-lg bg-primary px-4 py-2.5 text-sm font-semibold text-primary-foreground disabled:opacity-50">
          Save encrypted test IDs
        </button>
        <button type="button" disabled={busy} onClick={onCancel}
          className="rounded-lg border border-border px-4 py-2.5 text-sm font-semibold">Cancel</button>
      </div>
    </form>
  );
}
