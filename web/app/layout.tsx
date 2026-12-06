import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Fund Facts — Clear answers from HDFC scheme sources",
  description:
    "Ask about HDFC mutual fund scheme facts and get clear, source-backed answers. Facts-only, never investment advice.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
