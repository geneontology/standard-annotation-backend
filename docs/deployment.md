# Deployment guide

This guide is for developers who operate SABE's `dev` environment on AWS. It explains
how the environment is built, how code reaches it, and how to investigate problems.

`dev` is available at <https://sabe-dev.geneontology.io>. Every commit on `main` that
passes CI is deployed there automatically. Its data is disposable.

The commands in this guide use the AWS CLI and Terraform. They expect AWS credentials
for the BBOP account (`162763300381`) in the `us-east-1` region, with the permissions of
the `sabe-operators` group. If you use more than one AWS profile, set `AWS_PROFILE`
before running them.

## What runs where

```mermaid
flowchart LR
    client[API client or browser] --> cloudflare[Cloudflare]
    cloudflare --> alb[Load balancer sabe-dev]
    subgraph vpc[VPC 10.20.0.0/16]
        subgraph public[Public subnets]
            alb --> web[web]
            worker[worker]
            scheduler[scheduler]
            redis[(redis)]
        end
        subgraph private[Private subnets]
            rds[(RDS PostgreSQL sabe-dev)]
        end
    end
    web --> redis
    scheduler --> redis
    redis --> worker
    web --> rds
    worker --> rds
```

A request to `sabe-dev.geneontology.io` goes to Cloudflare first. Route 53 holds a CNAME
record that points the name at Cloudflare, which is how GO's partial Cloudflare setup
works. Cloudflare then passes the request to the load balancer.

The load balancer is an AWS application load balancer named `sabe-dev`. It accepts HTTPS
on port 443 with an ACM certificate for `sabe-dev.geneontology.io`. It redirects plain
HTTP on port 80 to HTTPS. It only sends requests to web containers that answer its
health check of `GET /health`.

SABE's containers run on ECS with Fargate, in the cluster `sabe-dev`. The cluster has
four services, each running one task.

| Service     | What it does                                                    |
|-------------|-----------------------------------------------------------------|
| `web`       | Serves SABE's API.                                              |
| `worker`    | Runs jobs, such as reference data refreshes and QC reports.     |
| `scheduler` | Runs Celery Beat, which sends the scheduled jobs to the worker. |
| `redis`     | Carries messages between the other three.                       |

There is also a task definition named `sabe-dev-migrate`. It is not a service. A deploy
runs it once to update the database before the services change.

The database is RDS PostgreSQL 17 on a `db.t4g.small` instance named `sabe-dev`. It
starts with 20 GB of storage and grows automatically up to 100 GB. RDS keeps seven days
of backups.

Redis runs as a container, not as a managed AWS service. Other containers reach it at
`redis.sabe-dev.internal`, and it requires a password. It keeps nothing on disk, so
replacing it loses any queued messages. SABE's job records let it recover from that.

The other pieces are:

- Images are on Docker Hub as `geneontology/standard-annotation-backend`. Each image is
  tagged with its commit. Task definitions refer to images by digest.
- Secrets are in SSM Parameter Store under `/sabe/dev/`. ECS reads them when a container
  starts.
- Each container logs to its own CloudWatch log group, such as `/sabe/dev/web`. Logs are
  kept for 30 days. SABE writes its logs as JSON.
- CloudWatch alarms named `sabe-dev-*` send email through the SNS topic
  `sabe-dev-alarms`.

The containers run in public subnets and have public addresses. That lets them reach
Docker Hub, GitHub, and AWS without a NAT gateway. Security groups limit what can reach
each container. The load balancer accepts ports 443 and 80 from anywhere. Web accepts
port 8000 only from the load balancer. Redis and the database accept connections only
from the web, worker, scheduler, and migrate containers.

The IAM roles and the operator groups are not managed here. They live in GO's
`operations` repository. The roles are `sabe-ecs-task-execution`, `sabe-ecs-task`, and
`sabe-github-deploy`. Terraform looks them up but never changes them.

## Terraform

The Terraform configuration for `dev` is in `deploy/terraform/dev/`. Each file covers
one part of the environment.

