"""Who may get answers from a document, and the database's own separation of companies."""

import os
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

from api.kb_access import may_read
from api.models import (
    AdminEventModel,
    Base,
    InviteModel,
    KnowledgePassageModel,
    OrganizationModel,
    OrgConfigModel,
    OrgKnowledgeDocModel,
    OrgUsageModel,
    TicketCommentModel,
    TicketModel,
    UserModel,
    UserSessionModel,
)
from api.row_security import _RULES, _protected, enable_row_security, limit_to_org
from tests.test_api import _register_and_verify, _register_member


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _user(role="member", team=None) -> UserModel:
    return UserModel(id="u", email="u@x.com", role=role, team=team)


def _doc(audience="everyone", teams=None) -> OrgKnowledgeDocModel:
    return OrgKnowledgeDocModel(title="d", content="c", audience=audience, audience_teams=teams)


@pytest.mark.parametrize("doc,user,allowed", [
    (_doc(), _user(), True),
    (_doc(), None, True),
    (_doc("admins"), _user(), False),
    (_doc("admins"), None, False),
    (_doc("admins"), _user("admin"), True),
    (_doc("teams", '["HR"]'), _user(team="hr"), True),
    (_doc("teams", '["HR"]'), _user(team="Finance"), False),
    (_doc("teams", '["HR"]'), _user(), False),
    (_doc("teams", '["HR"]'), None, False),
    (_doc("teams", None), _user(team="HR"), False),
    (_doc("something-new"), _user(team="HR"), False),
])
def test_who_may_read(doc, user, allowed):
    assert may_read(doc, user) is allowed


# ── Through the API ───────────────────────────────────────────────────────────


@pytest.fixture
def company(test_client, db_engine):
    """An admin, an HR person and another employee, with one document for each audience."""
    admin = _register_and_verify(test_client, "boss@acme.ai", "password123", "Acme")
    hr = _register_member(test_client, admin, "hr@acme.ai", "password123")
    other = _register_member(test_client, admin, "dev@acme.ai", "password123")
    members = {m["email"]: m["id"] for m in
               test_client.get("/orgs/members", headers=_auth(admin)).json()["members"]}
    r = test_client.patch(f"/orgs/members/{members['hr@acme.ai']}", json={"team": " HR "}, headers=_auth(admin))
    assert r.status_code == 200 and r.json()["team"] == "HR"
    docs = {}
    for title, body in {"open": {}, "boss": {"audience": "admins"},
                        "people": {"audience": "teams", "teams": ["HR", "hr", "Payroll"]}}.items():
        r = test_client.post("/admin/kb", headers=_auth(admin),
                             json={"title": title, "content": f"the {title} document", **body})
        assert r.status_code == 201, r.text
        docs[title] = r.json()
    return {"client": test_client, "admin": admin, "hr": hr, "dev": other, "members": members, "docs": docs}


def _titles_for(db_engine, email: str) -> set[str]:
    from api.main import _load_org_context

    with sessionmaker(bind=db_engine)() as db:
        user = db.query(UserModel).filter(UserModel.email == email).one()
        ctx = _load_org_context(db, TicketModel(id="t", user_id=user.id, org_id=user.org_id, raw_text="x"))
        assert ctx["org_has_kb"]
        return {db.get(OrgKnowledgeDocModel, i).title for i in ctx["org_kb_docs"]}


def test_agents_only_get_what_the_employee_may_read(company, db_engine):
    assert company["docs"]["people"]["teams"] == ["HR", "Payroll"]
    assert _titles_for(db_engine, "boss@acme.ai") == {"open", "boss", "people"}
    assert _titles_for(db_engine, "hr@acme.ai") == {"open", "people"}
    assert _titles_for(db_engine, "dev@acme.ai") == {"open"}


def test_changes_apply_at_once(company, db_engine):
    c, h = company["client"], _auth(company["admin"])
    url = f"/admin/kb/{company['docs']['people']['id']}"
    assert c.patch(url, json={"audience": "everyone", "teams": ["HR"]}, headers=h).json()["teams"] == []
    assert "people" in _titles_for(db_engine, "dev@acme.ai")
    c.patch(url, json={"audience": "teams", "teams": ["HR"]}, headers=h)
    member = f"/orgs/members/{company['members']['hr@acme.ai']}"
    assert c.patch(member, json={"role": "member"}, headers=h).json()["team"] == "HR"  # untouched
    assert c.patch(member, json={"team": None}, headers=h).json()["team"] is None
    assert _titles_for(db_engine, "hr@acme.ai") == {"open"}


