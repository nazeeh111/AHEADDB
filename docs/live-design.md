# AHEADDB Live consistency contract

Live is an optional PostgreSQL owned-source prediction layer around the existing
AHEADDB statistical engine. The original library, local API and numerical models
remain available. Install the `live` extra for the durable service and HTTP SDK.
This document defines the implemented consistency boundary. The
[verification record](live-verification.md) separates executed local checks,
workload measurements and remaining release gates; none is a reliability certification.

## Source ownership and coherent boundaries

Only the dedicated Live schema is written. This is an owned versioned source,
not a CDC adapter for existing application tables. Production CDC or schema
changes need separate authorization. Use a dedicated database role and namespace;
reserved PostgreSQL schemas are rejected and unrelated namespaces are preserved.

A source edit holds one revision-row lock until commit. It closes prior row
versions, writes replacement rows, validates the complete candidate snapshot,
records the outbox receipt and enqueues all declared views in one transaction.
Revisions therefore follow the serialization of committed owned edits. Request
IDs, job sequence IDs, event timestamps and allocation order are never source
progress cursors. Aborted transactions do not advance the revision. The same
request ID and exact contents return the same receipt; conflicting contents fail.

Live persists primary and foreign keys as strings. Source edits convert finite
JSON scalar identifiers with Python's `str` rule before storage (`1` → `"1"`,
`true` → `"True"`, `1.0` → `"1.0"`); null, array, object and nonfinite identifiers
are rejected. Bootstrap persists the validated Snapshot's string identifiers.
This prevents later pandas column inference from changing an unchanged row's
owner. Request deduplication still compares the exact submitted edit contents.

Pre-release databases/backups containing non-string persisted identifiers need an
explicit offline ownership migration. Live rejects edits over noncanonical current
rows and rejects purge/backup/restore when any retained identifier is noncanonical.
It preserves the source and refuses import rather than guessing that `"1"` and
`"1.0"` identify the same entity. The current release does not provide that legacy
migration. Normal purge/restore continues for canonical sources and backups.

A job names a source revision. Version intervals reconstruct precisely that
revision, including deletions and owner moves. The claim transaction records an
immutable snapshot and lease before computation. No old cursor is applied to
mutable current rows. Bootstrap and view registration share the revision lock;
a view's first queued revision is the current committed head at registration.
An edit before registration is included in that first snapshot; a later edit
creates another job. There is no independent bootstrap-to-stream watermark.

## Which edit does a publication cover?

An integer revision orders commits inside one source history. A portable
restore keeps the source ID and captured history. If a different edit then
takes the next revision, checking only the ID and a lower bound on the revision
can accept the wrong order.

The optional `POST /v1/source/commit` accepts an expected `source_id` and an
`edit`. The writer checks the ID under the existing revision lock, including
during retries. It applies one snapshot of the submitted edit and returns a
`CommitReceipt` after commit. Its `edit_sha256` is the existing outbox request
hash over the parsed edit, including its request ID. A repeat recovers the
original revision. The legacy `edit` API and its integer return remain available.

