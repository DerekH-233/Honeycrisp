'use client';

import { api, errorText } from '@/lib/api';
import { useI18n } from '@/lib/i18n';
import { useApp } from './AppState';

export const PRESETS = [
  { id: 'best', quality: 'alac:24:0', atmos: 'off', lossless: true },
  { id: 'cd', quality: 'alac:16:44100', atmos: 'off', lossless: true },
  { id: 'atmos', quality: 'alac:24:0', atmos: 'atmos', lossless: true },
  { id: 'aac', quality: 'aac:256', atmos: 'off', lossless: false },
] as const;

export function presetOf(quality?: string, atmos?: string): string {
  const p = PRESETS.find((x) => x.quality === quality && x.atmos === (atmos || 'off'));
  return p ? p.id : 'custom';
}

/** 四个音质预设，一点就改默认值（下次下载直接用）。 */
export default function QualityPicker({ compact = false }: { compact?: boolean }) {
  const { t } = useI18n();
  const { ready, refreshReady, toast } = useApp();
  const current = presetOf(ready?.quality, ready?.atmos);
  const aacOnly = ready ? !ready.lossless : false;

  const pick = async (id: string) => {
    const p = PRESETS.find((x) => x.id === id);
    if (!p) return;
    try {
      await api.put('/api/config', { quality: p.quality, atmos: p.atmos });
      refreshReady();
      if (aacOnly && p.lossless) toast(t('quality_needs_lossless'), 'info');
    } catch (e) {
      toast(errorText(e), 'err');
    }
  };

  if (compact) {
    return (
      <select className="input !w-auto !py-1.5 !text-[13px] !rounded-full" value={current}
        onChange={(e) => pick(e.target.value)} title={t('quality')}>
        {current === 'custom' && <option value="custom">{t('preset_custom')}</option>}
        {PRESETS.map((p) => <option key={p.id} value={p.id}>{t(`preset_${p.id}`)}</option>)}
      </select>
    );
  }

  return (
    <div className="flex items-center gap-2 flex-wrap">
      <span className="text-[12.5px] faint mr-1">{t('quality')}</span>
      {PRESETS.map((p) => {
        const on = current === p.id;
        const dim = aacOnly && p.lossless;
        return (
          <button key={p.id} onClick={() => pick(p.id)} title={t(`preset_${p.id}_hint`)}
            className={`px-3 py-1.5 rounded-full text-[12.5px] border transition-colors ${
              on ? 'border-[var(--accent)] bg-[var(--accent-soft)] text-strong'
                : 'border-[var(--line-strong)] text-[var(--text-2)] hover-strong hover:bg-[var(--bg-elev-2)]'} ${dim ? 'opacity-60' : ''}`}>
            {t(`preset_${p.id}`)}
          </button>
        );
      })}
      {current === 'custom' && <span className="text-[12px] faint">{t('preset_custom')}</span>}
    </div>
  );
}