def test_invalid_audiences_and_rights(company):
    c, h = company["client"], _auth(company["admin"])
    url = f"/admin/kb/{company['docs']['open']['id']}"
    for body in ({"audience": "teams"}, {"audience": "teams", "teams": ["a,b"]}, {"audience": "x"}, {}):
        assert c.patch(url, json=body, headers=h).status_code == 422
    assert c.patch(url, json={"audience": "everyone"}, headers=_auth(company["hr"])).status_code == 403
    rival = _register_and_verify(c, "boss@rival.ai", "password123", "Rival")
    assert c.patch(url, json={"audience": "everyone"}, headers=_auth(rival)).status_code == 404


def test_upload_takes_an_audience(company):
    c, h = company["client"], _auth(company["admin"])

    def up(**data):
        return c.post("/admin/kb/upload", headers=h, files={"file": ("pay.txt", b"salary bands")}, data=data)

    assert up().json()["audience"] == "everyone"
    assert up(audience="teams", teams="HR, Payroll").json()["teams"] == ["HR", "Payroll"]
    assert up(audience="teams").status_code == 422 and up(audience="nope").status_code == 422


def test_admin_can_set_own_team_but_not_own_role(company):
    c, h = company["client"], _auth(company["admin"])
    url = f"/orgs/members/{company['members']['boss@acme.ai']}"
    assert c.patch(url, json={"team": "IT"}, headers=h).json()["team"] == "IT"
    assert c.patch(url, json={"role": "member"}, headers=h).status_code == 400


def test_hidden_documents_are_not_replaced_by_samples():
    """Everything is hidden from this person: no answer, rather than a sample policy."""
    from agents.graph import build_initial_state
    from agents.knowledge_node import knowledge_node

    state = {**build_initial_state("how much leave do I get", org_has_kb=True), "category": "unknown"}
    with patch("agents.knowledge_node.get_retriever") as retriever:
        out = knowledge_node(state)
    retriever.assert_not_called()
    assert out["kb_grounded"] is False and out["retrieved_chunks"] == []


def test_mcp_returns_only_documents_for_everyone(company, db_engine, monkeypatch):
    import mcp_server

    S = sessionmaker(bind=db_engine)
    monkeypatch.setattr(mcp_server, "_session_factory", S)
    with S() as db:
        org_id = db.query(OrganizationModel.id).filter(OrganizationModel.name == "Acme").scalar()
        ids, has_docs = mcp_server._open_documents(org_id)
        assert [db.get(OrgKnowledgeDocModel, i).title for i in ids] == ["open"] and has_docs
        db.query(OrgKnowledgeDocModel).filter(OrgKnowledgeDocModel.title == "open").delete()
        db.commit()
    assert mcp_server.search_knowledge("leave", org_id)["results"] == []


# ── Row-level security (PostgreSQL only) ──────────────────────────────────────

_PG_URL = os.environ.get("TEST_POSTGRES_URL", "")
needs_postgres = pytest.mark.skipif(not _PG_URL, reason="set TEST_POSTGRES_URL to an empty Postgres database")

_MODELS = [OrganizationModel, OrgConfigModel, OrgUsageModel, UserModel, TicketModel, OrgKnowledgeDocModel,
           InviteModel, AdminEventModel, TicketCommentModel, UserSessionModel, KnowledgePassageModel]


@pytest.fixture
def pg():
    """Two companies with one row in every table, and the rules switched on."""
    from datetime import UTC, date, datetime

    engine = create_engine(_PG_URL)
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    assert enable_row_security(engine)
    S = sessionmaker(bind=engine)
    with S() as db:
        for o in ("a", "b"):
            db.add(OrganizationModel(id=o, name=o, slug=o, invite_code=o))
            db.flush()
            db.add(UserModel(id=f"u{o}", email=f"{o}@x.com", hashed_password="x", org_id=o))
            db.flush()
            db.add_all([
                OrgConfigModel(org_id=o), OrgUsageModel(org_id=o, day=date(2026, 1, 1)),
                TicketModel(id=f"t{o}", user_id=f"u{o}", org_id=o, raw_text="x"),
                OrgKnowledgeDocModel(id=f"d{o}", org_id=o, title="t", content="c"),
                InviteModel(org_id=o, code=f"c{o}", created_by=f"u{o}"),
                AdminEventModel(org_id=o, payload="{}"),
                UserSessionModel(jti=f"j{o}", user_id=f"u{o}", expires_at=datetime.now(UTC)),
            ])
            db.flush()
            db.add(TicketCommentModel(ticket_id=f"t{o}", user_id=f"u{o}", content="c"))
            db.add(KnowledgePassageModel(org_id=o, doc_id=f"d{o}", position=0, content="c", model="m", embedding=[1.0]))
        db.commit()
    yield S, engine
    _protected.discard(engine.url)  # later tests rebuild these tables without the rules
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


