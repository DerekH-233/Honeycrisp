'use client';

import { useState } from 'react';
import Link from 'next/link';
import { AlertTriangle, Loader2, RotateCw } from 'lucide-react';
import { api, errorText } from '@/lib/api';
import { useI18n } from '@/lib/i18n';
import { useApp } from './AppState';
import AppleLogin from './AppleLogin';

/** 超过这个秒数还没启动好，就提示可能要重新登录 */
export const BOOT_SLOW_SECONDS = 90;

/** 解密服务是不是正在启动（打开软件后通常要 30 秒到 1 分钟） */
export function useBooting() {
  const { ready } = useApp();
  const st = ready?.instance;
  const booting = !!ready?.service?.available && !ready.lossless && st?.state === 'starting';
  return { booting, elapsed: st?.elapsed ?? 0 };
}

/** 首页最上面：解密服务启动中 / 启动太久 / 启动失败。告诉用户等多久、等不到怎么办。 */
export default function ServiceStatus() {
  const { t } = useI18n();
  const { ready, refreshReady, toast } = useApp();
  const { booting, elapsed } = useBooting();
  const [relogin, setRelogin] = useState(false);
  const [retrying, setRetrying] = useState(false);
  if (!ready || !ready.service?.available || ready.lossless) return null;

  const failed = ready.instance?.state === 'failed';
  if (!booting && !failed) return null;

  const retry = async () => {
    setRetrying(true);
    // 启动要等虚拟机就绪，接口会一直等；这里不等它返回，靠轮询看进度
    api.post('/api/instance/start', {}).catch((e) => toast(errorText(e), 'err')).finally(() => setRetrying(false));
    setTimeout(() => refreshReady(), 800);
  };

  const slow = booting && elapsed >= BOOT_SLOW_SECONDS;
  const pct = Math.min(95, Math.round((elapsed / 60) * 100));

  return (
    <section className={`card p-5 mb-6 fade-in ${failed || slow ? 'border-[var(--warn-soft)]' : 'border-[var(--accent-soft)]'}`}>
      <div className="flex items-start gap-3">
        {failed || slow
          ? <AlertTriangle className="w-5 h-5 text-[var(--warn)] shrink-0 mt-0.5" />
          : <Loader2 className="w-5 h-5 text-[var(--accent)] shrink-0 mt-0.5 animate-spin" />}
        <div className="flex-1 min-w-0">
          <div className="font-semibold">
            {failed ? t('boot_failed_title') : slow ? t('boot_slow_title') : t('boot_title')}
          </div>
          <div className="text-[13px] muted mt-0.5">
            {failed ? (ready.instance.error || t('boot_failed_sub')) : slow ? t('boot_slow_sub', elapsed) : t('boot_sub')}
          </div>

          {booting && !slow && (
            <div className="mt-3">
              <div className="h-1.5 rounded-full bg-[var(--bg-elev-2)] overflow-hidden">
                <div className="h-full bg-[var(--accent)] transition-all duration-1000" style={{ width: `${pct}%` }} />
              </div>
              <div className="text-[12px] faint mt-1.5">{t('boot_elapsed', elapsed)}</div>
            </div>
          )}

          {(failed || slow) && (
            <div className="mt-3 flex flex-wrap items-center gap-2">
              <button className="btn btn-soft btn-sm" onClick={() => setRelogin(!relogin)}>{t('boot_relogin')}</button>
              {failed && (
                <button className="btn btn-soft btn-sm" disabled={retrying} onClick={retry}>
                  {retrying ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <RotateCw className="w-3.5 h-3.5" />}
                  {t('boot_retry')}
                </button>
              )}
              <Link href="/settings#lossless" className="text-[12.5px] text-[var(--accent-2)] hover:underline ml-1">
                {t('boot_details')}
              </Link>
            </div>
          )}
          {relogin && <div className="mt-4"><AppleLogin compact /></div>}
        </div>
      </div>
    </section>
  );
}
