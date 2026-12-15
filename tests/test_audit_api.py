"""The audit API: an org's admins can read, verify and export their own chain, and every read is recorded [S10]."""

from __future__ import annotations

import csv
import io
import json
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

import audit
from core.db.models import AuditEventModel, TicketModel
from tests.test_api import _register_and_verify
from tests.test_audit_routes import World


@pytest.fixture()
def world(test_client: TestClient, db_engine: Engine) -> World:
    """A registered org on a fresh database."""
    return World(test_client, db_engine)


def _get(world: World, path: str, token: str | None = None) -> Any:
    """GET as the org's admin unless another token is given."""
    return world.client.get(path, headers={"Authorization": f"Bearer {token or world.admin}"})


_READS = ["/v2/audit/events", "/v2/audit/verify", "/v2/audit/export.csv"]


@pytest.mark.parametrize("path", _READS)
def test_only_admins_read_the_audit_log(world: World, path: str) -> None:
    """Members get 403 and anonymous callers 401 or 403; neither sees a row."""
    assert _get(world, path, world.member).status_code == 403
    assert world.client.get(path).status_code in (401, 403)


@pytest.mark.parametrize("path", _READS)
def test_audit_reads_are_audited_before_data_is_returned(world: World, path: str, monkeypatch: Any) -> None:
    """Reading the log is itself on the log; if that can't be written, nothing is returned."""
    assert _get(world, path).status_code == 200
    last = world.events()[-1]
    assert (last.action, last.object_type) == ("data.read_sensitive", "audit_log")
    monkeypatch.setattr("api.auditing.audit.append", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    world.client = TestClient(world.client.app, raise_server_exceptions=False)
    broken = _get(world, path)
    assert broken.status_code == 500 and "auth.session_started" not in broken.text


def test_events_filters_and_pages(world: World) -> None:
    """Newest first, filtered, and paged with a cursor."""
    world.call("POST", "/tickets", world.member, json={"text": "I forgot my password"})
    page = _get(world, "/v2/audit/events?action=ticket.created").json()
    assert [e["action"] for e in page["events"]] == ["ticket.created"]
    event = page["events"][0]
    assert event["ticket_id"] and len(event["row_hash"]) == 64 and event["actor_id"] == world.user("ada@corp.com").id
    by_ticket = _get(world, f"/v2/audit/events?ticket_id={event['ticket_id']}").json()["events"]
    assert [e["seq"] for e in by_ticket] == [event["seq"]]

    seen: list[int] = []
    cursor = ""
    while cursor is not None:
        body = _get(world, f"/v2/audit/events?limit=3&to={event['occurred_at'].replace('+', '%2B')}{cursor}").json()
        seen += [e["seq"] for e in body["events"]]
        cursor = f"&cursor={body['next_cursor']}" if body["next_cursor"] else None
    assert seen == sorted(seen, reverse=True) and seen[0] == event["seq"] and seen[-1] == 1


def test_another_orgs_events_are_never_returned(world: World) -> None:
    """Neither listing, exporting nor verifying crosses orgs, whatever the filters say."""
    other = _register_and_verify(world.client, "eve@evil.com", "password123", "Evil")
    tid = world.call("POST", "/tickets", world.member, json={"text": "hello there"})["ticket_id"]
    assert _get(world, f"/v2/audit/events?ticket_id={tid}", other).json()["events"] == []
    with world.session() as db:
        mine = {e.row_hash.hex() for e in db.query(AuditEventModel).filter_by(org_id=world.user("ada@corp.com").org_id)}
    assert not any(h in _get(world, "/v2/audit/export.csv", other).text for h in mine)


def test_verify_reports_a_tampered_row(world: World, db_engine: Engine) -> None:
    """The answer names the broken seq, and only the caller's chain is checked."""
    good = _get(world, "/v2/audit/verify").json()
    assert good["ok"] is True and good["checked_rows"] == good["head_seq"] and good["first_broken_seq"] is None
    org = world.user("ada@corp.com").org_id
    with db_engine.begin() as conn:
        conn.execute(text("ALTER TABLE audit_events DISABLE TRIGGER USER"))
        conn.execute(text("UPDATE audit_events SET reason = 'x' WHERE org_id = :o AND seq = 2"), {"o": org})
        conn.execute(text("ALTER TABLE audit_events ENABLE TRIGGER USER"))
    bad = _get(world, "/v2/audit/verify").json()
    assert (bad["ok"], bad["first_broken_seq"]) == (False, 2)


def test_export_can_be_verified_offline(world: World) -> None:
    """The CSV holds every hashed field, so a reader can recompute the chain without the database."""
    reply = _get(world, "/v2/audit/export.csv")
    assert reply.headers["content-type"].startswith("text/csv")
    rows = list(csv.DictReader(io.StringIO(reply.text)))
    prev = bytes(32)
    for row in rows:
        fields: dict[str, Any] = {f: row[f] or None for f in audit.HASHED_FIELDS} | {"data": json.loads(row["data"])}
        prev = audit.row_hash(prev, fields)
        assert prev.hex() == row["row_hash"]
    assert len(rows) > 3


def test_export_neutralises_spreadsheet_formulas(world: World) -> None:
    """No cell can start a formula when the file is opened in a spreadsheet."""
    with world.session() as db:
        user = world.user("ada@corp.com")
        db.add(TicketModel(id="t", user_id=user.id, org_id=user.org_id, raw_text="x"))
        audit.append(db, org_id=user.org_id, actor=audit.Actor("user", user.id), action="ticket.created",
                     reason="=HYPERLINK(1)")
        db.commit()
    cells = [c for row in csv.reader(io.StringIO(_get(world, "/v2/audit/export.csv").text)) for c in row]
    assert not any(c.startswith(("=", "+", "-", "@")) for c in cells)
    assert "'=HYPERLINK(1)" in cells
