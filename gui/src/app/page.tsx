'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import { Download, FolderOpen, Loader2, Search as SearchIcon, X, Zap } from 'lucide-react';
import { api, errorText, pickFolder } from '@/lib/api';
import { useI18n } from '@/lib/i18n';
import { detailHref, duration, year } from '@/lib/format';
import type { Collection, SearchResults, Track } from '@/types';
import Artwork, { TraitChips } from '@/components/Artwork';
import { useApp } from '@/components/AppState';
import QualityPicker from '@/components/QualityPicker';
import SetupCard from '@/components/SetupCard';
import ServiceStatus, { useBooting } from '@/components/ServiceStatus';
import TaskList from '@/components/TaskList';

const LINK_RE = /https?:\/\/[^\s]*music\.apple\.com[^\s]*/gi;

export default function Home() {
  const { t } = useI18n();
  const { ready, download, refreshReady, toast } = useApp();
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [results, setResults] = useState<SearchResults | null>(null);
  const [searching, setSearching] = useState(false);
  const [searchErr, setSearchErr] = useState('');
  const box = useRef<HTMLTextAreaElement>(null);
  const { booting, elapsed } = useBooting();
  const [bootWarned, setBootWarned] = useState(0);
  const wantsLossless = !String(ready?.quality || '').startsWith('aac');

  // 链接可以夹在任何文字里（比如从聊天里整段复制过来），都能认出来
  const links = useMemo(() => Array.from(new Set(text.match(LINK_RE) || [])), [text]);
  const term = links.length ? '' : text.trim();

  useEffect(() => { box.current?.focus(); }, []);

  useEffect(() => {
    if (term.length < 2) return;
    let alive = true;
    const id = setTimeout(() => {
      setSearching(true);
      setSearchErr('');
      api.get<SearchResults>(`/api/search?q=${encodeURIComponent(term)}&limit=18`)
        .then((r) => { if (alive) setResults(r); })
        .catch((e) => { if (alive) setSearchErr(errorText(e)); })
        .finally(() => { if (alive) setSearching(false); });
    }, 400);
    return () => { alive = false; clearTimeout(id); };
  }, [term]);

  const go = async () => {
    if (!links.length) return;
    // 解密服务还在启动：现在开始只能下 AAC。先提醒一次，8 秒内再点才真的开始
    if (booting && wantsLossless && Date.now() - bootWarned > 8000) {
      setBootWarned(Date.now());
      toast(t('boot_wait_toast'), 'info');
      return;
    }
    setBusy(true);
    const ok = await download({ urls: links });
    setBusy(false);
    if (ok) { setText(''); setResults(null); }
  };

  const changeFolder = async () => {
    const p = await pickFolder(t('save_to'));
    if (!p) return;
    try {
      await api.put('/api/config', { output_path: p });
      refreshReady();
    } catch (e) {
      toast(errorText(e), 'err');
    }
  };

  const canGo = links.length > 0 && !busy && (ready ? ready.can_download : true);
  const showResults = !!term && term.length >= 2 && results;

  return (
    <div className="fade-in">
      <ServiceStatus />
      <SetupCard />

      <section className={`transition-all ${showResults ? 'pt-2' : 'pt-[7vh]'}`}>
        {!showResults && (
          <div className="text-center mb-7">
            <h1 className="text-[30px] font-bold tracking-tight">{t('home_title')}</h1>
            <p className="muted mt-2 text-[14px]">{t('home_sub')}</p>
          </div>
        )}

        <div className={`card p-2 flex items-start gap-2 transition-colors ${links.length ? 'border-[var(--accent)]' : ''} focus-within:border-[var(--line-strong)]`}>
          <div className="pl-3 pt-3 faint">{links.length ? <Zap className="w-5 h-5 text-[var(--accent)]" /> : <SearchIcon className="w-5 h-5" />}</div>
          <textarea
            ref={box}
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey && links.length) { e.preventDefault(); go(); }
            }}
            rows={Math.min(5, Math.max(1, text.split('\n').length))}
            placeholder={t('home_placeholder')}
            className="flex-1 bg-transparent outline-none resize-none py-2.5 text-[15px] leading-6 placeholder:text-[var(--text-3)]"
          />
          {text && !busy && (
            <button className="btn btn-icon mt-1" onClick={() => { setText(''); setResults(null); box.current?.focus(); }}>
              <X className="w-4 h-4" />
            </button>
          )}
          <button className="btn btn-primary !px-5 !py-2.5 !text-[14px]" disabled={!canGo} onClick={go}>
            {busy ? <Loader2 className="w-4 h-4 animate-spin" /> : <Download className="w-4 h-4" />}
            {links.length > 1 ? t('download_n_links', links.length) : t('download')}
          </button>
        </div>

        <div className="flex items-center justify-between gap-4 mt-3 px-1 flex-wrap">
          <QualityPicker />
          <button onClick={changeFolder} className="text-[12.5px] faint hover-strong inline-flex items-center gap-1.5 max-w-[46%] min-w-0"
            title={ready?.output.path}>
            <FolderOpen className="w-3.5 h-3.5 shrink-0" />
            <span className="truncate">{t('save_to')} {ready?.output.path || '…'}</span>
          </button>
        </div>

        {booting && wantsLossless && (
          <div className="mt-3 px-1 text-[12.5px] warn-text">{t('boot_note', elapsed)}</div>
        )}
        {ready && ready.can_download && !ready.lossless && !ready.service?.available && (
          <div className="mt-3 px-1 text-[12.5px] warn-text">
            {t('aac_only_note')} <Link href="/guide" className="underline hover-strong">{t('aac_only_link')}</Link>
          </div>
        )}
      </section>

      {term.length >= 2 && (searching && !results) && (
        <div className="flex items-center gap-2 faint text-sm mt-8"><Loader2 className="w-4 h-4 animate-spin" />{t('searching')}</div>
      )}
      {searchErr && term && <div className="mt-6 text-[13px] err-text">{searchErr}</div>}
      {showResults && <Results r={results} />}

      <TaskList />
    </div>
  );
}

