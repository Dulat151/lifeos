import Link from "next/link";
import { Illustration } from "@/components/illustrations";

export default function NotFound() {
  return (
    <div className="grid min-h-screen place-items-center p-6 text-center">
      <div className="max-w-sm">
        <Illustration name="lost" className="mx-auto mb-6 max-w-[260px]" />
        <h1 className="mb-2 text-2xl font-semibold">Страница не найдена</h1>
        <p className="mb-5 text-sm text-muted">Возможно, она была удалена или адрес введён неверно.</p>
        <Link href="/dashboard" className="inline-flex h-9 items-center rounded-xl bg-accent px-4 text-sm font-medium text-accent-fg">На главную</Link>
      </div>
    </div>
  );
}
