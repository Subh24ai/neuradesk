# NeuraDesk v2 — Infrastructure

> 2026-12-08, Phase 0-A. Decision: **k3s on a single GCP VM** ([ADR-0008](adr/0008-k3s-on-gcp-vm.md)).
> Everything here is **(planned, Phase 2)** unless it cites a file. No prices are written: budget
> amounts are set by the owner in Terraform variables, and current GCP/vendor pricing must be checked when they're set.
> **The owner runs `terraform apply` and production deploys; Claude Code never does.**

## 1. Today

- Image: `infra/Dockerfile` (multi-stage: `node:20-alpine` builds the SPA, a `torch-cpu` stage installs CPU-only PyTorch pinned by `constraints/torch.txt` (shared with CI and the local install) from the PyTorch CPU index (P0-C9; no CUDA wheels; amd64 and arm64), `python:3.11-slim` runtime, non-root); the only Dockerfile (root copy removed in P0-M2). Still installs the `[dev]` extras (P0-C10). Both pip steps use a BuildKit cache mount (`--mount=type=cache,id=pip,target=/root/.cache/pip`): downloaded wheels stay on the build host between local builds and never enter an image layer. **CI builds won't share this cache**: each GitHub Actions runner starts empty and downloads every wheel (about 365 MB arm64 / 447 MB amd64, P0-C9 dry-run), unless a later CI task adds a registry or `actions/cache` BuildKit cache backend. Entrypoint `infra/docker-entrypoint.sh` runs `python -m scripts.migrate_db` and then the command, unless `MIGRATE_ON_START=false`. The app never creates tables and refuses to start unless the DB is at Alembic head (P0-M2).
- Local compose: one-shot `migrate` service → `backend` waits for `service_completed_successfully`.
- Local: `docker-compose.yml` (services `db` Postgres 16 `:13`, `backend` `:33`, `enterprise-api` `:57`, `frontend` `:74`).
- Cloud: Cloud Run services `neuradesk` + `neuradesk-enterprise` (URL in README), deployed by hand with `gcloud run deploy --source .` and `.gcloudignore`. **Taken down (P0-D2, 2026-12-08)**: down since 2026-11-14 because billing is disabled on the GCP project, which stays disabled; the owner deletes the services and images ([DEPLOY_STATUS.md](DEPLOY_STATUS.md) §7). No cloud deploy until Phase 2 (k3s). The old `ENTERPRISE_API_SECRET` is compromised and must not be reused.

## 2. Target topology

```mermaid
flowchart TB
  user([Users / visitors]) -->|HTTPS| DNS[Cloud DNS<br/>+ managed cert via cert-manager]
  DNS --> IP[Static external IP]
  subgraph GCP["GCP project (one region)"]
    subgraph VPC["VPC nd-vpc"]
      FW[Firewall: 443/80 from internet,<br/>22 only via IAP]
      subgraph VM["Compute Engine VM nd-k3s-1<br/>(machine type = Terraform var)"]
        subgraph K3S[k3s]
          TR[Traefik ingress]
          subgraph NSP[neuradesk-prod]
            API1[api] --- WK1[worker] --- MCP1[mcp servers]
            PG1[(postgres+pgvector<br/>PVC)] --- RD1[(redis)]
          end
          subgraph NSS[neuradesk-staging]
            API2[api] --- WK2[worker]
          end
          subgraph NSB[sandbox]
            APP[demo app + chaos endpoints]
          end
          subgraph MON[monitoring]
            PROM[Prometheus] --- AM[Alertmanager] --- GRAF[Grafana] --- LOKI[Loki] --- TEMPO[Tempo]
          end
          ESO[External Secrets Operator]
        end
      end
    end
    AR[Artifact Registry]
    SM[Secret Manager]
    GCS[(GCS buckets:<br/>uploads, backups, audit-anchor)]
    BUD[Billing budget + alerts]
  end
  ESO --> SM
  K3S -->|pull| AR
  PG1 -->|nightly dump| GCS
  AM -->|webhook| API1
  ext1[(ServiceNow PDI)]
  ext2[(Neo4j Aura)]
  ext3[(Groq / Anthropic via LiteLLM)]
  ext4[(LangSmith)]
  WK1 --> ext1 & ext2 & ext3 & ext4
```

