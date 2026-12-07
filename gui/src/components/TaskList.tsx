'use client';

import { useState } from 'react';
import {
  AlertCircle, CheckCircle2, ChevronDown, CircleSlash, FolderOpen, Info, Loader2, Pause, Play, RotateCcw,
  ShieldAlert, ShieldCheck, X,
} from 'lucide-react';
import { api, errorText, openPath } from '@/lib/api';
import { useI18n } from '@/lib/i18n';
import { bytes } from '@/lib/format';
import type { Task, TaskItem } from '@/types';
import Artwork from './Artwork';
import { useApp } from './AppState';

const ACTIVE = new Set(['resolving', 'downloading', 'remuxing', 'tagging']);
const RUNNING = new Set(['pending', 'downloading']);

/** 首页的下载列表：进行中在上，结束的在下；每行一句话说清楚现在在干什么。 */
export default function TaskList() {
  const { t } = useI18n();
  const { tasks, refreshTasks, toast } = useApp();
  const running = tasks.filter((x) => RUNNING.has(x.status));
  const finished = tasks.filter((x) => !RUNNING.has(x.status)).slice(0, 40);

  const clearFinished = async () => {
    const done = finished.filter((x) => x.status === 'completed' && x.error_count === 0);
    try {
      await Promise.all(done.map((x) => api.del(`/api/tasks/${x.id}`)));
    } catch (e) {
      toast(errorText(e), 'err');
    }
    refreshTasks();
  };

  if (!tasks.length) return null;

  return (
    <section className="mt-10">
      {running.length > 0 && (
        <>
          <h2 className="label mb-3">{t('list_running', running.length)}</h2>
          <div className="space-y-2 mb-8">
            {running.map((task, i) => <TaskRow key={task.id} task={task} open={i === 0} />)}
          </div>
        </>
      )}
      {finished.length > 0 && (
        <>
          <div className="flex items-center justify-between mb-3">
            <h2 className="label">{t('list_recent')}</h2>
            {finished.some((x) => x.status === 'completed' && x.error_count === 0) && (
              <button className="text-[12px] faint hover-strong" onClick={clearFinished}>{t('list_clear')}</button>
            )}
          </div>
          <div className="space-y-2">
            {finished.map((task) => <TaskRow key={task.id} task={task} />)}
          </div>
        </>
      )}
    </section>
  );
}

function statusLine(task: Task, t: (k: string, ...a: (string | number)[]) => string): string {
  const cur = task.items.find((i) => ACTIVE.has(i.status));
  switch (task.status) {
    case 'pending': return t('st_pending');
    case 'downloading':
      if (!task.total) return t('st_preparing');
      if (cur) return t('st_track', task.completed + task.error_count + 1, task.total, cur.title, t(`phase_${cur.status}`));
      return t('st_progress', task.completed, task.total);
    case 'completed':
      return task.error_count ? t('st_done_partial', task.completed, task.error_count) : t('st_done', task.completed || task.total);
    case 'failed': return t('st_failed');
    case 'cancelled': return t('st_cancelled');
    case 'interrupted': return t('st_interrupted', task.completed, task.total);
    default: return task.status;
  }
}

