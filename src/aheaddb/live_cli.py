"""Live commands import the optional PostgreSQL extra only when invoked."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Annotated, Literal

import typer

app = typer.Typer(no_args_is_help=True, help="Durable owned-source predictive views (install aheaddb[live]).")


def _emit(data):
    from .project import json_text
    typer.echo(json_text(data))


def _store(namespace):
    dsn = os.environ.get("AHEAD_LIVE_DSN")
    if not dsn:
        raise typer.BadParameter("Set AHEAD_LIVE_DSN to your dedicated owned PostgreSQL database")
    from .live import Store
    return Store(dsn, namespace)


@app.command()
def init(namespace: str = "ahead_live"):
    """Create/version-check only the dedicated Live schema."""
    _store(namespace).migrate()
    typer.echo('{"schema_version":1}')


@app.command()
def demo(namespace: str = "ahead_live", entities: Annotated[int, typer.Option(min=24, max=2000)] = 40):
    """Bootstrap fresh synthetic owned rows, two recipes and two view definitions."""
    from .demo import demo_schema, demo_tables, demo_tasks
    from .live import ModelRecipe, ViewDefinition
    from .snapshot import Snapshot
    store = _store(namespace)
    store.migrate()
    store.bootstrap(Snapshot(demo_tables(entities=entities), demo_schema()))
    for task in demo_tasks():
        model = store.register_model(ModelRecipe(task=task, training_cutoffs=("2024-03-01", "2024-04-01", "2024-05-01"),
                                                 training_as_of="2024-07-01", backend="persistence"))
        store.publish_view(ViewDefinition(model_id=model, cutoff="2024-07-15"))
    _emit(store.status())


@app.command()
def worker(namespace: str = "ahead_live", policy: Literal["full", "fifo", "debounce", "budget"] = "budget",
           once: bool = False,
           lease_seconds: Annotated[float, typer.Option(min=0.001, max=300)] = 30,
           max_run_seconds: Annotated[float, typer.Option(min=0.001, max=86400)] = 900):
    """Run with renewable leases and a bounded compute lifetime. No daemon installation."""
    from .live import Worker
    worker = Worker(_store(namespace), policy, lease_seconds=lease_seconds, max_run_seconds=max_run_seconds)
    while True:
        try:
            receipt = worker.once()
            if receipt:
                _emit(receipt)
        except Exception:
            typer.echo("Refresh failed; inspect private local exception, durable work retained", err=True)
            if once:
                raise typer.Exit(1) from None
            time.sleep(1)
        if once:
            return
        time.sleep(0.05)


@app.command()
def serve(namespace: str = "ahead_live", port: int = 8790):
    """Serve the local v1 HTTP contract; run a worker in another terminal."""
    import uvicorn

    from .live.api import create_live_app
    uvicorn.run(create_live_app(_store(namespace)), host="127.0.0.1", port=port, access_log=False)


@app.command()
def model(recipe: Path, namespace: str = "ahead_live"):
    """Register a JSON training recipe (never load executable model bytes)."""
    from .live import ModelRecipe
    _emit({"model_id": _store(namespace).register_model(ModelRecipe.model_validate_json(recipe.read_text()))})


@app.command()
def view(definition: Path, namespace: str = "ahead_live"):
    from .live import ViewDefinition
    _emit({"view_name": _store(namespace).publish_view(ViewDefinition.model_validate_json(definition.read_text()))})


@app.command()
def edit(transaction: Path, namespace: str = "ahead_live"):
    from .live import Edit
    _emit({"revision": _store(namespace).edit(Edit.model_validate_json(transaction.read_text()))})


def _document(path: Path, model):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("Repeated JSON field")
        return result

    try:
        return model.model_validate(json.loads(path.read_bytes(), object_pairs_hook=unique))
    except (ValueError, OSError, RecursionError):
        raise typer.BadParameter(f"Provide a readable {model.__name__} JSON file with unique keys") from None


@app.command()
def commit(source_id: str, transaction: Path, namespace: str = "ahead_live"):
    """Apply an edit to the source ID from status. Save stdout for read-group --after."""
    from .live import Conflict, Edit
    edit = _document(transaction, Edit)
    try:
        receipt = _store(namespace).commit(edit, source_id=source_id)
    except Conflict:
        typer.echo("Conflict. Check the expected source and original transaction before retrying.", err=True)
        raise typer.Exit(3) from None
    typer.echo(receipt.model_dump_json(indent=2))


@app.command()
def read_group(names: list[str], namespace: str = "ahead_live", generation: str | None = None,
               max_age_seconds: float | None = None, allow_stale: bool = False,
               after: Annotated[list[Path] | None, typer.Option(help="One receipt from live commit.")] = None):
    """Read 2–8 views from one publication. Older data must still cover --after."""
    from .live import CommitReceipt, Conflict, Unavailable
    from .live.contracts import GroupRead
    if after and len(after) != 1:
        raise typer.BadParameter("Supply --after at most once")
    receipt = _document(after[0], CommitReceipt) if after else None
    try:
        query = GroupRead(names=tuple(names), generation=generation, max_age_seconds=max_age_seconds,
                          allow_stale=allow_stale, after=receipt)
    except ValueError:
        raise typer.BadParameter(
            "Use 2–8 distinct view names. If given, the generation must be nonempty and the age in (0, 86400]."
        ) from None
    try:
        group = _store(namespace).read_group(query)
    except Conflict:
        typer.echo("Conflict. Check the source and its retained edit history before using this receipt.", err=True)
        raise typer.Exit(3) from None
    except Unavailable as exc:
        typer.echo(f"No eligible publication. {exc}. Check status and retry the read.", err=True)
        raise typer.Exit(4) from None
    typer.echo(group.model_dump_json(indent=2))


@app.command()
def read(name: str, namespace: str = "ahead_live", generation: str | None = None,
         max_age_seconds: float | None = None, allow_stale: bool = False):
    answer = _store(namespace).read(name, generation=generation, max_age_seconds=max_age_seconds, allow_stale=allow_stale)
    typer.echo(answer.model_dump_json(indent=2))


@app.command()
def status(namespace: str = "ahead_live"):
    _emit(_store(namespace).status())


@app.command()
def cancel(name: str, namespace: str = "ahead_live"):
    _store(namespace).cancel(name)


@app.command()
def retry(name: str, namespace: str = "ahead_live"):
    _store(namespace).retry(name)


@app.command()
def retain(namespace: str = "ahead_live", per_view: int = 5):
    _emit(_store(namespace).retain(per_view))


@app.command()
def acknowledge_clock(namespace: str = "ahead_live"):
    """Assert clock is stable; invalidate existing publication pointers and refresh."""
    _store(namespace).acknowledge_clock()


@app.command()
def backup(destination: Path, ledger: Path, namespace: str = "ahead_live"):
    """Save a private data-only backup. Supply the current external purge ledger."""
    from .live.maintenance import backup
    _emit({"sha256": backup(_store(namespace), destination, ledger)})


@app.command()
def restore(source: Path, ledger: Path, namespace: Annotated[str, typer.Option()]):
    """Restore into a fresh namespace, replaying current purge intent first."""
    from .live.maintenance import restore
    restore(_store(namespace), source, ledger)
    typer.echo('{"restored":true,"clock_acknowledgement_required":true}')


@app.command()
def purge(entity: str, ledger: Path, namespace: str = "ahead_live"):
    """Erase an entity and all derived artifacts; preserve intent outside backups."""
    from .live.maintenance import purge
    _emit({"revision": purge(_store(namespace), entity, ledger)})


@app.command()
def bootstrap(source: Path, namespace: str = "ahead_live"):
    """Create the declared owned source once from a data-only JSON bootstrap file."""
    from .live.contracts import Bootstrap
    from .live.store import decode_snapshot
    document = Bootstrap.model_validate_json(source.read_text())
    store = _store(namespace)
    store.migrate()
    revision = store.bootstrap(decode_snapshot(document.model_dump(mode="json", by_alias=True)))
    _emit({"api_version": "v1", "revision": revision})


@app.command()
def evaluate(request: Path, namespace: str = "ahead_live"):
    """Chronological evaluation against prior, historical and tabular models."""
    from .live.contracts import EvaluationRequest
    report = _store(namespace).evaluate(EvaluationRequest.model_validate_json(request.read_text()))
    typer.echo(report.model_dump_json(indent=2))
