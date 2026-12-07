'use client';

import type { ReactNode } from 'react';
import { I18nProvider } from '@/lib/i18n';
import { AppStateProvider } from './AppState';
import { ThemeProvider } from './Theme';
import TopBar from './TopBar';

export default function ClientLayout({ children }: { children: ReactNode }) {
  return (
    <I18nProvider>
      <ThemeProvider>
      <AppStateProvider>
        <div className="flex-1 min-h-screen flex flex-col">
          <TopBar />
          <main className="flex-1">
            <div className="max-w-[1040px] mx-auto px-8 pt-6 pb-16">{children}</div>
          </main>
        </div>
      </AppStateProvider>
      </ThemeProvider>
    </I18nProvider>
  );
}
