"""Compatibility alias for :mod:`domain.roster` (核读名录 / reading roster)."""
from domain.roster import *  # noqa: F401,F403
from domain import roster as _core

register = _core.register
claim = _core.claim
inspect = _core.inspect
inspect_batch = _core.inspect_batch
available = _core.available
summary = _core.summary
cross_language_check = _core.cross_language_check
compute_plan = _core.compute_plan
ensure_plan = _core.ensure_plan
batch_stats = _core.batch_stats
footprint_report = _core.footprint_report
apply = _core.register
take_shift = _core.claim
claim_shift = _core.claim
read_result = _core.inspect
__all__ = [name for name in dir(_core) if not name.startswith("_")]
