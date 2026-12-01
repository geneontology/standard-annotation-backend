# The migrate task brings SABE dev's database up to date before new code runs. It
# applies Alembic's migrations, then loads authorization data if the database has
# never had any, so a new database is ready for its first sign-in. It isn't a service.
# It runs once when started, by hand or by the deploy workflow, and then exits.

# The recipe for the migrate task, using the SABE image and the settings every SABE
# container shares.
resource "aws_ecs_task_definition" "migrate" {
  family                   = "sabe-dev-migrate"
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
      name      = "migrate"
      image     = var.image
      essential = true
      command = [
        "sh", "-c",
        "alembic upgrade head && python -m standard_annotation_backend.cli.refresh authorization --if-never-loaded",
      ]
      environment = local.sabe_environment
      secrets     = local.sabe_secrets
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.main["migrate"].name
          awslogs-region        = "us-east-1"
          awslogs-stream-prefix = "migrate"
        }
      }
    },
  ])
}
