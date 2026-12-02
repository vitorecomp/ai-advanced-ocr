"""Official and local scoring integration for ocrbench."""

from ocrbench.scoring.runner import score_outputs
from ocrbench.scoring.stage import score_stage

__all__ = ["score_outputs", "score_stage"]
