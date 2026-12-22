resource "google_service_account" "run" {
  project      = var.project_id
  account_id   = "nature-quest-run"
  display_name = "Nature Quest Cloud Run runtime identity"
}

resource "google_cloud_run_v2_service" "app" {
  name     = "nature-quest-${var.environment}"
  project  = var.project_id
  location = var.region
  ingress  = "INGRESS_TRAFFIC_ALL"

  template {
    service_account = google_service_account.run.email

    # Cost-creep guardrail (see docs/decisions/ADR-007): caps worst-case
    # Cloud Run cost instead of the full Cloud Armor/load-balancer setup,
    # which was deferred as disproportionate to current traffic.
    scaling {
      max_instance_count = 2
    }

    containers {
      # Placeholder image - CI/CD's deploy step replaces this with the
      # real built image on every deploy (see lifecycle block below).
      image = "us-docker.pkg.dev/cloudrun/container/hello:latest"

      # Doubles CPU during container startup (+10s after) to speed up cold
      # starts - billed only for that short boosted window, negligible cost
      # at current traffic (see 211026 cold-start discussion).
      # 2Gi (up from the 512Mi default): the semantic fallback's embedding
      # model plus DuckDB's cache of the embeddings file peaked at ~760MB in
      # local measurement (21 Dec 2026), plateauing rather than growing.
      # cpu_idle = true is request-based billing: CPU (and billing) only
      # while requests are in flight, so the warm idle time between
      # keep_warm.tf's pings costs nothing.
      resources {
        startup_cpu_boost = true
        cpu_idle          = true
        limits = {
          cpu    = "1"
          memory = "2Gi"
        }
      }

      env {
        name  = "POSTHOG_PROJECT_TOKEN"
        value = var.posthog_project_token
      }

      # Deliberately no local default (see services/species_index.py) -
      # local dev points these at its own editable copies via .env, never
      # at this bucket, so the only place these gs:// paths are set is here.
      env {
        name  = "FACT_PARQUET_PATH"
        value = "gs://${google_storage_bucket.index_data.name}/fact_sorted_by_cell.parquet"
      }
      env {
        name  = "DIMENSION_PARQUET_PATH"
        value = "gs://${google_storage_bucket.index_data.name}/species_dimension_with_common_names.parquet"
      }
      env {
        name  = "EMBEDDINGS_PARQUET_PATH"
        value = "gs://${google_storage_bucket.index_data.name}/wikipedia_species_embeddings.parquet"
      }
    }
  }

  lifecycle {
    ignore_changes = [template[0].containers[0].image]
  }

  depends_on = [google_project_service.required]
}

resource "google_cloud_run_v2_service_iam_member" "public_access" {
  project  = var.project_id
  location = var.region
  name     = google_cloud_run_v2_service.app.name
  role     = "roles/run.invoker"
  member   = "allUsers"
}
