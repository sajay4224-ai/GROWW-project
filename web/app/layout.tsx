import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Fund Facts | HDFC Mutual Fund FAQ",
  description:
    "A facts-only FAQ for five HDFC Direct-Growth mutual fund schemes.",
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
