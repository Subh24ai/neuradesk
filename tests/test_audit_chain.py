"""The hash-chained audit log: one chain per org, tamper-evident, append-only [S10]."""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

import audit
from audit.__main__ import main as audit_cli
from core.db.models import AuditEventModel, OrganizationModel
from tests import pg

_USER = audit.Actor("user", "u-1")


@pytest.fixture()
def factory(db_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> sessionmaker[Session]:
    """Sessions on a migrated database that the app's own code uses too."""
    made = sessionmaker(bind=db_engine, autoflush=False)
    monkeypatch.setattr("core.db.session.SessionLocal", made)
    return made


def _append(factory: sessionmaker[Session], org: str | None = "org-a", n: int = 1, **kwargs: Any) -> None:
    """Append ``n`` events, each in its own transaction."""
    for _ in range(n):
        with factory() as db:
            audit.append(db, org_id=org, actor=_USER, action="ticket.created", **kwargs)
            db.commit()


def _as_owner(engine: Engine, statement: str) -> None:
    """Run a statement with the trigger off, as someone with owner rights could."""
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE audit_events DISABLE TRIGGER USER"))
        conn.execute(text(statement))
        conn.execute(text("ALTER TABLE audit_events ENABLE TRIGGER USER"))


def test_append_and_verify(factory: Any) -> None:
    """The first event opens the chain; the whole chain verifies."""
    _append(factory, n=3, data={"before": None, "after": {"n": 1, "share": 0.5, "ok": True}}, reason="why")
    with factory() as db:
        rows = db.query(AuditEventModel).filter_by(org_id="org-a").order_by(AuditEventModel.seq).all()
        assert [(r.seq, r.action) for r in rows] == [
            (1, "chain.opened"), (2, "ticket.created"), (3, "ticket.created"), (4, "ticket.created")]
        assert rows[0].prev_hash == bytes(32)
        assert all(b.prev_hash == a.row_hash for a, b in zip(rows, rows[1:], strict=False))
        result = audit.verify(db, "org:org-a")
    assert (result.ok, result.checked_rows, result.head_seq, result.first_broken_seq) == (True, 4, 4, None)


@pytest.mark.parametrize("statement, broken", [
    ("UPDATE audit_events SET actor_id = 'u-2' WHERE seq = 3", 3),
    ("UPDATE audit_events SET data = '{\"x\": 1}' WHERE seq = 2", 2),
    ("DELETE FROM audit_events WHERE seq = 3", 3),
    ("DELETE FROM audit_events WHERE seq = 5", 5),  # the newest row: only the head knows
    ("DELETE FROM audit_events", 1),
])
def test_tampered_row_detected_at_its_seq(factory: Any, db_engine: Engine, statement: str, broken: int) -> None:
    """A changed or missing row is named."""
    _append(factory, n=4)
    _as_owner(db_engine, statement)
    with factory() as db:
        result = audit.verify(db, "org:org-a")
    assert (result.ok, result.first_broken_seq) == (False, broken)


def test_rehashed_row_is_still_detected(factory: Any, db_engine: Engine) -> None:
    """Recomputing the changed row's own hash only moves the break to the next link."""
    _append(factory, n=3)
    with factory() as db:
        row = db.query(AuditEventModel).filter_by(seq=3).one()
        fields = {c: getattr(row, c) for c in audit.HASHED_FIELDS} | {"actor_id": "u-2"}
        forged = audit.row_hash(row.prev_hash, fields).hex()
    _as_owner(db_engine, f"UPDATE audit_events SET actor_id = 'u-2', row_hash = '\\x{forged}' WHERE seq = 3")
    with factory() as db:
        assert audit.verify(db, "org:org-a").first_broken_seq == 4


@pytest.mark.parametrize("statement", [
    "UPDATE audit_events SET reason = 'x'", "DELETE FROM audit_events", "TRUNCATE audit_events"])
def test_update_and_delete_blocked_by_trigger(factory: Any, db_engine: Engine, statement: str) -> None:
    """Even the table's owner can't change or empty the log by accident."""
    _append(factory)
    with pytest.raises(DBAPIError, match="append-only"), db_engine.begin() as conn:
        conn.execute(text(statement))


def test_parallel_appends_keep_one_chain_per_org(factory: Any) -> None:
    """Writers racing to open and extend two chains never fork or skip."""
    errors: list[BaseException] = []

    def work(org: str) -> None:
        try:
            _append(factory, org, n=10)
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=work, args=(org,)) for org in ("org-a", "org-b") * 4]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    with factory() as db:
        for org in ("org-a", "org-b"):
            result = audit.verify(db, f"org:{org}")
            assert (result.ok, result.checked_rows) == (True, 41)


