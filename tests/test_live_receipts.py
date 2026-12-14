"""Replay the shipped synthetic records through the public contracts, without a database.

Actual PostgreSQL commits, locks and divergent restores are exercised in test_live.py.
"""
# ruff: noqa: E402  # Collect only when the optional Live dependencies are installed.
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

pytest.importorskip("psycopg")

import aheaddb
from aheaddb import live_cli
from aheaddb.cli import app
from aheaddb.live import CommitReceipt, Conflict, Edit, Store, Unavailable
from aheaddb.live.api import create_live_app
from aheaddb.live.client import Client
from aheaddb.live.contracts import GroupAnswer
from aheaddb.live.store import _require_receipt
from aheaddb.spec import digest

ROOT = Path(__file__).resolve().parents[1]
ORDER = ROOT / "examples/live-order.json"
NAMES = ("return_14d", "revenue_14d")


@pytest.fixture
def archive():
    saved = ROOT / "docs/presentation"
    journey = json.loads((saved / "journey.json").read_text())
    backup = json.loads((saved / "synthetic-backup.json").read_text())
    assert journey["synthetic"] and digest(backup["payload"]) == backup["sha256"] == journey["backup_payload_digest"]
    tables = backup["payload"]["tables"]
    meta = tables["meta"][0]
    edit = Edit.model_validate_json(ORDER.read_text())
    row = next(row for row in tables["outbox"] if row["request_id"] == edit.request_id)
    assert row["revision"] == journey["edit_receipt"] == 2
    assert row["request_hash"] == digest(edit.model_dump())
    receipt = CommitReceipt(source_id=meta["source_id"], revision=row["revision"], edit_sha256=row["request_hash"])
    return journey, meta, row, receipt


def historical_group(journey, section):
    answers = journey[section]
    return GroupAnswer(generation=answers[NAMES[0]]["generation"], answers=answers)


def test_receipt_requires_the_recorded_edit_even_at_the_same_source_revision(archive):
    journey, meta, row, receipt = archive
    assert meta["source_id"] == journey["restore_status"]["source_id"]
    _require_receipt(receipt, meta, row)
    _require_receipt(receipt, dict(meta, revision=3), row)
    for other, record in [(meta, None), (dict(meta, revision=1), row),
                          (dict(meta, source_id="another"), row), (meta, dict(row, revision=3)),
                          (meta, dict(row, request_hash=digest({"other": "edit"})))]:
        with pytest.raises(Conflict):
            _require_receipt(receipt, other, record)


