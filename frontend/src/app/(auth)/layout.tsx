import { CalendarDays, Flame, Target, Trophy } from "lucide-react";
import { Suspense } from "react";
import { Illustration } from "@/components/illustrations";

const POINTS = [
  { icon: Target, text: "Цели, проекты и задачи — в одной системе" },
  { icon: Flame, text: "Привычки и серии, которые не хочется прерывать" },
  { icon: Trophy, text: "Уровни, квесты и награды за реальный прогресс" },
  { icon: CalendarDays, text: "Google и Apple календари, Telegram, Notion, Todoist" },
];

export default function AuthLayout({ children }: { children: React.ReactNode }) {
  return (
    <div className="grid min-h-screen lg:grid-cols-[1.05fr_1fr]">
      <aside className="relative hidden overflow-hidden border-r border-border bg-surface lg:flex lg:flex-col lg:justify-between lg:p-12">
        <div className="pointer-events-none absolute -left-24 -top-24 size-96 rounded-full bg-accent opacity-20 blur-3xl" />
        <div className="relative flex items-center gap-3">
          <div className="grid size-10 place-items-center rounded-xl bg-accent text-lg font-bold text-accent-fg">L</div>
          <span className="font-semibold tracking-wide">LIFE OS</span>
        </div>
        <div className="relative mx-auto w-full max-w-lg">
          <Illustration name="summit" className="drop-shadow-2xl" />
          <h2 className="mt-8 text-3xl font-semibold leading-tight tracking-tight">Стройте себя.<br /><span className="text-accent">Управляйте временем.</span></h2>
          <ul className="mt-6 space-y-3">
            {POINTS.map(({ icon: I, text }) => (
              <li key={text} className="flex items-center gap-3 text-sm text-muted">
                <span className="grid size-8 shrink-0 place-items-center rounded-lg bg-accent-softer text-accent"><I className="size-4" /></span>{text}
              </li>
            ))}
          </ul>
        </div>
        <p className="relative text-xs text-faint">Build yourself. Master your time. Design your future.</p>
      </aside>
      <main className="grid place-items-center px-4 py-10">
        <div className="w-full max-w-sm">
          <div className="mb-6 text-center lg:hidden">
            <Illustration name="summit" className="mx-auto mb-4 max-w-[220px]" />
            <h1 className="text-lg font-semibold tracking-wide">LIFE OS</h1>
            <p className="mt-1 text-xs text-muted">Build yourself. Master your time. Design your future.</p>
          </div>
          <Suspense>{children}</Suspense>
        </div>
      </main>
    </div>
  );
}
