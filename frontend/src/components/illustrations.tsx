"use client";
/** Hand-made SVG illustrations. Colours come from theme tokens (accent, surface, border), so every picture
 * follows dark/light mode and the user's accent colour. No external images. */
import * as React from "react";
import { cn } from "@/lib/utils";

export type ArtName = "empty" | "summit" | "connect" | "growth" | "sunrise" | "lost";

function useIds(n: number) {
  const base = React.useId().replace(/:/g, "");
  return Array.from({ length: n }, (_, i) => `${base}-${i}`);
}

const A = "var(--accent)";
const S = "var(--surface)";
const B = "var(--border-strong)";

function Empty() {
  const [g, h] = useIds(2);
  return (
    <>
      <defs>
        <radialGradient id={g} cx="50%" cy="45%" r="55%"><stop offset="0" stopColor={A} stopOpacity=".28" /><stop offset="1" stopColor={A} stopOpacity="0" /></radialGradient>
        <linearGradient id={h} x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor={A} stopOpacity=".9" /><stop offset="1" stopColor={A} stopOpacity=".55" /></linearGradient>
      </defs>
      <ellipse cx="120" cy="80" rx="110" ry="72" fill={`url(#${g})`} />
      <rect x="62" y="40" width="96" height="78" rx="14" fill={S} stroke={B} />
      <rect x="74" y="54" width="44" height="7" rx="3.5" fill={A} opacity=".8" />
      <rect x="74" y="68" width="70" height="5" rx="2.5" fill={B} />
      <rect x="74" y="79" width="58" height="5" rx="2.5" fill={B} />
      <rect x="74" y="90" width="64" height="5" rx="2.5" fill={B} opacity=".7" />
      <rect x="138" y="26" width="52" height="40" rx="11" fill={`url(#${h})`} transform="rotate(10 164 46)" />
      <circle cx="44" cy="44" r="5" fill={A} opacity=".5" /><circle cx="198" cy="112" r="4" fill={A} opacity=".4" />
      <path d="M38 112l4 8 8 4-8 4-4 8-4-8-8-4 8-4z" fill={A} opacity=".55" />
    </>
  );
}

function Summit() {
  const [sky, m1, m2, sun] = useIds(4);
  return (
    <>
      <defs>
        <linearGradient id={sky} x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor={A} stopOpacity=".35" /><stop offset="1" stopColor={A} stopOpacity="0" /></linearGradient>
        <linearGradient id={m1} x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor={A} /><stop offset="1" stopColor={A} stopOpacity=".35" /></linearGradient>
        <linearGradient id={m2} x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor={A} stopOpacity=".55" /><stop offset="1" stopColor={A} stopOpacity=".12" /></linearGradient>
        <radialGradient id={sun}><stop offset="0" stopColor="#fff" stopOpacity=".95" /><stop offset=".5" stopColor={A} stopOpacity=".6" /><stop offset="1" stopColor={A} stopOpacity="0" /></radialGradient>
      </defs>
      <rect width="240" height="160" fill={`url(#${sky})`} rx="18" />
      <circle cx="176" cy="44" r="30" fill={`url(#${sun})`} />
      <path d="M0 132 L52 78 L84 104 L128 50 L170 96 L198 76 L240 118 V160 H0Z" fill={`url(#${m2})`} />
      <path d="M0 160 L60 100 L92 124 L136 70 L190 130 L214 116 L240 136 V160Z" fill={`url(#${m1})`} />
      <path d="M136 70 L128 84 L136 80 L144 86Z" fill="#fff" opacity=".85" />
      <path d="M136 70 V48" stroke="#fff" strokeWidth="2" strokeLinecap="round" />
      <path d="M136 48 L154 54 L136 60Z" fill="#fff" />
      <path d="M44 132 C70 120 84 140 112 128 S158 118 172 136" stroke="#fff" strokeOpacity=".5" strokeWidth="2" strokeDasharray="3 6" fill="none" />
      {[[30, 30], [60, 18], [96, 34], [210, 24]].map(([x, y]) => <circle key={x} cx={x} cy={y} r="1.6" fill="#fff" opacity=".7" />)}
    </>
  );
}

