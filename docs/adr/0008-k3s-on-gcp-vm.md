# 0008. k3s on a GCP VM (not GKE Autopilot)
- Status: Accepted (owner decision 2026-12-08)
- Date: 2026-12-08

## Context
V2_DESIGN.md §5 says "k3s on a GCP VM (or GKE Autopilot)". Today the app runs on Cloud Run, and the
public URL is reported broken (NEURADESK_NOTES; PROGRESS.md Blockers). Phase 2 needs Kubernetes,
Helm, Terraform, Ansible and a sandbox namespace for chaos experiments, under a tight budget.

## Decision
- One GCP Compute Engine VM, provisioned by Terraform and bootstrapped and hardened by Ansible, runs k3s.
- Workloads are deployed with Helm into namespaces `neuradesk-staging`, `neuradesk-prod` and `sandbox`.
- Deploys use `helm upgrade --atomic`; the owner runs `terraform apply` and production deploys, never Claude Code (V2_DESIGN.md §9).
- GKE Autopilot is the documented upgrade path if one node is no longer enough.

## Consequences
- Lowest steady cost, and Ansible has real work to do (bootstrap, hardening, remediation playbooks).
- Single node = single point of failure. Acceptable for a demo; documented in INFRA.md with backups and a restore runbook.
- The control plane, upgrades and certificates are ours to run (k3s upgrade playbook).
- Cloud Run is retired after Phase 2, or the old demo is taken down in Phase 0 if it can't be fixed (P0-D2).

## Alternatives considered
- **GKE Autopilot.** Rejected for now: higher baseline cost, and less to automate.
- **Stay on Cloud Run.** Rejected: no Kubernetes, no kubectl remediation target, no sandbox namespace.

## Follow-up tasks
Phase 2 milestones in V2_ROADMAP.md; INFRA.md.
