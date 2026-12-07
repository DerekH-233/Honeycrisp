'use client';

import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import {
  CheckCircle2, ChevronDown, CircleAlert, Download, FolderOpen, Loader2, Play, PlugZap, RefreshCw, RotateCcw,
  ShieldCheck, Square, Trash2, Upload, XCircle,
} from 'lucide-react';
import { api, errorText, openUrl, pickFile, pickFolder } from '@/lib/api';
import { useI18n } from '@/lib/i18n';
import type { BackendInfo, Config, CookiesCheck, InstanceStatus, LadderOption } from '@/types';
import AppleLogin from '@/components/AppleLogin';
import { useApp } from '@/components/AppState';
import QualityPicker from '@/components/QualityPicker';
import Link from 'next/link';

const CREDITS = [
  ['dstdoll/cadence', 'https://github.com/dstdoll/cadence'],
  ['SyngUp/wrapper', 'https://github.com/SyngUp/wrapper'],
  ['zhaarey/apple-music-downloader', 'https://github.com/zhaarey/apple-music-downloader'],
  ['glomatico/gamdl', 'https://github.com/glomatico/gamdl'],
] as const;

export default function SettingsPage() {
  const { t } = useI18n();
  const { toast, refreshReady, ready } = useApp();
  const [cfg, setCfg] = useState<Config | null>(null);
  const [ladder, setLadder] = useState<LadderOption[]>([]);
  const [gamdlOpts, setGamdlOpts] = useState<{ available: boolean; codec_song: string[]; codec_music_video: string[] }>({
    available: false, codec_song: [], codec_music_video: [],
  });
  const [configPath, setConfigPath] = useState('');
  const [version, setVersion] = useState('');
  const [update, setUpdate] = useState<{ has_update: boolean; latest: string | null; error: string | null; release_url: string | null } | null>(null);
  const [saved, setSaved] = useState(false);
  const timers = useRef<Record<string, ReturnType<typeof setTimeout>>>({});

  useEffect(() => {
    api.get<Config>('/api/config').then(setCfg).catch((e) => toast(errorText(e), 'err'));
    api.get<LadderOption[]>('/api/quality/ladder').then(setLadder).catch(() => {});
    api.get<typeof gamdlOpts>('/api/gamdl/options').then(setGamdlOpts).catch(() => {});
    api.get<{ path: string }>('/api/config/path').then((r) => setConfigPath(r.path)).catch(() => {});
    api.get<{ version: string }>('/api/version').then((r) => setVersion(r.version)).catch(() => {});
  }, [toast]);

  /** 改一项就保存；文本框防抖。保存失败（校验不过）会把值回滚并说明原因。 */
  const set = useCallback((key: string, value: Config[string], debounce = false) => {
    setCfg((c) => (c ? { ...c, [key]: value } : c));
    const save = () => api.put<Config>('/api/config', { [key]: value })
      .then((next) => {
        setCfg((c) => (c ? { ...c, [key]: next[key] } : next));
        setSaved(true);
        setTimeout(() => setSaved(false), 1200);
        refreshReady(key === 'cookies_path');
      })
      .catch((e) => {
        toast(errorText(e), 'err');
        api.get<Config>('/api/config').then(setCfg).catch(() => {});
      });
    clearTimeout(timers.current[key]);
    if (debounce) timers.current[key] = setTimeout(save, 600);
    else save();
  }, [toast, refreshReady]);

  if (!cfg) return <div className="flex items-center gap-2 faint py-24 justify-center"><Loader2 className="w-5 h-5 animate-spin" />{t('loading')}</div>;

  const str = (k: string) => (cfg[k] ?? '') as string;
  const bool = (k: string) => Boolean(cfg[k]);

  return (
    <div className="fade-in max-w-[760px] mx-auto">
      <div className="flex items-center justify-between mt-2 mb-7">
        <h1 className="text-[26px] font-bold tracking-tight">{t('settings')}</h1>
        <span className={`text-[12.5px] text-[var(--ok)] transition-opacity ${saved ? 'opacity-100' : 'opacity-0'}`}>✓ {t('saved')}</span>
      </div>

      {/* ── 常用 ── */}
      <Section id="basics" title={t('sec_basics')}>
        <CookiesRow value={str('cookies_path')} onChange={(v) => set('cookies_path', v, true)} />
        <PathRow label={t('save_to')} value={str('output_path')} onChange={(v) => set('output_path', v, true)} />
        <div className="py-3.5">
          <div className="text-[13.5px] mb-2.5">{t('default_quality')}</div>
          <QualityPicker />
        </div>
        <Row label={t('lyrics')} hint={t('lyrics_hint')}>
          <Switch on={bool('embed_lyrics') || bool('download_lyrics')} onChange={(v) => { set('embed_lyrics', v); set('download_lyrics', v); }} />
        </Row>
        <Row label={t('cover')} hint={t('cover_hint')}>
          <Switch on={bool('embed_cover') || bool('save_cover')} onChange={(v) => { set('embed_cover', v); set('save_cover', v); }} />
        </Row>
      </Section>

      {/* ── 无损 ── */}
      <Section id="lossless" title={t('sec_lossless')} hint={
        <>
          {ready?.lossless ? <span className="ok-text">{t('lossless_on')}</span> : <span className="warn-text">{t('lossless_off')}</span>}
          {' '}<Link href="/guide" className="text-[var(--accent)] hover:underline">{t('lossless_guide')} →</Link>
        </>
      }>
        <LosslessPanel cfg={cfg} set={set} />
        <Row label={t('engine_mode')} hint={t('engine_hint')}>
          <Seg value={str('engine')} onChange={(v) => set('engine', v)}
            options={[['auto', t('engine_auto')], ['fairplay', t('engine_fp')], ['gamdl', t('engine_gd')]]} />
        </Row>
      </Section>

      {/* ── 高级（默认收起） ── */}
      <h2 className="text-[15px] font-bold mb-1">{t('sec_advanced')}</h2>
      <p className="text-[12.5px] faint mb-3">{t('advanced_hint')}</p>

      <Fold id="naming" title={t('fold_naming')}>
        {([
          ['album_folder_template', 'tpl_album_folder', 'album'],
          ['album_file_template', 'tpl_album_file', 'album'],
          ['album_file_template_multi_disc', 'tpl_album_file_md', 'album'],
          ['playlist_folder_template', 'tpl_playlist_folder', 'playlist'],
          ['playlist_file_template', 'tpl_playlist_file', 'playlist'],
          ['single_folder_template', 'tpl_single_folder', 'single'],
          ['single_file_template', 'tpl_single_file', 'single'],
        ] as const).map(([key, label, kind]) => (
          <TemplateRow key={key} label={t(label)} kind={kind} value={str(key)} onChange={(v) => set(key, v, true)}
            dropEp={bool('drop_ep_single_suffix')} />
        ))}
        <Row label={t('drop_ep')}><Switch on={bool('drop_ep_single_suffix')} onChange={(v) => set('drop_ep_single_suffix', v)} /></Row>
        <Row label={t('quality_subfolder')} hint={t('quality_subfolder_hint')}>
          <Switch on={bool('quality_subfolder')} onChange={(v) => set('quality_subfolder', v)} />
        </Row>
        <PathRow label={t('output_album')} hint={t('output_kind_hint')} value={str('album_output_path')} onChange={(v) => set('album_output_path', v, true)} />
        <PathRow label={t('output_playlist')} hint={t('output_kind_hint')} value={str('playlist_output_path')} onChange={(v) => set('playlist_output_path', v, true)} />
        <PathRow label={t('output_single')} hint={t('output_kind_hint')} value={str('single_output_path')} onChange={(v) => set('single_output_path', v, true)} />
        <Row label={t('overwrite')}><Switch on={bool('overwrite')} onChange={(v) => set('overwrite', v)} /></Row>
      </Fold>

      <Fold id="quality" title={t('fold_quality')}>
        <Row label={t('custom_quality')} hint={t('custom_quality_hint')}>
          <select className="input w-64" value={str('quality')} onChange={(e) => set('quality', e.target.value)}>
            {ladder.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
          </select>
        </Row>
        <Row label={t('atmos')}>
          <Seg value={str('atmos')} onChange={(v) => set('atmos', v)}
            options={[['off', t('atmos_off')], ['atmos', 'Dolby Atmos'], ['spatial', t('atmos_spatial')]]} />
        </Row>
        <Row label={t('check_alac')} hint={t('check_alac_hint')}><Switch on={bool('check_alac')} onChange={(v) => set('check_alac', v)} /></Row>
        <Row label={t('repair_alac')}><Switch on={bool('repair_alac')} onChange={(v) => set('repair_alac', v)} /></Row>
        <AlacTool defaultPath={str('output_path')} />
        <Row label={t('audio_format')} hint={t('audio_format_hint')}>
          <select className="input w-40" value={str('audio_format') || ''} onChange={(e) => set('audio_format', e.target.value || null)}>
            <option value="">{t('keep_original')}</option>
            {['flac', 'mp3', 'wav', 'aac', 'ogg'].map((f) => <option key={f} value={f}>{f.toUpperCase()}</option>)}
          </select>
        </Row>
      </Fold>

      <Fold id="meta" title={t('fold_meta')}>
        <Row label={t('embed_lyrics')}><Switch on={bool('embed_lyrics')} onChange={(v) => set('embed_lyrics', v)} /></Row>
        <Row label={t('save_lyrics')}><Switch on={bool('download_lyrics')} onChange={(v) => set('download_lyrics', v)} /></Row>
        <Row label={t('lyrics_format')}>
          <select className="input w-44" value={str('lyrics_format')} onChange={(e) => set('lyrics_format', e.target.value)}>
            <option value="lrc">{t('lrc')}</option><option value="lrc-word">{t('lrc_word')}</option>
            <option value="ttml">TTML</option><option value="txt">{t('txt')}</option>
          </select>
        </Row>
        <Row label={t('embed_cover')}><Switch on={bool('embed_cover')} onChange={(v) => set('embed_cover', v)} /></Row>
        <Row label={t('save_cover')}><Switch on={bool('save_cover')} onChange={(v) => set('save_cover', v)} /></Row>
        <Row label={t('cover_size')}>
          <select className="input w-36" value={String(cfg.cover_size)} onChange={(e) => set('cover_size', Number(e.target.value))}>
            {[600, 1000, 1400, 2000, 3000, 5000].map((n) => <option key={n} value={n}>{n} × {n}</option>)}
          </select>
        </Row>
        <Row label={t('cover_format')}><Seg value={str('cover_format')} onChange={(v) => set('cover_format', v)} options={[['jpg', 'JPG'], ['png', 'PNG']]} /></Row>
        <Row label={t('motion_cover')} hint={t('motion_cover_hint')}><Switch on={bool('save_motion_cover')} onChange={(v) => set('save_motion_cover', v)} /></Row>
        <Row label={t('album_date')}>
          <Seg value={str('album_date')} onChange={(v) => set('album_date', v)}
            options={[['full', t('date_full')], ['year', t('date_year')], ['none', t('date_none')]]} />
        </Row>
      </Fold>

      <Fold id="network" title={t('fold_network')}>
        <Row label={t('storefront')} hint={t('storefront_hint')}>
          <input className="input w-24 mono" placeholder="auto" value={str('storefront')} maxLength={2}
            onChange={(e) => set('storefront', e.target.value.toLowerCase(), true)} />
        </Row>
        <Row label={t('language')}>
          <select className="input w-44" value={str('language')} onChange={(e) => set('language', e.target.value)}>
            <option value="zh-Hans">简体中文</option><option value="zh-Hant">繁體中文</option>
            <option value="en-US">English</option><option value="ja">日本語</option><option value="ko">한국어</option>
          </select>
        </Row>
        <Row label={t('m3u8_device')} hint={t('m3u8_device_hint')}>
          <Switch on={bool('wrapper_m3u8_from_device')} onChange={(v) => set('wrapper_m3u8_from_device', v)} />
        </Row>
        <Row label={t('concurrency')} hint={t('concurrency_hint')}>
          <input type="number" min={1} max={16} className="input w-20" value={Number(cfg.segment_concurrency) || 6}
            onChange={(e) => set('segment_concurrency', Math.max(1, Math.min(16, Number(e.target.value) || 6)), true)} />
        </Row>
        <PathRow label={t('temp_path')} value={str('temp_path')} onChange={(v) => set('temp_path', v, true)} />
      </Fold>

      <Fold id="gamdl" title={t('fold_gamdl')}>
        <div className="py-3 text-[12.5px] faint">{t('gamdl_hint')}</div>
        <PathRow label={t('wvd')} value={str('wvd_path')} file="*.wvd" onChange={(v) => set('wvd_path', v, true)} />
        <Row label={t('codec_song')}>
          <select className="input w-44" value={str('codec_song')} onChange={(e) => set('codec_song', e.target.value)} disabled={!gamdlOpts.available}>
            {(gamdlOpts.codec_song.length ? gamdlOpts.codec_song : [str('codec_song')]).map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
        </Row>
        <Row label={t('codec_mv')}>
          <select className="input w-44" value={str('codec_music_video')} onChange={(e) => set('codec_music_video', e.target.value)} disabled={!gamdlOpts.available}>
            {(gamdlOpts.codec_music_video.length ? gamdlOpts.codec_music_video : [str('codec_music_video')]).map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
        </Row>
      </Fold>

      <Fold id="maint" title={t('fold_maint')}>
        <Row label={t('config_file')}><span className="text-[11.5px] font-mono faint break-all max-w-[360px] text-right">{configPath}</span></Row>
        <div className="flex gap-2 py-3.5">
          <button className="btn btn-ghost btn-sm" onClick={async () => {
            try {
              const r = await api.post<{ temp_deleted: number }>('/api/cleanup');
              toast(t('cleaned', r.temp_deleted), 'ok');
            } catch (e) { toast(errorText(e), 'err'); }
          }}><Trash2 className="w-3.5 h-3.5" />{t('cleanup_temp')}</button>
          <button className="btn btn-danger btn-sm" onClick={async () => {
            if (!window.confirm(t('reset_confirm'))) return;
            try {
              setCfg(await api.post<Config>('/api/config/reset'));
              refreshReady(true);
              toast(t('saved'), 'ok');
            } catch (e) { toast(errorText(e), 'err'); }
          }}><RotateCcw className="w-3.5 h-3.5" />{t('reset')}</button>
        </div>
      </Fold>

      {/* ── 关于 ── */}
      <section id="about" className="mt-10 pt-6 border-t border-[var(--line)] text-[12.5px] faint scroll-mt-20">
        <div className="flex items-center gap-3 flex-wrap">
          <span className="text-[var(--text-2)] font-medium">Honeycrisp v{version || '—'}</span>
          <button className="inline-flex items-center gap-1 hover-strong" onClick={async () => {
            try { setUpdate(await api.get('/api/update/check')); } catch (e) { toast(errorText(e), 'err'); }
          }}><RefreshCw className="w-3 h-3" />{t('check_update')}</button>
          {update && (update.error ? <span>{update.error}</span>
            : update.has_update && update.release_url
              ? <button className="text-[var(--accent-2)] hover:underline"   onClick={() => openUrl(update.release_url || '')}>{t('new_version', update.latest || '')}</button>
              : <span className="text-[var(--ok)]">{t('up_to_date')}</span>)}
        </div>
        <p className="mt-2 leading-relaxed">{t('about_desc')}</p>
        <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1">
          {CREDITS.map(([name, url]) => (
            <button key={name}   className="hover-strong" onClick={() => openUrl(url)}>{name}</button>
          ))}
        </div>
        <p className="mt-3 leading-relaxed">{t('disclaimer')}</p>
      </section>
    </div>
  );
}

/* ── 小组件 ───────────────────────────────────────────────── */

function Section({ id, title, hint, children }: { id: string; title: string; hint?: ReactNode; children: ReactNode }) {
  return (
    <section id={id} className="mb-9 scroll-mt-20">
      <h2 className="text-[15px] font-bold">{title}</h2>
      {hint && <div className="text-[12.5px] faint mt-1">{hint}</div>}
      <div className="card px-5 py-1 mt-3 divide-y divide-[var(--line)]">{children}</div>
    </section>
  );
}

function Fold({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  return (
    <details id={id} className="group card mb-3 scroll-mt-20">
      <summary className="cursor-pointer list-none flex items-center justify-between px-5 py-3.5 text-[14px] font-medium select-none">
        {title}
        <ChevronDown className="w-4 h-4 faint transition-transform group-open:rotate-180" />
      </summary>
      <div className="px-5 pb-2 divide-y divide-[var(--line)] border-t border-[var(--line)]">{children}</div>
    </details>
  );
}

function Row({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <div className="flex items-center gap-6 py-3.5">
      <div className="flex-1 min-w-0">
        <div className="text-[13.5px]">{label}</div>
        {hint && <div className="text-[11.5px] faint mt-0.5 leading-relaxed">{hint}</div>}
      </div>
      <div className="shrink-0 flex items-center gap-2">{children}</div>
    </div>
  );
}

function Switch({ on, onChange }: { on: boolean; onChange: (v: boolean) => void }) {
  return <button role="switch" aria-checked={on} className="switch" data-on={on} onClick={() => onChange(!on)} />;
}

function Seg({ value, options, onChange }: { value: string; options: readonly (readonly [string, string])[]; onChange: (v: string) => void }) {
  return (
    <div className="seg">
      {options.map(([v, l]) => <button key={v} data-on={value === v} onClick={() => onChange(v)}>{l}</button>)}
    </div>
  );
}

function PathRow({ label, hint, value, onChange, file }: { label: string; hint?: string; value: string; onChange: (v: string) => void; file?: string }) {
  const { t } = useI18n();
  const browse = async () => {
    const r = file ? await pickFile(label, file) : await pickFolder(label);
    if (r) onChange(r);
  };
  return (
    <div className="py-3.5">
      <div className="text-[13.5px] mb-1">{label}</div>
      {hint && <div className="text-[11.5px] faint mb-2">{hint}</div>}
      <div className="flex gap-2">
        <input className="input mono" value={value} onChange={(e) => onChange(e.target.value)} />
        <button className="btn btn-ghost btn-sm shrink-0" onClick={browse}><FolderOpen className="w-3.5 h-3.5" />{t('browse')}</button>
      </div>
    </div>
  );
}

function CookiesRow({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const { t } = useI18n();
  const { refreshReady, ready } = useApp();
  const [res, setRes] = useState<CookiesCheck | null>(null);
  const [busy, setBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  const check = async (path = value) => {
    setBusy(true);
    setRes(null);
    try {
      setRes(await api.post<CookiesCheck>('/api/cookies/check', { cookies_path: path }));
      refreshReady(true);
    } catch (e) {
      setRes({ valid: false, error: errorText(e), subscription: false });
    } finally {
      setBusy(false);
    }
  };

  const browse = async () => {
    const r = await pickFile(t('cookies'), '*.txt');
    if (r === null) fileRef.current?.click();
    else if (r) { onChange(r); check(r); }
  };

  return (
    <div className="py-3.5">
      <div className="text-[13.5px] mb-1">{t('cookies')} {ready && !ready.account_needed && <span className="chip ml-1">{t('optional')}</span>}</div>
      <div className="text-[11.5px] faint mb-2 leading-relaxed">{t('cookies_hint')}</div>
      <div className="flex gap-2">
        <input className="input mono" value={value} placeholder="C:\Users\…\cookies.txt" onChange={(e) => onChange(e.target.value)} />
        <button className="btn btn-ghost btn-sm shrink-0" onClick={browse}><Upload className="w-3.5 h-3.5" />{t('browse')}</button>
        <button className="btn btn-soft btn-sm shrink-0" disabled={!value || busy} onClick={() => check()}>
          {busy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <ShieldCheck className="w-3.5 h-3.5" />}
          {busy ? t('checking') : t('check')}
        </button>
        <input ref={fileRef} type="file" accept=".txt" className="hidden" onChange={async (e) => {
          const f = e.target.files?.[0];
          if (!f) return;
          e.target.value = '';
          try {
            const r = await api.upload<{ path: string }>('/api/cookies/upload', f);
            onChange(r.path);
            check(r.path);
          } catch (err) {
            setRes({ valid: false, error: errorText(err), subscription: false });
          }
        }} />
      </div>
      {res && (
        <div className="mt-3 space-y-1.5">
          {(res.steps && res.steps.length ? res.steps : [{ step: t('check'), ok: res.valid, detail: res.error || '' }]).map((x) => (
            <div key={x.step} className="flex items-start gap-2 text-[12.5px]">
              {x.ok ? <CheckCircle2 className="w-4 h-4 ok-text shrink-0 mt-px" /> : <XCircle className="w-4 h-4 text-[var(--err)] shrink-0 mt-px" />}
              <span className="font-medium w-20 shrink-0">{x.step}</span>
              <span className={x.ok ? 'faint break-all' : 'err-text break-all'}>{x.detail}</span>
            </div>
          ))}
          {res.valid && (
            <div className="text-[12.5px] pl-6">
              <span className={res.subscription ? 'chip chip-ok' : 'chip chip-err'}>{res.subscription ? t('cookies_sub') : t('cookies_nosub')}</span>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function WrapperRow({ cfg, set }: { cfg: Config; set: (k: string, v: Config[string], d?: boolean) => void }) {
  const { t } = useI18n();
  const [probe, setProbe] = useState<BackendInfo | null>(null);
  const [busy, setBusy] = useState(false);

  const test = async () => {
    setBusy(true);
    try {
      setProbe(await api.post<BackendInfo>('/api/wrapper/test', {
        decrypt_backend: 'classic', wrapper_host: cfg.wrapper_host,
        wrapper_decrypt_port: cfg.wrapper_decrypt_port, wrapper_m3u8_port: cfg.wrapper_m3u8_port,
      }));
    } finally {
      setBusy(false);
    }
  };

  const dot = (ok: boolean | undefined) => probe === null ? null : ok
    ? <span className="chip chip-ok">{t('online')}</span> : <span className="chip chip-err">{t('offline')}</span>;

  return (
    <div className="py-3.5">
      <div className="text-[13.5px]">{t('wrapper')}</div>
      <div className="text-[11.5px] faint mt-0.5 mb-3 leading-relaxed">{t('wrapper_hint')}</div>
      <div className="grid grid-cols-[1fr_130px_130px_auto] gap-2 items-end">
        <label className="text-[11.5px] faint">{t('host')}
          <input className="input mono mt-1" value={String(cfg.wrapper_host ?? '')} onChange={(e) => set('wrapper_host', e.target.value, true)} />
        </label>
        <label className="text-[11.5px] faint flex flex-col">
          <span className="flex items-center justify-between">{t('decrypt_port')}{dot(probe?.classic.decrypt)}</span>
          <input type="number" className="input mono mt-1" value={Number(cfg.wrapper_decrypt_port) || ''}
            onChange={(e) => set('wrapper_decrypt_port', Number(e.target.value), true)} />
        </label>
        <label className="text-[11.5px] faint flex flex-col">
          <span className="flex items-center justify-between">{t('m3u8_port')}{dot(probe?.classic.m3u8)}</span>
          <input type="number" className="input mono mt-1" value={Number(cfg.wrapper_m3u8_port) || ''}
            onChange={(e) => set('wrapper_m3u8_port', Number(e.target.value), true)} />
        </label>
        <button className="btn btn-soft btn-sm h-[38px]" onClick={test} disabled={busy}>
          {busy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <PlugZap className="w-3.5 h-3.5" />}{t('test')}
        </button>
      </div>
    </div>
  );
}

/** 无损：本机运行 wrapper-manager（启动 / 停止 / 登录），或连接已有的服务。 */
function LosslessPanel({ cfg, set }: { cfg: Config; set: (k: string, v: Config[string], d?: boolean) => void }) {
  const { t } = useI18n();
  const { ready, refreshReady, toast } = useApp();
  const [busy, setBusy] = useState<'' | 'start' | 'stop' | 'install'>('');
  const [inst, setInst] = useState<InstanceStatus | null>(null);
  const b = ready?.backend;
  const st = inst || ready?.instance;
  const mode = String(cfg.decrypt_backend || 'auto');
  const launcher = String(cfg.local_launcher ?? '');
  const isLite = /wrapper-lite/i.test(launcher.split(/[\\/]/).pop() || '');

  const install = async () => {
    setBusy('install');
    toast(t('install_running'), 'info');
    try {
      const r = await api.post<{ launcher: string; dir: string }>('/api/instance/install', {});
      set('local_launcher', r.launcher);
      toast(t('install_ok'), 'ok');
    } catch (e) {
      toast(errorText(e), 'err');
    } finally {
      setBusy('');
      refreshReady();
    }
  };

  const start = async () => {
    setBusy('start');
    try {
      setInst(await api.post<InstanceStatus>('/api/instance/start'));
      toast(t('instance_started'), 'ok');
    } catch (e) {
      toast(errorText(e), 'err');
      api.get<InstanceStatus>('/api/instance').then(setInst).catch(() => {});
    } finally {
      setBusy('');
      refreshReady();
    }
  };
  const stop = async () => {
    setBusy('stop');
    try { setInst(await api.post<InstanceStatus>('/api/instance/stop')); } catch (e) { toast(errorText(e), 'err'); }
    setBusy('');
    refreshReady();
  };
  const statusText = !b ? t('status_checking')
    : b.kind === 'manager' ? t('backend_manager_ok', b.manager.accounts || 1, b.region ? b.region.toUpperCase() : '—')
      : b.kind === 'classic' ? t('backend_classic_ok')
        : b.manager.online ? t('backend_manager_nologin') : t('backend_none');

  return (
    <>
      <div className="py-3.5 flex items-center gap-3">
        <span className={`w-2.5 h-2.5 rounded-full ${b?.kind ? 'bg-[var(--ok)]' : b?.manager.online ? 'bg-[var(--warn)]' : 'bg-[var(--text-3)]'}`} />
        <span className="text-[13.5px] flex-1">{statusText}</span>
        <Seg value={mode} onChange={(v) => set('decrypt_backend', v)}
          options={[['auto', t('engine_auto')], ['manager', 'wrapper-manager'], ['classic', t('backend_classic')]]} />
      </div>

      {mode !== 'classic' && (
        <div className="py-3.5">
          <div className="text-[13.5px] font-medium">{t('local_title')}</div>
          <div className="text-[11.5px] faint mt-0.5 mb-3 leading-relaxed">{t('local_hint')}</div>
          {!launcher && (
            <button className="btn btn-primary btn-sm mb-3" disabled={!!busy} onClick={install}>
              {busy === 'install' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Download className="w-3.5 h-3.5" />}
              {busy === 'install' ? t('installing') : t('install_service')}
            </button>
          )}
          <div className="flex gap-2">
            <input className="input mono" placeholder="D:\AMD\wrapper-manager\wrapper-lite-qemu.exe"
              value={String(cfg.local_launcher ?? '')} onChange={(e) => set('local_launcher', e.target.value, true)} />
            <button className="btn btn-ghost btn-sm shrink-0" onClick={async () => {
              const r = await pickFile(t('local_title'), '*.exe');
              if (r) set('local_launcher', r);
            }}><FolderOpen className="w-3.5 h-3.5" />{t('browse')}</button>
            {st?.running ? (
              <button className="btn btn-soft btn-sm shrink-0" disabled={!!busy} onClick={stop}>
                {busy === 'stop' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Square className="w-3.5 h-3.5" />}{t('stop')}
              </button>
            ) : (
              <button className="btn btn-primary btn-sm shrink-0" disabled={!!busy || !cfg.local_launcher} onClick={start}>
                {busy === 'start' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Play className="w-3.5 h-3.5" />}
                {busy === 'start' ? t('starting') : t('start')}
              </button>
            )}
          </div>
          {busy === 'start' && <div className="text-[12px] faint mt-2">{t('starting_hint')}</div>}
          {st && st.state === 'failed' && st.error && <div className="text-[12px] err-text mt-2">{st.error}</div>}
          {st && st.output.length > 0 && (
            <details className="mt-2">
              <summary className="text-[11.5px] faint cursor-pointer">{t('local_output')}</summary>
              <pre className="text-[11px] font-mono faint mt-1 max-h-40 overflow-auto whitespace-pre-wrap">{st.output.join('\n')}</pre>
            </details>
          )}
          <label className="flex items-center gap-2 mt-3 text-[12.5px] muted cursor-pointer">
            <Switch on={!!cfg.local_autostart} onChange={(v) => set('local_autostart', v)} />{t('local_autostart')}
          </label>
        </div>
      )}

      {mode !== 'classic' && ((isLite && !!launcher) || (b?.manager.online && b.manager.manager)) && (
        <div className="py-3.5">
          {b?.kind && <div className="text-[11.5px] faint mb-2">{isLite ? t('login_lite_again') : t('login_more')}</div>}
          <AppleLogin />
        </div>
      )}

      {mode !== 'classic' && (
        <Row label={t('manager_url')} hint={t('manager_url_hint')}>
          <input className="input mono w-48" value={String(cfg.manager_url ?? '')} onChange={(e) => set('manager_url', e.target.value, true)} />
        </Row>
      )}

      {mode !== 'manager' && <WrapperRow cfg={cfg} set={set} />}
    </>
  );
}

const TOKENS: Record<string, string[]> = {
  album: ['{albumartist}', '{artist}', '{album}', '{title}', '{track:02d}', '{disc}', '{year}', '{genre}', '{quality}', '{codec}', '{bitdepth}', '{samplerate}'],
  playlist: ['{playlist}', '{playlistartist}', '{index:02d}', '{artist}', '{album}', '{title}', '{year}', '{quality}'],
  single: ['{artist}', '{albumartist}', '{album}', '{title}', '{track:02d}', '{year}', '{genre}', '{quality}'],
};

const SAMPLE: Record<string, string> = {
  '{albumartist}': 'Taylor Swift', '{artist}': 'Taylor Swift', '{album}': '1989 (Taylor’s Version) - EP',
  '{title}': 'Style', '{track:02d}': '03', '{track}': '3', '{disc}': '1', '{disc:02d}': '01', '{disccount}': '1',
  '{year}': '2023', '{date}': '2023-10-27', '{genre}': 'Pop', '{playlist}': 'Today’s Hits',
  '{playlistartist}': 'Apple Music Pop', '{index:02d}': '07', '{index}': '7', '{codec}': 'ALAC',
  '{bitdepth}': '24B', '{samplerate}': '48kHz', '{quality}': '[ALAC] [24B-48kHz]',
};

function TemplateRow({ label, kind, value, onChange, dropEp }: { label: string; kind: string; value: string; onChange: (v: string) => void; dropEp: boolean }) {
  const { t } = useI18n();
  const ref = useRef<HTMLInputElement>(null);
  const insert = (tok: string) => {
    const el = ref.current;
    const pos = el?.selectionStart ?? value.length;
    const next = value.slice(0, pos) + tok + value.slice(el?.selectionEnd ?? pos);
    onChange(next);
    requestAnimationFrame(() => { el?.focus(); el?.setSelectionRange(pos + tok.length, pos + tok.length); });
  };
  let preview = value;
  for (const [k, v] of Object.entries(SAMPLE).sort((a, b) => b[0].length - a[0].length)) {
    const val = k === '{album}' && dropEp ? v.replace(/\s*-\s*(EP|Single)$/i, '') : v;
    preview = preview.split(k).join(val);
  }
  const unknown = /\{[^}]*\}/.test(preview);
  return (
    <div className="py-3.5">
      <div className="text-[13.5px] mb-2">{label}</div>
      <input ref={ref} className="input mono" value={value} onChange={(e) => onChange(e.target.value)} />
      <div className="flex flex-wrap gap-1 mt-2 items-center">
        <span className="text-[11px] faint mr-1">{t('tpl_tokens')}</span>
        {TOKENS[kind].map((tok) => <code key={tok} className="tok" onClick={() => insert(tok)}>{tok}</code>)}
      </div>
      <div className={`text-[11.5px] mt-2 font-mono flex items-center gap-1.5 ${unknown ? 'text-[var(--warn)]' : 'faint'}`}>
        {unknown && <CircleAlert className="w-3.5 h-3.5" />}{t('tpl_preview')}: {preview || '—'}
      </div>
    </div>
  );
}

function AlacTool({ defaultPath }: { defaultPath: string }) {
  const { t } = useI18n();
  const { toast } = useApp();
  const [path, setPath] = useState(defaultPath);
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState<{ checked: number; problems: number; results: { path: string; status: string; repaired?: number }[] } | null>(null);

  const run = async (repair: boolean) => {
    setBusy(true);
    setRes(null);
    try {
      setRes(await api.post('/api/alac/check', { path, repair }));
    } catch (e) {
      toast(errorText(e), 'err');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="py-3.5">
      <div className="text-[13.5px]">{t('alac_tool')}</div>
      <div className="text-[11.5px] faint mt-0.5 mb-2">{t('alac_tool_hint')}</div>
      <div className="flex gap-2">
        <input className="input mono" value={path} onChange={(e) => setPath(e.target.value)} />
        <button className="btn btn-ghost btn-sm shrink-0" onClick={async () => { const r = await pickFolder(t('alac_tool')); if (r) setPath(r); }}>
          <FolderOpen className="w-3.5 h-3.5" />
        </button>
        <button className="btn btn-soft btn-sm shrink-0" disabled={busy || !path} onClick={() => run(false)}>
          {busy && <Loader2 className="w-3.5 h-3.5 animate-spin" />}{t('alac_tool_run')}
        </button>
        <button className="btn btn-soft btn-sm shrink-0" disabled={busy || !path} onClick={() => run(true)}>{t('alac_tool_fix')}</button>
      </div>
      {res && (
        <div className="mt-2.5 text-[12.5px]">
          <div className={res.problems ? 'text-[var(--warn)]' : 'text-[var(--ok)]'}>{t('alac_tool_result', res.checked, res.problems)}</div>
          {res.results.slice(0, 20).map((r) => (
            <div key={r.path} className="font-mono text-[11px] faint truncate">{r.status} · {r.path}</div>
          ))}
        </div>
      )}
    </div>
  );
}