def test_sdk_recovers_lost_response_and_requires_the_acknowledged_boundary(archive):
    journey, _, _, receipt = archive
    submitted = []
    sections = iter(["explicit_older", "after"])

    def respond(request):
        body = json.loads(request.content)
        if request.url.path == "/v1/source/commit":
            submitted.append(body)
            if len(submitted) == 1:
                raise httpx.ReadTimeout("lost response")
            return httpx.Response(200, json=receipt.model_dump())
        assert request.url.path == "/v1/view-groups/read"
        assert body["after"] == receipt.model_dump()
        return httpx.Response(200, json=historical_group(journey, next(sections)).model_dump())

    edit = Edit.model_validate_json(ORDER.read_text())
    with Client(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(Unavailable):
            client.commit(edit, source_id=receipt.source_id)
        saved = client.commit(edit, source_id=receipt.source_id)
        assert saved == receipt and submitted[0] == submitted[1]
        with pytest.raises(Unavailable, match="required edit"):
            client.read_group(NAMES, after=saved, allow_stale=True)
        group = client.read_group(NAMES, after=saved)
        assert group.answers["revenue_14d"].predictions["C0000"] == 315


def test_sdk_rejects_different_receipt_and_separates_conflict_from_lag(archive):
    _, _, _, receipt = archive
    responses = iter([httpx.Response(200, json={**receipt.model_dump(), "edit_sha256": "0" * 64}),
                      httpx.Response(409), httpx.Response(503)])
    with Client(transport=httpx.MockTransport(lambda request: next(responses))) as client:
        with pytest.raises(Unavailable, match="receipt"):
            client.commit(Edit.model_validate_json(ORDER.read_text()), source_id=receipt.source_id)
        with pytest.raises(Conflict):
            client.read_group(NAMES, after=receipt)
        with pytest.raises(Unavailable):
            client.read_group(NAMES, after=receipt)


def test_old_group_request_does_not_send_new_fields(archive):
    journey, _, _, _ = archive

    def respond(request):
        assert "after" not in json.loads(request.content)
        return httpx.Response(200, json=historical_group(journey, "after").model_dump())

    with Client(transport=httpx.MockTransport(respond)) as client:
        assert client.read_group(NAMES).answers[NAMES[0]].coverage.revision == 2


def test_cli_and_http_use_the_same_edit_and_receipt(archive, monkeypatch, tmp_path):
    journey, _, _, receipt = archive

    class Recorded:
        def commit(self, edit, *, source_id):
            assert source_id == receipt.source_id
            assert digest(edit.model_dump()) == receipt.edit_sha256
            return receipt

        def read_group(self, query):
            assert query.names == NAMES and query.after == receipt
            return historical_group(journey, "after")

    recorded = Recorded()
    http = TestClient(create_live_app(recorded))
    body = {"source_id": receipt.source_id, "edit": json.loads(ORDER.read_text())}
    assert http.post("/v1/source/commit", json=body).json() == receipt.model_dump()
    response = http.post("/v1/view-groups/read", json={"names": NAMES, "after": receipt.model_dump()})
    assert response.status_code == 200
    monkeypatch.setattr(live_cli, "_store", lambda namespace: recorded)
    runner = CliRunner()
    written = runner.invoke(app, ["live", "commit", receipt.source_id, str(ORDER)])
    assert written.exit_code == 0 and json.loads(written.stdout) == receipt.model_dump()
    path = tmp_path / "receipt.json"
    path.write_text(written.stdout)
    args = ["live", "read-group", *NAMES, "--after", str(path)]
    result = runner.invoke(app, args)
    assert result.exit_code == 0 and json.loads(result.stdout) == response.json()
    assert runner.invoke(app, [*args, "--after", str(path)]).exit_code == 2
    path.write_text(written.stdout.replace('"revision": 2', '"revision": 1, "revision": 2'))
    assert runner.invoke(app, args).exit_code == 2


def test_cli_conflict_and_pending_are_distinct(monkeypatch):
    class Declined:
        def read_group(self, query):
            if query.generation:
                raise Conflict()
            raise Unavailable("Not yet published")

    monkeypatch.setattr(live_cli, "_store", lambda namespace: Declined())
    runner = CliRunner()
    args = ["live", "read-group", *NAMES]
    current = runner.invoke(app, args)
    assert current.exit_code == 4 and not current.stdout and "retry the read" in current.stderr
    different = runner.invoke(app, [*args, "--generation", "other"])
    assert different.exit_code == 3 and not different.stdout and "Conflict" in different.stderr


def test_v1_schema_matches_the_served_contract():
    assert create_live_app(Store("", "schema_only")).openapi() == json.loads(
        (ROOT / "contracts/v1/openapi.json").read_text()
    )


def test_help_skips_numerical_backends_and_package_exports_still_resolve():
    check = """
import sys
from aheaddb.cli import app
from typer.testing import CliRunner
result = CliRunner().invoke(app, ["live", "--help"])
assert result.exit_code == 0 and "read-group" in result.stdout
assert not {"duckdb", "numpy", "pandas", "scipy", "sklearn", "psycopg"} & sys.modules.keys()
"""
    subprocess.run([sys.executable, "-c", check], check=True)
    assert set(aheaddb.__all__) <= set(dir(aheaddb))
    for name in aheaddb.__all__:
        assert callable(getattr(aheaddb, name))
