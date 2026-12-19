"""Set one organisation's daily AI allowance (run by whoever hosts NeuraDesk).

    python -m scripts.set_usage_limit <organisation-slug> 250000
    python -m scripts.set_usage_limit <organisation-slug> none      # no limit
    python -m scripts.set_usage_limit <organisation-slug> default   # ORG_DAILY_TOKEN_LIMIT

Company admins can see their usage but not change the limit.
"""

from __future__ import annotations

import sys

from api.models import OrganizationModel, OrgConfigModel, SessionLocal


def set_limit(slug: str, value: str) -> int:
    """Save the limit. Returns a process exit code."""
    special: dict[str, int | None] = {"none": 0, "default": None}
    if value not in special and not value.isdigit():
        print("The limit must be a whole number, 'none' or 'default'.", file=sys.stderr)
        return 2
    limit = special[value] if value in special else int(value)
    with SessionLocal() as db:
        org = db.query(OrganizationModel).filter(OrganizationModel.slug == slug).first()
        if org is None:
            known = ", ".join(s for (s,) in db.query(OrganizationModel.slug).order_by(OrganizationModel.slug).limit(50))
            print(f"No organisation with slug {slug!r}. Known: {known}", file=sys.stderr)
            return 1
        cfg = db.get(OrgConfigModel, org.id) or OrgConfigModel(org_id=org.id)
        cfg.daily_token_limit = limit
        db.add(cfg)
        db.commit()
        print(f"{org.name}: daily AI limit set to {value}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print(__doc__)
        sys.exit(2)
    sys.exit(set_limit(sys.argv[1], sys.argv[2].lower()))