function Results({ r }: { r: SearchResults }) {
  const { t } = useI18n();
  const { download } = useApp();
  const empty = !r.songs.length && !r.albums.length && !r.playlists.length && !r.artists.length;
  if (empty) return <div className="text-center py-16 faint">{t('no_results')}</div>;

  const dlCollection = (c: Collection) => download({
    source: { type: c.type, id: c.id }, title: c.name, subtitle: c.artist, artwork: c.artwork,
  });
  const dlSong = (s: Track) => download({
    source: { type: 'songs', id: s.id }, title: s.name, subtitle: s.artist, artwork: s.artwork,
  });

  return (
    <div className="mt-8 space-y-9 fade-in">
      {r.albums.length > 0 && (
        <section>
          <h2 className="label mb-3">{t('tab_albums')}</h2>
          <div className="grid grid-cols-6 gap-4">
            {r.albums.slice(0, 12).map((c) => <CollectionCard key={c.id} c={c} onDownload={() => dlCollection(c)} />)}
          </div>
        </section>
      )}
      {r.songs.length > 0 && (
        <section>
          <h2 className="label mb-2">{t('tab_songs')}</h2>
          <div className="grid grid-cols-2 gap-x-6">
            {r.songs.slice(0, 10).map((s) => (
              <div key={s.id} className="group flex items-center gap-3 py-2 border-b border-[var(--line)]">
                <Artwork src={s.artwork} size={96} className="w-10 h-10 shrink-0" rounded="rounded-md" kind="songs" />
                <div className="flex-1 min-w-0">
                  <div className="text-[13.5px] truncate">{s.name}</div>
                  <div className="text-[12px] muted truncate">{s.artist} · {s.album}</div>
                </div>
                <TraitChips traits={s.traits} small />
                <span className="text-[11.5px] faint tabular-nums">{duration(s.durationMs)}</span>
                <button className="btn btn-soft btn-sm opacity-70 group-hover:opacity-100" onClick={() => dlSong(s)}>
                  <Download className="w-3.5 h-3.5" />
                </button>
              </div>
            ))}
          </div>
        </section>
      )}
      {r.playlists.length > 0 && (
        <section>
          <h2 className="label mb-3">{t('tab_playlists')}</h2>
          <div className="grid grid-cols-6 gap-4">
            {r.playlists.slice(0, 6).map((c) => <CollectionCard key={c.id} c={c} onDownload={() => dlCollection(c)} />)}
          </div>
        </section>
      )}
      {r.artists.length > 0 && (
        <section>
          <h2 className="label mb-3">{t('tab_artists')}</h2>
          <div className="flex gap-5 flex-wrap">
            {r.artists.slice(0, 8).map((a) => (
              <Link key={a.id} href={detailHref('artists', a.id)} className="w-24 text-center group">
                <Artwork src={a.artwork} size={200} kind="artists" rounded="rounded-full" className="w-24 h-24 group-hover:opacity-85" />
                <div className="text-[12.5px] mt-2 truncate">{a.name}</div>
              </Link>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}

function CollectionCard({ c, onDownload }: { c: Collection; onDownload: () => void }) {
  const { t } = useI18n();
  return (
    <div className="group min-w-0">
      <div className="relative">
        <Link href={detailHref(c.type, c.id)}>
          <Artwork src={c.artwork} size={300} kind={c.type} className="aspect-square shadow-lg" />
        </Link>
        <button onClick={onDownload} title={t('download')}
          className="absolute right-2 bottom-2 w-9 h-9 rounded-full grid place-items-center bg-[var(--accent)] text-[var(--on-accent)] shadow-xl opacity-0 group-hover:opacity-100 transition-opacity hover:scale-105">
          <Download className="w-4 h-4" />
        </button>
      </div>
      <Link href={detailHref(c.type, c.id)} className="block mt-2">
        <div className="text-[13px] font-medium truncate">{c.name}</div>
        <div className="text-[12px] muted truncate">{c.artist}{c.releaseDate ? ` · ${year(c.releaseDate)}` : ''}</div>
      </Link>
    </div>
  );
}
