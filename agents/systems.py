"""Can NeuraDesk carry out actions for an organisation, and if so, are they real?"""

from __future__ import annotations

from typing import Literal

from core.config import get_settings

# connected: the organisation's own IT/HR system. demo: the mock, nothing real happens.
# none: nobody could carry anything out, so a person has to.
Actions = Literal["connected", "demo", "none"]


def available_actions(org_api_url: str | None) -> Actions:
    """What happens to a password reset, leave request etc. of this organisation."""
    if org_api_url:
        return "connected"
    return "demo" if get_settings().demo_mode else "none"
