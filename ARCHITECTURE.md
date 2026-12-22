# New Standard Annotation Backend

This document proposes an architecture for a stable, initial version of the new Standard
Annotation Backend (SABE). It is intended as a starting point for technical review and
team discussion, not as a final implementation plan. The [glossary](docs/glossary.md)
defines the terms it uses.

## Resources

* A human-readable definition of standard annotations can be found
  here: [https://geneontology.org/docs/go-annotations/\#standard-go-annotations](https://geneontology.org/docs/go-annotations/#standard-go-annotations)
* A standard annotation is essentially one line from a GPAD file (along with the
  associated line from a GPI file). The format of these files is specified
  here: [https://github.com/geneontology/go-annotation/blob/master/specs/gpad-gpi-2-0.md](https://github.com/geneontology/go-annotation/blob/master/specs/gpad-gpi-2-0.md)
* New SABE project
  issue: [https://github.com/geneontology/project-management/issues/130](https://github.com/geneontology/project-management/issues/130)
  (contains links to a few older brainstorming documents)

## Scope and Goals

SABE is a *de novo* replacement for GO's current standard annotation storage and access
patterns. It is intended to be a long-term maintainable backend service that owns
Standard Annotation records, exposes them through a stable programmatic API, supports
reviewable change-set and direct mutation operations, and can derive GPAD/GPI-style
outputs from its database.

Once a group has been cut over, SABE is authoritative for that group's Standard
Annotation records and their lifecycle (creation, modification, deletion). Until then,
the group's imported GPAD source remains authoritative and its refresh may discard
SABE-side annotation records and their history as described below. SABE stores
references to external identifiers, ontology terms, evidence terms, publications, and
gene products, but it is explicitly not authoritative for those external resources.
External metadata may be cached for display, search, validation, or export support, but
those caches are not the source of truth.

Primary goals:

* Define a LinkML-based core Standard Annotation model.
* Provide a conventional JSON-over-HTTP API documented
  with [OpenAPI](https://www.openapis.org/).
* Store annotations in PostgreSQL using a relational-first model with JSONB snapshots.
* Support both
  direct [CRUD](https://en.wikipedia.org/wiki/Create,_read,_update_and_delete#RESTful_APIs)
  writes and reviewable [JSON Patch](https://jsonpatch.com/)\-based change sets.
* Preserve immutable annotation versions and first-class audit events.
* Support asynchronous GPAD annotation refresh and per-group cutover jobs, and (planned)
  GPAD/GPI export jobs.
* Support semantic validation and reporting.
* Prevent direct creates, direct updates, and accepted create/update change sets from
  creating duplicate annotations under a defined pairwise policy.
* Use GitHub OAuth as an identity provider and a simple role/scope model for
  authorization.
* Fit into GO's AWS/container deployment ecosystem.

Non-goals:

* Redesigning the Standard Annotation Editor (SAE) or optimizing SABE around the current
  editor/backend contract.
* Replacing ontology services, publication systems, gene product databases, or external
  identifier authorities.
* Treating GPAD/GPI files as the long-term source of truth.
* Automatically applying stale concurrent change sets.
* Encoding application internals such as jobs, audit logs, and authorization rules in
  LinkML.

## Architecture Overview

The recommended architecture is a conservative Python service stack:

* [FastAPI](https://fastapi.tiangolo.com/) for the HTTP API and OpenAPI documentation.
* [Pydantic](https://pydantic.dev/docs/validation/latest/get-started/) for API request
  and response models.
* [LinkML](https://linkml.io/linkml/) for the canonical Standard Annotation domain
  schema.
* [SQLAlchemy](https://www.sqlalchemy.org/)
  and [Alembic](https://alembic.sqlalchemy.org/en/latest/) for database models and
  migrations.
* [PostgreSQL](https://www.postgresql.org/) as the authoritative database.
* JSONB columns for full annotation snapshots and selected flexible metadata.
* [Celery](https://docs.celeryq.dev/en/stable/index.html) workers with Redis for
  asynchronous import/export, reference data refresh, and reporting jobs.
* S3-compatible object storage for import files, export files, and large job artifacts.

This approach keeps the operational and application stack based on widely used and
maintained technologies, using LinkML where it has direct value.

## Data Model and Schema

### Schema Definition and Usage

SABE should use LinkML as the schema definition language for the core Standard
Annotation data model. The LinkML schema should describe what a valid Standard
Annotation is:
required fields, optional fields, cardinality, identifier formats, controlled values,
documentation, and schema versioning.

The LinkML schema should stay focused on the domain objects. It should not model SABE
internals such as users, jobs, audit events, change-set state, derived database values,
or authorization. Those are application concerns.

The Standard Annotation LinkML schema should be developed in the standalone [
`geneontology/go-standard-annotation-schema`](https://github.com/geneontology/go-standard-annotation-schema)
repository outside the SABE codebase. SABE should consume generated artifacts, including
Pydantic models and JSON Schema definitions, from a pinned version of the PyPI package
published by that repository. Keeping the artifacts together in one versioned package
gives SABE a single schema dependency without making the SABE repository the
authoritative home for the schema.

Generated LinkML artifacts should be used by SABE where appropriate:

* JSON Schema or related validation artifacts for the canonical annotation payload.
* Pydantic models for request/response definitions.
* Documentation outputs for developers and collaborators.
* SQLAlchemy or SQL DDL output as a design aid or starting point, not as the
  authoritative persistence model.

The database models should be hand-authored using SQLAlchemy and Alembic, informed by
the LinkML model but not directly derived from it. The database needs to represent
application concerns such as versioning, change sets, audit events, jobs, authorization,
indexes, and migrations; those concerns do not belong in the core Standard Annotation
LinkML schema.

### Identifiers

A Standard Annotation record should store references to external entities as
identifiers, usually CURIEs or provider-specific IDs. Examples include gene product IDs,
GO terms, ECO terms, and references such as PMIDs. SABE may cache labels or lookup
metadata, but the annotation model itself should remain identifier reference-based.

Existing annotations do not have stable IDs, so SABE must assign them. SABE annotation
identifiers are backend-generated UUIDs stored as SABE metadata outside the Standard
Annotation payload. They should not be added to the core Standard Annotation LinkML
schema.

### Validation

SABE validates every annotation it would write in two stages. Structural validation
checks the payload against the Standard Annotation schema and applies to every write,
including each GPAD import row. Semantic validation checks a structurally valid
annotation against the active entity catalogs, the configured ontologies, the go-site
rule data, and SABE's other annotations: the subject must be an active entity, every
identifier with a configured ontology's prefix must be a current term of it, no other
active annotation may be a duplicate, and the annotation must satisfy every
write-blocking GO Rule. Client creates and updates, direct or through an accepted change
set, must produce an annotation with no semantic issues; deletes and GPAD imports are
never semantically checked. Both stages report through one error, `invalid_annotation`
(`invalid_change_set` for acceptance), which lists every issue the stage found. The
[annotation validation guide](docs/annotation-validation.md) describes the checks, issue
types, and errors.

One service, the annotation validator, runs both stages for every caller: direct
writes, change-set preview and acceptance, term replacement, and QC reports. Facts are
gathered by a repository and every check is a pure domain function. A write must lock
the annotation, have the validator check it while the locks are held, and pass the
validator's result to the repository, which refuses to write anything else. Previews
and QC reports use the same checks without locks, so their answers are advisory.
Checks read the reference data snapshots that were active when their transaction
resolved them (see Concurrency). A refresh can still give stored annotations issues at
any time. SABE does not store structurally invalid annotations; draft or quarantine
storage for invalid annotations is not part of the design.

## Data Store and Versioning

SABE should use PostgreSQL as its authoritative data store. The schema should be
relational-first. JSONB should be used judiciously for full annotation snapshots and
flexible metadata, rather than as the only representation of an annotation.

The main `annotation` table should represent the current state of each annotation.
Stable values used for querying or state management should be first-class columns:
annotation ID, `db_object_id`, `ontology_class_id`, `evidence_type`, `assigned_by`,
status, current version, created and updated timestamps, deletion state, record origin,
and the source import job ID when applicable. Record origin is restricted to `direct`
and
`import`. Direct annotations must not reference an import job, while imported
annotations must reference one. Indexes should support established lookup, filtering,
and ordering patterns; not every first-class column requires its own index. More complex
or multivalued structures can use child tables where they are important for query or
export behavior.

Each mutation should create an immutable annotation version. A lightweight
`annotation_version` table should store the full LinkML-shaped annotation snapshot,
version number, actor, timestamp, and the source of the change. The main `annotation`
table stores the current version and searchable annotation fields; historical versions
are stored separately in `annotation_version`.

A proposed table sketch:

```
annotation
  current annotation state, ownership/group fields, indexed query fields, 
  soft-delete status, record origin/import provenance, indexed duplicate base
  signature; multivalued annotation fields needed for querying may be stored in
  child tables

annotation_duplicate_reference
  current duplicate lookup data with annotation ID, duplicate base signature, and
  one distinct canonical reference per row; indexed by base signature and
  canonical reference for conflict lookup

annotation_version
  immutable full annotation snapshots, one row per accepted version

annotation_comment
  user-authored annotation comments with the annotation version observed at
  creation time, author, timestamps, body, and optional soft-delete metadata

change_set
  proposed create/update/delete annotation changes, review state, optional
  base annotation version, preview metadata

audit_event
  operational history across annotations, change sets, jobs, authorization refreshes, and
  admin actions; normally append-only, with a group-replacement exception

job
  records for import/export jobs and other asynchronous work

reference_snapshot
  one stored version of an ontology, of the go-site rule data, or of an entity
  catalog: its kind, source key, source provenance, reader version, and whether it
  is active; one detail table and data tables per kind hold its contents

ontology_closure
  precomputed ontology closure rows for approved predicates, with subject term,
  predicate, object term, and depth; subject is the more specific matched term,
  object is the broader queried term

user
  normalized identities, including GitHub login, the GitHub account ID recorded at
  first sign-in, and optional profile metadata

group                                                                                                                                                      
  normalized group identifiers referenced by SABE authorization and annotation
  ownership metadata                                                                                          
                                                                                                                                                           
api_token
  hashed bearer tokens, each bound to one owner, one selected authorization
  context, a required expiration timestamp, and optionally narrowed by a group
  restriction

authorization_assignment
  roles and scopes such as edit/group, admin/global, or edit/self
```

GPAD refreshes and cutovers load into staging tables rather than directly into
`annotation`. Each import creates its own staging tables as PostgreSQL temporary
tables in the job's transaction, and PostgreSQL drops them when that transaction
commits or rolls back, so they are not part of the table sketch above. Staged rows are
not visible to active queries, duplicate-conflict lookups, or other imports. They enter
the main annotation and derived-value tables only through the transactional
publication process described below.

Soft deletion should be used for normal deletes. Deleting an annotation marks it
deleted, creates a new version and audit event, and removes it from normal active
queries by default. Rows should not be physically removed as part of normal application
behavior; replacement of a not-yet-cut-over group's annotations is the explicit
exception.

### Duplicate Annotation Policy

The initial Protein2GO-aligned duplicate policy is a pairwise comparison over exactly
these nine Standard Annotation schema slots:

* `db_object_id`
* `negation`
* `relation`
* `ontology_class_id`
* `evidence_type`
* `references`
* `with_or_from`
* `interacting_taxon_id`
* `annotation_extensions`

No other fields participate in duplicate comparison. In particular, dates,
`assigned_by`,
`annotation_properties`, and SABE ownership or audit metadata do not affect duplicate
identity.

SABE should canonicalize the nine participating slots after structural schema validation
as follows:

* A missing `negation` value is equivalent to `false`.
* A missing optional list is equivalent to an empty list.
* Identifiers compare exactly after structural/schema validation. SABE should not
  normalize CURIE aliases or treat ontology-equivalent identifiers as equal for this
  policy.
* Repeated identical elements in a list collapse to one element, and list order is
  ignored.
* `with_or_from` and `interacting_taxon_id` are sets and require complete set equality.
* `annotation_extensions` is a set of `(extension_relation, extension_term)` pairs and
  requires complete set equality.
* `references` is a set, but its comparison differs from the other lists: the reference
  portion matches when the two canonical reference sets have a non-empty intersection.

Two distinct annotations are duplicates exactly when both are active and non-deleted,
all eight canonical non-reference components match, and their canonical reference sets
overlap. This predicate is symmetric, but it is not necessarily transitive when
multi-reference annotations occur. Multiple references on one annotation are alternate
identifiers for a single publication. For example, annotations with reference sets
`{PMID:1}`, `{PMID:1, DOI:10.1000/x}`, and `{DOI:10.1000/x}` form two overlapping
duplicate pairs, but the first and third are not duplicates of each other even though
all three cite the same publication. SABE must not take a transitive closure of these
pairs, infer a global alias-equivalence relation between references, or introduce a
conceptual-reference identity table. The schema should continue to support
multi-reference annotations without imposing a cardinality of one. Currently, surveyed
GPAD data did not contain multi-reference values, so this non-transitivity is an
accepted initial risk that should be reviewed if multi-reference source data becomes
material.

SABE should centralize this comparison in an application-level policy component. From
each validated annotation payload, it should compute a deterministic base signature from
the eight canonical non-reference components and store that signature on the indexed
current annotation record. It should also maintain indexed per-reference duplicate
lookup rows, one for each distinct canonical reference. A conflict lookup matches the
submitted base signature and any submitted canonical reference against active,
non-deleted annotations. The duplicate-conflict peer set for a candidate state is the
set of annotation IDs returned by that lookup, excluding the candidate annotation's own
ID.

A create or update is rejected if the resulting annotation has any duplicate-conflict
peer, reported as a `duplicate_annotation` issue that lists every peer. This includes an
update to one of two imported duplicates: it is rejected until the other annotation is
deleted or changed. A soft delete is always allowed and removes the annotation's active
duplicate conflicts. The same rules apply to accepted change sets.

This policy applies globally across active, non-deleted records, independent of source
or ownership group. Existing source data may already contain duplicate pairs, and making
the full database duplicate-free remains a longer-term cleanup goal. The signature and
reference lookup data must be maintained with the current annotation state under the
transaction and locking protocol described below. After legacy duplicate cleanup, SABE
could add stricter database-level protection over active per-reference lookup rows.

## API and Application Layer

SABE should be implemented as a Python service using FastAPI, Pydantic, SQLAlchemy, and
Alembic. FastAPI provides the HTTP application layer and OpenAPI generation. Pydantic
models define request/response validation at the API boundary. SQLAlchemy and Alembic
define the persistence model and migrations.

The public API should use conventional JSON over HTTP and be documented through OpenAPI.
Resource-oriented endpoints should cover ordinary annotation operations:

```
GET    /annotations/{annotation_id}
  Read an existing annotation

POST   /annotations
  Create a new annotation

PATCH  /annotations/{annotation_id}
  Modify an existing annotation

DELETE /annotations/{annotation_id}
  Delete an existing annotation

GET    /annotations?db_object_id=...&ontology_class_id=...&evidence_type=...
  List existing annotations with optional filters

GET    /annotations/{annotation_id}/versions
  List versions of an existing annotation

GET    /annotations/{annotation_id}/versions/{version}
  Read a specific version of an existing annotation

GET    /annotations/{annotation_id}/comments
  List comments for an existing annotation

POST   /annotations/{annotation_id}/comments
  Create a comment against the annotation's current version

PATCH  /annotations/{annotation_id}/comments/{comment_id}
  Edit an existing comment

DELETE /annotations/{annotation_id}/comments/{comment_id}
  Soft-delete an existing comment
```

List endpoints return results one page at a time. Each list has a fixed order. As a
result, walking through the pages returns each result that exists for the whole walk
exactly once. A page holds at most `limit` items. Its `next_cursor` is null when no more
items follow. To read the next page, a client passes `next_cursor` back as the `cursor`
parameter. Cursors are opaque. Clients must not build or parse them. A page includes the
exact `total` only when the request sets `include_total=true`. Counting a large result is
slow.

The initial annotation list API should support structured filtering across the modeled
Standard Annotation fields, except annotation extensions and annotation properties.
Scalar fields should be stored directly in indexed PostgreSQL columns. Values from
multivalued filterable fields can be stored individually in child tables so that
filtering does not depend on JSONB scans.

Ontology-valued fields should support both direct filtering and closure-based filtering.
A direct filter such as:

```
GET /annotations?ontology_class_id=GO:0003823
```

matches annotations that directly use `GO:0003823`. A closure filter should name the
ontology property to close over:

```
GET /annotations?ontology_class_id=GO:0003823&ontology_class_id_closure=rdfs:subClassOf
```

This returns annotations whose `ontology_class_id` is `GO:0003823` (antigen binding) or
a term in the precomputed `rdfs:subClassOf` closure beneath it, such as `GO:1990405`
(protein antigen binding). Closure requests should only be accepted for ontology-valued
fields and for predicates loaded by the ontology import job described below.

SABE should support two modification modes:

```
Direct CRUD (described above):
  Client writes directly to an annotation.
  SABE validates, applies the global create/update duplicate semantics and
  duplicate-state locking protocol, checks expected version, writes the new
  current state, creates an immutable version, and records audit events.

Change sets (described in the following section):
  Client proposes an annotation creation, update, or deletion.
  SABE stores the proposed change, computes a preview, validates the result,
  and allows another client/user to accept or reject it.
```

SABE should not prefer one mode globally. Clients can choose the path that fits their
workflow. Both modes must share the same underlying validation, pairwise duplicate and
locking policy, versioning, soft-delete, and audit behavior.

### Annotation Comments

SABE should support a narrow annotation comment resource for general commentary about an
annotation. Comments are application metadata, not part of the core Standard Annotation
payload, and should not be included in the Standard Annotation LinkML schema. The
initial design should not include topics, subtopics, or categories. Classification
mechanisms could be added later if there is a clear need, but SABE should prefer proper
data modeling and application support for structured concepts before relying on comment
topics.

When a comment is created, SABE should attach it to the target annotation and record the
annotation version that was current at creation time. The client should not choose this
version; SABE should derive it from the current annotation row when the comment is
written. This lets clients decide whether to show, hide, group, or flag comments that
were made against older versions after an annotation changes.

Creating, editing, or deleting a comment should not create a new annotation version,
affect duplicate identity, or alter GPAD/GPI export behavior. A comment may be edited or
deleted by its author or by a user with the `admin` role for the annotation. Comment
creation, editing, and soft deletion should be audited as application events.

## Change Sets

Change sets should support proposed annotation creation, update, and deletion. The
common `change_set` resource should record the requested operation, review state,
reason, preview metadata, and server-derived proposal metadata. Update operations should
use JSON Patch as the canonical machine-readable patch format. Create and delete
operations should use simpler operation-specific payloads.

Example client-submitted update payload:

```json
{
  "operation": "update",
  "annotation_id": "550e8400-e29b-41d4-a716-446655440000",
  "base_version": 3,
  "patch_format": "application/json-patch+json",
  "patch": [
    {
      "op": "replace",
      "path": "/evidence_type",
      "value": "ECO:0000269"
    }
  ],
  "reason": "Updated evidence mapping after review."
}
```

An update change set targets a specific `annotation_id` and `base_version`. Accepting it
applies the patch atomically only if the annotation is still at that base version.
Preview applies the patch to the base annotation snapshot, validates the resulting
annotation, and shows the proposed post-acceptance state.

Example client-submitted create payload:

```json
{
  "operation": "create",
  "annotation": {
    "...": "complete Standard Annotation payload"
  },
  "reason": "New annotation from curator review."
}
```

A create change set should carry the full candidate Standard Annotation payload. It does
not require an existing `annotation_id` or `base_version`. Preview structurally
validates the candidate annotation, determines ownership from token context or submitted
SABE metadata as usual, applies the pairwise duplicate policy against current active,
non-deleted records, and shows the annotation that would be created or the duplicate
conflict that would prevent acceptance. Because database state may change after preview,
acceptance must repeat the duplicate check after acquiring the required global shared
annotation-write lock and signature lock. Accepting a non-duplicate change set creates
the annotation, assigns the backend-generated SABE annotation ID, creates version `1`,
and records audit events.

Example client-submitted delete payload:

```json
{
  "operation": "delete",
  "annotation_id": "550e8400-e29b-41d4-a716-446655440000",
  "base_version": 3,
  "reason": "Annotation no longer supported."
}
```

A delete change set should target a specific `annotation_id` and `base_version`, but
should not require a patch. Preview shows the current annotation and indicates that it
would be soft-deleted. Soft deletion is always allowed by the duplicate policy and
removes the annotation's active duplicate conflicts. Accepting the change set applies
the normal soft-delete behavior only if a fresh re-read under the required global shared
annotation-write lock and signature lock shows that the annotation is still at the
requested base version: mark the annotation deleted, update its duplicate lookup data,
create a new annotation version, and record audit events.

These client-submitted payloads are not complete persisted `change_set` records. When
SABE stores a change set, it should add server-derived metadata such as who proposed the
change and when it was proposed. The proposer should be derived from the request token,
and the proposal timestamp should be assigned using the current server time.

SABE may reject JSON Patch operations whose meaning is unclear for the Standard
Annotation data model. In particular, some multivalued fields, such as references or
with/from values, are conceptually unordered even if they are represented as JSON
arrays. A positional patch such as "remove the first reference" is harder to review and
can misrepresent the client's intent, which is usually "remove this specific reference."
As an intentionally conservative starting point, SABE should reject positional array
operations for fields it treats as unordered. Clients that need to modify one of these
fields can use whole-field replacement, providing the complete desired value for the
field in a deterministic order. Previewing a create or update change set validates the
candidate annotation structurally and then semantically, including the duplicate check,
and lists every issue it finds. Acceptance repeats semantic validation after acquiring
the required global shared annotation-write lock and signature locks, so duplicate peers
are read freshly, and rejects the change set if any issue remains.

### Concurrency

If an update or delete change set targets a version of an annotation that is no longer
the current version, the change set becomes stale; SABE should not apply it to the
newer, current version.

Direct CRUD writes should also use optimistic concurrency. A client should identify the
version it intends to modify, and SABE should reject stale writes rather than silently
overwriting a newer annotation version.

Duplicate checking is vulnerable to a concurrency race: two independent transactions can
both find no conflicting annotation and then both write one. SABE must perform writes
that involve the same duplicate base signature serially so only one transaction can
check and write that state at a time, while allowing unrelated annotation writes to
proceed concurrently.

Every annotation create, update, and soft delete, whether direct or performed by
accepting a change set, should therefore run in a PostgreSQL `READ COMMITTED`
transaction using transaction-scoped advisory locks. The transaction first takes the
global annotation-write lock in shared mode, then takes exclusive locks for the affected
old and new duplicate base signatures in a consistent order. Writes to dependent records
such as comments and proposed change sets need only the shared global lock. Normal
writes can share that global lock, while annotation publication takes it exclusively so
those writes wait during publication.

After acquiring the locks, the transaction should freshly read the annotation version
and duplicate conflicts and gather the other semantic validation facts before making the
change. Reference data snapshots are resolved once per transaction and locked against
pruning until it ends: a write reads every fact from the ontology, rule data, and entity
catalog snapshots that were active when it resolved them, even if a refresh activates
newer snapshots meanwhile. Activation never waits for readers, and readers never wait
for activation. `READ COMMITTED` ensures that a transaction which waited for a lock sees
the preceding transaction's commit when it performs those reads. The checks, annotation
and version writes, duplicate lookup changes, and audit recording must then commit or
roll back together; the advisory locks are released when the transaction ends.

List reads run in a PostgreSQL `REPEATABLE READ READ ONLY` transaction. Every query in
that transaction reads the same transaction snapshot. As a result, a page and its total
always agree. A transaction snapshot is PostgreSQL's view of the data committed when the
transaction's first query ran. It is unrelated to the stored reference data snapshots.
List reads take no row locks. That way, they never wait for writers.

## Authentication, Authorization, and Audit

### API Authentication

The primary initial authentication use case is programmatic API access. API clients
should authenticate with SABE-issued bearer tokens:

```
Authorization: Bearer <sabe_api_token>
```

Developers should obtain an SABE API token before configuring their client application.
A token should map to a user, and SABE should use that mapping for authorization and
audit.

All read and write API access should require authentication. Writes require a bearer
token. Reads also accept a browser session. Every action must resolve to an
authenticated identity (a user or trusted internal worker acting on behalf of a recorded
job requester) for audit purposes.

GitHub OAuth should remain the primary authentication mechanism for users, but in the
initial architecture its most important purpose is token issuance and administration. A
developer or administrator logs into a small SABE-owned token management interface with
GitHub, creates a named token, and copies the generated token value from the creation
confirmation screen. The OpenAPI-generated interactive documentation can help developers
test authenticated API calls once they already have a token, but it should not be the
primary token management interface. Token creation and revocation should have a small
purpose-built SABE interface or protected administrative API.

SABE's own pages read the API with a browser session instead of a token. Signing in
with GitHub creates a session that lasts 24 hours. Using the session does not extend
it. A session can make `GET` requests to the data routes. Each request reads under the
authorization named by its `SABE-Grant` header. A user who holds only one authorization
may leave the header out. Writes still need a bearer token. Token management needs a
sign-in from the last 15 minutes. As a result, a user with an older session signs in
again before managing tokens. An authorization refresh that removes a user revokes all
of their sessions.

GitHub can give a login to a new account after its owner renames or deletes their
account. So SABE records the numeric ID of the first GitHub account that signs in with
each login. A later sign-in from a different account is refused with
`github_identity_changed`. SABE logs a warning that names the login and both account
IDs. When `users.yaml` follows a rename, the new login signs in normally. An
authorization refresh that removes a user forgets their recorded account. To let a
different account use a login, remove the login from `users.yaml` and refresh. Then add
it back and refresh again.

SABE's pages share the code in `static/common/`. Each page passes its own content to
`mountPage`. `mountPage` adds the header, the navigation, sign-in, sign-out, and the
choice of authorization.

### Authorization Model

Authorization should use two axes: role and scope. The role describes what kind of
action is allowed. The scope describes which annotations that role applies to. Some
scopes are tied to a group. In SABE, a group is the owner of a set of annotations for
authorization purposes; group identifiers are stored as SABE metadata, not as fields in
the Standard Annotation payload itself.

The user, group, and authorization tables can be populated from SABE-specific entries
that can be added to the existing GO `users.yaml` file
in [GitHub](https://github.com/geneontology/go-site/blob/master/metadata/users.yaml).
Each authorization refresh records its source provenance (type, locator, resolved
revision, checksum, and fetch time). Service-account authorization is deferred until a
concrete machine client requires it.

The existing `users.yaml` format should evolve. SABE should not remain permanently
coupled to Noctua-specific fields like `authorizations.noctua.go.allow-edit`. Instead,
the file should add SABE-specific authorization entries so that Noctua authorization and
SABE authorization are separate concerns while still using the same reviewed metadata
file.

Initial roles are:

```
read
  May read annotations, versions, and allowed job/status information within
  the allowed scope.

edit
  May create annotations, update and soft-delete annotations, and propose
  change sets within the allowed scope.

admin
  May accept/reject change sets, run privileged asynchronous jobs,
  manage authorization configuration, and perform administrative actions
  within the allowed scope.
```

Initial scopes are:

```
self
  Applies only to annotations created by the user. This supports trainee users
  who should not modify all annotations owned by their group. A self-scoped
  authorization entry must name a group so SABE can assign ownership when the
  user creates annotations.

group
  Applies to annotations whose owning group matches the group named in the
  authorization entry. A token restricted to a group further narrows requests
  to that group.

global
  Applies regardless of annotation owning group. A global authorization does not
  name a group. This supports users who can edit or administer annotations across
  groups.
```

Example `users.yaml` entries:

```
- accounts:
    github: curatorA
  authorizations:
    sabe:
      - group: 'http://informatics.jax.org'
        role: edit
        scope: group
  nickname: 'Example MGI Curator'
  organization: MGI
  xref: 'GOC:exa'

- accounts:
    github: curatorB
  authorizations:
    sabe:
      - group: 'http://informatics.jax.org'
        role: edit
        scope: group
      - group: 'http://geneontology.org'
        role: admin
        scope: group
  nickname: 'Example Multi-Group Curator'
  organization: GO
  xref: 'GOC:exb'

- accounts:
    github: adminA
  authorizations:
    sabe:
      - role: admin
        scope: global
  nickname: 'Example SABE Superadmin'
  organization: GO Central
  xref: 'GOC:admina'

- accounts:
    github: curatorC
  authorizations:
    sabe:
      - role: edit
        scope: global
      - group: 'http://informatics.jax.org'
        role: admin
        scope: group
  nickname: 'Example Global Editor / MGI Admin'
  organization: GO
  xref: 'GOC:exc'

- accounts:
    github: traineeA
  authorizations:
    sabe:
      - group: 'http://www.ebi.ac.uk/GOA'
        role: edit
        scope: self
  nickname: 'Example Trainee Curator'
  organization: GOA
  xref: 'GOC:traineea'
```

The `go-site` quality-control checks for `users.yaml` should be extended to validate the
SABE authorization shape. The SABE-specific checks should ensure that `role` is one of
`read`, `edit`, or `admin`; `scope` is one of `self`, `group`, or `global`; `group` is
required when `scope` is `self` or `group`; and `group` is omitted when `scope` is
`global`. When present, `group` should have the expected group identifier shape. SABE
should not require `authorizations.sabe[].group` to match the legacy top-level `groups`
field. SABE should treat `authorizations.sabe[]` as the source of truth for SABE
authorization.

### Bearer Token Context

SABE should generate high-entropy opaque tokens, display the raw token value only once
at creation time, and store only a hash of the token. After creation, the raw token
cannot be recovered; it can only be revoked and replaced. Every token should have a
required expiration timestamp. The token management interface should offer expiration
options of one week, one month, one year, or a custom timestamp no more than one year in
the future. The interface calculates a timezone-aware timestamp for the selected option,
and the backend accepts that single `expires_at` value, normalizes it to UTC, and
enforces the allowed range. Token metadata should include owner, optional restricted
group, token type, created time, last-used time, expiration timestamp, revocation
status, selected authorization role/scope context, and audit metadata.

Each bearer token should be bound to an owner and to one selected SABE authorization
entry. Token creation options should map directly to `authorizations.sabe` entries. A
`self` or `group` entry produces a group-restricted token option using the group named
in that entry. A `global` entry produces an unrestricted token option.

A token's authorization context is used for two purposes: to define the scope of the
token's privileges and to determine the default ownership for new annotations. A
group-restricted token cannot read or write annotations outside its restricted group,
and the restricted group also provides a default value for annotation ownership.

When SABE creates an annotation using a group-restricted token, the annotation's
`owning_group_id` should be derived from the token context. If the client submits
`owning_group_id` with a group-restricted token, it must match the token's restricted
group. When SABE creates an annotation using an unrestricted token, the client must
explicitly submit `owning_group_id` as SABE metadata outside the Standard Annotation
payload, and SABE should allow this only when the token was created from an
`edit/global`
or `admin/global` authorization entry. SABE should also record the user or service
account that created the annotation.

### Runtime Authorization

Runtime authorization decisions should use local database tables containing normalized
users, groups, role/scope assignments, and token metadata. On each request, SABE should
resolve the bearer token, load the token owner and optional restricted group, and then
evaluate two things: the token's selected authorization context and the user's current
SABE authorizations. The token defines the maximum role/scope/group context for the
request. The current authorizations confirm that the user is still allowed to use that
context. If the matching authorization entry has been removed from local database
tables, SABE should reject the request even if the token has not been revoked yet.

If a group restriction is present on the token, the target annotation must belong to
that group, and newly created annotations must use that group as their owning group. An
unrestricted token imposes no additional group limit, so a token created from an
`edit/global` or `admin/global` entry can use that authorization across groups.

For example, the `curatorB` example above has two SABE authorization entries. The token
management interface would offer two token options: an `edit/group` token for
`http://informatics.jax.org` and an `admin/group` token for `http://geneontology.org`. A
token created from the MGI edit entry can edit MGI-owned annotations and create
MGI-owned annotations. It cannot administer GO Central annotations; that requires a
separate token created from the GO Central admin entry.

### Audit

Audit should be first-class and normally append-only. The `audit_event` table should
record important actions even when they do not create annotation versions: token
creation/revocation, direct writes, soft deletes, change-set
proposal/acceptance/rejection/staleness, imports, exports, authorization refreshes, and
administrative changes. The only initial exception is replacement of a group's
annotations by a GPAD refresh or cutover, which permanently removes the
annotation-specific audit events of the replaced annotations and change sets while
retaining job-level audit events and import reports. Audit events for user requests
record the user and the authorization they acted under. They do not record which token
or session made the request. If a credential leaks or is misused, revoke all of that
user's tokens.

Failed authentication and authorization attempts should be handled through application
or security logs rather than stored as first-class database audit events in the initial
design.

Annotation versions, change sets, and audit events should be linked but distinct:

```
annotation_version
  What did the annotation look like after an accepted change?

change_set
  What patch was proposed, reviewed, accepted, rejected, or made stale?

audit_event
  Who did what, when, through which workflow, and with what result?
```

## Import, Export, and Jobs

Imports, exports, reference data refreshes, and QC reports can be long-running,
file-oriented, or scheduled operations, so SABE should run them as asynchronous jobs
rather than ordinary request/response work. API requests should create durable job
records and return `202 Accepted`; Celery workers should execute the jobs, Redis should
serve as the broker, PostgreSQL should store durable job state, and S3-compatible object
storage should hold uploaded inputs and generated artifacts where needed.

The common job API should look like:

```
POST /exports  (planned)
  Creates an annotation export job and returns 202 Accepted with a job ID.

POST /admin/authorization-refreshes
POST /admin/rules-refreshes
  Global-admin requests that refresh the single authorization source or the single
  GO Rule data source and return 202 Accepted with the created or reused job.

POST /admin/ontology-refreshes
POST /admin/entity-refreshes
POST /admin/annotation-refreshes
  Global-admin requests that refresh one configured source, or every configured
  source of the kind, and return 202 Accepted with the created or reused jobs.

POST /admin/annotation-cutovers
  Global-admin request that replaces one source's group annotations a final time
  and makes the group permanently SABE-managed. Requires `source_key`.

POST /admin/annotation-qc-reports
  Global-admin request that creates, or reuses the queued, annotation QC report job
  for all groups or one group and returns 202 Accepted with the job. The scheduler
  also creates a nightly all-groups report.

GET /reports/annotation-qc
GET /reports/annotation-qc/{report_id}
GET /reports/annotation-qc/{report_id}/findings
  List reports, and return one report's summary and findings, within the caller's
  scope.

GET /admin/jobs
  Global-admin request that lists jobs newest first, one page at a time. Filters
  select jobs by status, type, source, group, requester, the job that queued them,
  and when they were created or completed.

GET /admin/jobs/{job_id}
  Global-admin request that returns queued/running/succeeded/failed status,
  parameters, progress, counts, warnings/errors, and links to outputs where
  applicable. It also returns when the job was sent to a worker, the jobs that
  queued it, and its follow-ups.
```

Job handlers should be idempotent where practical and designed for retry without
corrupting annotation state.

One Celery task runs every job type, through a registry that maps each job type to
its runner. A job that no send reached fails with `dispatch_failed`. Term
replacement and QC reports are annotation scan jobs: one runner queues and runs them,
at most one job of a type runs per group set, and a scan job left running with no
process running it is marked `abandoned`. The [job guide](docs/jobs.md) describes the
lifecycle.

### Reference Data Refreshes

SABE keeps authorization, GO Rule data, ontologies, entity catalogs, and group
annotations current from the sources in `config/sources.yaml`. Every kind follows the
same pattern. A refresh job fetches one source, records its provenance (type, locator,
resolved revision, checksum, and fetch time), skips the source if its active data
already holds the same content, and otherwise validates the document before any of it
becomes active. Entity refreshes and ordinary annotation refreshes load the valid rows
of their file and report the rejected ones, and fail when no row is valid. Both read an
unchanged file again after a schema package upgrade. An entity refresh also does so
when its active catalog rejected a row as a collision, and an annotation refresh skips
only when the group has no local changes since its last import. Invalid documents and
unreachable sources fail the job with a stable failure code and leave the previous data
in place; the next scheduled refresh tries again. Jobs start from a schedule, a
global-admin API request, or the `just refresh` CLI. All three reuse an unfinished job
for the same source instead of creating another. The [refresh infrastructure
guide](docs/refresh-infrastructure.md) shows how these pieces fit together in the code.

**Authorization.** The go-site `users.yaml` replaces SABE's users and their
authorizations as described under Authorization Model.

**GO Rule data.** The `rules` entry names the go-site repository and ref. Each refresh
resolves the ref to one commit, reads the six metadata files GO Rules use
(`db-xrefs.yaml`, `gorefs.yaml`, `groups.yaml`, `retracted-publications.txt`,
`eco-usage-constraints.yaml`, and `extensions-constraints.yaml`), validates them, and
activates them together as one snapshot. An invalid or unreachable file fails the job
and leaves the previous snapshot active. This refresh is separate from the authorization
refresh, which reads `users.yaml` from the same repository on its own schedule. The
[refresh infrastructure guide](docs/refresh-infrastructure.md) describes its unchanged
check, stored tables, and warnings, and
[annotation validation](docs/annotation-validation.md#go-rules) describes how rules read
the data.

**Snapshots and jobs.** Ontologies, the go-site rule data, and entity catalogs are
stored as snapshots in one `reference_snapshot` table, with one detail table and data
tables per kind. `persistence/repositories/snapshots.py` states the contract: a refresh
job loads and activates a snapshot in one transaction, together with the job's success;
a refresh skips a source whose active snapshot already holds the same content (source
type, locator, checksum, and reader version, plus an ontology's prefixes and
predicates), unless it is an entity snapshot whose rows were checked with another
schema package version or that rejected a row as a collision; readers lock the
snapshots they resolve; each source keeps its active snapshot and the one it replaced,
and every refresh job prunes the rest of its kind. A job that stops partway stores
nothing and runs again from the start. At most one refresh job per source, and one GPAD
job per group, is queued or running at a time. Raising a kind's reader version in
`domain/snapshots.py` makes the next refresh of each of its sources read the document
again.

**Ontologies.** `config/sources.yaml` lists every ontology SABE loads and says how to
read each one: the `ontology:` header the file must declare, the identifier prefixes the
ontology owns, the relationships whose closure SABE computes, and the subsets the file
must declare. Each prefix belongs to exactly one ontology, and terms with other prefixes
in a file are ignored. A file that lacks a required subset is refused. GO is required
and is loaded from `go-basic.obo` for its complete inferred subclass hierarchy. Its
entry must list `rdfs:subClassOf` among its closure predicates and require the
`gocheck_do_not_annotate` and `gocheck_obsoletion_candidate` subsets that GO Rules
check; SABE refuses to start otherwise. The other ontologies are loaded as term lists
without closure. Before parsing, SABE removes the term clauses it does not read, such as
definitions and cross-references, so a malformed clause there cannot stop an ontology
file from loading. A refresh stores a complete snapshot of terms, their subsets,
alternative identifiers, and closure rows, then activates it. Activation changes no
annotations and does not block annotation writes, and it queues a term replacement job
for all groups, which replaces obsolete terms and alternative IDs wherever the result
passes semantic validation. A closure row records the subject term, predicate, object
term, and depth, where the subject is the more specific term and the object is the
broader queried term. The next refresh of every ontology retires the snapshot of an
ontology removed from `config/sources.yaml`; the
[refresh guide](docs/refresh-infrastructure.md#starting-a-refresh) says when to restart
SABE's processes.

**Entities.** An entity is an annotatable subject identified by `db_object_id`. Each
configured GPI source supplies a complete catalog. An identifier can be active in only
one source. A refresh rejects each row that cannot be read, fails schema validation,
lists an identifier that another row of the file also lists, or lists an identifier
that another source's active catalog lists, and activates the rest. Its result counts
every rejected row and lists the first 100 with their line numbers and reasons. A file
with no valid row fails the job and leaves the previous catalog active. Each entity's
taxon and type are also stored in their own columns, for validation. Semantic
validation requires an active `db_object_id` for client creates and updates; deletes
and imports do not need one. Replacing or retiring a catalog never modifies existing
annotations, and report jobs find annotations whose subject was removed. Validation
reads entity facts from the same resolved catalog snapshots as the other facts. The
next refresh of every entity source retires the catalog of a source removed from the
configuration; see the
[refresh guide](docs/refresh-infrastructure.md#starting-a-refresh).

**Annotation refreshes.** Each entry in the `annotations` section of the sources file
names a GPAD 2.0 file and the group (`owning_group_id`) whose annotations it supplies. A
group is `gpad_imported` by default, and its file is the source of truth: every refresh
replaces the group's complete annotation set. A cutover is the same replacement followed
by a permanent move to `sabe_managed`. The move is one-way and happens only when a
cutover publishes. After it, SABE rejects refreshes and cutovers for that group with
`group_sabe_managed`, and the schedule skips it. Cutovers start only from the
global-admin API, never from the schedule or CLI. Each publication queues a term
replacement job for the group.

Staging and publication happen in the job's transaction. Staging takes no annotation
lock. A row the reader cannot parse, or that fails structural validation, is rejected
and reported with its line number, and the rest of the file is still staged.
Publication takes the global annotation-write lock exclusively, so readers keep seeing
the complete old data while annotation writes wait, then see the complete new data
after commit. For the target group only, it deletes annotations (with their versions,
comments, and lookup rows), all change sets including pending create proposals, and the
audit events tied to those annotations or change sets. It then inserts the staged
annotations as version 1 imports. Other groups, jobs, job audit events, and
`annotation_import` records are never deleted. A failure rolls everything back, and
nothing can be undone after commit.

A group has at most one unfinished GPAD job, refresh or cutover, so jobs for one group
never overlap. Asking for the type of job that is already unfinished reuses it. Asking
for the other type fails with `409 annotation_job_in_progress`, and a refresh of every
source skips the group. Jobs for different groups run in parallel.

Any refresh, ordinary or cutover, fails with `no_valid_rows` and publishes nothing when
no valid annotation remains after staging. A cutover that has at least one valid
annotation fails with `cutover_rejected` if any record was rejected. A cutover never
skips as unchanged.

An ordinary refresh skips as unchanged only when the file checksum matches the group's
last published import, that import was validated with the running version of the
`go-standard-annotation-schema` package, and nothing local has changed since: no
annotation that is not an import from that job, no version above 1 (except versions
written by the term replacement job, which are not local edits), no comment, and no
change set for the group. The version condition imports an unchanged file again after a
schema upgrade, because its rows may validate differently. When the file does change,
the re-import restores any obsolete terms it contains, until the term replacement job
that the publication queues replaces them. Known limitation: after a schema upgrade,
stored annotations that the new schema rejects cannot be loaded, which blocks reading
them, until their group is imported again. SABE-managed groups are never re-imported, so
such annotations in those groups must be corrected directly.

A job that stops before it commits changes nothing and runs again from the start; a job
that succeeded is not run again. Removing a source from the configuration stops its
refreshes only; the group's annotations and mode are unchanged.

### Annotation Import and Export

SABE's PostgreSQL database is the long-term source of truth for Standard Annotations.
Until a group is cut over, that group's GPAD file is the source of truth and SABE
replaces the group's annotations from it, as described under Annotation refreshes above.
GPAD/GPI export is planned but not yet implemented.

Each GPAD source is configured with its owning group. A refresh replaces all of that
group's annotations rather than merging, which is acceptable because SABE-side changes
to a `gpad_imported` group are not authoritative. A cutover performs one final, clean
replacement and then permanently transfers authority for that group to SABE. Groups cut
over independently, with no single global cutover date.

Imports are never semantically validated: an annotation whose entity is not active is
imported, and report jobs find it.

A group has at most one unfinished GPAD job, enforced by a unique index on unfinished
jobs, so jobs for one group never overlap while different groups' jobs run
concurrently. A job runs its whole replacement, from staging through publication, in
one transaction. This prevents overlapping jobs from publishing a group's files out of
order without blocking normal annotation reads or writes.

A job parses the source file, structurally validates each record against the Standard
Annotation model, assigns backend-generated SABE UUIDs outside the Standard Annotation
payload, and loads the valid canonical records and their duplicate-signature/reference
lookup data into the job's temporary staging tables, along with each annotation's
initial immutable version data and source provenance. Structurally invalid records are
rejected and reported individually. Staging is isolated from live annotation state and
acquires neither the global annotation-write lock nor per-signature duplicate locks.

After staging succeeds, the job's transaction acquires the global annotation-write lock
in exclusive mode and permanently deletes the target group's annotations together with
their duplicate lookup data, immutable versions, comments, change sets, and
annotation-specific audit events. It then inserts the staged annotations, their initial
immutable versions and duplicate lookup data, records the job's provenance, and commits.
The job record, job-level audit events, and import report remain as the durable record
that the replacement occurred. This destructive replacement is an explicit exception to
normal annotation soft deletion and history retention because SABE is not yet
authoritative for the group.

Publication does not acquire per-signature locks. PostgreSQL readers continue to see the
previously committed annotation set while the transaction runs and see the complete
replacement after it commits; they never see the intermediate delete-and-insert state.
Every ordinary annotation mutation and write to an annotation-specific dependent record
acquires the same global annotation-write lock in shared mode, so those writes wait
during publication while reads remain available. If publication fails, the transaction
rolls back and leaves the group's previous annotations and associated records intact.
The consistent lock order is the global annotation-write lock first and signature locks
second when signature locks are required; publication needs only the exclusive global
annotation-write lock.

Staging and publication perform no duplicate checks or duplicate rejection because
duplicate pairs may already exist in current source files. This import exception does
not apply to direct creates, direct updates, or accepted create/update change sets,
which use the global pairwise duplicate policy.

Export should derive GPAD/GPI files from current active SABE records. When an export job
starts, SABE should determine the latest version number for each annotation included in
the export and then generate the output from those immutable rows in
`annotation_version`. This gives the job a stable view of the data even if annotations
are edited while the export is running. Export jobs should record enough metadata to
make outputs explainable: initiating actor, timestamp, export parameters, schema/model
version, code version if available, included annotation versions or a manifest that
identifies them, counts, and warnings/errors.

### QC Reporting

Semantic validation of client writes is synchronous, as described under Validation.
Stored annotations can still have issues, from GPAD imports or from later reference data
refreshes, so an `annotation_qc_report` job validates every active annotation in its
scope (all groups or one owning group) with the same checks, in batches read without
locks. Global admins start reports through the API, and the scheduler runs an all-groups
report nightly. A report keeps one finding per annotation with issues, and counts by
group and issue type. Duplicates are reported per annotation, each listing its peers:
because reference overlap is not transitive for multi-reference annotations, reports
never group duplicate pairs into connected components. Counts are kept permanently, and
findings only for the most recent completed report of each scope.
[Annotation validation](docs/annotation-validation.md#reports) describes the API, and the
[job guide](docs/jobs.md#annotation-scan-jobs) describes how the jobs run.

## Deployment and Operations

SABE should be containerized and designed to fit GO's existing AWS-oriented deployment
practices without requiring complex DevOps practices.

The service stack should have a small number of moving parts:

```
FastAPI web container
  Handles HTTP API requests, authentication callbacks, OpenAPI docs, and job creation.

Celery worker container
  Runs import/export jobs and other long-running background tasks.

Celery Beat scheduler container
  Sends scheduled reference data refreshes and QC reports to the worker.

PostgreSQL
  Authoritative relational database, preferably AWS RDS in deployed environments.

Redis
  Self-managed Redis container used as the Celery broker.

S3-compatible object storage
  Stores uploaded import files, generated export files, and large job artifacts. No
  current feature needs it, so no deployed environment has it yet.
```

Local development should use Docker Compose to run the web app, worker, PostgreSQL, and
Redis together. The local stack should be close enough to production that developers can
test API behavior, migrations, jobs, and import/export workflows without needing AWS
access.

For AWS deployment, the default recommendation is ECS/Fargate or an equivalent simple
container service, RDS PostgreSQL, a self-managed Redis container, S3, and CloudWatch
logs/metrics. Kubernetes, service meshes, bespoke event architectures, and complex
observability platforms should be avoided unless future scale or organizational
requirements clearly justify them.

PostgreSQL managed via AWS RDS is recommended here because of its built-in managed
backup, point-in-time recovery, and monitoring features. We could potentially build this
functionality into a self-managed container. However, since SABE will eventually hold
source-of-truth data the risk of a backup failure is very high, and using a managed
solution is a good tradeoff.

Redis, on the other hand, is only the message broker for Celery tasks. It should be
treated as replaceable coordination infrastructure, not as the durable record of job
state.

SABE should have at least two persistent deployed environments: `dev` and `prod`. The
`dev` environment should mirror the production system and use separate databases, Redis
instances, S3 buckets, OAuth credentials, secrets, and configuration. It should be used
to preview merged code before production deployment. It should not share mutable
production data except through explicit, controlled snapshots or imports.

The `dev` environment exists and follows this design: ECS on Fargate for web, worker,
scheduler, and a password-protected Redis container; RDS PostgreSQL in private
subnets; an application load balancer behind Cloudflare; secrets in SSM Parameter
Store; images on Docker Hub; and Terraform in `deploy/terraform/dev/`. To avoid a NAT
gateway, its containers run in public subnets with public addresses, and security groups
admit only the traffic each needs. [`docs/deployment.md`](docs/deployment.md) describes
how it is built and operated.

The deployment flow should be simple and mostly automated. When a GitHub PR is merged
and CI passes, a workflow builds and publishes the application image, applies
migrations to the `dev` environment, and rolls the worker, scheduler, and web services
there onto the new image.
Production deployment should be more controlled: an operator should be able to promote a
tested image to `prod` through a push-button workflow, with migrations and service
rollout handled by the deployment pipeline rather than by manual shell access.

Database migrations should use Alembic and run as an explicit release step, separate
from ordinary application startup. For example, a deployment can run a one-off
ECS/Fargate task using the new application image and the command `alembic upgrade head`;
only after that task succeeds should the web and worker services be updated to the new
image. If the migration fails, the deployment should stop before new application
containers are rolled out. Application startup should not silently run migrations in
production.

Deploys replace containers one at a time while the previous release keeps serving, so
for a few minutes both releases share the database and Redis. A release therefore has
to work alongside the previous one. A release that cannot, such as one whose migration
the previous code cannot run against, is marked for a stop-first deploy, which stops
the services before migrating and accepts a short outage instead.

### Operational Logging

`SABE_LOG_FORMAT=console|json` selects log presentation independently of the named
deployment environment. Local development uses console output, while production-like
deployments use JSON. Structlog's `ProcessorFormatter` provides the single schema and
rendering pipeline for both application and standard-library records. Uvicorn access
logs use the `http_request` event with nested `http` and `client` fields and do not
retain the formatted access-log sentence. Celery's setup signal prevents its default
handlers from replacing SABE's logging pipeline.

All records go to stdout for collection by the container runtime. Correlation IDs,
request duration, distributed tracing, proxy interpretation, and custom access
middleware remain deferred.

Operational requirements should include:

* structured JSON logs
* health/readiness endpoints
* database backups and restore testing
* basic CloudWatch alarms for service health, worker failures, queue depth, and database
  capacity
* configuration through environment variables or a standard secret/config mechanism
* separation of application secrets from source control
* repeatable deployment documentation

The target should be boring and supportable: a small Python service stack that GO
developers can run locally and operate in AWS with limited specialized DevOps burden.

## Decision Status and Deferred Inputs

| Decision area                                        | Status                                                                                                   | Owner or input needed                                                                                                                      | Implementation impact                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
|------------------------------------------------------|----------------------------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| SABE annotation identifiers                          | Settled for the initial implementation                                                                   | No further input is needed.                                                                                                                | The backend generates UUIDs as SABE metadata outside the Standard Annotation payload; UUID helpers and persistence may proceed.                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| Per-group GPAD replacement and cutover               | Settled for the initial implementation                                                                   | Each group's cutover is a global-admin decision; no further input is needed for the mechanism.                                             | Configured GPAD sources replace a `gpad_imported` group's annotations through temporary staging tables that each import creates in its job's transaction. A group has at most one unfinished GPAD job, enforced by a unique index. The job's one transaction stages the file, takes the global annotation-write lock exclusively, permanently deletes the group's annotations and dependent records, inserts the staged annotations, versions, and derived lookup data, and commits. Reads remain available; annotation writes wait during publication. A cutover does the same with zero rejections allowed and makes the group `sabe_managed` permanently. |
| Duplicate handling during GPAD import                | Settled for the initial implementation                                                                   | No further input is needed.                                                                                                                | Staging and publication perform no duplicate checks or rejection. Staging takes no duplicate locks; publication takes the global annotation-write lock exclusively but takes no signature locks. QC reports apply the settled pairwise predicate to stored annotations and list each annotation's peers rather than grouping duplicates into connected components.                                                                                                                                                                                                           |
| Initial Protein2GO-aligned pairwise duplicate policy | Settled for the initial implementation                                                                   | No further input is needed. The accepted non-transitivity risk should be reviewed if multi-reference source data becomes material.         | Implementation may proceed with an indexed base signature and per-reference lookup rows. Creates and updates reject any peer as a `duplicate_annotation` issue; soft deletes remove conflicts. Every ordinary annotation mutation uses `READ COMMITTED`, takes the global annotation-write lock in shared mode before ordered signature locks, then freshly re-reads state and peers.                                                                                                                                                                                        |
| Annotated-entity metadata for GPAD imports           | Settled for GPAD import; alternatives are deferred                                                       | GO domain reviewers must identify any alternative metadata sources and desired later reconciliation behavior before either is implemented. | GPAD imports do not check `db_object_id` against the entity catalog; semantic validation applies to client writes and term replacement writes, and QC reports flag stored annotations whose entity is unknown. No alternative source or reconciliation workflow is implied.                                                                                                                                                                                                                                                                                                  |
| Structural validation                                | Settled for the initial implementation                                                                   | No further policy input is needed.                                                                                                         | Structural schema validation blocks all writes and individual import records. Invalid imported records are isolated and reported instead of failing the whole import.                                                                                                                                                                                                                                                                                                                                                                                                        |
| GORULE-style semantic validation                     | Settled: entity, ontology-term, duplicate, and write-blocking GO Rule checks block client writes         | No further policy input is needed for the checks in `docs/annotation-validation.md`.                                                       | Client creates and updates must have no semantic issues; deletes and GPAD imports are not checked. The rules and SABE's reading of each are in `docs/annotation-validation.md`. Term replacement writes meet the same checks, and QC reports apply them to stored annotations.                                                                                                                                                                                                                                                                                               |
| Reference data snapshots                             | Settled for the initial implementation                                                                   | No further input is needed.                                                                                                                | One `reference_snapshot` table with one lifecycle; refresh jobs are one transaction. This removes recovery and pre-activation state, three storage models, and four change rules, and readers never see pruned data. |
| Job dispatch and abandoned jobs                      | Settled for the initial implementation                                                                   | No further input is needed.                                                                                                                | A job that cannot be sent to a worker fails with `dispatch_failed` if it is still queued and no earlier send of it succeeded; otherwise it is left as is. An annotation scan job that holds its scan lock marks other running jobs of the same type and groups `abandoned`; the lock shows no process runs them. A job that finishes meanwhile keeps its outcome. |

## Possible Future Expansion

*These are explicitly not goals for the initial implementation, but they are items that
have been discussed as possibilities for the future. They are listed here to ensure that
decisions made about the initial design do not preclude them.*

Eventually, the full set of curated annotations in SABE should have no pairs that
satisfy the settled duplicate predicate. Reaching that state requires identifying,
reviewing, and resolving duplicate pairs already present in imported source data. During
cleanup, creates and updates that would leave an annotation with any duplicate-conflict
peer are rejected, and soft deletes reduce those pairs. QC reports already list each
annotation's duplicate peers. Cleanup tools can use the base signature and per-reference
lookup rows, but any connected grouping they present for navigation must not be
described as an equivalence class because the pairwise predicate is not necessarily
transitive.

The initial design is intentionally very conservative about how it handles change sets
which target a version of an annotation that is not the current version. It will treat
such change sets as stale and not allow them to be applied. A possible future
enhancement is to allow some stale change sets to be "fast-forwarded" when the changes
made since the original annotation version do not conflict with the proposed patch.
Conceptually this would involve determining whether the result of applying the patch
current annotation version is equivalent to the result of applying the patch to the
original target annotation then applying a patch representing the difference between the
current and target versions.

SABE could eventually store read-only inferred from electronic annotation (IEA) records
to make annotation QC and reporting more complete. These records should be managed
separately from curated annotations, likely through drop-and-reload imports tied to
source metadata and import run IDs. They should not be exposed through the normal
annotation API, should not be editable through CRUD or change-set operations, and should
not become authoritative SABE records. Their purpose would be to provide additional
context available only to reporting and QC jobs.

SABE's own pages already read the API with browser sessions.
[API Authentication](#api-authentication) describes them. Frontend clients could use
SABE in more ways later.

- Sessions could also make writes. Today a write needs a bearer token.
- Clients on other `geneontology.io` subdomains could call SABE from the browser. That
  would need cross-origin resource sharing (CORS) rules.
- Clients on other sites could sign users in through SABE. That would make SABE an
  OAuth server.

In each case, a frontend would handle sign-in, the choice of authorization, and which
actions to show. SABE would still enforce every permission, ownership rule, and audit
record on the backend. It would use the same role, scope, and group model as bearer
tokens.
