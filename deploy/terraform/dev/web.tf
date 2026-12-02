# The web service runs SABE's API. Its containers sit behind the load balancer, which
# sends them requests only once they pass the health check. Deploys replace them one
# at a time, starting each new container before stopping an old one, so the API stays
# available throughout. Terraform creates the service and owns the shape of its task
# definition, but the deploy workflow chooses which revision runs and how many copies,
# so Terraform ignores changes to those two settings after creating the service.

# The recipe for the web container. It runs the image's default command, Uvicorn
# serving SABE's API on port 8000.
resource "aws_ecs_task_definition" "web" {
  family                   = "sabe-dev-web"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = "512"
  memory                   = "1024"
  execution_role_arn       = data.aws_iam_role.task_execution.arn
  task_role_arn            = data.aws_iam_role.task.arn

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }

  container_definitions = jsonencode([
    {
      name      = "web"
      image     = var.image
      essential = true
      # GitHub sign-in, which only the web container uses.
      environment = concat(local.sabe_environment, [
        { name = "SABE_GITHUB_OAUTH_CLIENT_ID", value = var.github_oauth_client_id },
        { name = "SABE_GITHUB_OAUTH_CALLBACK_URL", value = "https://sabe-dev.geneontology.io/auth/github/callback" },
      ])
      secrets = concat(local.sabe_secrets, [
        { name = "SABE_GITHUB_OAUTH_CLIENT_SECRET", valueFrom = "${local.parameters}/github-oauth-client-secret" },
      ])
      portMappings = [
        { containerPort = 8000, protocol = "tcp" },
      ]
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.main["web"].name
          awslogs-region        = "us-east-1"
          awslogs-stream-prefix = "web"
        }
      }
    },
  ])
}

# Keeps the web containers running and registered with the load balancer.
resource "aws_ecs_service" "web" {
  name                   = "web"
  cluster                = aws_ecs_cluster.main.id
  task_definition        = aws_ecs_task_definition.web.arn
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
    security_groups  = [aws_security_group.web.id]
    assign_public_ip = true
  }

  load_balancer {
    target_group_arn = aws_lb_target_group.web.arn
    container_name   = "web"
    container_port   = 8000
  }

  depends_on = [aws_lb_listener.https]

  lifecycle {
    ignore_changes = [task_definition, desired_count]
  }
}
