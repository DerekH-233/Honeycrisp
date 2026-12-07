'use client';

import { useEffect, useState } from 'react';
import { FileText, KeyRound, Loader2 } from 'lucide-react';
import { api, errorText, openPath } from '@/lib/api';
import type { InstanceStatus } from '@/types';
import { useI18n } from '@/lib/i18n';
import { useApp } from './AppState';

/** 登录 Apple ID：账号密码 → 手机验证码。首页和设置共用。密码只交给本机的解密服务。 */
export default function AppleLogin({ compact = false }: { compact?: boolean }) {
  const { t } = useI18n();
  const { ready, refreshReady, toast } = useApp();
  const [user, setUser] = useState('');
  const [pass, setPass] = useState('');
  const [code, setCode] = useState('');
  const [stage, setStage] = useState<'form' | 'booting' | 'code' | 'checking'>('form');
  const [error, setError] = useState('');
  const [lastLine, setLastLine] = useState('');

  // 虚拟机启动要一会儿：把它最新的一行输出显示出来，让人知道没卡死
  useEffect(() => {
    if (stage !== 'booting' && stage !== 'checking') return;
    const id = setInterval(() => {
      api.get<InstanceStatus>('/api/instance').then((st) => {
        const line = [...st.output].reverse().find((l) => l.trim());
        if (line) setLastLine(line.length > 140 ? line.slice(0, 140) + '…' : line);
      }).catch(() => {});
    }, 2000);
    return () => clearInterval(id);
  }, [stage]);

  const submit = async () => {
    const sendingCode = stage === 'code';
    setStage(sendingCode ? 'checking' : 'booting');
    setError(''); setLastLine('');
    try {
      const r = await api.post<{ done?: boolean; need_code?: boolean }>('/api/manager/login',
        { username: user.trim(), password: pass, code: sendingCode ? code : undefined });
      if (r.need_code) {
        setStage('code');
        toast(t('login_need_code'), 'info');
        return;
      }
      setPass(''); setCode(''); setStage('form');
      toast(t('login_ok'), 'ok');
      refreshReady(true);
    } catch (e) {
      setError(errorText(e));
      setStage('form'); setCode('');
    }
  };

  const busy = stage === 'booting' || stage === 'checking';
  return (
    <div>
      {!compact && <div className="text-[13.5px] font-medium flex items-center gap-2 mb-1"><KeyRound className="w-4 h-4" />{t('login_title')}</div>}
      {stage !== 'code' && stage !== 'checking' ? (
        <div className="grid grid-cols-[1fr_1fr_auto] gap-2">
          <input className="input" placeholder="Apple ID" autoComplete="username" value={user} disabled={busy}
            onChange={(e) => setUser(e.target.value)} />
          <input className="input" type="password" placeholder={t('password')} autoComplete="current-password" value={pass} disabled={busy}
            onChange={(e) => setPass(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter' && user && pass) submit(); }} />
          <button className="btn btn-primary btn-sm" disabled={!user || !pass || busy} onClick={submit}>
            {busy && <Loader2 className="w-3.5 h-3.5 animate-spin" />}{t('login')}
          </button>
        </div>
      ) : (
        <div className="flex gap-2 items-center">
          <input className="input mono !w-44 tracking-[.3em]" inputMode="numeric" maxLength={6} placeholder="000000" autoFocus
            value={code} disabled={busy} onChange={(e) => setCode(e.target.value.replace(/\D/g, ''))}
            onKeyDown={(e) => { if (e.key === 'Enter' && code.length === 6) submit(); }} />
          <button className="btn btn-primary btn-sm" disabled={code.length !== 6 || busy} onClick={submit}>
            {busy && <Loader2 className="w-3.5 h-3.5 animate-spin" />}{t('login_confirm')}
          </button>
          <span className="text-[12px] muted">{t('login_code_hint')}</span>
        </div>
      )}
      <div className="text-[11.5px] faint mt-2 leading-relaxed">
        {stage === 'booting' ? t('login_booting') : stage === 'checking' ? t('login_checking') : t('login_privacy')}
      </div>
      {(stage === 'booting' || stage === 'checking') && lastLine && (
        <div className="text-[11px] font-mono faint mt-1 truncate" title={lastLine}>› {lastLine}</div>
      )}
      {error && (
        <div className="mt-2 text-[12.5px] err-text leading-relaxed">
          {error}
          {ready?.log_dir && (
            <button className="ml-2 inline-flex items-center gap-1 text-[var(--accent-2)] hover:underline"
              onClick={() => openPath(ready.log_dir!)}><FileText className="w-3.5 h-3.5" />{t('open_logs')}</button>
          )}
        </div>
      )}
    </div>
  );
}
