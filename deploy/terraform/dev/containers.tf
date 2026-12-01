# This file holds what every SABE dev container shares. The cluster groups SABE's
# services and tasks, the private DNS namespace gives Redis a name the other containers
# can find, and each container sends its output to its own log group. The two IAM
# roles were created outside Terraform, so this file only looks them up.

# The cluster that SABE dev's services and tasks run in.
resource "aws_ecs_cluster" "main" {
  name = "sabe-dev"

  setting {
    name  = "containerInsights"
    value = "disabled"
  }
}

# A private DNS zone named `sabe-dev.internal` that only resolves inside the VPC. ECS
# records Redis's address in it, so the other containers can reach Redis by name.
resource "aws_service_discovery_private_dns_namespace" "main" {
  name        = "sabe-dev.internal"
  description = "Private names for SABE dev's services"
  vpc         = aws_vpc.main.id
}

# One log group per container, named `/sabe/dev/<container>`, each keeping 30 days of
# output.
resource "aws_cloudwatch_log_group" "main" {
  for_each = toset(["web", "worker", "scheduler", "redis", "migrate"])

  name              = "/sabe/dev/${each.key}"
  retention_in_days = 30
}

# The role ECS uses to start SABE's containers. It lets ECS read the containers'
# secrets from SSM and send their output to CloudWatch.
data "aws_iam_role" "task_execution" {
  name = "sabe-ecs-task-execution"
}

# The role SABE's running containers act as. It allows only ECS Exec, which opens a
# shell in a running container for investigating problems.
data "aws_iam_role" "task" {
  name = "sabe-ecs-task"
}

# The start of the ARN of every SSM parameter for SABE dev. A container's `secrets`
# entry adds the parameter's name, as in "${local.parameters}/redis-url".
locals {
  parameters = "arn:aws:ssm:us-east-1:${data.aws_caller_identity.current.account_id}:parameter/sabe/dev"
}

# The settings every SABE container shares. Plain values go in `environment`. Secrets
# go in `secrets` as SSM parameter ARNs, which ECS reads when a container starts. Web,
# worker, and scheduler will add their own settings to these.
locals {
  sabe_environment = [
    { name = "SABE_ENVIRONMENT", value = "dev" },
    { name = "SABE_LOG_FORMAT", value = "json" },
  ]
  sabe_secrets = [
    { name = "SABE_DATABASE_URL", valueFrom = "${local.parameters}/database-url" },
    { name = "SABE_REDIS_URL", valueFrom = "${local.parameters}/redis-url" },
    { name = "SABE_APPLICATION_SECRET", valueFrom = "${local.parameters}/application-secret" },
  ]
}
