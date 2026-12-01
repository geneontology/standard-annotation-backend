# The scheduler runs Celery Beat, which sends SABE's scheduled reference data refreshes
# and QC report to the worker through Redis at the times its cron settings give. Only
# one scheduler may run at a time, or each scheduled job would be sent twice, so a
# deploy stops the old scheduler before starting the new one. A health check replaces
# a scheduler whose main loop has stopped.

# The recipe for the scheduler container.
resource "aws_ecs_task_definition" "scheduler" {
  family                   = "sabe-dev-scheduler"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = "256"
  memory                   = "512"
  execution_role_arn       = data.aws_iam_role.task_execution.arn
  task_role_arn            = data.aws_iam_role.task.arn

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }

  container_definitions = jsonencode([
    {
      name      = "scheduler"
      image     = var.image
      essential = true
      command   = ["celery", "-A", "standard_annotation_backend.workers.celery_app:celery_app", "beat", "--loglevel=INFO"]
      # The current annotation sources are a stopgap (see `config/sources.yaml`), so
      # their scheduled refresh runs only on the first day of each quarter, as the
      # closest valid stand-in for no scheduled refresh. The admin API can still
      # start one at any time.
      environment = concat(local.sabe_environment, [
        { name = "SABE_ANNOTATION_REFRESH_CRON", value = "0 4 1 1,4,7,10 *" },
      ])
      secrets = local.sabe_secrets
      healthCheck = {
        command     = ["CMD", "python", "-m", "standard_annotation_backend.workers.health", "scheduler"]
        interval    = 30
        timeout     = 10
        retries     = 3
        startPeriod = 60
      }
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.main["scheduler"].name
          awslogs-region        = "us-east-1"
          awslogs-stream-prefix = "scheduler"
        }
      }
    },
  ])
}

# Keeps one scheduler running, never two.
resource "aws_ecs_service" "scheduler" {
  name                   = "scheduler"
  cluster                = aws_ecs_cluster.main.id
  task_definition        = aws_ecs_task_definition.scheduler.arn
  desired_count          = 1
  launch_type            = "FARGATE"
  enable_execute_command = true

  deployment_minimum_healthy_percent = 0
  deployment_maximum_percent         = 100

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  network_configuration {
    subnets          = aws_subnet.public[*].id
    security_groups  = [aws_security_group.jobs.id]
    assign_public_ip = true
  }

  lifecycle {
    ignore_changes = [task_definition, desired_count]
  }
}
