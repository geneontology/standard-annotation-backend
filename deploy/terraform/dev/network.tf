# SABE dev gets a VPC of its own, with a public and a private subnet in each of two
# availability zones. The internet gateway and route table make the public subnets
# public, and a security group acts as the firewall for each kind of resource. The
# load balancer and the ECS tasks run in the public subnets, and only the database
# runs in the private ones, which have no route to the internet. The internet can
# reach the load balancer and nothing else.

# Look up the region's availability zones that are currently usable.
data "aws_availability_zones" "available" {
  state = "available"
}

# SABE uses the first two available zones, because the load balancer and RDS each
# require subnets in at least two.
locals {
  zones = slice(data.aws_availability_zones.available.names, 0, 2)
}

# SABE's private network. All its addresses are in 10.20.0.0/16.
resource "aws_vpc" "main" {
  cidr_block           = "10.20.0.0/16"
  enable_dns_support   = true
  enable_dns_hostnames = true

  tags = {
    Name = "sabe-dev"
  }
}

# The VPC's connection to the internet, used only by the public subnets' route table.
resource "aws_internet_gateway" "main" {
  vpc_id = aws_vpc.main.id

  tags = {
    Name = "sabe-dev"
  }
}

# Two public subnets, one per zone (10.20.0.0/24 and 10.20.1.0/24), for the load
# balancer and the ECS tasks.
resource "aws_subnet" "public" {
  count = 2

  vpc_id            = aws_vpc.main.id
  cidr_block        = cidrsubnet(aws_vpc.main.cidr_block, 8, count.index)
  availability_zone = local.zones[count.index]

  tags = {
    Name = "sabe-dev-public-${local.zones[count.index]}"
  }
}

# Two private subnets, one per zone (10.20.10.0/24 and 10.20.11.0/24), for the
# database only. They have no route to the internet.
resource "aws_subnet" "private" {
  count = 2

  vpc_id            = aws_vpc.main.id
  cidr_block        = cidrsubnet(aws_vpc.main.cidr_block, 8, count.index + 10)
  availability_zone = local.zones[count.index]

  tags = {
    Name = "sabe-dev-private-${local.zones[count.index]}"
  }
}

# The public subnets send anything addressed outside the VPC to the internet gateway.
resource "aws_route_table" "public" {
  vpc_id = aws_vpc.main.id

  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.main.id
  }

  tags = {
    Name = "sabe-dev-public"
  }
}

# Attach the public route table to both public subnets.
resource "aws_route_table_association" "public" {
  count = 2

  subnet_id      = aws_subnet.public[count.index].id
  route_table_id = aws_route_table.public.id
}

# The load balancer's firewall is the only one that accepts traffic from the internet.
resource "aws_security_group" "load_balancer" {
  name        = "sabe-dev-load-balancer"
  description = "SABE dev load balancer"
  vpc_id      = aws_vpc.main.id
}

# The web tasks' firewall accepts Uvicorn traffic from the load balancer only.
resource "aws_security_group" "web" {
  name        = "sabe-dev-web"
  description = "SABE dev web tasks"
  vpc_id      = aws_vpc.main.id
}

# The worker, scheduler, and migrate tasks share a firewall that accepts no inbound
# traffic.
resource "aws_security_group" "jobs" {
  name        = "sabe-dev-jobs"
  description = "SABE dev worker, scheduler, and migrate tasks"
  vpc_id      = aws_vpc.main.id
}

# The Redis task's firewall accepts connections from SABE's tasks only.
resource "aws_security_group" "redis" {
  name        = "sabe-dev-redis"
  description = "SABE dev Redis task"
  vpc_id      = aws_vpc.main.id
}

# The database's firewall accepts connections from SABE's tasks only.
resource "aws_security_group" "database" {
  name        = "sabe-dev-database"
  description = "SABE dev RDS database"
  vpc_id      = aws_vpc.main.id
}

# Names for the security groups, so the rule blocks below can loop over them.
locals {
  security_groups = {
    load_balancer = aws_security_group.load_balancer.id
    web           = aws_security_group.web.id
    jobs          = aws_security_group.jobs.id
    redis         = aws_security_group.redis.id
    database      = aws_security_group.database.id
  }

  # The tasks that run SABE's code, and so connect to Redis and the database.
  sabe_task_groups = {
    web  = aws_security_group.web.id
    jobs = aws_security_group.jobs.id
  }
}

# Every group may make outbound connections anywhere. Terraform removes AWS's default
# allow-all outbound rule from the groups it creates, so this rule restores it.
resource "aws_vpc_security_group_egress_rule" "all" {
  for_each = local.security_groups

  security_group_id = each.value
  ip_protocol       = "-1"
  cidr_ipv4         = "0.0.0.0/0"
}

# The load balancer accepts HTTPS (443) and HTTP (80) from anywhere, and HTTP only
# redirects to HTTPS.
resource "aws_vpc_security_group_ingress_rule" "load_balancer" {
  for_each = { https = 443, http = 80 }

  security_group_id = aws_security_group.load_balancer.id
  ip_protocol       = "tcp"
  from_port         = each.value
  to_port           = each.value
  cidr_ipv4         = "0.0.0.0/0"
}

# The web tasks accept port 8000 from the load balancer only.
resource "aws_vpc_security_group_ingress_rule" "web" {
  security_group_id            = aws_security_group.web.id
  ip_protocol                  = "tcp"
  from_port                    = 8000
  to_port                      = 8000
  referenced_security_group_id = aws_security_group.load_balancer.id
}

# Redis accepts port 6379 from the web and jobs tasks only.
resource "aws_vpc_security_group_ingress_rule" "redis" {
  for_each = local.sabe_task_groups

  security_group_id            = aws_security_group.redis.id
  ip_protocol                  = "tcp"
  from_port                    = 6379
  to_port                      = 6379
  referenced_security_group_id = each.value
}

# The database accepts port 5432 from the web and jobs tasks only.
resource "aws_vpc_security_group_ingress_rule" "database" {
  for_each = local.sabe_task_groups

  security_group_id            = aws_security_group.database.id
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
  referenced_security_group_id = each.value
}
