import "@fontsource-variable/plus-jakarta-sans";
import "./globals.css";

import type { Metadata } from "next";

import { AppProvider } from "@/components/providers";
import { AppShell } from "@/components/shell";

export const metadata: Metadata = {
  title: "WikiMind",
  description:
    "A research workspace over a compiled, source-tracked knowledge wiki.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <AppProvider>
          <AppShell>{children}</AppShell>
        </AppProvider>
      </body>
    </html>
  );
}