def test_rollback_of_business_tx_rolls_back_event(factory: Any) -> None:
    """The change and its event commit together or not at all."""
    _append(factory)
    with factory() as db:
        db.add(OrganizationModel(id="org-x", name="X", slug="x", invite_code="x"))
        audit.append(db, org_id="org-a", actor=_USER, action="ticket.created")
        db.flush()
        db.rollback()
    with factory() as db:
        assert db.get(OrganizationModel, "org-x") is None
        assert audit.verify(db, "org:org-a").head_seq == 2


def test_no_email_or_name_in_audit_rows(factory: Any) -> None:
    """Emails and secrets are masked in data and reason, and refused as an actor [S13]."""
    _append(factory, reason="asked by ada@corp.com", data={"note": "bob@corp.com", "api_key": "sk-123"})
    with factory() as db:
        row = db.query(AuditEventModel).filter_by(seq=2).one()
        assert "@" not in f"{row.reason}{row.data}" and "sk-123" not in str(row.data)
        with pytest.raises(ValueError, match="ID"):
            audit.append(db, org_id="org-a", actor=audit.Actor("user", "ada@corp.com"), action="ticket.created")


def test_unknown_action_is_refused(factory: Any) -> None:
    """An action that isn't in the catalogue can't be written, so the list stays complete."""
    with factory() as db, pytest.raises(ValueError, match="made.up"):
        audit.append(db, org_id="org-a", actor=_USER, action="made.up")


def test_events_without_an_org_go_to_the_platform_chain(factory: Any) -> None:
    """Nothing is dropped for lack of an org."""
    _append(factory, org=None)
    with factory() as db:
        assert audit.verify(db, "platform").checked_rows == 2


def test_cli_verify_names_the_broken_seq(factory: Any, db_engine: Engine, capsys: Any) -> None:
    """`python -m audit verify` passes on intact chains and fails, naming the seq, on a broken one."""
    with factory() as db:
        db.add(OrganizationModel(id="org-a", name="A", slug="a", invite_code="a"))
        db.commit()
    _append(factory, n=2)
    _append(factory, org=None)
    assert audit_cli(["verify"]) == 0
    _as_owner(db_engine, "UPDATE audit_events SET reason = 'x' WHERE chain_id = 'org:org-a' AND seq = 2")
    assert audit_cli(["verify", "--org", "org-a"]) == 1
    assert "BROKEN at seq 2" in capsys.readouterr().out


def test_missing_chain_is_not_reported_as_fine(factory: Any) -> None:
    """An org whose whole chain, head included, was wiped does not verify."""
    with factory() as db:
        result = audit.verify(db, "org:gone")
    assert (result.ok, result.first_broken_seq) == (False, 1)


# ── Database roles (DATA_MODEL §4.4). The app logs in as neuradesk_app from B10 on ──


