"""SQL that protects the audit tables: the append-only trigger, two roles and their grants [S10].

Used by the migration, and by ``create_all`` so a database built from the models is protected too.
The roles can't log in by themselves: a login is made a member of one (from B10 on). They belong
to the whole server, so a downgrade drops the grants with the tables and leaves the roles.
"""

from __future__ import annotations

_ROLE: str = """
DO $$ BEGIN
  CREATE ROLE {name} NOLOGIN;
EXCEPTION WHEN duplicate_object OR unique_violation THEN NULL;  -- another database made it first
END $$
"""

PROTECT: tuple[str, ...] = (
    """
CREATE OR REPLACE FUNCTION audit_events_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF current_user = 'neuradesk_maint' AND current_setting('neuradesk.audit_maintenance', true) = 'on' THEN
    RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
  END IF;
  RAISE EXCEPTION 'audit_events is append-only (% refused)', TG_OP;
END $$
""",
    "CREATE TRIGGER audit_events_immutable BEFORE UPDATE OR DELETE ON audit_events "
    "FOR EACH ROW EXECUTE FUNCTION audit_events_immutable()",
    # Row triggers don't see TRUNCATE.
    "CREATE TRIGGER audit_events_no_truncate BEFORE TRUNCATE ON audit_events "
    "FOR EACH STATEMENT EXECUTE FUNCTION audit_events_immutable()",
    _ROLE.format(name="neuradesk_app"),
    _ROLE.format(name="neuradesk_maint"),
    "GRANT SELECT, INSERT ON audit_events TO neuradesk_app",
    "GRANT SELECT, INSERT, UPDATE ON audit_chain_heads TO neuradesk_app",
    "GRANT SELECT, INSERT, DELETE ON audit_events TO neuradesk_maint",
    "GRANT SELECT, INSERT, UPDATE, DELETE ON audit_chain_heads TO neuradesk_maint",
)

UNPROTECT: tuple[str, ...] = ("DROP FUNCTION IF EXISTS audit_events_immutable() CASCADE",)
