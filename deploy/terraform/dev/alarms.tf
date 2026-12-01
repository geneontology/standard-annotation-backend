# Alarms tell configured recipients by email when SABE dev needs attention. They watch
# metrics that AWS already collects at no charge from ECS, the load balancer, and
# RDS. Each alarm sends an email to the `sabe-dev-alarms` topic both when it fires
# and when it clears.

# The topic every alarm sends to. Each confirmed email subscription receives a copy.
resource "aws_sns_topic" "alarms" {
  name = "sabe-dev-alarms"
}

# One email subscription for each address in `alarm_emails`. AWS sends each address a
# confirmation link, and no alarm reaches the address until the link is followed.
resource "aws_sns_topic_subscription" "alarm_email" {
  for_each = toset(var.alarm_emails)

  topic_arn = aws_sns_topic.alarms.arn
  protocol  = "email"
  endpoint  = each.value
}

# Fires when a service has had no running container for five minutes. ECS reports a
# service's memory use every minute while any of its containers runs, so five minutes
# without a report means none ran. Each service wants one container, so none running
# is the same as fewer than it wants.
resource "aws_cloudwatch_metric_alarm" "service_not_running" {
  for_each = toset(["web", "worker", "scheduler", "redis"])

  alarm_name        = "sabe-dev-${each.key}-not-running"
  alarm_description = "No ${each.key} container has run in SABE dev for 5 minutes."
  namespace         = "AWS/ECS"
  metric_name       = "MemoryUtilization"
  dimensions = {
    ClusterName = aws_ecs_cluster.main.name
    ServiceName = each.key
  }
  statistic           = "SampleCount"
  period              = 60
  evaluation_periods  = 5
  comparison_operator = "LessThanThreshold"
  threshold           = 1
  treat_missing_data  = "breaching"
  alarm_actions       = [aws_sns_topic.alarms.arn]
  ok_actions          = [aws_sns_topic.alarms.arn]
}

# Fires when the load balancer has counted a web container as unhealthy for five
# minutes in a row.
resource "aws_cloudwatch_metric_alarm" "web_unhealthy" {
  alarm_name        = "sabe-dev-web-unhealthy"
  alarm_description = "A SABE dev web container has failed its health check for 5 minutes."
  namespace         = "AWS/ApplicationELB"
  metric_name       = "UnHealthyHostCount"
  dimensions = {
    LoadBalancer = aws_lb.main.arn_suffix
    TargetGroup  = aws_lb_target_group.web.arn_suffix
  }
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 5
  comparison_operator = "GreaterThanThreshold"
  threshold           = 0
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alarms.arn]
  ok_actions          = [aws_sns_topic.alarms.arn]
}

# Fires when SABE's API answered more than five requests with a server error in five
# minutes.
resource "aws_cloudwatch_metric_alarm" "web_server_errors" {
  alarm_name        = "sabe-dev-web-server-errors"
  alarm_description = "SABE dev's API returned more than 5 server errors (5xx) in 5 minutes."
  namespace         = "AWS/ApplicationELB"
  metric_name       = "HTTPCode_Target_5XX_Count"
  dimensions = {
    LoadBalancer = aws_lb.main.arn_suffix
    TargetGroup  = aws_lb_target_group.web.arn_suffix
  }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  comparison_operator = "GreaterThanThreshold"
  threshold           = 5
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alarms.arn]
  ok_actions          = [aws_sns_topic.alarms.arn]
}

# Fires when the database has less than 1 GiB of free storage. RDS grows the storage
# by itself when less than a tenth of it is free, so this only fires when that growth
# has not kept up or has reached its 100 GB limit.
resource "aws_cloudwatch_metric_alarm" "database_storage_low" {
  alarm_name          = "sabe-dev-database-storage-low"
  alarm_description   = "SABE dev's database has less than 1 GiB of free storage."
  namespace           = "AWS/RDS"
  metric_name         = "FreeStorageSpace"
  dimensions          = { DBInstanceIdentifier = aws_db_instance.main.identifier }
  statistic           = "Minimum"
  period              = 300
  evaluation_periods  = 1
  comparison_operator = "LessThanThreshold"
  threshold           = 1024 * 1024 * 1024
  alarm_actions       = [aws_sns_topic.alarms.arn]
  ok_actions          = [aws_sns_topic.alarms.arn]
}

# Fires when the database server has had less than 200 MiB of free memory for fifteen
# minutes.
resource "aws_cloudwatch_metric_alarm" "database_memory_low" {
  alarm_name          = "sabe-dev-database-memory-low"
  alarm_description   = "SABE dev's database has had less than 200 MiB of free memory for 15 minutes."
  namespace           = "AWS/RDS"
  metric_name         = "FreeableMemory"
  dimensions          = { DBInstanceIdentifier = aws_db_instance.main.identifier }
  statistic           = "Average"
  period              = 300
  evaluation_periods  = 3
  comparison_operator = "LessThanThreshold"
  threshold           = 200 * 1024 * 1024
  alarm_actions       = [aws_sns_topic.alarms.arn]
  ok_actions          = [aws_sns_topic.alarms.arn]
}
