"""Field encryption at rest (P0-S1): ``core/crypto.py`` and ``core/db_types.py``.

Covers the Fernet helpers (round trip, wrong key fails closed, key rotation),
the generic ``EncryptedString`` column type on the ``org_configs`` secret
columns, the startup check, and that the key never reaches logs or errors.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import StatementError
from sqlalchemy.orm import Session

from api.models import Base, OrganizationModel, OrgConfigModel
from core.crypto import (
    ENCRYPTION_KEY_ENV,
    DecryptionError,
    EncryptionKeyError,
    decrypt,
    encrypt,
    is_key_configured,
    rotate,
)
from core.db_types import EncryptedString, encrypted_columns, verify_encrypted_columns

_SECRET_COLUMNS: set[str] = {
    "org_configs.smtp_user",
    "org_configs.smtp_pass",
    "org_configs.slack_webhook_url",
}


@pytest.fixture
def key(monkeypatch: pytest.MonkeyPatch) -> str:
    """Set a fresh encryption key in the environment and return it."""
    value = Fernet.generate_key().decode()
    monkeypatch.setenv(ENCRYPTION_KEY_ENV, value)
    return value


@pytest.fixture
def no_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make sure no encryption key is configured."""
    monkeypatch.delenv(ENCRYPTION_KEY_ENV, raising=False)


def _add_org(session: Session, org_id: str = "org-1") -> None:
    """Insert one organization row."""
    session.add(OrganizationModel(
        id=org_id, name="Acme", slug=f"acme-{org_id}", invite_code=f"INV-{org_id}",
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
    ))
    session.flush()


def _raw_config(engine: Engine, org_id: str = "org-1") -> dict[str, str | None]:
    """Return the stored (raw, not decrypted) secret columns for one org."""
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT smtp_user, smtp_pass, slack_webhook_url FROM org_configs "
                 "WHERE org_id = :o"),
            {"o": org_id},
        ).mappings().one()
    return dict(row)


# ── core.crypto ───────────────────────────────────────────────────────────────

def test_round_trip(key: str) -> None:
    """encrypt → decrypt returns the plaintext; the token is not the plaintext."""
    token = encrypt("s3cret-pass")
    assert token != "s3cret-pass"
    assert "s3cret-pass" not in token
    assert decrypt(token) == "s3cret-pass"


def test_empty_and_unicode_round_trip(key: str) -> None:
    """Empty strings and non-ASCII text survive the round trip."""
    assert decrypt(encrypt("")) == ""
    assert decrypt(encrypt("pässwörd-密码")) == "pässwörd-密码"


def test_encryption_is_not_deterministic(key: str) -> None:
    """The same plaintext encrypts to different tokens (random IV)."""
    assert encrypt("same") != encrypt("same")


