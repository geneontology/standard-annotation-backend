# Standard Annotation Backend

The Standard Annotation Backend (SABE, pronounced /ˈsabe/ or "SAH-beh", like the
Spanish word *sabe*) is a Python service for storing and managing Gene Ontology standard
annotations.

## Set up a local development environment

The supported environment uses Docker Compose and
[`just`](https://just.systems/man/en/packages.html). Install Git, a recent version of
Docker with Compose support, and `just`, then confirm `just` is available:

```bash
just --version
```

Clone the repository, enter its directory, and prepare the project:

```bash
just setup
```

This creates `.env` from `.env.example` when needed, builds the application and
development images, and applies database migrations. It does not replace an existing
`.env` file. Local settings live in `.env`; `.env.example` contains development
defaults.

Start the web application, PostgreSQL, Redis, the background worker, and the scheduler:

```bash
just up
```

Check that the application is running:

```bash
curl http://localhost:8000/health
```

The response should be `{"status":"ok"}`. Open Swagger UI at
<http://localhost:8000/docs> or inspect the OpenAPI document at
<http://localhost:8000/openapi.json>.

The web container reloads when files under `src/` change. Restart the worker and
scheduler after changing background-job code. Follow web application logs with:

```bash
just logs
```

Apply new database migrations explicitly:

```bash
just migrate
```

Stop the environment without deleting PostgreSQL data:

```bash
just down
```

## Refresh reference data

SABE keeps five kinds of reference data current: authorization (go-site `users.yaml`),
GO Rule data (six other go-site metadata files), ontologies (GO, NCBITaxon, and the
ontologies used in annotation extensions), entity catalogs (GPI files), and group
annotations (GPAD files). Their sources are configured in `config/sources.yaml`.
`SABE_SOURCES_FILE` can be used to point to a different file. Each entry is a `github`
source (`repository`, `ref`, `path`) or an `https` source (`url`). The `rules` entry
is a `github` source with only `repository` and `ref`, because SABE reads a fixed set
of files from it.

After setup, load authorization into the local database so you can sign in and create
tokens:

```bash
just refresh authorization
```

Annotation creates and updates are validated against the GO Rule data, every configured
ontology, and the entity catalogs, so load them before writing annotations:

```bash
just refresh rules
just refresh entity
just refresh ontology
```

`just refresh KIND [SOURCE]` refreshes `authorization`, `rules`, `ontology`, `entity`,
or `annotation` sources in a one-off container and prints one line per job. Omit
`SOURCE` to refresh every configured source of that kind. Authorization and rules each
have a single source, so they take no `SOURCE`.

When `just up` is running, the scheduler refreshes each kind on a UTC cron schedule:
`SABE_AUTHORIZATION_REFRESH_CRON`, `SABE_RULES_REFRESH_CRON`,
`SABE_ONTOLOGY_REFRESH_CRON`, `SABE_ENTITY_REFRESH_CRON`, and
`SABE_ANNOTATION_REFRESH_CRON`. It runs the nightly annotation QC report on
`SABE_QC_REPORT_CRON`. With an `admin/global` bearer token, you can also
start a refresh and follow its job through the API:

```bash
curl -X POST \
  -H "Authorization: Bearer ${SABE_API_TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{"source_key":"go"}' \
  http://localhost:8000/admin/ontology-refreshes

curl -H "Authorization: Bearer ${SABE_API_TOKEN}" \
  http://localhost:8000/admin/jobs/<job_id>
```

To find jobs that no request returned, such as scheduled refreshes and their follow-ups,
use `GET /admin/jobs`. The [job guide](docs/jobs.md#finding-jobs) lists its filters.

The routes are `/admin/authorization-refreshes`, `/admin/rules-refreshes`,
`/admin/ontology-refreshes`, `/admin/entity-refreshes`, and
`/admin/annotation-refreshes`. The authorization and rules routes take no body. For
the others, send `{}` to refresh every configured source or `{"source_key": "<key>"}`
for one.

GPAD annotation sources are configured in the `annotations` section of
`config/sources.yaml`. Each refresh replaces all annotations of the source's group. To
move a group to SABE management permanently, a global admin sends
`POST /admin/annotation-cutovers` with the source key.

## Create and manage bearer tokens

Configure a GitHub OAuth app with this callback URL for local development:

```text
http://localhost:8000/auth/github/callback
```

Set its client ID and secret in `.env` as `SABE_GITHUB_OAUTH_CLIENT_ID` and
`SABE_GITHUB_OAUTH_CLIENT_SECRET`. After refreshing authorization and starting SABE,
open the API tokens page at <http://localhost:8000/token-management> and sign in with an
authorized GitHub account.

The page creates tokens for one of the signed-in user's current authorizations, lists
token metadata, and revokes existing tokens. A newly created bearer token is shown only
once, so copy it to secure storage before closing the confirmation.

## View QC reports

Open <http://localhost:8000/qc-reports> and sign in with GitHub. If you hold more than
one authorization, choose the one to read reports with. There are three pages.

- `/qc-reports` lists the reports, newest first.
- `/qc-reports/{report_id}` shows one report's counts by group and by issue type, and
  the reference data it used.
- `/qc-reports/{report_id}/findings` lists one report's findings. You can filter them by
  issue type and by group.

Each page has its own URL, so you can share a link to what you are reading.

## Use a bearer token

Keep tokens out of source files, logs, URLs, and shell history. Assuming an issued token
is already stored in `SABE_API_TOKEN`, send it in the `Authorization` header:

```bash
curl -H "Authorization: Bearer ${SABE_API_TOKEN}" \
  http://localhost:8000/annotations
```

Swagger UI also accepts an issued token through its **Authorize** control.

## Run tests

Run the complete test suite:

```bash
just test
```

Pass paths or other pytest arguments after the recipe to run a subset:

```bash
just test tests/unit/test_permissions.py
```

Tests reset the database configured by `SABE_TEST_DATABASE_URL`; always use a disposable
database whose name ends in `_test`.

## Run contributor checks

Run formatting, lint, and static type checks:

```bash
just check
```

Run `just` with no recipe to see all available project commands.

## Versioning

Release tags use `vMAJOR.MINOR.PATCH`, such as `v0.2.0`. Display the version for the
current checkout with:

```bash
just version
```

## Architecture

SABE separates HTTP handling, application operations, and database access into layers:

```text
HTTP route → service → unit of work → repository → PostgreSQL
```

Routes in `src/standard_annotation_backend/api/routes/` are grouped into modules named
after the resource they expose. They translate between HTTP and the application by
parsing paths, query parameters, headers, and request bodies; calling a service; and
constructing the appropriate response. HTTP concepts such as status codes and `ETag`
headers should remain in this layer.

Services carry out complete application operations, such as creating an annotation or
reading its version history. They validate input, coordinate calls to repositories,
record the identity responsible for a change, and commit only after the entire operation
succeeds. A unit of work provides a service with repositories that share one database
transaction and rolls back uncommitted changes when the operation fails.

Repositories contain the persistence details. They build SQLAlchemy queries, read and
write database records, maintain version and search records, and use database locks when
an operation must remain correct under concurrent requests. They may flush changes so
database errors appear promptly, but the calling service decides when to commit the
transaction.

When deciding where new code belongs:

- Put HTTP parsing and response formatting in a route.
- Put operation workflow, validation, and transaction coordination in a service.
- Put SQL, record storage, querying, and concurrency control in a repository.
- Put rules that require neither HTTP nor a database in the domain layer.

Some rules cross a layer boundary. Duplicate prevention, for example, is part of the
application's behavior, but its database check and write must occur together under a
repository lock to prevent two concurrent requests from creating the same annotation.

[`ARCHITECTURE.md`](ARCHITECTURE.md) describes the design in more detail, and the
[glossary](docs/glossary.md) defines the terms SABE uses. The
[deployment guide](docs/deployment.md) describes the `dev` environment on AWS and how
code reaches it.
