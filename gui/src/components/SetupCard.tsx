'use client';

import { useRef, useState } from 'react';
import { Check, ChevronDown, Download, ExternalLink, FileUp, FolderOpen, Loader2, Sparkles, X } from 'lucide-react';
import { api, errorText, openUrl, pickFile, pickFolder } from '@/lib/api';
import { useI18n } from '@/lib/i18n';
import { useApp } from './AppState';
import AppleLogin from './AppleLogin';
import { useBooting } from './ServiceStatus';

/** 还不能下载时，首页最上面这张卡告诉你缺什么、一步一步补上。 */
export default function SetupCard() {
  const { t } = useI18n();
  const { ready, refreshReady, toast } = useApp();
  const [busy, setBusy] = useState(false);
  const [howto, setHowto] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const [altOpen, setAltOpen] = useState(false);
  const [installing, setInstalling] = useState(false);
  const [installFailed, setInstallFailed] = useState(false);
  const [dismissed, setDismissed] = useState(false);
  const { booting } = useBooting();
  if (!ready) return null;
  // 解密服务正在启动：交给上面的启动提示，别急着让用户重新登录
  if ((booting || ready.instance?.state === 'failed') && ready.service?.available && ready.output.ok) return null;

  const svc = ready.service;
  const acc = ready.account;
  const signedIn = !!svc?.signed_in || ready.lossless;
  // 已经能下（AAC），只是没有无损：给一个能关掉的小提示，不挡路
  if (ready.can_download) {
    if (signedIn || dismissed || !svc?.available) return null;
    return (
      <section className="card p-5 mb-6 fade-in">
        <div className="flex items-start gap-3">
          <Sparkles className="w-5 h-5 text-[var(--accent)] shrink-0 mt-0.5" />
          <div className="flex-1 min-w-0">
            <div className="font-semibold">{t('unlock_title')}</div>
            <div className="text-[13px] muted mb-3">{t('unlock_sub')}</div>
            <AppleLogin compact />
          </div>
          <button className="btn btn-ghost btn-sm" title={t('unlock_dismiss')} onClick={() => setDismissed(true)}><X className="w-4 h-4" /></button>
        </div>
      </section>
    );
  }

  const install = async (source?: string) => {
    setInstalling(true);
    toast(t(source ? 'install_from_file' : 'install_running'), 'info');
    try {
      await api.post('/api/instance/install', source ? { source } : {});
      setInstallFailed(false);
      toast(t('install_ok'), 'ok');
    } catch (e) {
      setInstallFailed(true);
      toast(errorText(e), 'err');
    } finally {
      setInstalling(false);
      refreshReady(true);
    }
  };

  // 自动下载不成功时：用户在浏览器里下载官方 zip，再选中它（zip 或解压后的 wrapper-lite-qemu.exe 都行）
  const chooseDownloaded = async () => {
    const p = await pickFile(t('install_pick_title'), '*.zip;*.exe');
    if (p === null) toast(t('install_pick_desktop_only'), 'err');
    else if (p) await install(p);
  };

  const applyCookies = async (path: string) => {
    setBusy(true);
    try {
      await api.put('/api/config', { cookies_path: path });
      refreshReady(true);
    } catch (e) {
      toast(errorText(e), 'err');
    } finally {
      setBusy(false);
    }
  };

  const chooseCookies = async () => {
    const p = await pickFile(t('setup_cookies_title'), '*.txt');
    if (p === null) fileRef.current?.click();   // 浏览器里没有原生对话框，用上传
    else if (p) await applyCookies(p);
  };

  const chooseFolder = async () => {
    const p = await pickFolder(t('setup_output_title'));
    if (!p) return;
    try {
      await api.put('/api/config', { output_path: p });
      refreshReady();
    } catch (e) {
      toast(errorText(e), 'err');
    }
  };

  const cookiesBody = acc.ok ? t('setup_cookies_ok', `${acc.storefront_emoji || ''} ${acc.storefront_name || acc.storefront || ''}`)
    : acc.code === 'COOKIES_MISSING' ? t('setup_cookies_body') : `${acc.message}。${acc.hint || ''}`;

  return (
    <section className="card p-5 mb-6 fade-in border-[var(--accent-soft)]">
      {svc?.available ? (
        <>
          <div className="font-semibold mb-1">{t('start_title')}</div>
          <div className="text-[13px] muted mb-4">{t('start_sub')}</div>
          <AppleLogin compact />
        </>
      ) : (
        <>
          <div className="font-semibold mb-1">{t('start_install_title')}</div>
          <div className="text-[13px] muted mb-4">{t('start_install_sub')}</div>
          <div className="flex flex-wrap items-center gap-2">
            <button className="btn btn-primary" disabled={installing} onClick={() => install()}>
              {installing ? <Loader2 className="w-4 h-4 animate-spin" /> : <Download className="w-4 h-4" />}
              {installing ? t('installing') : t('install_service')}
            </button>
            <button className="btn btn-soft" disabled={installing} onClick={chooseDownloaded}>
              <FileUp className="w-4 h-4" />{t('install_pick')}
            </button>
          </div>
          {installFailed && (
            <div className="mt-3 text-[12.5px] muted">
              {t('install_manual_hint')}{' '}
              <button className="text-[var(--accent-2)] hover:underline inline-flex items-center gap-1"
                onClick={() => openUrl('https://nightly.link/SyngUp/wrapper/workflows/build-lite/lite')}>
                {t('install_open_page')}<ExternalLink className="w-3 h-3" />
              </button>
            </div>
          )}
        </>
      )}

      {!ready.output.ok && (
        <div className="mt-4 flex items-center gap-3 text-[13px]">
          <span className="err-text flex-1">{t('setup_output_title')}：{ready.output.message}</span>
          <button className="btn btn-soft btn-sm" onClick={chooseFolder}><FolderOpen className="w-3.5 h-3.5" />{t('change')}</button>
        </div>
      )}

      <div className="mt-4 pt-3 border-t border-[var(--line)]">
        <button className="text-[12.5px] text-[var(--accent-2)] inline-flex items-center gap-1" onClick={() => setAltOpen(!altOpen)}>
          {t('alt_cookies')}<ChevronDown className={`w-3 h-3 transition-transform ${altOpen ? 'rotate-180' : ''}`} />
        </button>
        {altOpen && (
          <div className="mt-3 text-[12.5px] muted">
            <div className="flex items-center gap-3">
              <span className="flex-1">{acc.ok ? <span className="inline-flex items-center gap-1"><Check className="w-3.5 h-3.5 text-[var(--ok)]" />{cookiesBody}</span> : cookiesBody}</span>
              <button className="btn btn-soft btn-sm shrink-0" onClick={chooseCookies} disabled={busy}>
                {busy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <FileUp className="w-3.5 h-3.5" />}
                {acc.code === 'COOKIES_MISSING' ? t('setup_cookies_btn') : t('setup_cookies_again')}
              </button>
            </div>
            <button className="text-[12px] text-[var(--accent-2)] mt-2 inline-flex items-center gap-1" onClick={() => setHowto(!howto)}>
              {t('setup_howto')}<ChevronDown className={`w-3 h-3 transition-transform ${howto ? 'rotate-180' : ''}`} />
            </button>
            {howto && (
              <ol className="mt-2 space-y-1 list-decimal pl-5">
                <li>{t('setup_howto_1')}</li>
                <li>
                  {t('setup_howto_2')}{' '}
                  <button className="text-[var(--accent-2)] hover:underline" onClick={() => openUrl('https://chromewebstore.google.com/detail/cclelndahbckbenkjhflpdbgdldlbecc')}>Chrome / Edge</button>
                  {' · '}
                  <button className="text-[var(--accent-2)] hover:underline" onClick={() => openUrl('https://addons.mozilla.org/en-US/firefox/addon/get-cookies-txt-locally')}>Firefox</button>
                </li>
                <li>{t('setup_howto_3')}</li>
              </ol>
            )}
          </div>
        )}
      </div>
      <input ref={fileRef} type="file" accept=".txt" className="hidden" onChange={async (e) => {
        const f = e.target.files?.[0];
        e.target.value = '';
        if (!f) return;
        try {
          const r = await api.upload<{ path: string }>('/api/cookies/upload', f);
          await applyCookies(r.path);
        } catch (err) {
          toast(errorText(err), 'err');
        }
      }} />
    </section>
  );
}
