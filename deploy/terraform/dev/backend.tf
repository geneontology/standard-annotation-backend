# Terraform keeps a record of every resource it created, called its state, and
# cannot tell what it manages without it. This file stores the state in the S3
# bucket `go-workspace-sabe`, which was created by hand with versioning on before
# the first `terraform init`. Each environment has its own state file in the
# bucket, and `use_lockfile` stops two runs from changing the state at once.

terraform {
  backend "s3" {
    bucket       = "go-workspace-sabe"
    key          = "dev/terraform.tfstate"
    region       = "us-east-1"
    encrypt      = true
    use_lockfile = true
  }
}
