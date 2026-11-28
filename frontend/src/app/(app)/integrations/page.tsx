"use client";
import { Bell, CalendarDays, CheckCircle2, CheckSquare, Dumbbell, ExternalLink, FileText, GitBranch, HardDrive, Plug, RefreshCw, Send, StickyNote, Unplug } from "lucide-react";
import { useSearchParams } from "next/navigation";
import * as React from "react";
import { Illustration } from "@/components/illustrations";
import { CalendarIntegrations, NotesImport } from "@/components/integrations";
import { Badge, Button, Card, PageHeader, QueryState, Segmented, Skeleton, useToast } from "@/components/ui";
import { useGet } from "@/hooks/use-api";
import { del, get, post } from "@/lib/api";
import { cn, fmtDate } from "@/lib/utils";

type Entry = {
  id: string; name: string; category: string; status: "available" | "import"; description: string;
  connected: boolean; configured: boolean; email?: string | null; last_sync_at?: string | null; last_error?: string | null;
  needs_reconnect?: boolean; stats?: Record<string, number> | null;
  github?: { login: string; year_total: number; last30: number; streak: number; days: [string, number][] } | null;
};

const LOGO: Record<string, { bg: string; fg: string; icon: React.ElementType }> = {
  google_calendar: { bg: "#e8f0fe", fg: "#1a73e8", icon: CalendarDays },
  apple_calendar: { bg: "#f1f1f4", fg: "#111318", icon: CalendarDays },
  google_tasks: { bg: "#e8f0fe", fg: "#1a73e8", icon: CheckSquare },
  google_drive: { bg: "#e6f4ea", fg: "#188038", icon: HardDrive },
  telegram: { bg: "#e3f2fd", fg: "#229ed9", icon: Send },
  todoist: { bg: "#fdecea", fg: "#db4c3f", icon: CheckCircle2 },
  microsoft: { bg: "#e8f1fb", fg: "#0078d4", icon: CheckSquare },
  notion: { bg: "#f4f4f4", fg: "#111111", icon: FileText },
  strava: { bg: "#fff0e8", fg: "#fc4c02", icon: Dumbbell },
  github: { bg: "#eef0f3", fg: "#1f2328", icon: GitBranch },
  google_keep: { bg: "#fef7e0", fg: "#e5a400", icon: StickyNote },
  apple_notes: { bg: "#fff8db", fg: "#d4a017", icon: StickyNote },
};

const ENV: Record<string, string> = {
  google_calendar: "GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET", google_tasks: "GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET",
  google_drive: "GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET", telegram: "TELEGRAM_BOT_TOKEN, TELEGRAM_BOT_USERNAME",
  todoist: "TODOIST_CLIENT_ID, TODOIST_CLIENT_SECRET", microsoft: "MICROSOFT_CLIENT_ID, MICROSOFT_CLIENT_SECRET",
  notion: "NOTION_CLIENT_ID, NOTION_CLIENT_SECRET", strava: "STRAVA_CLIENT_ID, STRAVA_CLIENT_SECRET",
  github: "GITHUB_CLIENT_ID, GITHUB_CLIENT_SECRET",
};
const OAUTH = new Set(["todoist", "microsoft", "notion", "strava", "github"]);
const GROUPS = [
  { value: "all", label: "Все" }, { value: "connected", label: "Подключённые" },
  { value: "calendar", label: "Календари" }, { value: "tasks", label: "Задачи" }, { value: "notes", label: "Заметки" }, { value: "other", label: "Другое" },
] as const;
const KEY = ["integrations", "catalog"];

function Logo({ id }: { id: string }) {
  const l = LOGO[id] ?? { bg: "var(--surface-2)", fg: "var(--muted)", icon: Plug };
  const I = l.icon;
  return <span className="grid size-11 shrink-0 place-items-center rounded-2xl shadow-sm ring-1 ring-black/5" style={{ background: l.bg, color: l.fg }}><I className="size-5" /></span>;
}

function StatusBadge({ e }: { e: Entry }) {
  const cls = "whitespace-normal text-left leading-snug";
  if (e.status === "import") return <Badge tone="info" className={cls}>Импорт файлов</Badge>;
  if (e.connected) return <Badge tone="success" className={cls}>Подключено</Badge>;
  if (!e.configured) return <Badge tone="warning" className={cls}>Нужна настройка сервера</Badge>;
  if (e.needs_reconnect) return <Badge tone="warning" className={cls}>Нужно переподключить Google</Badge>;
  return <Badge className={cls}>Не подключено</Badge>;
}

