# Redis carries Celery's messages between SABE dev's web, worker, and scheduler
# containers. It runs as a single container that keeps everything in memory, so
# replacing it loses any queued messages, and SABE's job records let those jobs be
# found and run again. ECS registers the running container as
# `redis.sabe-dev.internal`, the host name in `/sabe/dev/redis-url`.

# The name `redis` in the `sabe-dev.internal` namespace. ECS keeps it pointed at the
# running Redis container's private address.
resource "aws_service_discovery_service" "redis" {
  name = "redis"

  dns_config {
    namespace_id = aws_service_discovery_private_dns_namespace.main.id

    dns_records {
      type = "A"
      ttl  = 10
    }
  }
}

# The recipe for the Redis container. Redis requires the password from SSM and keeps
# nothing on disk.
resource "aws_ecs_task_definition" "redis" {
  family                   = "sabe-dev-redis"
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
      name      = "redis"
      image     = "redis@sha256:ff02b58f971e7d7d156a1267e283fcbbeee91773b6aa36c49dac28ecfe28eadf" # 7.4.11
      essential = true
      user      = "redis"
      command = [
        "sh", "-c",
        "exec redis-server --requirepass \"$REDIS_PASSWORD\" --save '' --appendonly no",
      ]
      secrets = [
        { name = "REDIS_PASSWORD", valueFrom = "${local.parameters}/redis-password" },
      ]
      portMappings = [
        { containerPort = 6379, protocol = "tcp" },
      ]
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.main["redis"].name
          awslogs-region        = "us-east-1"
          awslogs-stream-prefix = "redis"
        }
      }
    },
  ])
}

# Keeps one Redis container running. A new revision stops the old container before
# starting its replacement, so two Redis servers never run at once.
resource "aws_ecs_service" "redis" {
  name                   = "redis"
  cluster                = aws_ecs_cluster.main.id
  task_definition        = aws_ecs_task_definition.redis.arn
  desired_count          = 1
  launch_type            = "FARGATE"
  enable_execute_command = true

  deployment_minimum_healthy_percent = 0
  deployment_maximum_percent         = 100

  network_configuration {
    subnets          = aws_subnet.public[*].id
    security_groups  = [aws_security_group.redis.id]
    assign_public_ip = true
  }

  service_registries {
    registry_arn = aws_service_discovery_service.redis.arn
  }
}
