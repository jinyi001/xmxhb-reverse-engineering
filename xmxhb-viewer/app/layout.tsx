import type { Metadata } from 'next';
import './globals.css';

export const metadata: Metadata = {
  title: '小黑板实时查看',
  description: '局域网小黑板笔迹查看器',
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="zh-CN">
      <body>{children}</body>
    </html>
  );
}
