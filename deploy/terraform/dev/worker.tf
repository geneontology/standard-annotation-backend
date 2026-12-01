# The worker runs SABE's jobs, such as reference data refreshes and QC reports, which
# it receives from Redis. Deploys start a new worker before stopping the old one, and
# SABE's job records keep two workers from running the same job. When ECS stops a
# worker, the worker lets its running job finish for up to 20 seconds, then cancels it
# and returns its message to Redis for another worker. Its 30-second stop timeout
# leaves room for that. A health check replaces a worker whose main process has
# stopped working, for example one stuck reconnecting to Redis.

# The recipe for the worker container. It runs one job at a time.
resource "aws_ecs_task_definition" "worker" {
  family                   = "sabe-dev-worker"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = "1024"
  memory                   = "2048"
  execution_role_arn       = data.aws_iam_role.task_execution.arn
  task_role_arn            = data.aws_iam_role.task.arn

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }

  container_definitions = jsonencode([
    {
      name      = "worker"
      image     = var.image
      essential = true
      command   = ["python", "-m", "standard_annotation_backend.workers.worker", "--loglevel=INFO"]
      environment = concat(local.sabe_environment, [
        { name = "SABE_WORKER_CONCURRENCY", value = "1" },
      ])
      secrets     = local.sabe_secrets
      stopTimeout = 30
      healthCheck = {
        command     = ["CMD", "python", "-m", "standard_annotation_backend.workers.health", "worker"]
        interval    = 30
        timeout     = 10
        retries     = 3
        startPeriod = 60
      }
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.main["worker"].name
          awslogs-region        = "us-east-1"
          awslogs-stream-prefix = "worker"
        }
      }
    },
  ])
}

# Keeps one worker running.
resource "aws_ecs_service" "worker" {
  name                   = "worker"
  cluster                = aws_ecs_cluster.main.id
  task_definition        = aws_ecs_task_definition.worker.arn
  desired_count          = 1
  launch_type            = "FARGATE"
  enable_execute_command = true

  deployment_minimum_healthy_percent = 100
  deployment_maximum_percent         = 200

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
