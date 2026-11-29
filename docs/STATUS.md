# STATUS.md — acceptance criteria and known limitations

Verified on 2026-11-22 in a Linux workspace with PostgreSQL 16.15, Redis, Python 3.13, Node 22, Google Chrome.

## Test results (actually executed)
| Suite | Result |
|---|---|
| Backend pytest (real PostgreSQL, schema built by Alembic) | **42 passed** |
| Alembic `upgrade` → `downgrade base` → `upgrade` round trip, `alembic check` | OK, models in sync |
| Ruff (pyflakes + syntax) | clean |
| Frontend TypeScript strict | clean |
| Vitest | **8 passed** |
| `next build` (production) | OK, 42 routes |
| Playwright E2E in Chrome against the running stack (API + scheduler + Next) | **12 passed**, all 30 sections open with no runtime/console errors or 5xx |

## Acceptance criteria (section 36)
| Criterion | Status |
|---|---|
| User can register / log in | ✅ tests + E2E |
| Data stored in PostgreSQL | ✅ |
| User sees only own data | ✅ `test_isolation.py` |
| Main CRUD works | ✅ |
| Goals linked to milestones and tasks | ✅ |
| Habits keep history | ✅ |
| Calendar shows real events | ✅ (incl. recurring, DST) |
| Reminders scheduled and delivered | ✅ in-app + browser channel verified; email / Web Push implemented, need SMTP / VAPID keys to deliver |
| Learning Center saves progress | ✅ |
| Flashcards support repetition | ✅ SM-2 |
| Books track reading progress | ✅ |
| Journal saves entries | ✅ |
| Focus timer saves sessions | ✅ (server-side state + heartbeat autosave) |
| Finance saves transactions | ✅ |
| Analytics computes real metrics | ✅ documented formulas, `null` when no data |
| XP not awarded twice | ✅ |
| AI uses allowed context | ✅ verified with a test provider; real LLM calls need an API key |
| Settings persist | ✅ |
| Responsive UI | ✅ checked at 390 px and 1440 px |
| PWA works in supported browsers | ⚠️ manifest, icons, service worker, install prompt, offline page and offline write queue are implemented and build; the service worker and install flow were **not** exercised by automated tests |
| Main tests pass | ✅ |
| Documentation created | ✅ |
| App starts by the instructions | ✅ local (non-Docker) instructions verified. ⚠️ `docker compose config` validated, but images could not be built here because Docker Hub is blocked in this workspace — run `docker compose up --build` once on your machine |

## Known limitations (honest list)
- **External integrations need your keys**: SMTP, Web Push (VAPID), AI provider, Google OAuth/Calendar. Without keys they show a clear "not configured" state; they were not tested against the real services. Check that `ANTHROPIC_MODEL` matches a model available to your account.
- **Calendars:** two-way sync with Google Calendar and Apple iCloud / any CalDAV server (see `docs/INTEGRATIONS.md`). Verified with tests against in-memory fakes and live against a Radicale CalDAV server (2026-11-28); not yet against real Google / iCloud accounts. Google *login* (OAuth sign-in) is not implemented.
- **Notes import:** Google Keep (Takeout) and Apple Notes (export script / Markdown). The export script was syntax-checked but not run against a real Notes library.
- **Offline**: private data is deliberately not cached, so pages need the network to read data; writes made offline are queued and replayed (server wins on conflict). Not covered by automated tests.
- **Translations**: Kazakh and English cover navigation, common UI, auth and dashboard labels; many inner-page strings are Russian only (they fall back to ru).
- **Notes editor** is Markdown with live preview (not a WYSIWYG rich-text editor).
- **Drag and drop**: Kanban columns and calendar (non-recurring events). Dashboard widgets are reordered with up/down buttons, not dragging.
- **Social**: friends, requests, blocking, groups, group challenges with leaderboard, shared goals, public achievements. Not implemented: shared learning plans and dedicated "team habits" (use group challenges with the `habit_checks` metric).
- **Currencies**: per-transaction currency and a main currency; no exchange-rate conversion (other currencies are reported separately).
- **Health**: tracking only, no medical advice or diagnoses by design.
- No full accessibility audit or load testing was performed.


## Update 2026-11-28: redesign and unified system

Verified locally (Docker, PostgreSQL 16, Chrome): backend 63 tests, frontend 8 unit tests, 15 Playwright e2e
(main flows + projects, notes from template with checklist, quests, command menu, all 38 routes without runtime
errors), production build, Render single-container image (API, worker, beat, web).

Done: new design system (dark default, accent recolourable from the shop), new navigation with mobile tab bar,
⌘K command menu with global search and quick create, dashboard (today focus, day/level/streak rings, quests,
continue section), projects with Kanban, goals as mission hub, notes with templates / pinning / clickable
checklists / split view, calendar done-marks and category colours, habit calendar grid, rewards page (quests,
streaks with restore, shop, achievements, XP history), progress page with weekly report, integrations page with
honest statuses, sectioned settings with real switches (incl. daily/weekly review reminders).

Connectors: Google Tasks, Google Drive, Todoist, Microsoft To Do + Outlook, Notion, Strava, GitHub and a Telegram bot are implemented (tested with mocked APIs; each needs its OAuth app registered by the admin).
Google Calendar was tested with mocked Google API responses only (needs OAuth credentials to test live).
New screens are in Russian; Kazakh/English cover navigation and common UI only. Drag-and-drop in the calendar
moves events by hour slots (no resize). Recurring tasks are not shown as calendar occurrences.


## Update 2026-11-29: automation and AI reliability

- **AI errors fixed.** Causes found live: Gemini returns 503 "high demand" on `gemini-flash-latest` most of the time,
  the single fallback was often overloaded too, one fallback id (`gemini-2.5-flash-lite`) is retired for new keys, and
  the Next.js proxy cut any request longer than 30 s. Now: a chain of models
  (`GEMINI_MODEL` → 2.5-flash → flash-lite-latest → 3.5-flash-lite → 3.1-flash-lite) within a 90 s budget, proxy timeout
  120 s, empty history turns skipped, friendly Russian errors, "Повторить" button that keeps the typed question.
- **Smart quick add** (`POST /api/v1/quick-add`, dashboard input, ⌘K, Telegram bot): one phrase → task with date/time
  and reminder, expense/income with guessed category, book, or note. Rule based, works without AI.
- **Books**: search by title/author/ISBN (Google Books → Open Library → AI suggestion), one click fills author, pages,
  cover, description. Open Library covers are served via archive.org, which is sometimes very slow — an icon is shown
  until the cover loads.
- **Automatic habits** (`habits.auto_source`, migration 0005): checked from reading, workouts/Strava, focus, learning,
  flashcards, journal, GitHub, sleep/water/walking. A manual check-in always wins.
- **Overdue date-only tasks move to today** (setting "Переносить невыполненные задачи на сегодня", on by default);
  tasks with a time are left alone.

Verified: backend 81 tests (9 new), alembic check, frontend typecheck + unit tests, Docker build, and in Chrome against
the local stack: quick add task/expense, book search and add, auto habit from a reading session, AI chat answering after
the primary model timed out.
