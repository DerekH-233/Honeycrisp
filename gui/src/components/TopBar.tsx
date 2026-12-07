'use client';

import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { ArrowLeft, Languages, Monitor, Moon, Settings, Sun } from 'lucide-react';
import Logo from './Logo';
import { useTheme, type ThemePref } from './Theme';
import { useI18n } from '@/lib/i18n';
import { useApp } from './AppState';

/** 顶栏：左边回首页，右边一个状态灯 + 设置。没有别的入口，打开就是下载。 */
export default function TopBar() {
  const { t, lang, setLang } = useI18n();
  const { ready, tasks } = useApp();
  const { pref, setPref } = useTheme();
  const nextTheme: Record<ThemePref, ThemePref> = { system: 'light', light: 'dark', dark: 'system' };
  const path = (usePathname() || '/').replace(/\/$/, '') || '/';
  const home = path === '/';
  const active = tasks.filter((x) => x.status === 'downloading' || x.status === 'pending').length;

  let dot = 'bg-[var(--text-3)]';
  let label = t('status_checking');
  const st = ready?.instance?.state;
  if (ready && ready.service?.available && !ready.lossless && (st === 'starting' || st === 'logging_in')) {
    dot = 'bg-[var(--warn)] animate-pulse';
    label = st === 'starting' ? t('status_starting', ready.instance.elapsed ?? 0) : t('status_signing_in');
  } else if (ready) {
    if (!ready.can_download) { dot = 'bg-[var(--err)]'; label = t('status_setup'); }
    else if (ready.lossless) { dot = 'bg-[var(--ok)]'; label = t('status_lossless'); }
    else { dot = 'bg-[var(--warn)]'; label = t('status_aac'); }
  }

  return (
    <header className="sticky top-0 z-40 h-14 border-b border-[var(--line)] glass">
      <div className="max-w-[1040px] mx-auto h-full px-8 flex items-center gap-3">
        <Link href="/" className="flex items-center gap-2.5 group">
          {home ? (
            <Logo className="w-8 h-8 drop-shadow-sm" />
          ) : (
            <span className="w-8 h-8 rounded-[10px] grid place-items-center bg-[var(--bg-elev-2)] group-hover:bg-[var(--bg-hover)]">
              <ArrowLeft className="w-4 h-4" />
            </span>
          )}
          <span className="font-bold tracking-tight">Honeycrisp</span>
          {!home && active > 0 && (
            <span className="text-[11.5px] px-2 py-0.5 rounded-full bg-[var(--accent-soft)] text-[var(--accent-2)]">
              {t('topbar_active', active)}
            </span>
          )}
        </Link>
        <div className="flex-1" />
        <Link href={ready && !ready.can_download ? '/' : ready && !ready.lossless ? '/guide' : '/settings#lossless'}
          className="flex items-center gap-2 text-[12.5px] muted hover-strong px-2.5 py-1.5 rounded-lg hover:bg-[var(--bg-elev-2)]">
          <span className={`w-2 h-2 rounded-full ${dot}`} />{label}
        </Link>
        <button onClick={() => setPref(nextTheme[pref])} title={t(`theme_${pref}`)}
          className="btn btn-icon">
          {pref === 'light' ? <Sun className="w-4 h-4" /> : pref === 'dark' ? <Moon className="w-4 h-4" /> : <Monitor className="w-4 h-4" />}
        </button>
        <button onClick={() => setLang(lang === 'zh' ? 'en' : 'zh')} title="中文 / English"
          className="btn btn-icon"><Languages className="w-4 h-4" /></button>
        <Link href="/settings" title={t('settings')}
          className={`btn btn-icon ${path === '/settings' ? '!text-[var(--text)] !bg-[var(--bg-hover)]' : ''}`}>
          <Settings className="w-4 h-4" />
        </Link>
      </div>
    </header>
  );
}
