# 0007. ServiceNow Personal Developer Instance for ITSM/CMDB
- Status: Accepted
- Date: 2026-12-08

## Context
Enterprise actions today go to a mocked service (`services/enterprise_api.py`, `services/iam_api.py`)
behind a bearer secret. README "Remaining" says there's no real ITSM integration. V2_DESIGN.md §3 and §6
need real incidents, CMDB configuration items and change records for high-risk steps.

## Decision
- Use a free ServiceNow Personal Developer Instance (PDI) through its REST Table API (`incident`, `cmdb_ci`, `change_request`).
- Wrap it as the `servicenow` MCP server with read and write tools; credentials come from Secret Manager in deployed environments and `.env` locally.
- The mocks remain for tests and offline dev (`pytest-httpx` fixtures). Tests never hit the PDI.
- The employee-ticket intents (`password_reset`, etc.) keep calling the mocked IAM/HR endpoints until a real target exists; ServiceNow is used for incidents and change records.

## Consequences
- PDIs hibernate when idle and can be reclaimed. Health checks and a "PDI asleep" degraded mode are needed (create the incident later, keep working).
- Free-tier and instance terms must be checked at adoption (V2_DESIGN.md §10).

## Alternatives considered
- **Jira Service Management.** Rejected: weaker CMDB and change-management model for the Ops pack's incident and change workflow.
- **Keep mocks only.** Rejected: not "real enterprise integration".

## Follow-up tasks (amended 2026-12-08, Phase 0-B)
- **Phase 1 MVP, P1-37a:** a minimal `servicenow` MCP server with create, update and resolve incident against the PDI. Credentials come from env; mocks are kept for tests. The incident graph opens and closes a real incident for every chaos scenario.
- **Phase 1.5:** P1-30, P1-31 and P1-42 extend it with CMDB CI lookup and change records for high-risk steps.
- Degraded mode: if the PDI is asleep or the credentials are unset, the run continues and records "ServiceNow unavailable" on the incident. The Phase 1 gate still requires real PDI incidents.