Pass that receipt as `after` on `POST /v1/view-groups/read`. The read takes the
same [PostgreSQL row lock](https://www.postgresql.org/docs/16/explicit-locking.html)
as other Live reads, then performs **one lookup by the existing outbox primary key**.
The source ID, revision and hash must all match. Every selected member must
belong to one generation at least as new as the edit. Existing age, clock and
view-definition checks still apply. No polling runs while holding the lock.
No new table, index, model recipe or backup conversion is required.

- `Conflict` / HTTP 409 means the intended source or retained edit history
  disagrees. A worker retry alone cannot establish a missing receipt.
- `Unavailable` / HTTP 503 means no acceptable answer was returned. A newer
  publication may be needed. A caller choosing an earlier generation still
  cannot read before the receipt, even with `allow_stale=True`.
- A match demonstrates that one particular edit occurs in the retained source
  history through the covered revision. Later edits can change or remove those
  rows. Other earlier edits may differ across restored copies. A matching
  receipt establishes neither an entire common history nor forecast quality.
  Keep receipts private because request digests can be linkable.

[etcd](https://etcd.io/docs/v3.6/learning/api/) separates cluster identity from
revision, and [Cosmos DB session reads](https://learn.microsoft.com/en-us/azure/cosmos-db/consistency-levels)
illustrate a minimum read position. AHEADDB also checks the edit digest to
distinguish divergent histories. PostgreSQL's
[recovery timelines](https://www.postgresql.org/docs/16/continuous-archiving.html)
illustrate this distinction for physical recovery. Live's portable data-only
restore uses its own retained outbox.

## Clocks and freshness

These times have distinct meanings:

| Field | Meaning |
|---|---|
| Event occurred_at | When a domain event happened |
| Event available_at | When that event was available for the temporal learning task |
| Prediction cutoff | The explicit information instant for feature/window selection |
| Revision | Logical committed source boundary, unrelated to event timestamps |
| observed_at | Worker observation of the identified source snapshot |
| source_as_of | Conservative instant when the covered owned source state was verified |
| published_at | Wall-clock observation inside the publication transaction; a lower bound on commit, not source freshness |
| processed_revision | Minimum published source revision across current view definitions |

At read time Live locks and checks the same owned source revision row used by
writers. If that revision still equals the generation revision and its definition
matches, the read has new evidence that the prediction covers the entire committed
owned source. It may renew source_as_of from that verification, leaving publication
and original snapshot-observation times intact. Source silence therefore does not
require unnecessary model work. This guarantee ends at the owned source; it says
nothing about an external upstream feed that has stopped ingesting.

Known uncovered edits, replaced models/cutoffs and old observations are stale.
Clock discontinuities are unknown. Both require explicit `allow_stale=true`;
otherwise reads fail with 503. A database/network outage is unavailable, never a
fresh cached success. Latest-published and retained-generation reads use the same
checks. `max_age_seconds` adds a caller's stricter source-observation bound.
A fixed prediction cutoff stays fixed until a new view definition advances it.
Fresh source coverage does not imply the forecast cutoff is appropriate for today.

Every DB connection commits clock evidence separately from the requested operation.
A backward DB wall-clock movement, or a wall-vs-process-monotonic discrepancy above
two seconds while a process is running, latches unknown coverage. Operator clock
acknowledgement invalidates publication pointers and queues new work. Leases use
the DB clock and monotonically increasing fences; a clock jump never authorizes an
expired worker to overwrite a newer claimant. A forward jump during complete
process downtime cannot be distinguished from elapsed downtime using these clocks;
leases/deadlines expire conservatively. A new owned-source verification can establish
a new observation. There is no external trusted-clock SLA.

## Models, reuse and generations

Models are safe declarative training recipes plus a retained training snapshot,
not executable serialized files. A recovered process deterministically refits the
recipe using pinned dependencies and checks a canonical model identity. The Live
identity includes learned state, task, training data, feature preprocessing,
numerical runtime and compiler/model implementation hashes. An incompatible
runtime requires explicit replacement registration. Model replay costs count as
recovery/refresh costs. No untrusted pickle or arbitrary Python/SQL is loaded.

The existing Engine computes dependency differences across full snapshot indexes,
invalidates both owners on moves, and handles insert/update/delete and late rows.
All event relations participate in context reuse decisions. Entity availability,
history, cutoff, schema, model and preprocessing are semantic dependencies.
Changing the cutoff or model conservatively rebuilds; unsupported schema changes
fail. Expiring windows are handled by advancing the declared cutoff, not by silently
changing the task on wall-clock ticks. Provenance describes invalidation/input
membership, never causal effects.

A worker claims bounded jobs with a lease and per-view monotonic fence. `once()`
renews the entire claimed group during computation, at one third of the lease
interval. Renewal and publication share one ownership check under the revision
lock: every lease must still be live and every fence, definition and purge epoch
must match, with a known clock. Renewal changes only the lease expiry; it does not
increase attempts or advance source coverage. An invalid member prevents renewal
of the whole group. Publication then atomically writes the
complete selected generation, pointers, job completion/supersession and minimum
consumer progress. An older source revision cannot replace a newer publication.
Expired/cancelled workers are fenced. Retried computation may repeat; only
publication is idempotent at this transaction boundary. There is no universal
exactly-once external-effect claim.

The renewal thread stops and joins before publication or error handling. A failed
renewal rejects the computed result. Process death stops renewals, so another
worker can reclaim after the last lease expires. `max_run_seconds` bounds renewal
and acceptance of computation using the process monotonic clock; it defaults to
900 seconds (maximum 86400). At that limit renewal stops, and a late result cannot
publish. A hung Python/native computation is not forcibly interrupted; its last
lease can remain live for up to another lease interval, plus in-flight database
operation time. End the worker process to release its CPU/memory. The low-level
`claim()` / `compute()` / `publish()` API stays explicit: callers managing their
own lifecycle must call `renew(claim)` before expiry or use `once()`.

Views bundled into one generation publish mutually atomically. Separately
requested latest views can return different generation/source revisions.
`POST /v1/view-groups/read` reads two to eight distinct named views under the
same owned revision lock used by publishing, source edits and retention. Under
PostgreSQL's default [Read Committed isolation](https://www.postgresql.org/docs/16/transaction-iso.html#XACT-READ-COMMITTED),
successive statements can observe commits; the revision lock serializes these
Live operations through the end of each transaction. A latest grouped read
requires every current pointer to share a generation. A pinned read requires
every requested view to be retained in the specified generation. Neither mode
substitutes another generation. Every answer shares the generation ID,
snapshot, data version, source revision, observation time and publication time.
The worker rejects reuse of a retained generation ID. Coverage is assessed
against one clock and source observation and each view's freshness budget. An unavailable member
fails the entire read, except that callers may explicitly opt into stale or
unknown coverage for complete groups.

## Planner and bounds

Full rebuild and FIFO process the oldest durable job. FIFO may use the original
incremental Engine when its process still retains a compatible prior context.
Debouncing coalesces newer source revisions after a quiet period with a maximum
wait. The budget planner preserves the earliest outstanding age/deadline, uses an
interpretable conservative moving average of observed cost, and prioritizes aged
work before deadline slack. Compatible tasks share source revision, schema,
history, cutoff and preprocessing, while running their own models. Superseded jobs
are completed only when a covering newer source generation commits.

Default bounds: 10,000 pending/running jobs (projected transaction size checked),
128 views, 100,000 source rows/64 MiB stored source payload, three attempts per job,
30-second renewable leases (maximum 300), 900-second compute lifetime, four cached
engine groups and 128 cached models.
Backpressure rejects the whole source edit. Poison work becomes failed, keeps
coverage stale, and needs correction/retry or a covering later valid revision.
Limits are safety bounds, not measured throughput guarantees. Choose a lease long
enough for normal database round trips and scheduling pauses. A process pause,
database outage or model holding the Python interpreter lock can still prevent
timely renewal; the worker then fails safely. Increasing the compute lifetime
allows longer work without increasing the ordinary dead-worker lease delay.

Retention protects active pointers and job source versions. Purging an entity
removes all retained versions of its events, including moved events, and invalidates
all models and generations because training can depend on every entity. Refitting
is then required. Old retained generation IDs cannot retrieve purged data. Backups
are private source artifacts; pre-purge backups need an external current purge
ledger replayed before any service is started. The portable restore path locks a source-bound ledger through its import commit and replays purge intent before importing rows. The owner must supply the current external ledger; stale ledger copies cannot prove later deletions. Restores are offline cutovers, without automatic purge propagation to other live copies.

## Foundations and alternatives

PostgreSQL's [isolation documentation](https://www.postgresql.org/docs/current/transaction-iso.html)
warns that sequences are not transactional; its [logical decoding documentation](https://www.postgresql.org/docs/current/logicaldecoding-explanation.html)
requires duplicate handling after crashes and a coordinated snapshot transition.
The owned revision lock avoids claiming production CDC correctness.
[Hypothesis](https://hypothesis.readthedocs.io/) supplies generated test sequences.

[Materialize](https://materialize.com/docs/fundamentals/concepts/views/) already
maintains durable incremental SQL views and supports explicit
[bounded-staleness reads](https://materialize.com/docs/serve-results/isolation-level/).
[dbt State](https://docs.getdbt.com/docs/deploy/dbt-state-about) already makes reuse
and freshness-aware rebuild decisions. [Feast](https://docs.feast.dev/getting-started/concepts/point-in-time-joins)
already supports point-in-time feature retrieval. Live does not claim those ideas
as new. Its bounded experiment is maintaining this existing statistical engine's
entity predictions through owned-source edits and worker failure. Whether its
planner improves end-to-end work or deadlines is an experimental question.


### Lossless integer source transport

Live snapshot JSON and the read-only PostgreSQL adapter reconstruct declared
numeric columns before pandas dtype inference. Signed and unsigned 64-bit
integers retain exact values with missing entries. A mixed integer/float column
is refused if binary64 conversion would change any supplied integer. PostgreSQL
`numeric`/decimal values retain the existing binary64 conversion contract.
All-null wire columns carry missing values without a serialized pandas dtype.
Already rounded historical payloads cannot recover their original integers.

The pinned Live model runtime now includes snapshot-ingestion source identity.
Models registered under an older runtime must be explicitly registered again;
existing records and historical results are preserved. The v4 compiler and its
preprocessing identity are unchanged by this source-transport correction.
