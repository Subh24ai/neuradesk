# NeuraDesk — Deploy status (Cloud Run demo)

> P0-D1, checked 2026-12-08 08:46 UTC with read-only commands only (`curl` GETs, `gcloud run services describe`,
> `gcloud run revisions list`, `gcloud logging read`, `gcloud billing projects describe`). Nothing was deployed,
> updated or deleted. Secret **values** are never written here; env vars are listed by name, source and strength.
> The owner runs every deploy, update and delete command.

## 0. Decision (P0-D2)

**2026-12-08, owner: (b) take the demo down.** Billing on the GCP project **stays disabled**. The README no longer
links to the demo ("Live demo: offline while v2 is built; returns in Phase 2"). The owner deletes the services and
images with the checklist in §7. The next public deployment is the Phase 2 k3s sandbox (roadmap M2.6).

**`ENTERPRISE_API_SECRET` is compromised:** the deployed value equals the one published in `.env.example`. The Phase 2
deploy must use a new value from Secret Manager (Phase 2 gate in V2_ROADMAP.md; PROGRESS.md B26). The other secrets
the demo held (`API_SECRET_KEY`, `A2A_API_KEY`, `GROQ_API_KEY`) were only in Cloud Run env vars. Don't reuse them in
Phase 2 either; rotating the Groq key is cheap insurance.

## 1. Summary

| | |
|---|---|
| Public URL | `https://neuradesk-<project-number>.<region>.run.app` (removed from README in P0-D2) |
| State | **Down.** Every path returns a Google front-end error page |
| Root cause | **Billing is disabled on the GCP project** (`gcloud billing projects describe` → `billingEnabled: False`). Cloud Run rejects every request: 38 of the 44 WARNING+ log entries read "The request failed because billing is disabled for this project." First seen 2026-11-14 15:13 UTC, last at the time of this check |
| Service config | Healthy on paper: revision `neuradesk-00009-4q7` is `Ready=True` and serves 100 % of traffic |
| Deployed code | Image built 2026-06-02 (≈ commit `2094485`). It predates every Nov–Dec 2026 hardening commit (`dea69bf` … `1bcb516`), P0-M1 and P0-S1 |

### Endpoint check

`curl -sS -m 60 -o body -w "%{http_code} %{time_total}"`, one request each:

| Path | Status | Total time | Body |
|---|---|---|---|
| `/` | 500 | 0.381 s | Google "500 Server Error … try again in 30 seconds" |
| `/health` | 503 | 0.312 s | Google "503 … service you requested is not available yet" |
| `/health/deep` | 503 | 0.360 s | same |
| `/docs` | 503 | 0.308 s | same |
| `/.well-known/agent.json` | 503 | 0.329 s | same |

All responses arrive in under 0.4 s, from Google's front end. No request reached the container.

### Log excerpt (last 100 WARNING/ERROR, 44 found, 2026-05-30 → 2026-12-08)

| Count | Severity | Message | When |
|---|---|---|---|
| 38 | ERROR | The request failed because billing is disabled for this project. | 2026-11-14 → 2026-12-08, revision `neuradesk-00009-4q7` |
| 6 | ERROR | Ready condition False: "The user-provided container failed to start and listen on the port defined provided by the PORT=8000 environment variable" | 2026-05-30 (×4), 2026-06-02 (×2): earlier deploys only; later revisions became Ready |

## 2. What is deployed

