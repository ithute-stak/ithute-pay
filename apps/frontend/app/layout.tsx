import type { Metadata } from "next";
import "./globals.css";
import { StoreProvider } from "@/components/providers/store-provider";

export const metadata: Metadata = {
  title: "iPay",
  description: "Centralized payment infrastructure for Ithute and external projects by Ithute Solutions",
  icons: { icon: "/brand/ipay-icon.svg?v=transfer" },
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="en"><body><StoreProvider>{children}</StoreProvider></body></html>;
}