function statsLine(e: Entry): string | null {
  const s = e.stats;
  if (e.github) return `${e.github.last30} вкладов за 30 дней · ${e.github.year_total} за год · серия ${e.github.streak} дн.`;
  if (!s) return null;
  const parts = [s.imported ? `новых: ${s.imported}` : "", s.updated ? `обновлено: ${s.updated}` : "", s.completed ? `выполнено: ${s.completed}` : "", s.events ? `событий: ${s.events}` : ""].filter(Boolean);
  return parts.length ? `Последняя синхронизация — ${parts.join(", ")}` : "Последняя синхронизация — без изменений";
}

function GithubBars({ days }: { days: [string, number][] }) {
  const max = Math.max(1, ...days.map((d) => d[1]));
  return (
    <div className="flex h-8 items-end gap-[2px]" aria-label="Вклад на GitHub за 30 дней">
      {days.map(([d, c]) => <div key={d} title={`${d}: ${c}`} className="w-full rounded-sm bg-accent" style={{ height: `${Math.max(8, (c / max) * 100)}%`, opacity: c ? 0.35 + (c / max) * 0.65 : 0.12 }} />)}
    </div>
  );
}

function ConnectorCard({ e, onScroll }: { e: Entry; onScroll: (id: string) => void }) {
  const toast = useToast();
  const [busy, setBusy] = React.useState(false);
  const refresh = useGet<Entry[]>(KEY, "/integrations/catalog", { enabled: false });
  const run = async (fn: () => Promise<unknown>, ok?: string) => {
    setBusy(true);
    try { await fn(); if (ok) toast(ok); await refresh.refetch(); } catch (err) { toast((err as Error).message, "error"); } finally { setBusy(false); }
  };
  const connect = () => run(async () => {
    if (e.id === "telegram") {
      const r = await post<{ url: string }>("/integrations/telegram/connect");
      window.open(r.url, "_blank", "noopener");
      toast("Нажмите «Start» в Telegram — статус обновится сам");
      for (let i = 0; i < 40; i++) {
        await new Promise((res) => setTimeout(res, 3000));
        const list = (await refresh.refetch()).data;
        if (list?.find((x) => x.id === "telegram")?.connected) { toast("Telegram подключён", "success"); return; }
      }
      return;
    }
    const path = OAUTH.has(e.id) ? `/integrations/oauth/${e.id}/connect` : "/integrations/google/connect";
    const r = await get<{ url: string }>(path);
    location.href = r.url;
  });
  const sync = () => run(async () => {
    const path = e.id === "google_tasks" ? "/integrations/google/tasks/sync" : `/integrations/oauth/${e.id}/sync`;
    await post(path);
  }, "Синхронизировано");
  const disconnect = () => {
    if (!confirm(`Отключить ${e.name}? Уже импортированные данные останутся.`)) return;
    run(() => del(e.id === "telegram" ? "/integrations/telegram" : `/integrations/oauth/${e.id}`), "Отключено");
  };
  const isGoogleChild = e.id === "google_tasks" || e.id === "google_drive";
  const isCalendar = e.id === "google_calendar" || e.id === "apple_calendar";
  const line = statsLine(e);

  return (
    <Card className={cn("flex flex-col gap-3 p-4 transition-shadow", e.connected && "ring-1 ring-success/30")}>
      <div className="flex items-start gap-3">
        <Logo id={e.id} />
        <div className="min-w-0 flex-1">
          <div className="font-medium leading-tight">{e.name}</div>
          <div className="mt-1"><StatusBadge e={e} /></div>
        </div>
      </div>
      <p className="text-xs leading-relaxed text-muted">{e.description}</p>
      {e.connected && (e.email || e.last_sync_at) && (
        <p className="text-[11px] text-faint">{e.email}{e.email && e.last_sync_at ? " · " : ""}{e.last_sync_at ? `синхр. ${fmtDate(e.last_sync_at, "ru", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}` : ""}</p>
      )}
      {e.github?.days?.length ? <GithubBars days={e.github.days} /> : null}
      {e.connected && line && <p className="text-[11px] text-muted">{line}</p>}
      {e.last_error && <p className="rounded-lg bg-danger/10 px-2 py-1.5 text-[11px] text-danger">{e.last_error}</p>}
      {!e.configured && e.status !== "import" && ENV[e.id] && (
        <p className="rounded-lg bg-surface-2 px-2 py-1.5 text-[11px] leading-relaxed text-muted">Администратор задаёт на сервере: <code className="text-text">{ENV[e.id]}</code>. Инструкция — docs/INTEGRATIONS.md</p>
      )}
      <div className="mt-auto flex flex-wrap gap-2 pt-1">
        {e.status === "import" && <Button size="xs" variant="soft" onClick={() => onScroll("import-notes")}>Импортировать</Button>}
        {isCalendar && <Button size="xs" variant={e.connected ? "ghost" : "soft"} onClick={() => onScroll("integrations")}>{e.connected ? "Настроить" : "Подключить"}</Button>}
        {!isCalendar && e.status !== "import" && e.configured && !e.connected && (
          <Button size="xs" onClick={connect} disabled={busy}>{busy ? <RefreshCw className="animate-spin" /> : <Plug />}{e.needs_reconnect ? "Переподключить Google" : isGoogleChild ? "Подключить Google" : "Подключить"}</Button>
        )}
        {e.connected && (OAUTH.has(e.id) || e.id === "google_tasks") && <Button size="xs" variant="soft" onClick={sync} disabled={busy}><RefreshCw className={cn(busy && "animate-spin")} />Синхронизировать</Button>}
        {e.connected && e.id === "telegram" && <Button size="xs" variant="soft" disabled={busy} onClick={() => run(() => post("/integrations/telegram/test"), "Сообщение отправлено в Telegram")}><Bell />Тест</Button>}
        {e.connected && e.id === "google_drive" && <span className="text-[11px] text-muted">Кнопка «В Google Drive» — на странице заметки</span>}
        {e.connected && (OAUTH.has(e.id) || e.id === "telegram") && <Button size="xs" variant="ghost" onClick={disconnect} disabled={busy}><Unplug />Отключить</Button>}
        {e.connected && e.github && <a className="inline-flex items-center gap-1 text-[11px] text-muted hover:text-accent" href={`https://github.com/${e.github.login}`} target="_blank" rel="noreferrer">@{e.github.login}<ExternalLink className="size-3" /></a>}
      </div>
    </Card>
  );
}

