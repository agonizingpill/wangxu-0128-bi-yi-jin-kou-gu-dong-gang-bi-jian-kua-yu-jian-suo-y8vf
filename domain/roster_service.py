"""Compatibility service facade for the 核读名录 aggregate."""
from domain.roster import *  # noqa: F401,F403
from domain import roster as _core

register_roster = _core.register
claim_roster = _core.claim
inspect_roster = _core.inspect
list_rosters = _core.available
roster_summary = _core.summary
roster_footprint = _core.footprint_report
apply = _core.register
claim = _core.claim
inspect = _core.inspect
available = _core.available
__all__ = [name for name in dir(_core) if not name.startswith("_")]
