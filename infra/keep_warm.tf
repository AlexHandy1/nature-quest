# Pings /health every 10 minutes (inside Cloud Run's ~15 min idle shutdown)
# so visitors rarely hit a cold start. Cheap only because cloud_run.tf uses
# request-based billing (cpu_idle = true) - idle time between pings is free.
#
# Runs 06:00-23:50 UTC only (all of the European day, about half the US
# day). The 00:00-06:00 UTC gap lets idle instances shut down daily, so a
# fresh instance with fresh caches starts each morning - including after the
# monthly GBIF update, which runs at 00:00 UTC on the 7th
# (monthly_gbif_update_job.tf).
resource "google_cloud_scheduler_job" "keep_warm" {
  project   = var.project_id
  region    = var.region
  name      = "nature-quest-keep-warm"
  schedule  = "*/10 6-23 * * *"
  time_zone = "UTC"

  http_target {
    http_method = "GET"
    uri         = "${google_cloud_run_v2_service.app.uri}/health"
  }

  depends_on = [google_project_service.required]
}
