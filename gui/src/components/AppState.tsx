'use client';

import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react';
import { CheckCircle2, Info, XCircle } from 'lucide-react';
import { api, errorText } from '@/lib/api';
import { useI18n } from '@/lib/i18n';
import type { CreateResult, DownloadRequest, Ready, Task, WsMessage } from '@/types';

interface Toast { id: number; text: string; tone: 'ok' | 'err' | 'info' }

interface AppCtx {
  tasks: Task[];
  logs: Record<string, string[]>;
  ready: Ready | null;
  refreshReady: (force?: boolean) => void;
  refreshTasks: () => void;
  toast: (text: string, tone?: Toast['tone']) => void;
  /** 发起下载；成功返回 true。错误和“已经在队列里”都会弹提示。 */
  download: (req: DownloadRequest) => Promise<boolean>;
}

const Ctx = createContext<AppCtx>({
  tasks: [], logs: {}, ready: null, refreshReady: () => {}, refreshTasks: () => {}, toast: () => {},
  download: async () => false,
});

function merge(tasks: Task[], patch: Partial<Task> & { id: string }): Task[] {
  const i = tasks.findIndex((t) => t.id === patch.id);
  if (i < 0) return [{ items: [], ...patch } as Task, ...tasks];
  const next = tasks.slice();
  const items = patch.items && patch.items.length ? patch.items : next[i].items;
  next[i] = { ...next[i], ...patch, items };
  return next;
}

export function AppStateProvider({ children }: { children: ReactNode }) {
  const { t } = useI18n();
  const [tasks, setTasks] = useState<Task[]>([]);
  const [logs, setLogs] = useState<Record<string, string[]>>({});
  const [ready, setReady] = useState<Ready | null>(null);
  const [toasts, setToasts] = useState<Toast[]>([]);
  const wsRef = useRef<WebSocket | null>(null);

  const toast = useCallback((text: string, tone: Toast['tone'] = 'info') => {
    const id = Date.now() + Math.random();
    setToasts((ts) => [...ts.slice(-2), { id, text, tone }]);
    setTimeout(() => setToasts((ts) => ts.filter((x) => x.id !== id)), tone === 'err' ? 7000 : 3200);
  }, []);

  const refreshReady = useCallback((force = false) => {
    api.get<Ready>(`/api/ready${force ? '?force=true' : ''}`).then(setReady).catch(() => {});
  }, []);

  const refreshTasks = useCallback(() => {
    api.get<Task[]>('/api/tasks').then(setTasks).catch(() => {});
  }, []);

  const download = useCallback(async (req: DownloadRequest) => {
    try {
      const r = await api.post<CreateResult>('/api/downloads', req);
      if (r.tasks.length) {
        setTasks((ts) => r.tasks.reduce((acc, x) => merge(acc, x), ts));
        toast(t('toast_started', r.tasks[0].title || req.title || ''), 'ok');
      } else if (r.duplicates.length) {
        toast(t('toast_duplicate'), 'info');
      }
      return true;
    } catch (e) {
      toast(errorText(e), 'err');
      refreshReady();
      return false;
    }
  }, [toast, t, refreshReady]);

  // 全局 WebSocket：断线后退避重连
  useEffect(() => {
    let closedByUs = false;
    let delay = 1000;
    let timer: ReturnType<typeof setTimeout> | null = null;

    const handle = (msg: WsMessage) => {
      switch (msg.type) {
        case 'snapshot':
          setTasks(msg.tasks);
          break;
        case 'task':
          setTasks((ts) => merge(ts, msg.task));
          break;
        case 'item':
          setTasks((ts) => ts.map((x) => {
            if (x.id !== msg.task_id) return x;
            const items = x.items.slice();
            const idx = items.findIndex((it) => it.id === msg.item.id);
            if (idx >= 0) items[idx] = msg.item; else items.push(msg.item);
            return { ...x, items, progress: msg.progress, completed: msg.completed, total: msg.total, error_count: msg.error_count };
          }));
          break;
        case 'progress':
          setTasks((ts) => ts.map((x) => x.id === msg.task_id
            ? { ...x, progress: msg.progress, completed: msg.completed, total: msg.total } : x));
          break;
        case 'log':
          setLogs((l) => ({ ...l, [msg.task_id]: [...(l[msg.task_id] || []).slice(-300), msg.message] }));
          break;
        default:
          break;
      }
    };

    const connect = () => {
      const ws = new WebSocket(api.wsUrl('/api/ws'));
      wsRef.current = ws;
      ws.onopen = () => { delay = 1000; };
      ws.onmessage = (e) => {
        try { handle(JSON.parse(e.data) as WsMessage); } catch { /* ignore */ }
      };
      ws.onclose = () => {
        if (closedByUs) return;
        timer = setTimeout(connect, delay);
        delay = Math.min(delay * 2, 15000);
      };
    };
    connect();
    return () => {
      closedByUs = true;
      if (timer) clearTimeout(timer);
      wsRef.current?.close();
    };
  }, []);

  // 平时 20 秒查一次；解密服务启动 / 登录 / 安装期间 3 秒一次，界面能及时变成「无损可用」
  const svcBusy = ['starting', 'logging_in', 'installing'].includes(ready?.instance?.state || '');
  useEffect(() => {
    refreshReady();
  }, [refreshReady]);
  useEffect(() => {
    const id = setInterval(() => refreshReady(), svcBusy ? 3000 : 20000);
    return () => clearInterval(id);
  }, [refreshReady, svcBusy]);

  return (
    <Ctx.Provider value={{ tasks, logs, ready, refreshReady, refreshTasks, toast, download }}>
      {children}
      <div className="fixed bottom-6 left-1/2 -translate-x-1/2 z-[60] flex flex-col items-center gap-2 pointer-events-none">
        {toasts.map((x) => (
          <div key={x.id}
            className={`fade-in pointer-events-auto flex items-start gap-2.5 px-4 py-3 rounded-2xl text-[13.5px] shadow-2xl border backdrop-blur-xl max-w-[620px] ${
              x.tone === 'err' ? 'glass-strong border-[var(--err-line)] text-[var(--err-text)]'
                : x.tone === 'ok' ? 'glass-strong border-[var(--line-strong)] text-[var(--ok)]'
                  : 'glass-strong border-[var(--line-strong)] text-[var(--text)]'}`}>
            {x.tone === 'err' ? <XCircle className="w-4 h-4 mt-0.5 shrink-0" />
              : x.tone === 'ok' ? <CheckCircle2 className="w-4 h-4 mt-0.5 shrink-0" /> : <Info className="w-4 h-4 mt-0.5 shrink-0" />}
            <span className="leading-relaxed">{x.text}</span>
          </div>
        ))}
      </div>
    </Ctx.Provider>
  );
}

export function useApp() {
  return useContext(Ctx);
}
