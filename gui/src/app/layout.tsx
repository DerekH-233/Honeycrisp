import type { Metadata } from "next";
import "./globals.css";
import ClientLayout from "@/components/ClientLayout";

export const metadata: Metadata = {
  title: "Honeycrisp",
  description: "Apple Music 下载工具",
};

// 在页面画出来之前就定好主题，避免先闪一下黑色再变浅色
const THEME_BOOT = `(function(){try{var t=localStorage.getItem('amdl_theme')||'system';
var d=t==='system'?(matchMedia('(prefers-color-scheme: light)').matches?'light':'dark'):t;
document.documentElement.dataset.theme=d;}catch(e){}})();`;

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="zh-CN" className="h-full" data-theme="dark" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_BOOT }} />
      </head>
      <body className="min-h-full flex">
        <ClientLayout>{children}</ClientLayout>
      </body>
    </html>
  );
}