| Item | Value |
|---|---|
| Services | `neuradesk` (app + SPA) and `neuradesk-enterprise` (mock enterprise API), region `us-central1` |
| Deploy method | `gcloud run deploy --source .` (image repo `cloud-run-source-deploy`; `cloudbuild.yaml` removed in `f8dcece`). Built the root `Dockerfile`, identical to `infra/Dockerfile` (the root copy was removed in P0-M2; `--source .` would now need `gcloud builds submit` with `-f infra/Dockerfile` and `--image`) |
| Image (`neuradesk`) | `us-central1-docker.pkg.dev/<project>/cloud-run-source-deploy/neuradesk@sha256:e6246e33…ae1f` |
| Image (`neuradesk-enterprise`) | `…/neuradesk-enterprise@sha256:792ec6c0…b3b` |
| Revisions | 9; `00006`–`00009` share the same image (env-only redeploys, 2026-06-02 → 06-05) |
| Resources | 2 vCPU, 2 GiB, `maxScale` 5, startup CPU boost, TCP startup probe, no liveness probe |
| Runtime identity | default compute service account (`***@developer.gserviceaccount.com`) |
| Entrypoint | `uvicorn api.main:app --host 0.0.0.0 --port 8000` (no migration step) |
| **Database** | **SQLite inside the container** (`DATABASE_URL` scheme `sqlite`). No Cloud SQL, no volume. The file is on the instance's in-memory filesystem: lost on every restart and scale-to-zero, and **each of up to 5 instances has its own database** |

### Env vars (`neuradesk`), names only

`GROQ_API_KEY`, `API_SECRET_KEY`, `ENTERPRISE_API_SECRET`, `ENTERPRISE_API_BASE_URL` (→ the `neuradesk-enterprise` service),
`APP_ENV=production`, `DATABASE_URL` (SQLite), `LANGCHAIN_TRACING_V2=false`, `ALLOWED_ORIGINS=*`, `A2A_API_KEY`.
`neuradesk-enterprise`: `ENTERPRISE_API_SECRET`, `APP_ENV=production`.

Not set: `NEURADESK_ENCRYPTION_KEY`, `SMTP_*`, `SUPPORT_EMAIL`, `ORG_CREATION_SECRET`, `TRUSTED_PROXY_HOPS`,
`RATE_LIMIT_STORAGE_URI`, `LANGCHAIN_API_KEY`.

### Secrets check

