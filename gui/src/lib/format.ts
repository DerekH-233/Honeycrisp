/** 小工具：时长、大小、封面地址、音质徽章 */

export function art(template: string | undefined | null, size = 300, fmt = 'webp'): string {
  if (!template) return '';
  return template.replace('{w}', String(size)).replace('{h}', String(size)).replace('{f}', fmt).replace('{c}', '');
}

export function duration(ms: number): string {
  if (!ms) return '';
  const s = Math.round(ms / 1000);
  const m = Math.floor(s / 60);
  return `${m}:${String(s % 60).padStart(2, '0')}`;
}

export function totalDuration(ms: number): string {
  const min = Math.round(ms / 60000);
  if (min < 60) return `${min} 分钟`;
  return `${Math.floor(min / 60)} 小时 ${min % 60} 分钟`;
}

export function bytes(n: number): string {
  if (!n) return '';
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / 1024 / 1024).toFixed(1)} MB`;
  return `${(n / 1024 / 1024 / 1024).toFixed(2)} GB`;
}

export function year(date: string | undefined): string {
  return (date || '').slice(0, 4);
}

/** Apple 的 audioTraits → 徽章 */
export function traitBadges(traits: string[] = []): { key: string; label: string; tone: 'gold' | 'blue' | 'gray' }[] {
  const out: { key: string; label: string; tone: 'gold' | 'blue' | 'gray' }[] = [];
  if (traits.includes('atmos')) out.push({ key: 'atmos', label: 'Dolby Atmos', tone: 'blue' });
  if (traits.includes('hi-res-lossless')) out.push({ key: 'hires', label: 'Hi-Res Lossless', tone: 'gold' });
  else if (traits.includes('lossless')) out.push({ key: 'lossless', label: 'Lossless', tone: 'gray' });
  return out;
}

export function detailHref(type: string, id: string, opts: { sf?: string | null; song?: string | null; lib?: boolean } = {}): string {
  const p = new URLSearchParams({ type, id });
  if (opts.sf) p.set('sf', opts.sf);
  if (opts.song) p.set('song', opts.song);
  if (opts.lib) p.set('lib', '1');
  if (type === 'artists') return `/artist?${p.toString()}`;
  return `/detail?${p.toString()}`;
}