@pytest.fixture()
def connect_as(db_engine: Engine) -> Iterator[Callable[[str], Engine]]:
    """Factory: an engine logged in as an ordinary user that is only a member of the given role."""
    login = f"nd_login_{uuid.uuid4().hex[:8]}"
    admin = create_engine(pg.server_url(), isolation_level="AUTOCOMMIT")
    engines: list[Engine] = []

    def _connect(role: str) -> Engine:
        with admin.connect() as conn:
            conn.execute(text(f"CREATE ROLE {login} LOGIN PASSWORD 'x' IN ROLE {role}"))
        url = make_url(str(db_engine.url.render_as_string(hide_password=False)))
        engines.append(create_engine(url.set(username=login, password="x"),
                                     connect_args={"options": f"-c role={role}"}))
        return engines[-1]

    yield _connect
    for engine in engines:
        engine.dispose()
    with admin.connect() as conn:
        conn.execute(text(f"DROP ROLE IF EXISTS {login}"))
    admin.dispose()


def test_app_role_can_only_append(factory: Any, connect_as: Callable[[str], Engine]) -> None:
    """Logged in as neuradesk_app: appending works; changing or emptying the log is a permission error."""
    _append(factory)
    app = connect_as("neuradesk_app")
    with app.connect() as conn:
        assert conn.execute(text("SELECT current_user, rolsuper FROM pg_roles WHERE rolname = session_user")
                            ).one() == ("neuradesk_app", False)
    _append(sessionmaker(bind=app), n=2)
    with factory() as db:
        assert audit.verify(db, "org:org-a").checked_rows == 4
    for statement in ("UPDATE audit_events SET reason = 'x'", "DELETE FROM audit_events", "TRUNCATE audit_events",
                      "DELETE FROM audit_chain_heads", "TRUNCATE audit_chain_heads",
                      "ALTER TABLE audit_events DISABLE TRIGGER USER"):
        with pytest.raises(DBAPIError, match="permission denied|must be owner"), app.begin() as conn:
            conn.execute(text(statement))


def test_roles_have_only_the_designed_grants(db_engine: Engine) -> None:
    """The grants on the audit tables are exactly the ones in DATA_MODEL §4.4, and neither role is privileged."""
    with db_engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT grantee, table_name, privilege_type FROM information_schema.role_table_grants "
            "WHERE grantee IN ('neuradesk_app', 'neuradesk_maint', 'PUBLIC') AND table_schema = 'public'")).all()
        flags = conn.execute(text(
            "SELECT bool_or(rolsuper OR rolcreaterole OR rolcreatedb OR rolbypassrls OR rolcanlogin) "
            "FROM pg_roles WHERE rolname IN ('neuradesk_app', 'neuradesk_maint')")).scalar_one()
    grants: dict[tuple[str, str], set[str]] = {}
    for grantee, table, privilege in rows:
        grants.setdefault((grantee, table), set()).add(privilege)
    assert grants == {
        ("neuradesk_app", "audit_events"): {"SELECT", "INSERT"},
        ("neuradesk_app", "audit_chain_heads"): {"SELECT", "INSERT", "UPDATE"},
        ("neuradesk_maint", "audit_events"): {"SELECT", "INSERT", "DELETE"},
        ("neuradesk_maint", "audit_chain_heads"): {"SELECT", "INSERT", "UPDATE", "DELETE"},
    }
    assert flags is False


def test_maintenance_role_deletes_only_with_the_switch_on(
    factory: Any, connect_as: Callable[[str], Engine],
) -> None:
    """neuradesk_maint can remove a chain, but only inside a transaction that says so."""
    _append(factory)
    maint = connect_as("neuradesk_maint")
    with pytest.raises(DBAPIError, match="append-only"), maint.begin() as conn:
        conn.execute(text("DELETE FROM audit_events"))
    with maint.begin() as conn:
        conn.execute(text("SET LOCAL neuradesk.audit_maintenance = 'on'"))
        assert conn.execute(text("DELETE FROM audit_events WHERE org_id = 'org-a'")).rowcount == 2
    with pytest.raises(DBAPIError, match="permission denied"), maint.begin() as conn:
        conn.execute(text("SET LOCAL neuradesk.audit_maintenance = 'on'"))
        conn.execute(text("UPDATE audit_events SET reason = 'x'"))
