# 0002. Keep React + Vite (not Next.js)
- Status: Accepted
- Date: 2026-12-08

## Context
The existing SPA (`frontend/`, React 18.3.1 + Vite 6.0.11 + TypeScript 5.7.2 + Tailwind 3.4.17) is
served by FastAPI (`api/main.py:1088`) from the same image (`infra/Dockerfile`). It already
implements login/OTP, the ticket form, the live timeline, history, admin and account screens.
V2_DESIGN.md §5 keeps it and adds shadcn/ui.

## Decision
Keep React + Vite as a client-rendered SPA talking to FastAPI. Add shadcn/ui primitives, Vitest +
Testing Library for unit tests and Playwright for e2e (planned). Add a small client router once the
screen count grows (USER_WORKFLOWS.md lists the new screens).

## Consequences
- No server-side rendering. SEO doesn't matter for an authenticated app; the public demo page stays a static route.
- One deployable for API + SPA stays possible; Helm can split them later.

## Alternatives considered
- **Next.js App Router.** Rejected: it means a rewrite of working screens and a second server runtime (Node) next to FastAPI, for no product gain.
- **Remix / SvelteKit.** Rejected for the same reason.

## Follow-up tasks
P1 frontend tasks (Vitest setup, approval card, incident view, audit viewer, Playwright).