Checked by a script that reads the service JSON from `gcloud` and prints only source, length, a character-entropy
estimate and whether the value equals a documented default (`.env.example` or the test suite's values). No value was printed.

| Name | Source | Strength | Verdict |
|---|---|---|---|
| `API_SECRET_KEY` | plain env var | 64 chars, high entropy; not a documented default | **PLAIN-ENV** (strength OK) |
| `ENTERPRISE_API_SECRET` (both services) | plain env var | 20 chars; **equals the value published in `.env.example`** | **WEAK + PLAIN-ENV**: anyone who reads the public repo can call the public mock enterprise API |
| `A2A_API_KEY` | plain env var | 43 chars (`token_urlsafe(32)` shape); not a default | **PLAIN-ENV** (strength OK) |
| `GROQ_API_KEY` | plain env var | provider key format | **PLAIN-ENV** |
| `NEURADESK_ENCRYPTION_KEY` | — | — | **MISSING** (see §4) |
| `DATABASE_URL` | plain env var | SQLite, no credentials | n/a |

None come from Secret Manager. Whether a value is the same as in the owner's local `.env` was **not** checked:
Claude Code never reads `.env`. To check it yourself without printing anything:

```bash
python - <<'EOF'
import json, subprocess
from dotenv import dotenv_values
local = dotenv_values(".env")
svc = json.loads(subprocess.check_output(
    ["gcloud", "run", "services", "describe", "neuradesk", "--region", "us-central1", "--format=json"]))
env = {e["name"]: e.get("value") for e in svc["spec"]["template"]["spec"]["containers"][0].get("env", [])}
for k in ("API_SECRET_KEY", "ENTERPRISE_API_SECRET", "A2A_API_KEY", "GROQ_API_KEY"):
    same = bool(local.get(k)) and local.get(k) == env.get(k)
    print(f"{k}: {'SAME AS LOCAL .env' if same else 'differs (or unset locally)'}")
EOF
```

## 3. How the schema is created today (input for P0-M2)

Only by **`Base.metadata.create_all` in the app's startup** (`lifespan`, `api/main.py:234`). Each new instance gets an
empty SQLite file, and `create_all` builds the tables. The image never runs `scripts/migrate_db.py` or `alembic`.
Nothing survives an instance restart, so there is no existing data to migrate. **P0-M2 is not blocked by this deploy.**
If the demo is kept (option a), P0-M2 must add a migrate step before uvicorn (entrypoint script or a Cloud Run job).
If it is taken down (option b), P0-M2 only has to cover docker-compose and the Phase 2 Helm hook.

## 4. Would current main start there?

Main means main including P0-S1 (`c2f600b`, merged in `e2b7c24` right after this check).

| Check | Result |
|---|---|
| `API_SECRET_KEY` required in production (`api/auth.py:83`) | Set, so OK |
| P0-S1 startup check (`verify_encrypted_columns`) | Passes without `NEURADESK_ENCRYPTION_KEY` as long as no encrypted values are stored. With an empty SQLite per instance and no code that writes `org_configs` yet, that holds today. **Set the key anyway** before the first deploy of main: once an admin stores an SMTP or Slack secret, a missing key stops startup |
| Migrations | Not run (see §3). It still starts, because `create_all` builds the schema |
| It starts, but is it usable? | **No.** `APP_ENV=production` with no `SMTP_*` means sign-up and OTP return 503 by design (`api/auth.py:267`, `tests/test_product_readiness.py`), so no new visitor can sign in. Per-instance SQLite means a user created on one instance doesn't exist on another (`maxScale` 5) |
| Other config issues | `ALLOWED_ORIGINS=*` in production; `TRUSTED_PROXY_HOPS` unset, so rate limits key on Google's front-end IP and all visitors share one bucket (should be `1` on Cloud Run, `core/ratelimit.py`); `RATE_LIMIT_STORAGE_URI` is per-instance memory |
| Cold start | The FAISS index and sentence-transformers models are not in the image (`.gcloudignore` excludes `rag/faiss_index/`), so each cold start rebuilds them. That is a likely cause of the 2026-05-30 / 06-02 "failed to start and listen on PORT=8000" errors. **Not verified**: those revisions' logs weren't read |

Re-enabling billing alone would bring back the **June image**, with none of the later security fixes and the weak
enterprise secret, not current main.

## 5. Options (P0-D2)

### (a) Fix the demo on Cloud Run

Owner runs every step.
1. Re-enable billing on the project (Cloud Console → Billing). Before that, find out why it was disabled (budget
   cap, trial end, payment issue), because re-enabling it also restarts charges for anything else in the project.
2. Rotate and move secrets to Secret Manager: a new `ENTERPRISE_API_SECRET` (both services), new `API_SECRET_KEY`
   and `A2A_API_KEY`, `GROQ_API_KEY`, and a new `NEURADESK_ENCRYPTION_KEY`. Wire them with `--set-secrets`, and give the
   runtime service account `secretAccessor` on those secrets only. Better: a dedicated service account, not the default compute one.
3. Choose persistence: **Cloud SQL Postgres** (a fixed monthly cost, plus `migrate_db` before start), or SQLite with
   `maxScale=1` and accept that data resets (a fresh demo on every cold start).
4. Make sign-in work: configure SMTP for real, or add an explicit, rate-limited demo mode (code change, new task).
   Right now production without SMTP blocks every new user.
5. Set `TRUSTED_PROXY_HOPS=1`, `ALLOWED_ORIGINS=<service URL>`, and optionally a Redis `RATE_LIMIT_STORAGE_URI`.
6. Rebuild from current main (`gcloud run deploy --source .` for both services), then check that `/health/deep` returns OK and that one ticket resolves (P0-D2 done-when).

Effort: about 1–1.5 days, including the sign-in decision and the migrate step (overlaps P0-M2). Cost: Cloud Run scales
to zero; ongoing cost is Groq usage, any Cloud SQL instance, and Secret Manager versions. Check current GCP pricing
before deciding (INFRA.md: no prices are written in the docs). This all serves a platform that Phase 2 retires (M2.6: "Cloud Run retired").

### (b) Take the demo down (chosen)

The owner runs the checklist in §7. Repo changes (done in P0-D2): README "Live Demo" now reads "Live demo: offline while
v2 is built; returns in Phase 2" with a link to Quickstart; the v1.2 changelog row no longer says "live"; INFRA.md §1
says it was taken down. The Cloud Run URL and project number appear nowhere else in the repo (checked with `git grep`).
Effort: about 0.25 day. Cost: none.

## 6. Recommendation (accepted 2026-12-08)

**(b) Take it down.** It is down already, and fixing it means spending money and about a day on a platform Phase 2
replaces with k3s. Even with billing back, the current design can't work as a public demo: per-instance SQLite and
production without SMTP block sign-in. Re-enabling billing on its own would also bring back a June build with a public,
known `ENTERPRISE_API_SECRET`. Taking it down meets the Phase 0 gate ("no broken public link") at no cost, and
the Phase 2 sandbox (M2.6) gives a demo built for public use: rate limits, Postgres, secrets from Secret Manager.

## 7. Take-down checklist (owner runs)

Placeholders: `<project>` = GCP project ID, `<region>` = `us-central1`. Run the read-only `list` and `describe`
commands first, and delete only what they show belongs to NeuraDesk. Other apps in the same project may share the
Artifact Registry repository and the Cloud Build buckets.

**Cloud Run services**
- [ ] `gcloud run services list --project <project> --region <region>`. Expect `neuradesk` and `neuradesk-enterprise`.
- [ ] `gcloud run services delete neuradesk-enterprise --project <project> --region <region>` (the one with the public secret; do it first)
- [ ] `gcloud run services delete neuradesk --project <project> --region <region>`
- [ ] Check: the `list` above no longer shows them, and `curl -sS -o /dev/null -w "%{http_code}" https://neuradesk-<project-number>.<region>.run.app/` returns 404.

**Container images (Artifact Registry, repository `cloud-run-source-deploy`)**
- [ ] `gcloud artifacts packages list --repository cloud-run-source-deploy --location <region> --project <project>`
- [ ] `gcloud artifacts packages delete neuradesk --repository cloud-run-source-deploy --location <region> --project <project>` (every digest of that image)
- [ ] `gcloud artifacts packages delete neuradesk-enterprise --repository cloud-run-source-deploy --location <region> --project <project>`
- [ ] Only if the `packages list` showed nothing else: `gcloud artifacts repositories delete cloud-run-source-deploy --location <region> --project <project>`

**Legacy Container Registry (probably empty: deploys used Artifact Registry)**
- [ ] `gcloud container images list --repository gcr.io/<project>`. If NeuraDesk images are listed:
      `gcloud container images list-tags gcr.io/<project>/<image>`, then
      `gcloud container images delete gcr.io/<project>/<image>@<digest> --force-delete-tags` for each digest.

**Uploaded source from `--source` deploys (copies of the repo as it was when deployed; `.env` was excluded by `.gcloudignore`)**
- [ ] `gcloud storage ls gs://<project>_cloudbuild/source/` and `gcloud storage ls gs://run-sources-<project>-<region>/` (either may not exist)
- [ ] Delete the NeuraDesk tarballs listed there: `gcloud storage rm gs://<bucket>/<path>/<file>.tgz`. Delete a whole bucket only if nothing else uses it.

**If a delete fails because billing is disabled**

Some admin calls may be refused while billing is off (an error mentioning billing, or `FAILED_PRECONDITION`). Choose one:
1. **Leave it.** With billing off, nothing is served and nothing is charged, and the README no longer links to it.
   Retry the checklist the next time billing is on for any reason. Recommended if you don't plan to use the project.
2. **Re-enable billing for a few minutes, delete, disable again.** While billing is on, the June build and its public
   `ENTERPRISE_API_SECRET` are live again, so have the two `services delete` commands ready, run them right after
   re-enabling (enterprise first), then do the image steps and disable billing.
3. **Shut down the whole project** (`gcloud projects delete <project>`), only if nothing else lives in it. This removes
   everything, with a 30-day recovery window.

Record what was done (date, commands, results) in PROGRESS.md → Ops notes.
