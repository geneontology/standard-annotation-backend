# These values are published after each `apply` and shown by `just output`.
# Resources in this configuration refer to each other directly, so outputs exist
# for people and tools outside it, such as running the migrate task by hand or
# giving Seth the load balancer's DNS name.

# The VPC's ID, for finding SABE's network in the console and CLI.
output "vpc_id" {
  description = "ID of the SABE dev VPC."
  value       = aws_vpc.main.id
}

# The public subnets' IDs, needed to run one-off tasks such as the migrate task.
output "public_subnet_ids" {
  description = "IDs of the public subnets, one per availability zone."
  value       = aws_subnet.public[*].id
}

# The private subnets' IDs, where the database lives.
output "private_subnet_ids" {
  description = "IDs of the private subnets, one per availability zone, used by RDS."
  value       = aws_subnet.private[*].id
}

# Every security group's ID by role, needed to run one-off tasks and to check rules.
output "security_group_ids" {
  description = "IDs of the security groups: load_balancer, web, jobs, redis, database."
  value       = local.security_groups
}

# The database's hostname, needed to build `/sabe/dev/database-url`.
output "database_address" {
  description = "Hostname of the SABE dev database."
  value       = aws_db_instance.main.address
}

# The database's port.
output "database_port" {
  description = "Port of the SABE dev database."
  value       = aws_db_instance.main.port
}

# The load balancer's own DNS name. It is given to Cloudflare as the origin when
# SABE dev goes live, and until then it is how to reach SABE dev.
output "load_balancer_dns_name" {
  description = "DNS name of the SABE dev load balancer."
  value       = aws_lb.main.dns_name
}