function TaskRow({ task, open: initial = false }: { task: Task; open?: boolean }) {
  const { t } = useI18n();
  const { toast, logs, refreshTasks } = useApp();
  const [open, setOpen] = useState(initial);
  const [showLog, setShowLog] = useState(false);
  const [remoteLog, setRemoteLog] = useState<string[] | null>(null);
  const running = RUNNING.has(task.status);
  const items = task.items || [];
  const done = task.status === 'completed';
  const bad = task.status === 'failed' || (done && task.error_count > 0);
  const canRetry = !running && (task.status === 'interrupted' || task.status === 'failed' || task.status === 'cancelled'
    || items.some((i) => i.status === 'failed'));

  const act = async (fn: () => Promise<unknown>) => {
    try { await fn(); refreshTasks(); } catch (e) { toast(errorText(e), 'err'); }
  };

  const folder = items.find((i) => i.path)?.path?.replace(/[\\/][^\\/]+$/, '') || task.output_path;
  const logLines = logs[task.id]?.length ? logs[task.id] : remoteLog || [];

  return (
    <div className={`card overflow-hidden ${running ? 'border-[var(--line-strong)]' : ''}`}>
      <div className="flex items-center gap-3.5 p-3 pr-2">
        <Artwork src={task.artwork} size={120} kind={task.kind} className="w-12 h-12 shrink-0" rounded="rounded-lg" />
        <button className="flex-1 min-w-0 text-left" onClick={() => setOpen(!open)}>
          <div className="flex items-center gap-2 min-w-0">
            <span className="font-medium text-[14px] truncate">{task.title || t('untitled')}</span>
            {task.engine === 'gamdl' && <span className="chip shrink-0">AAC</span>}
          </div>
          <div className={`text-[12.5px] truncate mt-0.5 ${bad ? 'err-text' : 'muted'}`}>{statusLine(task, t)}</div>
          {running && (
            <div className="bar mt-2" data-indeterminate={task.status === 'downloading' && !task.total}>
              <i style={{ width: `${task.progress}%` }} />
            </div>
          )}
        </button>
        <div className="flex items-center gap-0.5 shrink-0">
          <StatusIcon task={task} />
          {running && (
            <button className="btn btn-icon" title={t('cancel')} onClick={() => act(() => api.post(`/api/tasks/${task.id}/cancel`))}>
              <Pause className="w-4 h-4" />
            </button>
          )}
          {canRetry && (
            <button className="btn btn-ghost btn-sm" onClick={() => act(() => api.post(`/api/tasks/${task.id}/retry`))}>
              {task.status === 'interrupted' || task.status === 'cancelled'
                ? <><Play className="w-3.5 h-3.5" />{t('resume')}</>
                : <><RotateCcw className="w-3.5 h-3.5" />{t('retry')}</>}
            </button>
          )}
          {done && folder && (
            <button className="btn btn-ghost btn-sm" onClick={async () => { if (!(await openPath(folder))) toast(folder, 'info'); }}>
              <FolderOpen className="w-3.5 h-3.5" />{t('open_folder')}
            </button>
          )}
          {!running && (
            <button className="btn btn-icon" title={t('remove')} onClick={() => act(() => api.del(`/api/tasks/${task.id}`))}>
              <X className="w-4 h-4" />
            </button>
          )}
          <button className="btn btn-icon" onClick={() => setOpen(!open)}>
            <ChevronDown className={`w-4 h-4 transition-transform ${open ? 'rotate-180' : ''}`} />
          </button>
        </div>
      </div>

      {bad && task.last_error && (
        <div className="mx-3 mb-3 text-[12.5px] rounded-lg px-3 py-2 err-box">
          <div className="err-text">{task.last_error}</div>
          {task.error_hint && <div className="muted mt-0.5">→ {task.error_hint}</div>}
        </div>
      )}

      {open && (
        <div className="border-t border-[var(--line)]">
          {items.length > 0 ? (
            <div className="max-h-[380px] overflow-y-auto">
              {items.map((it) => <ItemRow key={it.id} it={it} />)}
            </div>
          ) : (
            <div className="px-4 py-3 text-[12px] faint space-y-0.5">
              {task.urls.length ? task.urls.map((u) => <div key={u} className="truncate font-mono">{u}</div>) : t('st_preparing')}
            </div>
          )}
          <div className="px-4 py-2 border-t border-[var(--line)] flex items-center justify-between text-[11.5px] faint">
            <span className="truncate">{task.output_path}</span>
            <button className="hover-strong shrink-0 ml-4" onClick={async () => {
              if (!showLog && !logs[task.id]?.length) {
                const r = await api.get<{ logs: string[] }>(`/api/tasks/${task.id}/logs`).catch(() => ({ logs: [] as string[] }));
                setRemoteLog(r.logs);
              }
              setShowLog(!showLog);
            }}>{showLog ? t('hide_log') : t('show_log')}</button>
          </div>
          {showLog && (
            <pre className="px-4 pb-4 text-[11.5px] leading-5 font-mono muted max-h-60 overflow-auto whitespace-pre-wrap">
              {logLines.join('\n') || '—'}
            </pre>
          )}
        </div>
      )}
    </div>
  );
}