export default function IntegrationsPage() {
  return <React.Suspense><Integrations /></React.Suspense>;
}

function Integrations() {
  const q = useGet<Entry[]>(KEY, "/integrations/catalog");
  const toast = useToast();
  const params = useSearchParams();
  const [group, setGroup] = React.useState<(typeof GROUPS)[number]["value"]>("all");
  React.useEffect(() => {
    for (const [k, v] of params.entries()) {
      if (v === "connected") toast("Сервис подключён", "success");
      else if (v === "denied") toast(`Подключение ${k} отменено`, "error");
    }
  }, [params, toast]);
  const go = (id: string) => document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" });
  return (
    <div className="max-w-6xl">
      <PageHeader icon={<Plug />} title="Интеграции" subtitle="Подключайте сервисы одной кнопкой. Статусы честные: ничего не имитируется." />
      <QueryState q={q} skeleton={<div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">{Array.from({ length: 6 }).map((_, i) => <Skeleton key={i} className="h-44" />)}</div>}>
        {(list) => {
          const connected = list.filter((e) => e.connected).length;
          const shown = list.filter((e) => group === "all" ? true : group === "connected" ? e.connected
            : group === "other" ? !["calendar", "tasks", "notes"].includes(e.category) : e.category === group);
          return (
            <div className="space-y-8">
              <Card className="relative overflow-hidden p-5 sm:p-6" style={{ backgroundImage: "radial-gradient(120% 140% at 100% 0%, var(--accent-soft), transparent 60%)" }}>
                <Illustration name="connect" className="pointer-events-none absolute -right-4 top-1/2 hidden w-56 -translate-y-1/2 md:block" />
                <div className="relative md:pr-56">
                  <div className="text-3xl font-semibold tabular-nums">{connected}<span className="text-lg text-muted"> / {list.length}</span></div>
                  <p className="mt-1 text-sm text-muted">сервисов подключено. Данные из них попадают в задачи, заметки, календарь и фитнес — и приносят XP.</p>
                  <p className="mt-3 text-xs text-faint">Ключи сервисов хранятся только на сервере, токены — в зашифрованном виде. Отключение не удаляет уже импортированные данные.</p>
                </div>
              </Card>
              <div className="overflow-x-auto pb-1"><Segmented size="sm" value={group} onChange={setGroup} options={GROUPS.map((g) => ({ ...g }))} /></div>
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                {shown.map((e) => <ConnectorCard key={e.id} e={e} onScroll={go} />)}
                {!shown.length && <p className="text-sm text-muted">В этой группе пока ничего не подключено.</p>}
              </div>
              <CalendarIntegrations />
              <NotesImport />
            </div>
          );
        }}
      </QueryState>
    </div>
  );
}