Postgres runs in-cluster on a PVC with nightly dumps to GCS. That's the cheapest option, and it has the
single-node risk accepted in ADR-0008. Cloud SQL is the documented upgrade if uptime matters more than cost.

## 3. GCP resources

| Resource | Purpose | Terraform module |
|---|---|---|
| Project services (compute, secretmanager, artifactregistry, iap, dns, logging, monitoring, billingbudgets) | Enable APIs | `project` |
| VPC, subnet, firewall rules, Cloud NAT (if VM has no public egress IP) | Network | `network` |
| Static external IP, Cloud DNS zone + records | Ingress | `dns` |
| Compute Engine VM (+ boot disk, data disk for PVCs, snapshot schedule) | k3s node | `vm_k3s` |
| Service accounts: `nd-vm` (pull images, read secrets), `nd-ci` (push images, Workload Identity Federation for GitHub) | Least privilege | `iam` |
| Artifact Registry (Docker) | Images | `artifact_registry` |
| Secret Manager secrets (values added by owner, never in Terraform state as plaintext) | Secrets | `secrets` |
| GCS buckets: `uploads` (lifecycle = retention), `backups`, `audit-anchor` (retention lock) | Storage | `storage` |
| Billing budget with threshold alerts to owner email; Pub/Sub topic for programmatic cap | Cost control | `budget` |
| Uptime check + alert policy on `/health/deep` | Availability | `monitoring` |

Terraform layout: `infra/terraform/{modules/<name>, envs/prod}`. State lives in a GCS backend bucket
(created once by hand, documented). `terraform plan` runs in CI on PRs that touch `infra/terraform/`;
`apply` is owner-only.

## 4. Ansible roles

`infra/ansible/` with inventory generated from Terraform outputs.

| Role | Does |
|---|---|
| `base_hardening` | OS updates, unattended-upgrades, SSH via IAP only, no password auth, fail2ban, auditd, time sync |
| `k3s` | Install pinned k3s, disable unused components, kubeconfig to owner |
| `helm_bootstrap` | Install Helm, cert-manager, External Secrets Operator, Traefik config |
| `monitoring_stack` | kube-prometheus-stack, Loki, Tempo values |
| `backups` | Cron: `pg_dump` → GCS, snapshot check, restore drill script |
| `remediation_*` | Playbooks the Ops agent may run via the `ansible` MCP server (e.g. `remediation_disk_cleanup`, `remediation_cert_renew`, `remediation_restart_service`), each with an owner and a README (GOVERNANCE.md), sandbox inventory only |

## 5. Kubernetes and Helm layout

```text
infra/helm/
  neuradesk/              # umbrella chart: api, worker, mcp-servers, frontend (served by api today)
    values.yaml
    values-staging.yaml
    values-prod.yaml
  sandbox-app/            # demo app + chaos endpoints + PrometheusRule alerts
  platform/               # postgres(+pgvector), redis, (neo4j optional), ExternalSecret objects
```

- Namespaces: `neuradesk-prod`, `neuradesk-staging`, `sandbox`, `monitoring`, `external-secrets`, `cert-manager`.
- The Ops agent's Kubernetes credentials are a ServiceAccount whose RoleBinding covers **`sandbox` only**, which enforces agent scope at the platform level (GOVERNANCE.md "Agent permissions").
- NetworkPolicies: sandbox can't reach prod namespaces; only the worker can reach Postgres and Redis.
- Resource requests/limits and PodDisruptionBudgets are set; one replica each on a single node.
- Deploy: `helm upgrade --install --atomic --timeout <t>`; rollback with `helm rollback`.
- Migrations (P0-M2): a Helm **pre-upgrade/pre-install Job** runs `python -m scripts.migrate_db` with the release image; app pods set `MIGRATE_ON_START=false` and refuse to start until the DB is at head, so a failed migration fails the release and `--atomic` rolls it back. `scripts/migrate_db.py` holds a **Postgres advisory lock** (`pg_advisory_lock`, key `MIGRATION_LOCK_KEY`) for the whole run, so a Job and a pod entrypoint, or several replicas, can't race: the second waits, then finds the DB at head and does nothing. A migration must stay compatible with the previous app version while pods roll (expand → migrate → contract, DEV_WORKFLOW.md §8).

