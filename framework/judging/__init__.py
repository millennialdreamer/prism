"""Scorecard-driven structured judgment.

A scorecard (YAML) declares *what to ask*; a provider answers it; judge.py
persists the answers into the features table. Swap the card, judge something
else — the engine never changes.

Deliberately absent: any notion of a composite/overall score. Cards emit a
vector of independent judgments. Weighting them into a single number is a
policy decision that needs its own validation against real outcomes, so it
does not live here (and no formula field exists to evaluate — see card.py).
"""
from .card import Scorecard, ScorecardError, load_card
from .provider import JevProvider, JudgeProvider, ProviderError, ReplayProvider

__all__ = [
    "Scorecard",
    "ScorecardError",
    "load_card",
    "JudgeProvider",
    "JevProvider",
    "ReplayProvider",
    "ProviderError",
]
