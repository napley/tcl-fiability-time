import type { Metadata } from 'next';
import type { ReactNode } from 'react';
import { SITE_DESCRIPTION, SITE_NAME } from '@/lib/seo';
import '@fontsource-variable/inter/wght.css';
import './globals.css';

export const metadata: Metadata = {
  title: SITE_NAME,
  description: SITE_DESCRIPTION,
};

export default function RootLayout({ children }: Readonly<{ children: ReactNode }>) {
  return (
    <html lang="fr">
      <body>{children}</body>
    </html>
  );
}