## 6. Secrets flow

```mermaid
sequenceDiagram
  participant O as Owner
  participant SM as Secret Manager
  participant ESO as External Secrets Operator
  participant K as k8s Secret
  participant P as Pod
  O->>SM: gcloud secrets versions add (value never in git/Terraform)
  ESO->>SM: read with nd-vm SA (secretAccessor on named secrets only)
  ESO->>K: sync ExternalSecret → Secret (refresh interval)
  K->>P: env / mounted file
  Note over P: app reads via pydantic-settings (core/config.py), never logs values
```

- Local dev keeps `.env` (gitignored; `.env.example` documents the keys). CI uses GitHub encrypted secrets and Workload Identity Federation instead of a JSON key.
- gitleaks runs in pre-commit and CI (planned).
- Per-org integration secrets are encrypted at rest (P0-S1, DATA_MODEL.md §4): `org_configs.smtp_user`, `smtp_pass` and `slack_webhook_url` use the generic `EncryptedString` column type (`core/db_types.py`) with Fernet (`core/crypto.py`); per-org ServiceNow credentials will reuse it. The key is **`NEURADESK_ENCRYPTION_KEY`**:
  - **Generate:** `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`
  - **Local:** `.env` (name documented in `.env.example`, never a value).
  - **Phase 2:** Secret Manager secret → ESO → k8s Secret → env var in the pod, like the other secrets above. Losing the key makes the stored secrets unreadable; keep the Secret Manager version history.
  - **Rotation:** set `NEW_KEY,OLD_KEY` (the first encrypts, all decrypt, `MultiFernet`), re-encrypt the rows with `core.crypto.rotate` (a script is a later task), then drop the old key.
  - **Fail closed:** the app refuses to start when stored secrets exist and the key is missing or cannot decrypt them (`verify_encrypted_columns`, `api/main.py:237`); the migration refuses to run without a key when there are values to encrypt.
  - **Never logged:** errors name the env var and the column, never the key or a value (`tests/test_crypto.py::test_key_never_logged_or_in_errors`).

## 7. Networking

- Ingress: Traefik on 443 with cert-manager (ACME). HTTP redirects to HTTPS. Security headers are already set by the app (`api/main.py:297-321`).
- SSH: IAP TCP forwarding only; no 22 open to the internet.
- Egress allow-list for the worker (planned NetworkPolicy + VPC firewall): LLM providers, ServiceNow PDI, Neo4j Aura, LangSmith, Slack, SMTP.
- `TRUSTED_PROXY_HOPS=1` behind Traefik so rate limits key on the real client IP (`core/ratelimit.py`).
- Alertmanager → API webhook stays in-cluster (ClusterIP), never public.

## 8. Budget alerts and cost caps

No amounts are written here; the owner sets them as Terraform variables after checking current pricing.

| Control | Mechanism | Where |
|---|---|---|
| Monthly GCP budget | Billing budget with alert thresholds (e.g. 50/90/100% of `var.monthly_budget`) to owner email | `budget` module |
| Hard stop (optional) | Budget Pub/Sub → small function that scales the VM down / stops it | `budget` module, owner opt-in |
| VM size | Single machine type variable; no autoscaling | `vm_k3s` |
| LLM spend | LiteLLM routing to small model, Redis response cache, daily token cap per org (`nd:tokens:*`), demo org tighter cap | core llm (ADR-0004) |
| Public abuse | Per-IP rate limits (slowapi with Redis), chaos one-at-a-time per visitor, upload size/type limits, upload retention | API, sandbox |
| Observability volume | Loki retention, Tempo sampling, LangSmith sampling for the demo org | Helm values |
| Free tiers | ServiceNow PDI, Neo4j Aura, LangSmith, Groq: check current limits before Phase 2, and keep each behind an interface (V2_DESIGN.md §10) | — |
