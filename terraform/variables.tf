variable "project_id" {
  description = "Google Cloud Project ID"
  type        = string
}

variable "region" {
  description = "GCP Region for Firestore (Tokyo)"
  type        = string
  default     = "asia-northeast1"
}
