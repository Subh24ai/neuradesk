# NeuraDesk: gaps between v2.0 and a launch with paying customers

Dec 18, 2026. A running list (Decision 12), kept up to date by Subhash and Claude Code. v2.0 (ROADMAP §0) makes the product work. This file lists what else a real launch needs. Most of it isn't code, so no milestone tracks it.

Add an item when one comes up, and mark it done with a date and a link to the evidence. Never remove an item; mark it dropped, with the reason.

## 1. Customer discovery (the biggest gap)

| Item | Owner | Status |
|---|---|---|
| Talk to 10 IT or HR managers **before B6**. Ask which identity, ticketing and HR systems they use; what they'd pay, and per what (seat, ticket, resolved ticket); and their security requirements (SSO, data location, audit, certifications) | Subhash | Not started |
| Write up what they said and the decisions it changes (connectors, pricing, the v2.1 order) | Subhash | Not started |
| Find 2–3 design partners willing to try the product before it's public | Subhash | Not started |

## 2. Legal and data protection

| Item | Owner | Status |
|---|---|---|
| Terms of service | Subhash, with a lawyer | Not started |
| Privacy policy | Subhash, with a lawyer | Not started |
| Data processing agreement (DPA) for customers | Subhash, with a lawyer | Not started |
| Public list of sub-processors: LLM providers, the email provider (Postmark), cloud (GCP), telemetry (Grafana), tracing (LangSmith), WorkOS once used | Subhash | Not started |
| Each LLM provider's terms on training and retention of prompt data. Ticket text goes to them, so record which providers don't train on API data and how long they keep it. Prefer zero-retention options where offered | Subhash, Claude Code researches | Not started |
| India's Digital Personal Data Protection Act (DPDP): what applies to a processor of employee data | Subhash | Not started |
| GDPR for EU customers: lawful basis, data location, transfer terms, data-subject requests (S14 covers export and erasure in v2.1) | Subhash | Not started |

## 3. Operations

| Item | Owner | Status |
|---|---|---|
| On-call plan for one person: what pages you, when, and what waits until morning | Subhash | Not started |
| Status page for customers | Subhash | Not started |
| Backups with a **tested** restore: a local drill is in B12 (H4); a Cloud SQL restore drill comes in the deployment phase | Claude Code, Subhash | Not started |
| Incident runbook: who to tell, how fast, what to write after | Subhash | Not started |
| Support channel and response-time promise for customers | Subhash | Not started |

## 4. Product gaps that are code but not in v2.0

| Item | Where it goes | Status |
|---|---|---|
| Real connectors beyond Okta and ServiceNow: Microsoft Entra ID, Jira Service Management, Google Workspace admin, Microsoft 365 admin. Every v1 action other than the Okta flow is still a mock, and hands off to a person in production (T13) | v2.1; order set by customer discovery | Not started |
| A console for people working handed-off tickets: queue, filters, take over, notes (U3, R2), and email updates to requesters | v2.1 | Not started |
| ROI report for the buyer: tickets resolved without a person, time saved, cost per ticket | v2.1 (builds on O7, U10, U11) | Not started |
| Tenant onboarding wizard: create the org, verify the email domain, connect Okta, upload policies, invite people | v2.1 | Not started |
| SAML and SCIM (WorkOS), TOTP, verified email domains | When a customer asks | Not started |
| Billing: plans and usage-based charges (Stripe) | Before the first paid contract | Not started |
| Slack and Teams channels (C5, C7) | v2.1 or later | Not started |
| Managed Redis with a replica, then Pub/Sub if outgrown (no Kafka) | Deployment phase | Not started |

## 5. Security before the first paid contract

| Item | Owner | Status |
|---|---|---|
| External penetration test | Subhash hires; Claude Code fixes | Not started |
| Dependency and container image scanning in CI, and an SBOM per release | Deployment phase | Not started |
| WAF and edge rate limits (Cloud Armor) | Deployment phase | Not started |
| Security questionnaire answers (the standard ones buyers send) | Subhash | Not started |
| A path to SOC 2 or ISO 27001 if customers require it | Subhash | Not started |
