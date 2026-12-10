terraform {
  required_version = ">= 1.5.0"
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 5.0"
    }
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}

# 1. Firestore API の有効化
resource "google_project_service" "firestore" {
  service            = "firestore.googleapis.com"
  disable_on_destroy = false
}

# 2. Cloud Firestore (Nativeモード / 東京リージョン) の作成
resource "google_firestore_database" "database" {
  name        = "(default)"
  location_id = var.region
  type        = "FIRESTORE_NATIVE"

  depends_on = [google_project_service.firestore]
}

# 3. アプリケーション専用サービスアカウントの作成
resource "google_service_account" "voice_partner_sa" {
  account_id   = "hybrid-voice-partner-sa"
  display_name = "Hybrid Voice Partner App Service Account"
}

# 4. 最小権限の原則に基づくIAMロール付与 (Firestoreの読み書きのみ)
resource "google_project_iam_member" "firestore_user" {
  project = var.project_id
  role    = "roles/datastore.user"
  member  = "serviceAccount:${google_service_account.voice_partner_sa.email}"
}

output "service_account_email" {
  description = "Created Service Account Email"
  value       = google_service_account.voice_partner_sa.email
}
