'use client';

import Link from 'next/link';
import type { ReactNode } from 'react';
import { CheckCircle2, ExternalLink } from 'lucide-react';
import { openUrl } from '@/lib/api';
import { useI18n } from '@/lib/i18n';
import { useApp } from '@/components/AppState';
import AppleLogin from '@/components/AppleLogin';

const LINKS = {
  manager: 'https://github.com/WorldObservationLog/wrapper-manager',
  wrapper: 'https://github.com/SyngUp/wrapper',
  amd: 'https://github.com/WorldObservationLog/AppleMusicDecrypt',
};

function Ext({ href, children }: { href: string; children: ReactNode }) {
  return (
    <button onClick={() => openUrl(href)} className="text-[var(--accent)] hover:underline inline-flex items-center gap-0.5">
      {children}<ExternalLink className="w-3 h-3" />
    </button>
  );
}

const Code = ({ children }: { children: ReactNode }) => (
  <code className="font-mono text-[12px] px-1.5 py-0.5 rounded bg-[var(--bg-hover)] text-strong">{children}</code>
);

/** 无损说明：默认已经带好了解密服务，只需要登录一次。自建服务放在「高级」里。 */
export default function GuidePage() {
  const { lang } = useI18n();
  const { ready } = useApp();
  const zh = lang === 'zh';
  const svc = ready?.service;

  return (
    <div className="fade-in max-w-[680px] mx-auto mt-2">
      <h1 className="text-[26px] font-bold tracking-tight">{zh ? '无损与杜比全景声' : 'Lossless & Dolby Atmos'}</h1>
      <p className="muted mt-2 leading-relaxed text-[14px]">
        {zh ? 'Honeycrisp 已经自带解密服务，打开软件时会自动在后台启动。你只需要登录一次 Apple ID（需要 Apple Music 订阅）。'
          : 'Honeycrisp ships with the decryption service and starts it in the background. You only need to sign in with your Apple ID once (Apple Music subscription required).'}
      </p>

      <section className="card p-6 mt-5">
        {ready?.lossless ? (
          <div className="flex items-center gap-3 text-[14px]">
            <CheckCircle2 className="w-5 h-5 ok-text" />
            <span>{zh ? '已经可以下载无损和全景声了，回首页粘贴链接就行。' : 'Lossless is ready — go back and paste a link.'}</span>
          </div>
        ) : svc?.available ? (
          <AppleLogin />
        ) : (
          <div className="text-[13.5px] muted space-y-3">
            <p>{zh ? '这个版本里没有带解密服务。回到首页点「一键安装解密服务」，装好后在这里登录。'
              : 'This copy has no decryption service bundled. Click “Install decryption service” on the home page, then sign in here.'}</p>
            <Link href="/" className="btn btn-primary btn-sm">{zh ? '回首页' : 'Home'}</Link>
          </div>
        )}
      </section>

      <section className="mt-6 text-[13px] faint leading-relaxed space-y-2">
        <h3 className="font-semibold muted">{zh ? '遇到问题' : 'Trouble?'}</h3>
        <p>{zh ? '· 登录要等 1~3 分钟：它要先启动一个小虚拟机。打开 Windows 功能里的「Windows 虚拟机监控程序平台」并重启，会快很多。'
          : '· Sign-in takes 1–3 minutes because a small VM boots first. Turning on “Windows Hypervisor Platform” in Windows features (then restarting) makes it much faster.'}</p>
        <p>{zh ? '· 杀毒软件（如火绒）拦截 qemu-system-x86_64.exe 时，请允许它。'
          : '· If antivirus blocks qemu-system-x86_64.exe, allow it.'}</p>
        <p>{zh ? '· 提示地区不一致：登录的账号地区要和歌曲上架的地区一致。'
          : '· Region errors: the signed-in account’s storefront must match where the track is available.'}</p>
        <p>{zh ? '· 不想登录：首页可以改用 cookies.txt，只能下载 AAC。'
          : '· Rather not sign in: use cookies.txt on the home page (AAC only).'}</p>
      </section>

      <details className="mt-6 text-[13px] faint">
        <summary className="cursor-pointer muted">{zh ? '高级：用自己部署的解密服务' : 'Advanced: use your own decryption service'}</summary>
        <div className="mt-3 leading-relaxed space-y-2">
          <p>{zh ? <>如果你已经在 Linux / WSL2 / Docker 里跑了 <Ext href={LINKS.wrapper}>wrapper</Ext>（lite，端口 12340）或 <Ext href={LINKS.manager}>wrapper-manager</Ext>，到 <Link className="text-[var(--accent)] hover:underline" href="/settings#lossless">设置 → 无损与全景声</Link> 填它的地址即可。经典 wrapper 用 <Code>-H 0.0.0.0 -D 10020 -M 20020</Code> 启动。</>
            : <>If you already run <Ext href={LINKS.wrapper}>wrapper</Ext> (lite, port 12340) or <Ext href={LINKS.manager}>wrapper-manager</Ext> on Linux / WSL2 / Docker, enter its address under <Link className="text-[var(--accent)] hover:underline" href="/settings#lossless">Settings → Lossless & Atmos</Link>. Start the classic wrapper with <Code>-H 0.0.0.0 -D 10020 -M 20020</Code>.</>}</p>
          <p>{zh ? <>Honeycrisp 自带的解密服务和 <Ext href={LINKS.amd}>AppleMusicDecrypt</Ext> 的 Windows 包用的是同一个官方 wrapper-lite。</>
            : <>The bundled service is the same official wrapper-lite that the <Ext href={LINKS.amd}>AppleMusicDecrypt</Ext> Windows package uses.</>}</p>
        </div>
      </details>
    </div>
  );
}