def test_wrong_key_fails_closed(key: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """A token made with another key raises DecryptionError, never returns data."""
    token = encrypt("s3cret")
    monkeypatch.setenv(ENCRYPTION_KEY_ENV, Fernet.generate_key().decode())
    with pytest.raises(DecryptionError):
        decrypt(token)


def test_tampered_token_fails_closed(key: str) -> None:
    """A modified token raises DecryptionError."""
    token = encrypt("s3cret")
    tampered = token[:-4] + ("AAAA" if not token.endswith("AAAA") else "BBBB")
    with pytest.raises(DecryptionError):
        decrypt(tampered)


def test_plaintext_is_not_a_token(key: str) -> None:
    """A plaintext value (never encrypted) raises DecryptionError."""
    with pytest.raises(DecryptionError):
        decrypt("hunter2")


def test_missing_key_raises_clear_error(no_key: None) -> None:
    """Without the key, encrypt and decrypt raise an error naming the env var."""
    assert is_key_configured() is False
    with pytest.raises(EncryptionKeyError, match=ENCRYPTION_KEY_ENV):
        encrypt("x")
    with pytest.raises(EncryptionKeyError, match=ENCRYPTION_KEY_ENV):
        decrypt("x")


def test_invalid_key_raises_without_echoing_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """A malformed key raises EncryptionKeyError whose message omits the value."""
    bad = "not-a-valid-fernet-key-but-secret-looking"
    monkeypatch.setenv(ENCRYPTION_KEY_ENV, bad)
    with pytest.raises(EncryptionKeyError) as exc_info:
        encrypt("x")
    assert bad not in str(exc_info.value)
    assert ENCRYPTION_KEY_ENV in str(exc_info.value)


def test_key_rotation(monkeypatch: pytest.MonkeyPatch) -> None:
    """New key first + old key second decrypts old tokens; rotate() moves them to the new key."""
    old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    monkeypatch.setenv(ENCRYPTION_KEY_ENV, old)
    old_token = encrypt("rotate-me")

    monkeypatch.setenv(ENCRYPTION_KEY_ENV, f"{new}, {old}")
    assert decrypt(old_token) == "rotate-me"
    new_token = rotate(old_token)

    monkeypatch.setenv(ENCRYPTION_KEY_ENV, new)
    assert decrypt(new_token) == "rotate-me"
    with pytest.raises(DecryptionError):
        decrypt(old_token)


# ── EncryptedString column type ───────────────────────────────────────────────

def test_secret_columns_use_encrypted_string() -> None:
    """smtp_user, smtp_pass and slack_webhook_url are the encrypted columns."""
    found = {f"{c.table.name}.{c.name}" for c in encrypted_columns(Base.metadata)}
    assert found == _SECRET_COLUMNS
    for name in ("smtp_user", "smtp_pass", "slack_webhook_url"):
        assert isinstance(OrgConfigModel.__table__.c[name].type, EncryptedString)


def test_orm_stores_ciphertext_and_reads_plaintext(key: str, db_engine: Engine) -> None:
    """Raw SQL sees ciphertext; the ORM sees plaintext; NULL stays NULL."""
    with Session(db_engine) as s:
        _add_org(s)
        s.add(OrgConfigModel(
            org_id="org-1", smtp_user="mailer@acme.test", smtp_pass="pw-123",
            slack_webhook_url="https://hooks.slack.com/services/T0/B0/XYZ",
        ))
        s.commit()

    raw = _raw_config(db_engine)
    assert raw["smtp_pass"] and raw["smtp_pass"] != "pw-123"
    assert decrypt(raw["smtp_pass"]) == "pw-123"
    assert raw["smtp_user"] and decrypt(raw["smtp_user"]) == "mailer@acme.test"
    assert raw["slack_webhook_url"] and "hooks.slack.com" not in raw["slack_webhook_url"]

    with Session(db_engine) as s:
        cfg = s.get(OrgConfigModel, "org-1")
        assert cfg is not None
        assert cfg.smtp_pass == "pw-123"
        assert cfg.smtp_user == "mailer@acme.test"
        assert cfg.slack_webhook_url == "https://hooks.slack.com/services/T0/B0/XYZ"
        cfg.smtp_pass = None
        s.commit()
    assert _raw_config(db_engine)["smtp_pass"] is None


def test_orm_write_without_key_fails(no_key: None, db_engine: Engine) -> None:
    """Writing a secret without a key raises instead of storing plaintext."""
    with Session(db_engine) as s:
        _add_org(s)
        s.add(OrgConfigModel(org_id="org-1", smtp_pass="pw"))
        with pytest.raises(StatementError) as exc_info:
            s.commit()
    assert isinstance(exc_info.value.orig, EncryptionKeyError)


def test_orm_read_with_wrong_key_fails(
    key: str, db_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reading a secret with the wrong key raises instead of returning garbage."""
    with Session(db_engine) as s:
        _add_org(s)
        s.add(OrgConfigModel(org_id="org-1", smtp_pass="pw"))
        s.commit()
    monkeypatch.setenv(ENCRYPTION_KEY_ENV, Fernet.generate_key().decode())
    with Session(db_engine) as s, pytest.raises(DecryptionError):
        s.get(OrgConfigModel, "org-1")


# ── Startup check ─────────────────────────────────────────────────────────────

def _insert_raw(engine: Engine, **cols: str) -> None:
    """Insert an org and an org_configs row with raw (unencrypted) column values."""
    with Session(engine) as s:
        _add_org(s)
        s.commit()
    names = ", ".join(["org_id", *cols])
    params = ", ".join([":org_id", *(f":{c}" for c in cols)])
    with engine.begin() as conn:
        conn.execute(text(f"INSERT INTO org_configs ({names}) VALUES ({params})"),
                     {"org_id": "org-1", **cols})


def test_verify_passes_without_key_when_no_secrets_stored(
    no_key: None, db_engine: Engine
) -> None:
    """No stored secrets → no key needed."""
    verify_encrypted_columns(db_engine, Base.metadata)


def test_verify_fails_without_key_when_secrets_stored(
    key: str, db_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Stored secrets + missing key → EncryptionKeyError naming the env var and column."""
    _insert_raw(db_engine, smtp_pass=encrypt("pw"))
    monkeypatch.delenv(ENCRYPTION_KEY_ENV)
    with pytest.raises(EncryptionKeyError) as exc_info:
        verify_encrypted_columns(db_engine, Base.metadata)
    assert ENCRYPTION_KEY_ENV in str(exc_info.value)
    assert "org_configs.smtp_pass" in str(exc_info.value)


def test_verify_fails_with_wrong_key(
    key: str, db_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Stored secrets that the configured key cannot decrypt → DecryptionError."""
    _insert_raw(db_engine, slack_webhook_url=encrypt("https://hooks.slack.com/x"))
    monkeypatch.setenv(ENCRYPTION_KEY_ENV, Fernet.generate_key().decode())
    with pytest.raises(DecryptionError, match="org_configs.slack_webhook_url"):
        verify_encrypted_columns(db_engine, Base.metadata)


def test_verify_fails_on_leftover_plaintext(key: str, db_engine: Engine) -> None:
    """A plaintext value (migration skipped) is reported and never returned."""
    _insert_raw(db_engine, smtp_pass="plain-pw")
    with pytest.raises(DecryptionError) as exc_info:
        verify_encrypted_columns(db_engine, Base.metadata)
    assert "plain-pw" not in str(exc_info.value)


def test_verify_passes_with_right_key(key: str, db_engine: Engine) -> None:
    """Stored secrets + the right key → no error."""
    _insert_raw(db_engine, smtp_user=encrypt("u"), smtp_pass=encrypt("p"))
    verify_encrypted_columns(db_engine, Base.metadata)


@pytest.fixture
def app_engine_with_secret(key: str) -> Iterator[Engine]:
    """Store an encrypted secret in the app's own (test) database; remove it afterwards."""
    from api.models import engine as app_engine

    with Session(app_engine) as s:
        _add_org(s, "org-startup")
        s.add(OrgConfigModel(org_id="org-startup", smtp_pass="pw"))
        s.commit()
    yield app_engine
    with app_engine.begin() as conn:
        conn.execute(text("DELETE FROM org_configs WHERE org_id = 'org-startup'"))
        conn.execute(text("DELETE FROM organizations WHERE id = 'org-startup'"))


def test_app_startup_refuses_without_key(
    app_engine_with_secret: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The app does not start when secrets are stored and the key is missing."""
    from api.main import app

    monkeypatch.delenv(ENCRYPTION_KEY_ENV)
    with pytest.raises(EncryptionKeyError, match=ENCRYPTION_KEY_ENV), TestClient(app):
        pass


def test_app_startup_with_key(app_engine_with_secret: Engine) -> None:
    """The app starts when the key can decrypt the stored secrets."""
    from api.main import app

    with TestClient(app) as client:
        assert client.get("/health").status_code == 200


# ── The key is never logged ───────────────────────────────────────────────────

def test_key_never_logged_or_in_errors(
    key: str,
    db_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """No success or failure path writes the key to logs, stdout/stderr or error text."""
    caplog.set_level(logging.DEBUG)
    errors: list[str] = []

    token = encrypt("pw")
    decrypt(token)
    _insert_raw(db_engine, smtp_pass=token)
    verify_encrypted_columns(db_engine, Base.metadata)

    other = Fernet.generate_key().decode()
    monkeypatch.setenv(ENCRYPTION_KEY_ENV, f"{other},{key}")
    rotate(token)

    monkeypatch.setenv(ENCRYPTION_KEY_ENV, other)
    for call in (lambda: decrypt(token),
                 lambda: verify_encrypted_columns(db_engine, Base.metadata)):
        with pytest.raises(DecryptionError) as exc_info:
            call()
        errors.append(repr(exc_info.value))

    monkeypatch.setenv(ENCRYPTION_KEY_ENV, key[:-3] + "!!=")  # malformed variant of the key
    with pytest.raises(EncryptionKeyError) as key_exc:
        encrypt("pw")
    errors.append(repr(key_exc.value))

    out, err = capsys.readouterr()
    captured = "\n".join([out, err, caplog.text, *errors])
    for secret in (key, other, key[:-3]):
        assert secret not in captured
