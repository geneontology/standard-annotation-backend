# Values given to Terraform when it runs, instead of written into the configuration.
# Terraform reads them from `terraform.tfvars`, which Git ignores;
# `terraform.tfvars.sample` shows what it should contain.

# The SABE image for task definition revisions Terraform registers. The deploy
# workflow changes the image of running services without Terraform, so this value
# only matters when Terraform creates or changes a SABE task definition.
variable "image" {
  description = "SABE image for new task definition revisions, pinned by digest."
  type        = string

  validation {
    condition     = can(regex("@sha256:[0-9a-f]{64}$", var.image))
    error_message = "The image must be pinned by digest, as in `name@sha256:<64 hex digits>`."
  }
}

# The email addresses that receive SABE dev's alarms. Each one must confirm its
# subscription from the email AWS sends before any alarm reaches it.
variable "alarm_emails" {
  description = "Email addresses that receive SABE dev's alarms."
  type        = list(string)
}

# The client ID of SABE dev's GitHub OAuth app. It isn't secret: GitHub sign-in sends
# it to the browser. The app's client secret is in SSM.
variable "github_oauth_client_id" {
  description = "Client ID of SABE dev's GitHub OAuth app."
  type        = string
}
