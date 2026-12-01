# SABE dev's PostgreSQL database runs on RDS in the private subnets, where only
# SABE's tasks can reach it. Its master password comes from SSM through an
# ephemeral read and a write-only argument, so it never enters Terraform's state.
# Backups are kept for seven days, and nothing protects the database from deletion,
# because dev's data is disposable.

# The account's ID, used to build the SSM parameter's ARN below.
data "aws_caller_identity" "current" {}

# The subnets RDS may place the database in: the two private ones.
resource "aws_db_subnet_group" "main" {
  name        = "sabe-dev"
  description = "SABE dev database subnets"
  subnet_ids  = aws_subnet.private[*].id
}

# PostgreSQL settings for the database. It starts with RDS's defaults for
# PostgreSQL 17 and gives SABE a place to change settings later.
resource "aws_db_parameter_group" "main" {
  name        = "sabe-dev"
  description = "SABE dev PostgreSQL settings"
  family      = "postgres17"
}

# The master password, read from SSM only while a plan or apply runs and never
# stored in the state.
ephemeral "aws_ssm_parameter" "database_password" {
  arn             = "arn:aws:ssm:us-east-1:${data.aws_caller_identity.current.account_id}:parameter/sabe/dev/database-password"
  with_decryption = true
}

# The database itself.
resource "aws_db_instance" "main" {
  identifier     = "sabe-dev"
  engine         = "postgres"
  engine_version = "17"
  instance_class = "db.t4g.small"

  allocated_storage     = 20
  max_allocated_storage = 100
  storage_type          = "gp3"
  storage_encrypted     = true

  db_name             = "sabe"
  username            = "sabe"
  password_wo         = ephemeral.aws_ssm_parameter.database_password.value
  password_wo_version = 1

  db_subnet_group_name   = aws_db_subnet_group.main.name
  parameter_group_name   = aws_db_parameter_group.main.name
  vpc_security_group_ids = [aws_security_group.database.id]
  publicly_accessible    = false
  multi_az               = false

  backup_retention_period    = 7
  auto_minor_version_upgrade = true
  apply_immediately          = true
  deletion_protection        = false
  skip_final_snapshot        = true
  copy_tags_to_snapshot      = true
}
