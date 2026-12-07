'use client';

import { Suspense, useEffect, useMemo, useState } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { Check, Download, ListChecks, Loader2 } from 'lucide-react';
import { api, errorText } from '@/lib/api';
import { useI18n } from '@/lib/i18n';
import { duration, totalDuration, year } from '@/lib/format';
import type { Collection, Track } from '@/types';
import Artwork, { TraitChips } from '@/components/Artwork';
import { useApp } from '@/components/AppState';
import QualityPicker from '@/components/QualityPicker';

export default function DetailPage() {
  return (
    <Suspense fallback={null}>
      <Detail />
    </Suspense>
  );
}

function Detail() {
  const params = useSearchParams();
  const router = useRouter();
  const { t } = useI18n();
  const { download } = useApp();
  const type = params.get('type') || 'albums';
  const id = params.get('id') || '';
  const sf = params.get('sf');
  const song = params.get('song');
  const lib = params.get('lib') === '1';

  const [data, setData] = useState<Collection | null>(null);
  const [error, setError] = useState('');
  const [picking, setPicking] = useState(false);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!id) return;
    let alive = true;
    const q = new URLSearchParams();
    if (sf) q.set('storefront', sf);
    if (lib) q.set('library', 'true');
    const load = async () => {
      if (type === 'songs') {
        const s = await api.get<Track & { albumId?: string }>(`/api/catalog/songs/${id}?${q}`);
        if (s.albumId) {
          router.replace(`/detail?type=albums&id=${s.albumId}&song=${id}${sf ? `&sf=${sf}` : ''}`);
          return;
        }
      }
      const c = await api.get<Collection>(`/api/catalog/${type}/${id}?${q}`);
      if (!alive) return;
      setData(c);
      if (song) { setPicking(true); setPicked(new Set([song])); }
    };
    load().catch((e) => { if (alive) setError(errorText(e)); });
    return () => { alive = false; };
  }, [type, id, sf, song, lib, router]);

  const tracks = useMemo(() => data?.tracks || [], [data]);
  const playable = useMemo(() => tracks.filter((x) => x.playable), [tracks]);
  const discs = useMemo(() => {
    const m = new Map<number, Track[]>();
    for (const tr of tracks) {
      const d = type === 'albums' ? tr.disc || 1 : 1;
      if (!m.has(d)) m.set(d, []);
      m.get(d)!.push(tr);
    }
    return [...m.entries()].sort((a, b) => a[0] - b[0]);
  }, [tracks, type]);

  if (error) return <div className="card p-6 mt-4"><div className="err-text">{t('load_failed')}</div><div className="muted text-sm mt-1">{error}</div></div>;
  if (!data) return <div className="flex items-center gap-2 faint py-24 justify-center"><Loader2 className="w-5 h-5 animate-spin" />{t('loading')}</div>;

  const totalMs = tracks.reduce((a, b) => a + (b.durationMs || 0), 0);
  const src = { type: data.type, id: data.id, storefront: sf, library: lib };
  const meta = { title: data.name, subtitle: data.artist, artwork: data.artwork };

  const run = async (tracksIds?: string[]) => {
    setBusy(true);
    const ok = await download({ source: src, tracks: tracksIds, ...meta });
    setBusy(false);
    if (ok) { setPicking(false); setPicked(new Set()); }
  };

  const toggle = (tid: string) => {
    const n = new Set(picked);
    if (n.has(tid)) n.delete(tid); else n.add(tid);
    setPicked(n);
  };

  return (
    <div className="fade-in pb-28">
      <header className="flex gap-7 items-end mt-2 mb-8">
        <Artwork src={data.artwork} size={600} kind={data.type} className="w-[200px] h-[200px] shrink-0 shadow-soft" rounded="rounded-2xl" />
        <div className="min-w-0 flex-1">
          <div className="label mb-1.5">{data.type === 'playlists' ? t('kind_playlists') : data.isSingle ? t('kind_single') : t('kind_albums')}</div>
          <h1 className="text-[28px] font-bold tracking-tight leading-tight line-clamp-2">{data.name}</h1>
          <div className="text-[16px] text-[var(--accent-2)] mt-1 truncate">{data.artist}</div>
          <div className="text-[12.5px] muted mt-1.5 flex flex-wrap items-center gap-x-2">
            {data.releaseDate && <span>{year(data.releaseDate)}</span>}
            <span>· {t('tracks_n', tracks.length)}</span>
            {totalMs > 0 && <span>· {totalDuration(totalMs)}</span>}
            <span className="ml-1"><TraitChips traits={data.traits} small /></span>
          </div>
          <div className="flex items-center gap-2 mt-5 flex-wrap">
            <button className="btn btn-primary !px-5 !py-2.5" disabled={busy || !playable.length} onClick={() => run()}>
              {busy ? <Loader2 className="w-4 h-4 animate-spin" /> : <Download className="w-4 h-4" />}
              {data.type === 'playlists' ? t('download_playlist') : t('download_album')}
            </button>
            <button className={`btn ${picking ? 'btn-soft' : 'btn-ghost'}`} onClick={() => { setPicking(!picking); setPicked(new Set()); }}>
              <ListChecks className="w-4 h-4" />{picking ? t('pick_cancel') : t('pick_some')}
            </button>
            <QualityPicker compact />
          </div>
        </div>
      </header>

      <div className="card overflow-hidden">
        {discs.map(([disc, list]) => (
          <div key={disc}>
            {discs.length > 1 && <div className="px-4 pt-4 pb-1 label">{t('disc_n', disc)}</div>}
            {list.map((tr, i) => {
              const on = picked.has(tr.id);
              const off = !tr.playable;
              return (
                <div key={tr.id + i}
                  onClick={() => picking && !off && toggle(tr.id)}
                  className={`group flex items-center gap-3.5 px-4 py-2.5 border-t border-[var(--line)] first:border-t-0 ${
                    off ? 'opacity-40' : picking ? 'cursor-pointer row-hover select-none' : 'row-hover'}`}>
                  {picking && <span className="check" data-on={on}>{on && <Check className="w-3 h-3 text-white" strokeWidth={3} />}</span>}
                  <span className="w-6 text-right text-[12.5px] faint tabular-nums">{data.type === 'albums' ? tr.track || i + 1 : i + 1}</span>
                  {data.type !== 'albums' && <Artwork src={tr.artwork} size={96} className="w-9 h-9 shrink-0" rounded="rounded-md" kind="songs" />}
                  <div className="flex-1 min-w-0">
                    <div className="text-[13.5px] truncate">{tr.name}{tr.isVideo && <span className="chip ml-2">MV</span>}</div>
                    {(data.type !== 'albums' || tr.artist !== data.artist) && <div className="text-[12px] muted truncate">{tr.artist}</div>}
                  </div>
                  <TraitChips traits={tr.traits} small />
                  <span className="text-[12px] faint tabular-nums w-10 text-right">{duration(tr.durationMs)}</span>
                  {!picking && !off && (
                    <button className="btn btn-icon opacity-0 group-hover:opacity-100" title={t('download_this')}
                      onClick={() => download({ source: src, tracks: [tr.id], ...meta })}>
                      <Download className="w-4 h-4" />
                    </button>
                  )}
                  {!picking && off && <span className="text-[11px] faint w-8">{t('na')}</span>}
                </div>
              );
            })}
          </div>
        ))}
      </div>
      {data.copyright && <div className="text-[11.5px] faint mt-3 px-1">{data.copyright}</div>}

      {picking && (
        <div className="fixed bottom-6 left-0 right-0 z-30 flex justify-center pointer-events-none fade-in">
          <div className="pointer-events-auto flex items-center gap-3 rounded-full border border-[var(--line-strong)] glass-strong p-1.5 pl-5 shadow-2xl">
            <button className="text-[13px] muted hover-strong" onClick={() =>
              setPicked(picked.size === playable.length ? new Set() : new Set(playable.map((x) => x.id)))}>
              {picked.size === playable.length ? t('select_none') : t('select_all')}
            </button>
            <span className="text-[13px] faint">{t('selected_n', picked.size, playable.length)}</span>
            <button className="btn btn-primary" disabled={!picked.size || busy}
              onClick={() => run(playable.filter((x) => picked.has(x.id)).map((x) => x.id))}>
              <Download className="w-4 h-4" />{t('download_n', picked.size)}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