| File                                              | Contents                                                                                            |
|---------------------------------------------------|-----------------------------------------------------------------------------------------------------|
| `network.tf`                                      | The VPC, subnets, and security groups                                                               |
| `database.tf`                                     | The RDS database                                                                                    |
| `containers.tf`                                   | The ECS cluster, Redis's private DNS name, the log groups, and settings shared by SABE's containers |
| `redis.tf`, `web.tf`, `worker.tf`, `scheduler.tf` | One service each                                                                                    |
| `migrate.tf`                                      | The migrate task definition                                                                         |
| `load_balancer.tf`                                | The load balancer, its certificate, and the DNS records                                             |
| `alarms.tf`                                       | The alarms and their email topic                                                                    |

Terraform keeps its state in the S3 bucket `go-workspace-sabe`, at the key
`dev/terraform.tfstate`. It locks the state while a plan or apply runs.

A few values are personal or are set by hand. They live in
`deploy/terraform/dev/terraform.tfvars`, which Git ignores. To create the file, copy
`terraform.tfvars.sample` and fill in these values.

- `image` is the SABE image that Terraform uses when it registers a task definition. It
  must be pinned by digest.
- `alarm_emails` lists the addresses that receive alarms. AWS sends each address an
  email to confirm the subscription.
- `github_oauth_client_id` is the client ID of the `dev` GitHub OAuth app.

Run Terraform through the recipes in `deploy/terraform/justfile`. Run them from that
directory, or from anywhere with `just -f deploy/terraform/justfile <recipe>`.

```bash
just init     # Once per checkout. Downloads the provider and connects to the state.
just check    # Checks formatting and validates the configuration.
just plan     # Shows what would change and saves the plan.
just apply    # Applies exactly the saved plan.
just output   # Prints the configuration's outputs, such as the load balancer's name.
```

Read every plan before you apply it. A plan that replaces a task definition is normal.
Task definition revisions cannot be edited, so any change registers a new one. A plan
that replaces the database or the load balancer is not normal, and should be
investigated first.

### Task definitions and deploys

Terraform and the deploy workflow both work with SABE's task definitions, and each owns
a different part of them.

Terraform owns everything except the image. That includes the commands, the CPU and
memory sizes, the settings, and the secrets.

The deploy workflow owns the image. For each task definition, it copies the latest
revision and changes only the image. It registers the copy as a new revision and moves
the service to it.

The services tell Terraform to ignore which revision they run and how many tasks they
want. That way, `terraform apply` never moves a service back to an older revision, and
never restarts a service that a deploy stopped on purpose.

