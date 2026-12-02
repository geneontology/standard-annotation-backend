# This file holds SABE dev's public entrance. An application load balancer in the
# public subnets accepts HTTPS on port 443 with a certificate for
# `sabe-dev.geneontology.io`, redirects plain HTTP to HTTPS, and passes requests to the
# web containers on port 8000. AWS issues the certificate after it finds a DNS record
# that Terraform adds to the `geneontology.io` zone in Route 53.

# The public `geneontology.io` zone in Route 53. It will hold the certificate's DNS
# record now and SABE dev's public name once it goes live.
data "aws_route53_zone" "geneontology" {
  name         = "geneontology.io"
  private_zone = false
}

# The certificate for `sabe-dev.geneontology.io`. AWS issues it once it finds the DNS
# record below, and renews it automatically for as long as that record stays in place.
resource "aws_acm_certificate" "main" {
  domain_name       = "sabe-dev.geneontology.io"
  validation_method = "DNS"

  lifecycle {
    create_before_destroy = true
  }
}

# The name and value AWS asks to find in DNS before it issues the certificate.
locals {
  certificate_check = one(aws_acm_certificate.main.domain_validation_options)
}

# The DNS record that shows AWS that whoever requested the certificate controls
# `geneontology.io`.
resource "aws_route53_record" "certificate_validation" {
  zone_id = data.aws_route53_zone.geneontology.zone_id
  name    = local.certificate_check.resource_record_name
  type    = local.certificate_check.resource_record_type
  records = [local.certificate_check.resource_record_value]
  ttl     = 300
}

# Waits until AWS has issued the certificate, so the HTTPS listener never uses one
# that isn't valid yet.
resource "aws_acm_certificate_validation" "main" {
  certificate_arn         = aws_acm_certificate.main.arn
  validation_record_fqdns = [aws_route53_record.certificate_validation.fqdn]
}

# The load balancer, reachable from the internet in both public subnets.
resource "aws_lb" "main" {
  name               = "sabe-dev"
  load_balancer_type = "application"
  internal           = false
  subnets            = aws_subnet.public[*].id
  security_groups    = [aws_security_group.load_balancer.id]
}

resource "aws_lb_target_group" "web" {
  name                 = "sabe-dev-web"
  vpc_id               = aws_vpc.main.id
  target_type          = "ip"
  protocol             = "HTTP"
  port                 = 8000
  deregistration_delay = 30

  health_check {
    path                = "/health"
    matcher             = "200"
    interval            = 15
    timeout             = 5
    healthy_threshold   = 2
    unhealthy_threshold = 3
  }
}

# Accepts HTTPS on port 443 and forwards every request to the web containers.
resource "aws_lb_listener" "https" {
  load_balancer_arn = aws_lb.main.arn
  port              = 443
  protocol          = "HTTPS"
  ssl_policy        = "ELBSecurityPolicy-TLS13-1-2-2021-06"
  certificate_arn   = aws_acm_certificate_validation.main.certificate_arn

  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.web.arn
  }
}

# Answers plain HTTP on port 80 with a permanent redirect to the same address over
# HTTPS.
resource "aws_lb_listener" "http" {
  load_balancer_arn = aws_lb.main.arn
  port              = 80
  protocol          = "HTTP"

  default_action {
    type = "redirect"

    redirect {
      protocol    = "HTTPS"
      port        = "443"
      status_code = "HTTP_301"
    }
  }
}

# SABE dev's public name. In Cloudflare's partial setup for `geneontology.io`, Route 53
# points the name at Cloudflare, which answers visitors and passes their requests on
# to the load balancer.
resource "aws_route53_record" "public" {
  zone_id = data.aws_route53_zone.geneontology.zone_id
  name    = "sabe-dev.geneontology.io"
  type    = "CNAME"
  ttl     = 300
  records = ["sabe-dev.geneontology.io.cdn.cloudflare.net"]
}

# Hands the certificate checks for SABE dev's public name to Cloudflare, so Cloudflare
# can obtain and renew the certificate it shows visitors.
resource "aws_route53_record" "cloudflare_certificate" {
  zone_id = data.aws_route53_zone.geneontology.zone_id
  name    = "_acme-challenge.sabe-dev.geneontology.io"
  type    = "CNAME"
  ttl     = 300
  records = ["sabe-dev.geneontology.io.e3df2d1704273d51.dcv.cloudflare.com"]
}
