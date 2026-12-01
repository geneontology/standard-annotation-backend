# This file sets the Terraform and AWS provider versions the configuration works
# with. Each `~>` constraint accepts newer releases of the same major version and
# refuses the next major version, which could change behavior. The exact provider
# version in use is recorded in `.terraform.lock.hcl`, and it changes only when
# someone runs `terraform init -upgrade`.

terraform {
  required_version = "~> 1.17"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}