As a result, a Terraform change to a SABE task definition takes effect at the next
deploy. To apply it sooner, run a deploy by hand, as described
in [Deploying by hand](#deploying-by-hand).

Redis is different. The deploy workflow never touches it. Terraform manages its task
definition and service alone, and a Terraform change to Redis takes effect when you
apply it.

## Secrets

Each secret is an SSM `SecureString` parameter. Secrets are created with the AWS CLI
from a file. That keeps each value off the command line, out of Terraform's state, and
out of Git. Task definitions list the parameters a container needs in `secrets`. They
never put a secret's value in `environment`.

| Parameter                              | Used by                               | Contents                                                       |
|----------------------------------------|---------------------------------------|----------------------------------------------------------------|
| `/sabe/dev/database-password`          | Terraform, as the RDS master password | 48 hexadecimal characters                                      |
| `/sabe/dev/database-url`               | web, worker, scheduler, migrate       | `postgresql+psycopg://sabe:<password>@<RDS address>:5432/sabe` |
| `/sabe/dev/redis-password`             | redis                                 | 48 hexadecimal characters                                      |
| `/sabe/dev/redis-url`                  | web, worker, scheduler, migrate       | `redis://:<password>@redis.sabe-dev.internal:6379/0`           |
| `/sabe/dev/application-secret`         | web, worker, scheduler, migrate       | 64 hexadecimal characters                                      |
| `/sabe/dev/github-oauth-client-secret` | web                                   | The `dev` OAuth app's client secret                            |
| `/sabe/dev/database-reader-password`   | people browsing the database          | 48 hexadecimal characters, for the `sabe_reader` login         |

Terraform needs the database password to create the database. It reads the password with
an ephemeral read and passes it to RDS as a write-only argument. The password is never
saved in the state.

The passwords are hexadecimal, so they need no escaping inside the URLs.

To create a parameter, first write its value to a file that only you can read. The file
must not end with a newline. Then give the file to the AWS CLI. This example creates the
Redis password and URL.

```bash
umask 077 && mkdir -p ~/sabe-secrets
openssl rand -hex 24 | tr -d '\n' > ~/sabe-secrets/redis-password
printf 'redis://:%s@redis.sabe-dev.internal:6379/0' \
  "$(cat ~/sabe-secrets/redis-password)" > ~/sabe-secrets/redis-url
aws ssm put-parameter --name /sabe/dev/redis-password --type SecureString \
  --value file://$HOME/sabe-secrets/redis-password
aws ssm put-parameter --name /sabe/dev/redis-url --type SecureString \
  --value file://$HOME/sabe-secrets/redis-url
rm -r ~/sabe-secrets
```

Run these commands in a terminal that you close afterwards. `umask 077` makes every new
file private to you for the rest of the shell's session. If the setting stays on, files
that Git creates in your checkout become private too, and Docker builds of SABE fail
because they cannot read them.

To change a secret, put a new value with `--overwrite`. Containers read secrets only
when they start, so the containers that use the secret then need replacing. For the SABE
services, run a deploy by hand. For Redis, run this command.

```bash
aws ecs update-service --cluster sabe-dev --service redis --force-new-deployment
```

Changing the database password takes two more steps. Raise `password_wo_version` in
`database.tf` and apply, which sends the new password to RDS. Then create a new
`database-url` with the new password.

## Building the environment from nothing

Some pieces need others to exist first, so the order of these steps matters.

1. Create the state bucket `go-workspace-sabe`. Turn versioning on and block public
   access. Then run `just init`.
2. Create the `dev` GitHub OAuth app in the `geneontology` organization. Its callback
   URL is `https://sabe-dev.geneontology.io/auth/github/callback`. The callback only
   needs to work once the public name exists, in step 7.
3. Create the parameters `database-password`, `redis-password`, `redis-url`,
   `application-secret`, and `github-oauth-client-secret`, as described in
   [Secrets](#secrets). Terraform's first plan fails with `ParameterNotFound` until
   `database-password` exists.
4. Push a SABE image to Docker Hub. Then fill in `terraform.tfvars`. Set `image` to the
   image's digest, `github_oauth_client_id` to the OAuth app's client ID, and
   `alarm_emails` to the addresses that should receive alarms.
5. Create the database, along with the network it needs. The database must exist
   before its URL can be stored, so target it on its own first.

   ```bash
   terraform -chdir=dev plan -target=aws_db_instance.main -out=dev.tfplan
   just apply
   ```

   Then create `database-url`, using the `database_address` output.
6. Run `just plan` and `just apply` to create everything else. Confirm the alarm
   subscriptions from the emails AWS sends. Then run a deploy by hand. Its migrate task
   creates the database schema and loads authorization data.
7. The apply in step 6 also created the Route 53 records that send
   `sabe-dev.geneontology.io` to Cloudflare. In Cloudflare's `geneontology.io` zone,
   add a proxied CNAME record named `sabe-dev`. Point it at the load balancer's DNS
   name, which `just output` shows. Until that record exists, requests to the name get
   an error page from Cloudflare. Cloudflare issues its own certificate for the name
   within a few minutes of the record being added.
8. Sign in at `/token-management` and create a token with the authorization "Admin
   access to all groups". Use it to load reference data through the admin API. You can
   also let the scheduler load it overnight.
9. Create the `sabe_reader` login for browsing the database, as described in [Creating
   the read-only login](#creating-the-read-only-login). The login lives in the database,
   so it has to be created again whenever the database is rebuilt.

## Deploys

The workflow `.github/workflows/deploy-dev.yml` deploys `main`. It runs automatically
when CI succeeds for a push to `main`. You can also run it by hand from the Actions tab.

Only one deploy runs at a time. A deploy that starts while another is running waits for
it to finish.

A deploy takes about 11 minutes. Most of that time is ECS starting each service's new
container and waiting until the container is healthy.

A deploy takes these steps.

1. It finds out which commit `dev` is running. The commit is recorded in the
   `org.opencontainers.image.revision` label of web's current task definition. If the
   commit being deployed does not include that commit in its history, the deploy does
   nothing. That keeps a deploy from moving `dev` back to an older commit.
2. It checks whether any pull request merged since that commit has the label
   `deploy: stop-first`.
3. It builds the image for `linux/amd64` and pushes it to Docker Hub.
4. It registers new revisions of the migrate, worker, scheduler, and web task
   definitions that use the new image.
5. In a stop-first deploy, it scales web, worker, and scheduler down to zero tasks.
6. It runs the migrate task. The task runs `alembic upgrade head`. If authorization has
   never been loaded, it then loads it. The task's log appears in the workflow's output.
   If the task fails, the deploy stops here, and no service changes.
7. It moves the worker, then the scheduler, then web to their new revisions. It updates
   one service at a time and waits until ECS reports that service's deployment complete.
   In a stop-first deploy, it also starts each service again with one task.

The worker goes first for a reason. By the time the new scheduler and web are running,
every worker is running the new code. So new code never hands a job to an old worker.

Web is replaced without a gap. ECS starts the new container and waits for the load
balancer to report it healthy. Only then does it stop the old one.

The scheduler and Redis work the other way. ECS stops the old container before it starts
the new one, so two never run at the same time.

If a new container keeps failing, ECS gives up and returns the service to its previous
revision. This is called a circuit-breaker rollback. When it happens, the deploy fails.

### Compatible releases and stop-first

In an ordinary deploy, old and new code use the database and Redis at the same time for
several minutes. The migration runs while the old code is still serving requests. Then
the services are replaced one at a time.

So each release must work alongside the previous release. Its migration must not break
the previous release's code. Both releases must also understand the same Celery task
names and messages, job types, and advisory lock keys.

When a release cannot work alongside the previous one, label its pull request
`deploy: stop-first` before merging it. Its deploy stops web, worker, and scheduler
before the migration runs, and starts them again afterwards. `dev` is unavailable for
about eight minutes. The outage lasts from the stop until the new web container is
healthy.

If the migration fails during a stop-first deploy, the services stay stopped until
someone fixes the problem. The next successful deploy starts them again. That deploy
also counts as stop-first, because the labeled pull request is still among the changes
it deploys.

### Deploying by hand

Run **Deploy dev** from the Actions tab, or use this command.

```bash
gh workflow run deploy-dev.yml --ref main \
  --repo geneontology/standard-annotation-backend
```

This deploys the current `main`. It is useful for applying a Terraform change to a task
definition. It is also useful for retrying a deploy that failed for a reason outside the
code.

### Rolling back

To roll back a release, revert its change on `main`. The revert is deployed like any
other merge. The deploy workflow never deploys an older image directly.

An ordinary release's migrations stay applied after a revert. That is safe, because each
release must work alongside the previous one.

A stop-first release is different. Its migration may need to be undone, and only the
newer image contains the migration's `downgrade()` function. So the downgrade must run
before the revert is deployed. Follow these steps.

1. Scale web, worker, and scheduler down to zero tasks.

   ```bash
   for service in web worker scheduler; do
     aws ecs update-service --cluster sabe-dev --service "$service" --desired-count 0 \
       > /dev/null
   done
   ```

2. Run the current migrate task definition with a downgrade command. The task uses the
   worker's network settings.

   ```bash
   network=$(aws ecs describe-services --cluster sabe-dev --services worker \
     --query 'services[0].networkConfiguration' --output json)
   task=$(aws ecs run-task --cluster sabe-dev --task-definition sabe-dev-migrate \
     --launch-type FARGATE --network-configuration "$network" \
     --overrides '{"containerOverrides": [{"name": "migrate",
       "command": ["alembic", "downgrade", "<previous revision>"]}]}' \
     --query 'tasks[0].taskArn' --output text)
   aws ecs wait tasks-stopped --cluster sabe-dev --tasks "$task"
   aws ecs describe-tasks --cluster sabe-dev --tasks "$task" \
     --query 'tasks[0].[containers[0].exitCode, stoppedReason]' --output text
   aws logs tail /sabe/dev/migrate --since 30m
   ```

   The exit code must be `0`. The log shows Alembic's downgrade steps.
3. Merge the revert with the `deploy: stop-first` label. Its deploy finds the database
   already at the older revision. It then starts the services with the older code.

## Investigating problems

### Logs

Each container writes to its own log group. For example:

```bash
aws logs tail /sabe/dev/web --since 30m --follow
aws logs tail /sabe/dev/worker --since 2h --format short
```

Jobs appear in the worker's log as Celery tasks named `sabe.job.run`. The task's
argument is the job's ID. To see the job's status, progress, and result, request
`GET /admin/jobs/{job_id}`.

### Services and tasks

This command shows each service's revision and how many tasks it wants and runs.

```bash
aws ecs describe-services --cluster sabe-dev --services web worker scheduler redis \
  --query 'services[].[serviceName, taskDefinition, desiredCount, runningCount]' \
  --output table
```

This command shows a service's recent events.

```bash
aws ecs describe-services --cluster sabe-dev --services worker \
  --query 'services[0].events[0:10].[createdAt, message]' --output text
```

The events say when ECS started or stopped tasks, and why. To see why a particular task
stopped, run `aws ecs describe-tasks` with `--query 'tasks[0].stoppedReason'`.

The worker and the scheduler each have a container health check. Their main process
writes a heartbeat file, and the check makes sure the file is recent. If the check keeps
failing, ECS replaces the container. Web has no container health check. The load
balancer's check of `/health` covers it instead.

You can open a shell in a running container. This needs AWS's Session Manager plugin for
the AWS CLI.

```bash
aws ecs execute-command --cluster sabe-dev --task <task ID> --container web \
  --interactive --command /bin/bash
```

### Browsing the database

The database has no public address, so a database client cannot reach it directly.
Instead, Session Manager forwards a port on your computer through a running web
container to the database. RDS sees the connection come from the web container, which
its security group already allows. Nothing is opened to the internet, and your AWS
permissions decide who can open the tunnel.

Browse as the `sabe_reader` login, not as the master user `sabe`. `sabe_reader` can read
every table but cannot change anything.

Opening the tunnel needs AWS's Session Manager plugin for the AWS CLI. Run these
commands in a terminal of their own, and leave it running while you use the database.

```bash
task=$(aws ecs list-tasks --cluster sabe-dev --service-name web \
  --query 'taskArns[0]' --output text)
runtime=$(aws ecs describe-tasks --cluster sabe-dev --tasks "$task" \
  --query 'tasks[0].containers[0].runtimeId' --output text)
address=$(aws rds describe-db-instances --db-instance-identifier sabe-dev \
  --query 'DBInstances[0].Endpoint.Address' --output text)
aws ssm start-session --target "ecs:sabe-dev_${task##*/}_${runtime}" \
  --document-name AWS-StartPortForwardingSessionToRemoteHost \
  --parameters "{\"host\":[\"$address\"],\"portNumber\":[\"5432\"],\"localPortNumber\":[\"15432\"]}"
```

The command prints `Waiting for connections...` once the tunnel is open. Stop it with
Ctrl-C. A deploy replaces the web container, which closes the tunnel. Run the commands
again to open a new one.

Then connect your database client with these settings.

| Setting  | Value                                                                    |
|----------|--------------------------------------------------------------------------|
| Host     | `localhost`                                                              |
| Port     | `15432`                                                                  |
| Database | `sabe`                                                                   |
| User     | `sabe_reader`                                                            |
| Password | The value of `/sabe/dev/database-reader-password`                        |
| SSL mode | `verify-ca`, with Amazon's RDS certificate bundle as the root certificate |

Download the certificate bundle once.

```bash
mkdir -p ~/.postgresql
curl -sS -o ~/.postgresql/rds-global-bundle.pem \
  https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem
```

The `verify-ca` mode checks that the server's certificate comes from Amazon's RDS
authority. The stricter `verify-full` mode would fail. It also compares the
certificate's name with the host, and through the tunnel the host is `localhost`.

To copy the password without displaying it, run this command and paste the result into
your client. Clear the clipboard afterwards with `pbcopy < /dev/null`.

```bash
aws ssm get-parameter --name /sabe/dev/database-reader-password --with-decryption \
  --query Parameter.Value --output text | tr -d '\n' | pbcopy
```

#### Creating the read-only login

`sabe_reader` exists in the database itself, not in Terraform or the migrations. Create
it once for each new database, as the master user `sabe`, through the tunnel.

1. Create the password and store it in SSM, as described in [Secrets](#secrets). Name
   the parameter `/sabe/dev/database-reader-password`.
2. Connect as `sabe` with `psql`. The master password is in
   `/sabe/dev/database-password`. If `psql` is installed, connect to the tunnel
   directly.

   ```bash
   psql "host=localhost port=15432 dbname=sabe user=sabe sslmode=require"
   ```

   Otherwise, use the `psql` in the PostgreSQL image that `docker-compose.yml` uses.
   The tunnel listens only on your computer's own loopback address, so the container
   has to reach that address. How it does so depends on how Docker runs.

   With Docker Desktop, on macOS or Windows, the name `host.docker.internal` reaches
   your computer's loopback address.

   ```bash
   docker run --rm -it postgres@sha256:18cfe3ef5e6815560c98237d6216d1e5119702fb0f3894c8785dd58b8bbe5d73 \
     psql "host=host.docker.internal port=15432 dbname=sabe user=sabe sslmode=require"
   ```

   With Docker Engine on Linux, run the container on the host's network. It then shares
   your computer's loopback address, and `localhost` reaches the tunnel.

   ```bash
   docker run --rm -it --network host postgres@sha256:18cfe3ef5e6815560c98237d6216d1e5119702fb0f3894c8785dd58b8bbe5d73 \
     psql "host=localhost port=15432 dbname=sabe user=sabe sslmode=require"
   ```

3. Create the login and give it read access.

   ```sql
   CREATE ROLE sabe_reader LOGIN;
   GRANT pg_read_all_data TO sabe_reader;
   \password sabe_reader
   ```

   `pg_read_all_data` is a role built into PostgreSQL. Its members can read every
   table, including tables that later migrations add. `\password` asks for the new
   password and sends only a hash of it. So the password never appears in a SQL
   statement or in the database's logs.

### Alarms

| Alarm                            | Fires when                                                                                         |
|----------------------------------|----------------------------------------------------------------------------------------------------|
| `sabe-dev-<service>-not-running` | A service has no running container. There is one alarm each for web, worker, scheduler, and redis. |
| `sabe-dev-web-unhealthy`         | The load balancer has counted a web container as unhealthy for five minutes.                       |
| `sabe-dev-web-server-errors`     | SABE answered more than five requests with a 5xx status in five minutes.                           |
| `sabe-dev-database-storage-low`  | The database has less than 1 GiB of free storage.                                                  |
| `sabe-dev-database-memory-low`   | The database has had less than 200 MiB of free memory for 15 minutes.                              |

Each alarm sends one email when it fires and another when it clears.

The not-running alarms take a while to fire. ECS reports a metric for each service every
minute while one of its containers runs. When no container runs, the reports stop.
CloudWatch waits for late reports before it treats them as missing. As a result, a
not-running alarm fires about 13 minutes after a service's last container stops. A crash
that ECS recovers from within a few minutes does not set it off, and neither does a
stop-first deploy.

### Cloudflare

Cloudflare does not cache SABE's responses. Responses carry the header
`cf-cache-status: DYNAMIC`.

Cloudflare's Browser Integrity Check is turned off for `sabe-dev.geneontology.io`. The
check is meant for websites, and it rejects some ordinary API clients. For example, it
answered requests from Python's standard `urllib` library with `403` and the body
`error code: 1010`. If a client gets that answer from `dev` again, the check has been
turned back on, and the request never reached SABE.

### Scheduled jobs

The scheduler uses SABE's default schedules, in UTC, for everything except annotation
refreshes. The current annotation sources are only a stopgap, as `config/sources.yaml`
explains. So the scheduler refreshes annotations only on the first day of each quarter.
To refresh annotations at another time, start a refresh through the admin API.
