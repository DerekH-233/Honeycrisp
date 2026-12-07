'use client';

import { Disc3, ListMusic, Mic2, Music } from 'lucide-react';
import { art } from '@/lib/format';

const ICONS = { albums: Disc3, playlists: ListMusic, artists: Mic2, songs: Music } as const;

export default function Artwork({
  src, size = 300, className = '', rounded = 'rounded-[10px]', kind = 'albums', alt = '',
}: {
  src?: string | null;
  size?: number;
  className?: string;
  rounded?: string;
  kind?: string;
  alt?: string;
}) {
  const Icon = ICONS[kind as keyof typeof ICONS] || Music;
  const url = art(src, size);
  return (
    <div className={`artwork ${rounded} ${className}`}>
      {url ? (
        // eslint-disable-next-line @next/next/no-img-element
        <img src={url} alt={alt} loading="lazy" draggable={false} />
      ) : (
        <div className="absolute inset-0 grid place-items-center text-[var(--text-3)]">
          <Icon className="w-1/3 h-1/3" strokeWidth={1.5} />
        </div>
      )}
    </div>
  );
}

export function TraitChips({ traits, small = false }: { traits: string[]; small?: boolean }) {
  const out: { k: string; label: string; cls: string }[] = [];
  if (traits.includes('atmos')) out.push({ k: 'a', label: small ? 'ATMOS' : 'Dolby Atmos', cls: 'chip-blue' });
  if (traits.includes('hi-res-lossless')) out.push({ k: 'h', label: small ? 'HI-RES' : 'Hi-Res Lossless', cls: 'chip-gold' });
  else if (traits.includes('lossless')) out.push({ k: 'l', label: small ? 'LOSSLESS' : 'Lossless', cls: '' });
  if (!out.length) return null;
  return (
    <span className="inline-flex gap-1.5 flex-wrap">
      {out.map((c) => <span key={c.k} className={`chip ${c.cls}`}>{c.label}</span>)}
    </span>
  );
}
