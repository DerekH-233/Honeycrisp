/** Honeycrisp 图标：浅底圆角方块 + 珊瑚渐变苹果（右侧咬痕、左侧叶子）+ 中间下载箭头。和 icon.ico 同一张图。 */
export default function Logo({ className = 'w-8 h-8' }: { className?: string }) {
  return (
    <svg viewBox="0 0 150 150" className={className} aria-hidden="true">
      <defs>
        <linearGradient id="hc-logo-g" gradientUnits="userSpaceOnUse" x1="0" y1="0" x2="150" y2="150">
          <stop offset="0" stopColor="#ef7480" />
          <stop offset="1" stopColor="#f39b86" />
        </linearGradient>
      </defs>
      <rect x="1" y="1" width="148" height="148" rx="34" fill="#fffdfa" stroke="#ebe5db" strokeWidth="3" />
      <path d="M75 52 Q74 40 69 34" fill="none" stroke="#de5f6e" strokeWidth="7" strokeLinecap="round" />
      <ellipse cx="59" cy="37" rx="12" ry="6" fill="#8fbe7e" transform="rotate(30 59 37)" />
      <path
        d="M75 52 C63 44 33 46 33 76 C33 104 53 126 65 124 C70 123 72 121 75 121 C78 121 80 123 85 124 C97 126 117 104 117 76 C117 46 87 44 75 52 Z"
        fill="url(#hc-logo-g)"
      />
      <circle cx="120" cy="80" r="14" fill="#fffdfa" />
      <line x1="75" y1="68" x2="75" y2="100" stroke="#fffdfa" strokeWidth="10" strokeLinecap="round" />
      <polyline points="63,90 75,102 87,90" fill="none" stroke="#fffdfa" strokeWidth="10"
        strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}