function Connect() {
  const [g] = useIds(1);
  const nodes: [number, number, number][] = [[40, 40, 14], [200, 36, 12], [36, 124, 12], [204, 122, 14], [120, 18, 9], [120, 146, 9]];
  return (
    <>
      <defs><radialGradient id={g}><stop offset="0" stopColor={A} stopOpacity=".45" /><stop offset="1" stopColor={A} stopOpacity="0" /></radialGradient></defs>
      <circle cx="120" cy="80" r="76" fill={`url(#${g})`} />
      {nodes.map(([x, y]) => <path key={`${x}${y}`} d={`M120 80 L${x} ${y}`} stroke={A} strokeOpacity=".45" strokeWidth="1.5" strokeDasharray="4 4" />)}
      {nodes.map(([x, y, r]) => <g key={`n${x}${y}`}><circle cx={x} cy={y} r={r} fill={S} stroke={B} /><circle cx={x} cy={y} r={r / 2.6} fill={A} opacity=".75" /></g>)}
      <rect x="94" y="54" width="52" height="52" rx="16" fill={A} />
      <path d="M110 80h20M120 70v20" stroke="#fff" strokeWidth="5" strokeLinecap="round" />
    </>
  );
}

function Growth() {
  const [g, l] = useIds(2);
  const bars = [34, 52, 44, 70, 62, 92];
  return (
    <>
      <defs>
        <linearGradient id={g} x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor={A} /><stop offset="1" stopColor={A} stopOpacity=".25" /></linearGradient>
        <linearGradient id={l} x1="0" y1="0" x2="1" y2="0"><stop offset="0" stopColor={A} stopOpacity=".2" /><stop offset="1" stopColor={A} /></linearGradient>
      </defs>
      <rect x="20" y="16" width="200" height="128" rx="16" fill={S} stroke={B} />
      {bars.map((h, i) => <rect key={i} x={40 + i * 29} y={128 - h} width="17" height={h} rx="5" fill={`url(#${g})`} opacity={0.45 + i * 0.1} />)}
      <path d="M48 96 L77 80 L106 86 L135 60 L164 66 L193 34" stroke={`url(#${l})`} strokeWidth="3" fill="none" strokeLinecap="round" strokeLinejoin="round" />
      <circle cx="193" cy="34" r="6" fill={A} stroke={S} strokeWidth="3" />
    </>
  );
}

function Sunrise() {
  const [g, s] = useIds(2);
  return (
    <>
      <defs>
        <radialGradient id={g} cx="50%" cy="100%" r="80%"><stop offset="0" stopColor={A} stopOpacity=".55" /><stop offset="1" stopColor={A} stopOpacity="0" /></radialGradient>
        <linearGradient id={s} x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor="#fff" stopOpacity=".95" /><stop offset="1" stopColor={A} /></linearGradient>
      </defs>
      <rect width="240" height="160" rx="18" fill={`url(#${g})`} />
      {[0, 1, 2, 3, 4, 5, 6].map((i) => { const a = Math.PI * (0.1 + i * 0.133); return <path key={i} d={`M${120 + Math.cos(a) * 50} ${118 - Math.sin(a) * 50} L${120 + Math.cos(a) * 66} ${118 - Math.sin(a) * 66}`} stroke={A} strokeWidth="3" strokeLinecap="round" opacity=".6" />; })}
      <path d="M80 118 a40 40 0 0 1 80 0Z" fill={`url(#${s})`} />
      <rect x="20" y="118" width="200" height="3" rx="1.5" fill={A} opacity=".5" />
      <rect x="60" y="130" width="120" height="3" rx="1.5" fill={A} opacity=".25" />
    </>
  );
}

function Lost() {
  return (
    <>
      <Empty />
      <text x="120" y="96" textAnchor="middle" fontSize="30" fontWeight="700" fill={A} opacity=".9">404</text>
    </>
  );
}

const ART: Record<ArtName, () => React.ReactElement> = { empty: Empty, summit: Summit, connect: Connect, growth: Growth, sunrise: Sunrise, lost: Lost };

export function Illustration({ name, className, title }: { name: ArtName; className?: string; title?: string }) {
  const Art = ART[name];
  return (
    <svg viewBox="0 0 240 160" className={cn("h-auto w-full select-none", className)} role={title ? "img" : "presentation"} aria-label={title} aria-hidden={title ? undefined : true}
>
      <Art />
    </svg>
  );
}
