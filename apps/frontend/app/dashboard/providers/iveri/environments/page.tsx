import { redirect } from "next/navigation";

// Keep the original workspace URL working without duplicating credential forms.
export default function IVeriEnvironments() {
  redirect("/dashboard/providers/iveri/environment-profiles");
}
