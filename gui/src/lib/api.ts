/** API 客户端（REST 与 WebSocket 共用一个地址） */

/** 后端统一错误：message 是一句人话，hint 是下一步该怎么做 */
export class ApiError extends Error {
  code: string;
  hint: string;
  constructor(message: string, code = 'INTERNAL', hint = '') {
    super(message);
    this.code = code;
    this.hint = hint;
  }
}

async function toError(res: Response): Promise<ApiError> {
  const body = (await res.json().catch(() => ({}))) as {
    detail?: unknown; error?: { code?: string; message?: string; hint?: string };
  };
  if (body.error?.message) return new ApiError(body.error.message, body.error.code, body.error.hint || '');
  if (typeof body.detail === 'string') return new ApiError(body.detail);
  if (Array.isArray(body.detail)) return new ApiError('请求参数不对', 'INVALID_REQUEST');
  return new ApiError(res.statusText || `HTTP ${res.status}`);
}

/** 把任何错误变成一句给人看的话（带提示） */
export function errorText(e: unknown): string {
  if (e instanceof ApiError) return e.hint ? `${e.message}。${e.hint}` : e.message;
  if (e instanceof TypeError) return '连不上 Honeycrisp 后台，请重启程序';
  return (e as Error)?.message || String(e);
}
// 地址优先级：localStorage > window.HONEYCRISP_BACKEND_URL（桌面壳注入）> 初始值

class ApiClient {
  private base: string;

  constructor(base: string) {
    this.base = base;
  }

  private resolveBase(): string {
    if (typeof window !== 'undefined') {
      try {
        const stored = localStorage.getItem('amdl_api_base');
        if (stored) return stored;
      } catch { /* ignore */ }
      const win = window as unknown as Record<string, unknown>;
      if (win.HONEYCRISP_BACKEND_URL) return win.HONEYCRISP_BACKEND_URL as string;
      // 打包版：界面就是后端自己提供的，同一个地址
      const { protocol, port, origin } = window.location;
      if (protocol.startsWith('http') && port !== '3000') return origin;
    }
    return this.base;
  }

  private async request<T>(method: string, path: string, body?: unknown): Promise<T> {
    const res = await fetch(`${this.resolveBase()}${path}`, {
      method,
      headers: body !== undefined ? { 'Content-Type': 'application/json' } : undefined,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
    if (!res.ok) throw await toError(res);
    return res.json() as Promise<T>;
  }

  get<T = unknown>(path: string) { return this.request<T>('GET', path); }
  post<T = unknown>(path: string, body?: unknown) { return this.request<T>('POST', path, body ?? {}); }
  put<T = unknown>(path: string, body?: unknown) { return this.request<T>('PUT', path, body ?? {}); }
  del<T = unknown>(path: string) { return this.request<T>('DELETE', path); }

  async upload<T = unknown>(path: string, file: File): Promise<T> {
    const fd = new FormData();
    fd.append('file', file);
    const res = await fetch(`${this.resolveBase()}${path}`, { method: 'POST', body: fd });
    if (!res.ok) throw await toError(res);
    return res.json() as Promise<T>;
  }

  wsUrl(path: string): string {
    return this.resolveBase().replace(/^http/, 'ws') + path;
  }
}

export const api = new ApiClient('http://127.0.0.1:18000');

/** 桌面壳（pywebview）暴露的文件对话框；浏览器里返回 null */
export async function pickFile(title: string, types = '*.txt'): Promise<string | null> {
  const w = window as unknown as { pywebview?: { api?: { select_file?: (t: string, f: string) => Promise<string> } } };
  if (w.pywebview?.api?.select_file) {
    const r = await w.pywebview.api.select_file(title, types);
    return r || '';
  }
  return null;
}

export async function pickFolder(title: string): Promise<string | null> {
  const w = window as unknown as { pywebview?: { api?: { select_folder?: (t: string) => Promise<string> } } };
  if (w.pywebview?.api?.select_folder) {
    const r = await w.pywebview.api.select_folder(title);
    return r || '';
  }
  return null;
}

export async function openPath(path: string): Promise<boolean> {
  const w = window as unknown as { pywebview?: { api?: { open_path?: (p: string) => Promise<boolean> } } };
  if (w.pywebview?.api?.open_path) return w.pywebview.api.open_path(path);
  return false;
}

/** 外部链接：桌面版用系统浏览器打开；浏览器里开新标签页 */
export function openUrl(url: string): void {
  const w = window as unknown as { pywebview?: { api?: { open_url?: (u: string) => Promise<boolean> } } };
  if (w.pywebview?.api?.open_url) { w.pywebview.api.open_url(url); return; }
  window.open(url, '_blank', 'noopener');
}
