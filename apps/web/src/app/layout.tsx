import type { Metadata } from "next";
import "./globals.css";
import { AuthProvider } from "@/components/AuthProvider";

export const metadata: Metadata = {
  title: "OpenListKit — B2B Lead Discovery, Verification & Outbound Console",
  description:
    "Self-hosted AGPLv3 B2B lead intelligence, 3-stage email verification, multi-step sequencing, deliverability warmup, and Master Inbox.",
  icons: {
    icon: "/favicon.svg",
  },
};

const themeInitScript = `
(function() {
  try {
    var t = localStorage.getItem('olk_theme');
    if (!t) {
      t = window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
    }
    document.documentElement.setAttribute('data-theme', t);
    if (t === 'dark') document.documentElement.classList.add('dark');
    else document.documentElement.classList.remove('dark');
  } catch (e) {}
})();
`;

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: themeInitScript }} />
      </head>
      <body className="min-h-screen bg-surface-canvas font-sans text-ink-primary antialiased">
        <AuthProvider>{children}</AuthProvider>
      </body>
    </html>
  );
}
