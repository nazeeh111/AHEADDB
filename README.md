# AHEADDB Live

**A committed order is not yet a covered forecast.**

AHEADDB adds temporal predictions to a PostgreSQL source and makes their coverage explicit. Source edits and refresh jobs commit together. Workers publish complete generations; current reads refuse results that do not cover the source. An older result is available only when the caller asks for it.

[Check a saved edit](#check-a-saved-edit) · [Run SignalDesk](docs/live-quickstart.md) · [Replay this example](docs/presentation/README.md) · [Python SDK](#use-the-library) · [HTTP contract](contracts/v1/openapi.json)

<picture>
  <source media="(max-width: 600px)" srcset="docs/presentation/coverage-mobile.png">
  <img src="docs/presentation/coverage.png" alt="Recorded synthetic workflow: source and generation both cover revision 1; a 450-unit order commits revision 2 while current reads refuse generation1; after worker recovery generation2 is accepted. C0000 expected revenue changes from 97.3 to 315.0 synthetic shop units, with the same task, model and July 15 information cutoff.">
</picture>

The distinction is observable. In the [completed synthetic run](docs/presentation/journey.json), a **450-unit order** advances source revision **1→2**. Both current feature reads refuse the uncovered edit. Explicit older-result reads remain marked **stale**. The worker then publishes revision 2; C0000's expected-revenue output changes **97.3→315.0 synthetic shop units**, with task, model and July 15, 2024 cutoff fixed. These values demonstrate software integration, not forecasting accuracy.

## One source boundary, visible recovery

- **A receipt belongs to the source edit.** Retrying the same request recovers revision 2 without adding another order. An invalid orphan-customer edit leaves the source revision unchanged.
- **A generation belongs to a covered revision.** A fresh Store instance reopens the same published generation. Use a grouped read for two features that must come from one publication.
- **A backup belongs to a captured boundary.** The data-only export reopens in a fresh namespace with its clock marked **unknown**. Restore does not claim knowledge of later writes or silently turn old coverage fresh. [Files, replay route and limits](docs/presentation/README.md).

SignalDesk Live is the included shop-planning application. Choose a customer, record a synthetic order and inspect return probability and expected revenue. Source entry remains available when the worker is stopped, while current estimates are hidden. The application saves the request in this tab before sending; **Retry saved order** recovers a lost receipt and keeps customer/amount fixed until confirmation. The desk reports publication freshness. To verify one particular order, [save a source-bound receipt](#check-a-saved-edit) when you submit it.

[Actual recovered desktop](docs/presentation/recovered-desktop.png) · [Actual 390px phone](docs/presentation/recovered-mobile.png) · [Worker-wait capture](docs/presentation/worker-wait.png) · [Browser journey](docs/presentation/browser-journey.json)

The captures show a separate real browser order advancing revision 2→3. No outreach, purchases, private records, external model or paid service is involved. The existing warm-paper SignalDesk interface is preserved.

## Check a saved edit

A worker can fall behind. A restored source can reach revision 2 again with a different order. The SDK can bind a grouped read to **the edit you submitted**.

```python
from pathlib import Path
from aheaddb.live import Edit, Unavailable
from aheaddb.live.client import Client

order = Edit.model_validate_json(Path("examples/live-order.json").read_text())
with Client() as shop:
    source = shop.status_typed().source_id
    receipt = shop.commit(order, source_id=source)
    try:
        group = shop.read_group(("return_14d", "revenue_14d"), after=receipt)
        print(group.generation, group.answers["revenue_14d"].predictions["C0000"])
    except Unavailable:
        print("Keep the receipt. Wait for the worker and retry the grouped read.")
```

Run this against the synthetic Live shop from the repository root. Save the intended source ID before sending the order. If a response is lost, reuse the original source ID and identical transaction. A conflict requires checking the source and retained history. Keep the receipt private because it contains a request digest. [CLI steps and recovery](docs/live-quickstart.md#read-after-one-specific-edit) · [Precise guarantee](docs/live-design.md#which-edit-does-a-publication-cover)

## Run it locally

Use Python 3.12 or 3.13 and uv. From a checkout, the shortest local experiment creates a synthetic DuckDB shop and explains a prediction plan without PostgreSQL.

```sh
uv sync --frozen
uv run --no-sync ahead demo run/intro
uv run --no-sync ahead plan --task return_14d --project run/intro/ahead.json
```

For **SignalDesk Live**, add a dedicated PostgreSQL 15+ development source.

```sh
git clone https://github.com/nazeeh111/AHEADDB.git
cd AHEADDB
uv sync --frozen --extra live
# Set AHEAD_LIVE_DSN to your own dedicated development database.
uv run --no-sync ahead live demo
uv run --no-sync ahead live worker
```

In two more terminals, start the API and application. Only the API and worker
need the database setting:

```sh
uv run --no-sync ahead live serve
# Another terminal:
uv run --no-sync python examples/live_desk/app.py
```

Open **http://127.0.0.1:8791**. [Database setup and recovery walkthrough](docs/live-quickstart.md).
This is a synthetic, historical shop with a fixed July 15, 2024 information cutoff.
It needs no API key, model download, GPU or paid service.

## What is covered

| Surface | Contract |
|---|---|
| Source | Explicit entity/event keys, event and availability clocks; owned PostgreSQL edits with durable revision receipts |
| Tasks | Binary count/sum thresholds and numerical count/sum outcomes; mature labels and purged chronological evaluation |
| Models | Conventional CPU estimators, prior/historical comparisons and explicit model/preprocessing identities |
| Worker | Renewable leases, bounded compute lifetime, fencing, retry and atomic publication of complete generations |
| Reads | Task, model, information cutoff, source ID/revision, generation and freshness; explicit older-result opt-in |
| Recovery | Retention, source-bound purge ledger and portable data-only backups; fresh-namespace restore |
| Integration | Typed Python SDK, JSON CLI, v1 HTTP contract and an independent developer application example |

Two independent latest reads can observe separate publications, even at one
source revision. Use `read_group` to require one shared generation. A source check cannot detect an absent external
feed. This local implementation does not provide production authentication,
external CDC, automatic retraining, high availability or continuous WAL/PITR.
[Full boundaries](docs/live-design.md) · [Security](SECURITY.md).

## Development compiler and historical evidence

The current checkout is **0.3.1.dev1**. Its v4 compiler preserves large integer
sums and representable floating-point cancellation, rejects non-finite inputs
and true overflow, and distinguishes missing features from invalid labels.
Nullable integers also survive JSON and PostgreSQL ingestion without float
rounding; lossy mixed columns are refused. Snapshot-ingestion code is part of
the pinned model runtime. **Old model recipes refuse reload** until
explicitly refitted; retain the previous source and backup for migration.
[Exact numerical semantics](docs/architecture.md).

Earlier v4 checks passed 150 core/adapter tests and 64 PostgreSQL Live integration cases,
plus Ruff and mypy. The shipped browser handler has a separate pending/unconfirmed
edit regression. These checks establish bounded software behavior, not forecast
quality. [Current verification and limits](docs/live-verification.md).

The v0.3.0 release, its recordings and 90-case workload study remain frozen.
The earlier public-data experiments include failures and mixed results. They
were **not rerun or resealed for the v4 compiler** and do not establish current
predictive quality or a general speed advantage.
[Historical overview](docs/historical-overview.md) · [Frozen Live workload](docs/live-results.md) ·
[Earlier temporal results](docs/v020-results.md) ·
[v0.3.0 release](https://github.com/nazeeh111/AHEADDB/releases/tag/v0.3.0).

## Use the library

```python
from aheaddb import Compiler, Snapshot
from aheaddb.demo import demo_schema, demo_tables, demo_tasks

snapshot = Snapshot(demo_tables(), demo_schema())
task = demo_tasks()[0]
print(Compiler(snapshot).plan(task, "2024-07-15"))
```

Declare your own `Schema`, `Event`, `Task` and `Outcome`; consume predictions
through `Engine` or the Live SDK. The [developer walkthrough](examples/live_developer.py)
declares an independent accounts/activity schema, evaluates temporal tasks,
publishes views and waits for its acknowledged edit revision. Its generated rows
are integration evidence. [SDK and temporal contracts](docs/architecture.md) ·
[Compatibility inspector](docs/quickstart.md) · [MCP integration](docs/agents.md).

## Verify a checkout

```sh
uv sync --frozen --extra dev --extra mcp --extra live
# AHEAD_TEST_POSTGRES must point only at a disposable test source.
uv run --no-sync pytest -q
node tests/live_desk.browser.mjs
uv run --no-sync ruff check src scripts tests examples/live_desk examples/live_developer.py
uv run --no-sync mypy src/aheaddb
uv build
```

Database tests skip without the explicit test connection. Optional FastDFS checks
need their separate extra. Public-data studies are separate, expensive experiments;
routine tests do not rerun them. Node is needed only for the small shipped-handler
regression, not for the application itself.

Apache 2.0 source. UCI-derived evaluation records retain CC BY 4.0 attribution.
[License](LICENSE) · [Data attribution](docs/data.md) ·
[Third-party research notices](docs/THIRD_PARTY_RESEARCH.md).
