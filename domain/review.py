"""Compatibility alias for the 核读名录 aggregate (review checklist naming)."""
from domain.roster import *  # noqa: F401,F403
from domain import roster as _core

register = _core.register
claim = _core.claim
inspect = _core.inspect
available = _core.available
apply = _core.register
__all__ = [name for name in dir(_core) if not name.startswith("_")]