@needs_postgres
def test_a_query_without_a_filter_sees_one_company(pg):
    S, _ = pg
    with S() as db:
        assert all(db.query(m).count() == 2 for m in _MODELS)  # work across companies still can
        db.get(UserModel, "ua")
        limit_to_org(db, "a")  # in the middle of a transaction, like a request
        for _ in range(2):
            for m in _MODELS:
                assert db.query(m).count() == 1, m.__tablename__
            db.commit()  # the limit must survive a commit
    with S() as db:  # and must not stay on the pooled connection
        assert db.query(TicketModel).count() == 2


@needs_postgres
def test_another_companys_rows_cannot_be_changed(pg):
    S, _ = pg
    with S() as db:
        limit_to_org(db, "a")
        assert db.query(TicketModel).filter(TicketModel.id == "tb").update({"status": "x"}) == 0
        assert db.query(OrgKnowledgeDocModel).filter(OrgKnowledgeDocModel.id == "db").delete() == 0
        assert db.get(TicketModel, "tb") is None
        db.commit()
        for row in (OrgKnowledgeDocModel(org_id="b", title="t", content="c"),
                    KnowledgePassageModel(org_id="b", doc_id="db", position=1, content="c", model="m", embedding=[1.0]),
                    TicketCommentModel(ticket_id="tb", user_id="ua", content="c")):
            db.add(row)
            with pytest.raises(DBAPIError):
                db.flush()
            db.rollback()
        with pytest.raises(DBAPIError):  # moving a row to another company
            db.query(TicketModel).update({"org_id": "b"})
        db.rollback()
        with pytest.raises(DBAPIError):  # a table that isn't needed is out of reach
            db.execute(text("SELECT * FROM login_attempts"))


@needs_postgres
def test_setup_can_run_again_and_covers_every_table(pg):
    _, engine = pg
    assert enable_row_security(engine)
    unlisted = set(Base.metadata.tables) - set(_RULES)
    assert unlisted == {"login_attempts"}  # a new table needs a decision in _RULES


@needs_postgres
def test_works_for_a_login_that_is_not_a_superuser(pg):
    """Hosted databases don't give superuser rights; CREATEROLE and ownership are enough.

    The grant is what PostgreSQL 16 gives a login that created the role itself.
    """
    _, engine = pg
    with engine.begin() as c:
        c.execute(text("DROP ROLE IF EXISTS nd_test_login"))
        c.execute(text("CREATE ROLE nd_test_login LOGIN CREATEROLE PASSWORD 'x'"))
        c.execute(text("GRANT neuradesk_tenant TO nd_test_login WITH ADMIN TRUE, INHERIT FALSE, SET FALSE"))
        for t in Base.metadata.tables:
            c.execute(text(f"ALTER TABLE {t} OWNER TO nd_test_login"))
    login = create_engine(engine.url.set(username="nd_test_login", password="x"))
    try:
        assert enable_row_security(login)
        with sessionmaker(bind=login)() as db:
            assert db.query(TicketModel).count() == 2
            limit_to_org(db, "a")
            assert db.query(TicketModel).count() == 1
    finally:
        login.dispose()
        with engine.begin() as c:
            c.execute(text("REASSIGN OWNED BY nd_test_login TO CURRENT_USER"))
            c.execute(text("DROP OWNED BY nd_test_login"))
            c.execute(text("DROP ROLE nd_test_login"))


@needs_postgres
def test_when_it_cannot_be_enabled(pg, monkeypatch):
    from api import row_security

    S, engine = pg

    def refuse(conn):
        raise RuntimeError("permission denied to create role")

    monkeypatch.setattr(row_security, "_install", refuse)
    assert enable_row_security(engine) is False
    with S() as db:  # the app keeps working with the filters in its queries
        limit_to_org(db, "a")
        assert db.query(TicketModel).count() == 2
    monkeypatch.setattr(row_security.get_settings(), "db_row_security", "required")
    with pytest.raises(RuntimeError):
        enable_row_security(engine)


@needs_postgres
async def test_processing_a_ticket_stays_in_its_company(pg, monkeypatch):
    from unittest.mock import MagicMock

    import api.main as main_mod

    S, _ = pg
    monkeypatch.setattr(main_mod, "SessionLocal", S)
    monkeypatch.setattr("api.models.SessionLocal", S)

    async def astream(state, **_kw):
        from core.usage import add_tokens
        add_tokens(5)
        yield {"action_node": {**state, "status": "resolved", "resolution": "ok",
                               "extra_requests": ["install Slack"]}}

    monkeypatch.setattr(main_mod, "langgraph_graph", MagicMock(astream=astream))
    assert main_mod._claim_ticket("ta")
    assert (await main_mod._process_ticket("ta"))["status"] == "resolved"
    with S() as db:
        assert db.query(TicketModel).filter(TicketModel.org_id == "a").count() == 2
        assert db.query(AdminEventModel).filter(AdminEventModel.org_id == "a").count() == 2
        assert db.query(OrgUsageModel).filter(OrgUsageModel.org_id == "a", OrgUsageModel.tokens == 5).count() == 1