function StatusIcon({ task }: { task: Task }) {
  if (task.status === 'downloading') return <Loader2 className="w-4 h-4 animate-spin text-[var(--accent)] mx-1.5" />;
  if (task.status === 'completed' && !task.error_count) return <CheckCircle2 className="w-4 h-4 text-[var(--ok)] mx-1.5" />;
  if (task.status === 'completed' || task.status === 'failed') return <AlertCircle className="w-4 h-4 text-[var(--err)] mx-1.5" />;
  if (task.status === 'cancelled' || task.status === 'interrupted') return <CircleSlash className="w-4 h-4 faint mx-1.5" />;
  return null;
}

function ItemRow({ it }: { it: TaskItem }) {
  const { t } = useI18n();
  const [why, setWhy] = useState(false);
  const active = ACTIVE.has(it.status);
  const alac = it.alac;

  return (
    <div className="px-4 py-2 border-b border-[var(--line)] last:border-0">
      <div className="flex items-center gap-3">
        <span className="w-5 text-right text-[11.5px] faint tabular-nums">{it.index}</span>
        <div className="flex-1 min-w-0">
          <div className="text-[13px] truncate">{it.title || it.id}</div>
          {it.artist && <div className="text-[11.5px] faint truncate">{it.artist}</div>}
        </div>
        {it.quality && (
          <button onClick={() => setWhy(!why)} title={t('why_quality')}
            className={`chip ${it.quality_kind === 'atmos' || it.quality_kind === 'spatial' ? 'chip-blue' : it.quality_kind === 'alac' ? 'chip-gold' : ''}`}>
            {it.quality}<Info className="w-3 h-3" />
          </button>
        )}
        {alac && alac.escape_frames > 0 && (
          alac.status === 'clean'
            ? <span className="chip chip-ok" title={t('alac_ok')}><ShieldCheck className="w-3 h-3" />{alac.repaired ? t('alac_repaired', alac.repaired) : 'OK'}</span>
            : <span className="chip chip-err"><ShieldAlert className="w-3 h-3" />{t('alac_bad')}</span>
        )}
        <span className="w-24 text-right text-[12px]">
          {it.status === 'done' ? <span className="text-[var(--ok)]">{bytes(it.size) || t('phase_done')}</span>
            : it.status === 'failed' ? <span className="text-[var(--err)]">{t('phase_failed')}</span>
              : <span className={active ? '' : 'faint'}>{t(`phase_${it.status}`)}</span>}
        </span>
      </div>
      {active && (
        <div className="flex items-center gap-3 mt-1.5 pl-8">
          <div className="bar flex-1" data-indeterminate={it.status === 'resolving'}>
            <i style={{ width: `${Math.round(it.progress * 100)}%` }} />
          </div>
          <span className="text-[11px] faint tabular-nums w-28 text-right">
            {it.bytes ? `${bytes(it.bytes)}${it.estimated ? ` / ~${bytes(it.estimated)}` : ''}` : `${Math.round(it.progress * 100)}%`}
          </span>
        </div>
      )}
      {why && it.reason && <div className="mt-1 pl-8 text-[11.5px] muted">{it.reason}</div>}
      {it.error && it.status !== 'done' && (
        <div className="mt-1 pl-8 text-[11.5px]">
          <span className={it.status === 'skipped' ? 'faint' : 'err-text'}>{it.error}</span>
          {it.hint && it.status !== 'skipped' && <span className="muted"> → {it.hint}</span>}
        </div>
      )}
    </div>
  );
}
