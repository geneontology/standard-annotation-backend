# This file configures the AWS provider and the tags it adds to every resource. It
# holds no credentials, because the provider reads `AWS_PROFILE` (for example
# `bbop`) from the shell, and the deploy workflow supplies its own short-lived
# credentials.

provider "aws" {
  region = "us-east-1"

  default_tags {
    tags = {
      Project     = "sabe"
      Environment = "dev"
    }
  }
}
