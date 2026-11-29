"use client";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { BookOpen, CornerDownLeft, ListChecks, Sparkles, StickyNote, TrendingDown, TrendingUp } from "lucide-react";
import * as React from "react";
import { Button, Card, useToast } from "@/components/ui";
import { post } from "@/lib/api";
import { cn } from "@/lib/utils";

export type QuickResult = {
  kind: "task" | "expense" | "income" | "book" | "note"; title: string; summary: string; created: boolean; id?: string;
  due_at?: string | null; has_time?: boolean; amount?: string; currency?: string | null; category?: string;
};

export const QUICK_META: Record<QuickResult["kind"], { label: string; icon: React.ElementType; tone: string }> = {
  task: { label: "Задача", icon: ListChecks, tone: "text-accent" },
  expense: { label: "Расход", icon: TrendingDown, tone: "text-danger" },
  income: { label: "Доход", icon: TrendingUp, tone: "text-success" },
  book: { label: "Книга", icon: BookOpen, tone: "text-warning" },
  note: { label: "Заметка", icon: StickyNote, tone: "text-muted" },
};
const INVALIDATE: Record<QuickResult["kind"], string[]> = {
  task: ["tasks", "reminders", "calendar"], expense: ["finance"], income: ["finance"], book: ["books"], note: ["notes"],
};
export const QUICK_EXAMPLES = ["завтра в 15 позвонить врачу", "кофе 1500", "книга Атомные привычки", "зарплата 300000", "заметка идея для поста"];

/** Debounced preview of what a phrase will become. */
export function useQuickPreview(text: string) {
  const [term, setTerm] = React.useState("");
  React.useEffect(() => { const id = setTimeout(() => setTerm(text.trim()), 250); return () => clearTimeout(id); }, [text]);
  return useQuery({
    queryKey: ["quick-preview", term], enabled: term.length >= 2, staleTime: 60_000,
    queryFn: () => post<QuickResult>("/quick-add", { text: term, preview: true }),
  });
}

export function useQuickCommit() {
  const qc = useQueryClient();
  const toast = useToast();
  const [busy, setBusy] = React.useState(false);
  const commit = async (text: string): Promise<QuickResult | null> => {
    setBusy(true);
    try {
      const r = await post<QuickResult>("/quick-add", { text });
      for (const k of [...INVALIDATE[r.kind], "dashboard", "gamification", "search"]) qc.invalidateQueries({ queryKey: [k] });
      toast(r.summary);
      return r;
    } catch (e) {
      toast((e as Error).message, "error");
      return null;
    } finally { setBusy(false); }
  };
  return { commit, busy };
}

/** One input for everything: type a phrase, the right record is created. */
export function SmartAdd({ className, compact }: { className?: string; compact?: boolean }) {
  const [text, setText] = React.useState("");
  const input = React.useRef<HTMLInputElement>(null);
  const preview = useQuickPreview(text);
  const { commit, busy } = useQuickCommit();
  const p = text.trim().length >= 2 ? preview.data : undefined;
  const meta = p ? QUICK_META[p.kind] : null;
  const submit = async () => { const t = text.trim(); if (!t || busy) return; if (await commit(t)) setText(""); };
  return (
    <Card className={cn("p-3", className)}>
      <form className="flex items-center gap-2" onSubmit={(e) => { e.preventDefault(); submit(); }}>
        <Sparkles className="size-4 shrink-0 text-accent" />
        <input ref={input} value={text} onChange={(e) => setText(e.target.value)} aria-label="Быстро добавить"
          placeholder={compact ? "Быстро добавить…" : "Пишите как обычно: «завтра в 15 позвонить врачу», «кофе 1500», «книга Дюна»"}
          className="h-9 min-w-0 flex-1 bg-transparent text-sm outline-none placeholder:text-faint" />
        <Button size="sm" type="submit" loading={busy} disabled={!text.trim()}><CornerDownLeft />Добавить</Button>
      </form>
      {p && meta && (
        <div className="mt-2 flex items-center gap-2 border-t border-border pt-2 text-xs text-muted">
          <meta.icon className={cn("size-3.5", meta.tone)} />
          <span className="truncate">{p.summary}</span>
        </div>
      )}
      {!text && !compact && (
        <div className="mt-2 flex flex-wrap gap-1.5">{QUICK_EXAMPLES.map((ex) => (
          <button key={ex} type="button" onClick={() => { setText(ex); input.current?.focus(); }} className="rounded-full bg-surface-2 px-2.5 py-1 text-[11px] text-muted hover:text-text">{ex}</button>))}
        </div>
      )}
    </Card>
  );
}
