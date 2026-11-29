# Production Release & Incident Policy (Atlas Platform)

## 1. Standard Deployments
- Every production deployment requires at least **2 approving reviews** from code owners and a green CI build.
- Standard deployments are permitted only **Monday through Thursday between 09:00 and 16:00 UTC**.
- Friday deployments and weekend deployments are frozen for all standard changes.
- Canary rollout is mandatory for services handling over **500 requests per second**: deploy to 5% traffic for at least **20 minutes** with error rate below **0.5%** before promoting to 100%.

## 2. Database & Schema Migrations
- Destructive schema changes (dropping columns or tables) must be split into a **2-release expand-and-contract** cycle separated by at least **7 days**.
- Additive migrations (adding nullable columns or new indexes) may ship in a single release if built concurrently without table locks.
- Migrations on tables larger than **50 GB** require sign-off from the Data Platform lead in addition to the 2 code-owner reviews.

## 3. Emergency Hotfixes (Sev-1 Override)
- During an active **Sev-1 incident** (customer-facing outage or data-loss risk), the Friday/weekend freeze and the 20-minute canary soak are waived.
- A Sev-1 hotfix requires only **1 approving review** from any senior on-call engineer, plus an active incident ticket ID in the commit message.
- **Hard exception (never waived):** Even during a Sev-1 incident, **destructive database schema drops** and **disabling authentication checks** are strictly prohibited without written VP Engineering approval.

## 4. Rollbacks & Postmortems
- Any on-call engineer may trigger a rollback to the previous known-good artifact **without waiting for peer review** if p99 latency exceeds **2x baseline** or error rate exceeds **2%** for 5 consecutive minutes.
- A blameless postmortem must be published within **48 hours** of resolving any Sev-1 or Sev-2 incident, listing root cause, detection gap, and at least one automated prevention item.
- Sev-3 incidents do not require a formal postmortem, only a brief summary in the weekly ops log.
