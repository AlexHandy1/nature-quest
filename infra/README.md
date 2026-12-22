# Infrastructure (Terraform)

Provisions Nature Quest's GCP infrastructure per
`docs/specs/spec-infrastructure-production-foundation-300726.md` (REQ-004
through REQ-011).

## One-time bootstrap (outside Terraform)

Terraform's remote-state backend (REQ-004) needs a GCS bucket to exist
before `terraform init` can point at it — Terraform can't create the
bucket it will then use to store its own state. This one step is done
manually, once, per environment:

```bash
gcloud storage buckets create gs://nature-quest-504414-tfstate \
  --project=nature-quest-504414 \
  --location=europe-west1 \
  --uniform-bucket-level-access \
  --public-access-prevention
```

Run this again with a different bucket name if a second environment
(e.g. staging) is ever added, per REQ-006's environment-as-a-variable
design.

The bucket name and project ID are not sensitive — GCS access is
IAM-controlled, not secrecy-controlled, so publishing this command is
safe (see ADR-008). What must never be public is the state file's
*contents*, which is why the bucket itself stays private/IAM-restricted
and state is never committed to the repo (REQ-004).

Every `gcloud`/Terraform action taken against the project is also
automatically recorded in the project's Cloud Audit Logs (Admin
Activity logs, always-on) — that's the tamper-evident audit trail of
what actually happened, separate from this README's job of documenting
how to reproduce the setup.

## Everything else

All other infrastructure (Cloud Run, Artifact Registry, Secret Manager,
IAM) is managed by Terraform in this directory — see the `.tf` files.
Applying changes is a manual step (no `terraform apply` in CI/CD):

```bash
cd infra
TF_VAR_posthog_project_token=$(gh variable get POSTHOG_PROJECT_TOKEN) \
TF_VAR_alert_email="alex.handy.research@gmail.com" \
TF_VAR_operator_member="user:alex.handy.research@gmail.com" \
  terraform plan   # review the diff before applying
TF_VAR_posthog_project_token=$(gh variable get POSTHOG_PROJECT_TOKEN) \
TF_VAR_alert_email="alex.handy.research@gmail.com" \
TF_VAR_operator_member="user:alex.handy.research@gmail.com" \
  terraform apply
```

All three undefaulted variables are required for every `plan`/`apply` in
this repo — missing any one makes Terraform prompt interactively instead
of erroring cleanly, which looks like it's hung. The real, current value
for both `alert_email` and `operator_member` (the human operator who
impersonates the index-refresh service account) is the maintainer's own
address, **alex.handy.research@gmail.com** — this is the one actually
live in the deployed notification channel and IAM binding, not a
placeholder. Supplying a different value here would make `plan` propose
changing those live resources, not just whatever you actually meant to
change — always pass the same value shown above unless you deliberately
intend to change the maintainer/operator identity.

`posthog_project_token` is sourced from the same GitHub Actions
repository variable the frontend build already uses (`vars.
POSTHOG_PROJECT_TOKEN` — see `.github/workflows/ci-cd.yml`'s `VITE_
POSTHOG_KEY` build arg), not a local `.tfvars` file — one source of
truth for a value that's already non-sensitive (PostHog project tokens
are designed for client-side/public use; it's already baked into the
public frontend JS bundle). `gh variable get` requires the caller to be
authenticated as a GitHub user with write access to this repo — GitHub
does not expose repository variables/secrets to arbitrary public-repo
readers or fork-originated PRs, only to explicit collaborators, so this
scales safely to future contributors without a manual out-of-band
credential hand-off.

**Secret rotation requires a redeploy to actually take effect.** The
backend caches the OpenRouter API key and the GCS HMAC credentials in
memory for the life of each container instance (see
`docs/status_docs/REPORT_duckdb_caching_latency_experiment_221026.md` —
this was a deliberate latency fix: re-fetching these from Secret Manager
on every request cost ~300–850ms/request). Rotating a secret's value in
Secret Manager only affects *new* instances — any already-running
instance keeps using its cached value until it's replaced. After
rotating `openrouter-api-key`, `gcs-index-data-hmac-key-id`, or
`gcs-index-data-hmac-secret` (e.g. responding to a leak), force a
redeploy (`gcloud run deploy` with the current image, or re-running
CI/CD) to cycle every running instance onto the new value — rotating the
secret alone is not sufficient incident response on its own.

**Cloud Monitoring gotchas** (see `ADR-010` for full detail): a
Terraform-created email notification channel needs its verification
manually triggered (`notificationChannels:sendVerificationCode` then
`:verify` — the Console UI's own flow does this automatically, the API
doesn't); a freshly-created log-based metric can 404 in an alert
policy for a couple of minutes before it propagates; and the Console's
project selector can silently disagree with a page's `?project=` URL,
showing the wrong project's (empty) data.

**Recurring, harmless plan drift.** Every `plan` proposes clearing
`client`/`client_version` on the Cloud Run service and the monthly job, and
removing a service-level `scaling` block (min/manual instance count 0).
CI's `gcloud run deploy` re-adds these labels and that block on every
deploy. Applying it changes nothing in practice. Don't mistake it for a
real change; check the rest of the diff.

**Apply required env vars before merging code that reads them.**
`routers/query.py` reads `FACT_PARQUET_PATH`, `DIMENSION_PARQUET_PATH` and
`EMBEDDINGS_PARQUET_PATH` at import time. A deploy whose code expects a
variable Cloud Run doesn't have fails to start. So `terraform apply` the
env var first. The currently running code simply ignores an extra
variable.

**Cold starts: billing mode and keep-warm pings (ADR-022).** The service
uses request-based billing (`cpu_idle = true` in `cloud_run.tf`), so a
warm instance costs nothing while idle. `keep_warm.tf` pings `/health`
every 10 minutes from 06:00 to 23:50 UTC. The deliberate 00:00-06:00 UTC
gap lets instances shut down nightly, after the monthly GBIF update, so
caches refresh. Do manual embeddings uploads inside that gap. The first
upgrade, if cold starts remain common, is `min_instance_count = 1` (about
$15-20/month at 2Gi; see ADR-022 before switching, since it removes the
nightly restart).

**Budget alert lives in the Cloud Console, not Terraform.** It's a monthly
£5 budget on this project, alerting at 20% (£1), 50% and 100% of actual
spend and at 100% of forecast (Billing → Budgets & alerts). Google budgets
have no daily period, so the £1 and forecast thresholds stand in for a
daily alert. Managing it in Terraform would need the billing account ID
and `billingbudgets.googleapis.com` enabled on the project; neither is set
up.

## Manual deploy (CI/CD unavailable)

The normal path is merging to `main`, which deploys automatically via
GitHub Actions. If Actions itself is unavailable (e.g. a GitHub platform
incident — check githubstatus.com), `infra/manual_deploy.sh` reproduces
CI's build+deploy jobs from the local machine instead:

```bash
./infra/manual_deploy.sh
```

Requires local `gcloud`/`docker`/`gh` auth already configured. Builds
and deploys the current git `HEAD`, tagged by its commit SHA (same
tagging scheme CI uses, so it composes cleanly with normal CI deploys
and doesn't collide with or overwrite them) — includes the
`VITE_POSTHOG_KEY` build arg (sourced from the same GitHub Actions
repository variable CI uses) that a bare `docker build` would silently
omit, and runs the same post-deploy smoke test CI does.

Terraform's `lifecycle.ignore_changes` on the Cloud Run image (see
`cloud_run.tf`) means a later `terraform apply` won't revert this back
to the placeholder image.
