'use client';

import { Suspense, useEffect, useMemo, useState } from 'react';
import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { Download, Loader2 } from 'lucide-react';
import { api } from '@/lib/api';
import { useI18n } from '@/lib/i18n';
import { detailHref, year } from '@/lib/format';
import type { Artist } from '@/types';
import Artwork, { TraitChips } from '@/components/Artwork';
import { useApp } from '@/components/AppState';

export default function ArtistPage() {
  return (
    <Suspense fallback={null}>
      <ArtistView />
    </Suspense>
  );
}

function ArtistView() {
  const params = useSearchParams();
  const { download } = useApp();
  const { t } = useI18n();
  const id = params.get('id') || '';
  const sf = params.get('sf');
  const [data, setData] = useState<Artist | null>(null);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!id) return;
    let alive = true;
    api.get<Artist>(`/api/catalog/artists/${id}${sf ? `?storefront=${sf}` : ''}`)
      .then((a) => { if (alive) setData(a); })
      .catch((e: Error) => { if (alive) setError(e.message); });
    return () => { alive = false; };
  }, [id, sf]);

  const groups = useMemo(() => {
    const albums = (data?.albums || []).slice().sort((a, b) => (b.releaseDate || '').localeCompare(a.releaseDate || ''));
    return [
      { key: 'albums', items: albums.filter((a) => !a.isSingle && !a.isCompilation) },
      { key: 'singles', items: albums.filter((a) => a.isSingle) },
      { key: 'compilations', items: albums.filter((a) => a.isCompilation) },
    ].filter((g) => g.items.length);
  }, [data]);

  if (error) return <div className="card p-6 text-[var(--err)]">{t('load_failed')}：{error}</div>;
  if (!data) return <div className="flex items-center gap-2 faint py-24 justify-center"><Loader2 className="w-5 h-5 animate-spin" />{t('loading')}</div>;

  return (
    <div className="fade-in">
      <header className="flex items-center gap-7 mb-10 mt-2">
        <Artwork src={data.artwork} size={500} kind="artists" rounded="rounded-full" className="w-44 h-44 shrink-0 shadow-2xl" />
        <div>
          <div className="label mb-2">{t('kind_artists')}</div>
          <h1 className="text-[36px] font-bold tracking-tight">{data.name}</h1>
          {data.genre && <div className="muted mt-1">{data.genre}</div>}
        </div>
      </header>

      {groups.map((g) => (
        <section key={g.key} className="mb-10">
          <h2 className="text-lg font-bold mb-3">
            {g.key === 'albums' ? t('tab_albums') : g.key === 'singles' ? `${t('kind_single')} & ${t('kind_ep')}` : 'Compilations'}
            <span className="faint font-normal text-sm ml-2">{g.items.length}</span>
          </h2>
          <div className="grid grid-cols-6 gap-5">
            {g.items.map((c) => (
              <div key={c.id} className="group min-w-0">
                <div className="relative">
                  <Link href={detailHref('albums', c.id, { sf })}>
                    <Artwork src={c.artwork} size={360} className="aspect-square shadow-lg" />
                  </Link>
                  <button title={t('download')}
                    onClick={() => download({ source: { type: 'albums', id: c.id, storefront: sf }, title: c.name, subtitle: c.artist, artwork: c.artwork })}
                    className="absolute right-2 bottom-2 w-9 h-9 rounded-full grid place-items-center bg-[var(--accent)] text-[var(--on-accent)] shadow-xl opacity-0 group-hover:opacity-100 transition-opacity">
                    <Download className="w-4 h-4" />
                  </button>
                </div>
                <Link href={detailHref('albums', c.id, { sf })} className="block">
                  <div className="mt-2 text-[13px] font-medium truncate">{c.name}</div>
                  <div className="text-xs muted">{year(c.releaseDate)}</div>
                  <div className="mt-1"><TraitChips traits={c.traits} small /></div>
                </Link>
              </div>
            ))}
          </div>
        </section>
      ))}
    </div>
  );
}
