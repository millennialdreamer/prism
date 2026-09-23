#!/usr/bin/env python3
"""
card.py — Scorecard: YAML in, validated question set out.

A scorecard declares which judgments to ask about a piece of content. Change
the card and the same engine grades a different domain; the code never moves.

Three safety properties, by construction rather than by policy:

  1. **No formulas anywhere.** There is no field on any dataclass that holds an
     expression, so there is nothing to `eval`. Cards ship between users; a card
     that could carry executable text would be a remote-code-execution hole in a
     tool whose whole point is sharing cards.
  2. **Unknown keys are errors, not silences.** A typo'd field name fails loudly
     at load time instead of quietly disabling a question at run time.
  3. **Field sources come from a whitelist.** A card names `items.title`, not a
     SQL fragment, so a card can never widen its own data access.

Limits mirror the TypeSafe API contract (choice ≤ 255 options, score 2–10
levels); breaking them locally beats a 400 after you have paid for the call.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

SCHEMA_VERSION = 1

#: Where a card may pull text from: card field name -> (table, column-ish selector).
#: Kept deliberately small. Widening it is a deliberate act, not a card author's choice.
FIELD_SOURCES = {
    "items.title": ("items", "title"),
    "items.url": ("items", "url"),
    "items.category": ("items", "category"),
    "items.segment": ("items", "segment"),
    "texts.desc": ("texts", "desc"),
    "texts.transcript": ("texts", "transcript"),
    "texts.comment": ("texts", "comment"),
    "entities.name": ("entities", "name"),
}

_CARD_KEYS = {"schema_version", "id", "version", "description", "input",
              "questions", "known_limitations"}
_INPUT_KEYS = {"scope", "fields", "required"}
_QUESTION_KEYS = {"type", "instructions", "criteria"}
_TYPES = {"choice", "noul", "score"}

# TypeSafe API limits, verified against docs.typesafe.ai/api
MAX_CHOICE_OPTIONS = 255
MIN_SCORE_LEVELS, MAX_SCORE_LEVELS = 2, 10


class ScorecardError(ValueError):
    """A scorecard is malformed. Raised at load time, never at judge time."""


@dataclass(frozen=True)
class Question:
    """One judgment. `criteria` shape depends on `type` and is validated on load."""

    qid: str
    type: str
    instructions: str
    criteria: dict[str, str] | list[str] | None = None

    def to_api(self) -> dict[str, Any]:
        """Render into the TypeSafe request shape."""
        q: dict[str, Any] = {"type": self.type, "instructions": self.instructions}
        if self.criteria:
            q["criteria"] = self.criteria
        return q


@dataclass(frozen=True)
class Scorecard:
    card_id: str
    version: str
    questions: dict[str, Question]
    scope: str = "item"
    description: str = ""
    #: card field name -> FIELD_SOURCES key, e.g. {"标题": "items.title"}
    fields: dict[str, str] = field(default_factory=dict)
    #: card field names that must be non-empty, else the item is `missing_input`
    required: tuple[str, ...] = ()
    #: free-text notes for humans; surfaced in reports so limits are not forgotten
    known_limitations: tuple[str, ...] = ()

    @property
    def feature_set(self) -> str:
        """Namespaced key for the features table, so cards never mix in analysis."""
        return f"judge:{self.card_id}@{self.version}"

    def questions_api(self) -> dict[str, dict[str, Any]]:
        return {qid: q.to_api() for qid, q in self.questions.items()}


class _StrictLoader(yaml.SafeLoader):
    """SafeLoader that refuses duplicate mapping keys.

    Plain YAML lets the last duplicate win in silence, so a card with two
    `questions:` blocks — or two options spelled the same — quietly loses one
    and still validates. For a format meant to be shared and reviewed, that is a
    difference you have to be told about.
    """


def _no_duplicate_keys(loader, node, deep=False):
    seen: set = set()
    for key_node, _ in node.value:
        key = loader.construct_object(key_node, deep=deep)
        try:
            duplicate = key in seen
        except TypeError:  # unhashable key; the base loader will complain
            duplicate = False
        if duplicate:
            raise ScorecardError(
                f"duplicate key {key!r} at line {key_node.start_mark.line + 1} — "
                "YAML would silently keep only the last one"
            )
        seen.add(key)
    return yaml.SafeLoader.construct_mapping(loader, node, deep=deep)


_StrictLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    lambda loader, node: _no_duplicate_keys(loader, node),
)


def _reject_unknown(got: Any, allowed: set[str], where: str) -> dict:
    if not isinstance(got, dict):
        raise ScorecardError(f"{where} must be a mapping, got {type(got).__name__}")
    unknown = set(got) - allowed
    if unknown:
        raise ScorecardError(
            f"{where}: unknown key(s) {sorted(unknown)}; allowed {sorted(allowed)}"
        )
    return got


def _parse_question(qid: str, raw: Any) -> Question:
    where = f"questions.{qid}"
    raw = _reject_unknown(raw, _QUESTION_KEYS, where)

    if not qid or not isinstance(qid, str) or not qid.strip():
        raise ScorecardError(f"question id {qid!r} must be a non-empty string")

    qtype = raw.get("type")
    # Check the type before the membership test: an unhashable value such as
    # `type: []` would otherwise raise a bare TypeError from `in`.
    if not isinstance(qtype, str) or qtype not in _TYPES:
        raise ScorecardError(f"{where}.type must be one of {sorted(_TYPES)}, got {qtype!r}")

    instructions = raw.get("instructions")
    if not isinstance(instructions, str) or not instructions.strip():
        raise ScorecardError(f"{where}.instructions must be a non-empty string")

    criteria = raw.get("criteria")
    if qtype == "choice":
        if not isinstance(criteria, dict) or len(criteria) < 2:
            raise ScorecardError(f"{where}.criteria must be a mapping of 2+ options")
        if len(criteria) > MAX_CHOICE_OPTIONS:
            raise ScorecardError(
                f"{where}.criteria has {len(criteria)} options; API limit is {MAX_CHOICE_OPTIONS}"
            )
        if any(not isinstance(v, str) or not v.strip() for v in criteria.values()):
            raise ScorecardError(f"{where}.criteria: every option needs a description")
        criteria = {str(k): v for k, v in criteria.items()}
    elif qtype == "score":
        if not isinstance(criteria, list):
            raise ScorecardError(
                f"{where}.criteria must be an ordered list of level descriptions "
                "(low to high), not a mapping — the order carries the meaning"
            )
        if not MIN_SCORE_LEVELS <= len(criteria) <= MAX_SCORE_LEVELS:
            raise ScorecardError(
                f"{where}.criteria has {len(criteria)} levels; "
                f"API allows {MIN_SCORE_LEVELS}-{MAX_SCORE_LEVELS}"
            )
        if any(not isinstance(c, str) or not c.strip() for c in criteria):
            raise ScorecardError(f"{where}.criteria: every level needs a description")
        criteria = [str(c) for c in criteria]
    else:  # noul — criteria optional, only ever clarifies what yes/no mean
        if criteria is not None and not isinstance(criteria, dict):
            raise ScorecardError(f"{where}.criteria for a noul must be a mapping or omitted")

    return Question(qid=qid, type=qtype, instructions=instructions.strip(), criteria=criteria)


def parse_card(raw: Any, origin: str = "<dict>") -> Scorecard:
    """Validate a already-loaded mapping into a Scorecard. Raises ScorecardError."""
    raw = _reject_unknown(raw, _CARD_KEYS, f"{origin}: card")

    sv = raw.get("schema_version")
    if sv != SCHEMA_VERSION:
        raise ScorecardError(
            f"{origin}: schema_version must be {SCHEMA_VERSION}, got {sv!r}"
        )
    for key in ("id", "version"):
        if not isinstance(raw.get(key), str) or not raw[key].strip():
            raise ScorecardError(f"{origin}: {key} is required and must be a non-empty string")

    raw_qs = raw.get("questions")
    if not isinstance(raw_qs, dict) or not raw_qs:
        raise ScorecardError(f"{origin}: questions must be a non-empty mapping")
    questions = {str(qid): _parse_question(str(qid), q) for qid, q in raw_qs.items()}

    inp = _reject_unknown(raw.get("input") or {}, _INPUT_KEYS, f"{origin}: input")
    scope = inp.get("scope", "item")
    if scope not in ("item", "entity"):
        raise ScorecardError(f"{origin}: input.scope must be 'item' or 'entity', got {scope!r}")

    fields = inp.get("fields") or {}
    if not isinstance(fields, dict) or not fields:
        raise ScorecardError(f"{origin}: input.fields must name at least one source field")
    for name, src in fields.items():
        if src not in FIELD_SOURCES:
            raise ScorecardError(
                f"{origin}: input.fields.{name} = {src!r} is not a known source; "
                f"allowed: {sorted(FIELD_SOURCES)}"
            )

    # Only an absent or null key means "nothing required". `required: false` is
    # a boolean, and quietly reading it as an empty list is the same silent
    # coercion this loader exists to prevent.
    raw_required = inp.get("required")
    if raw_required is None:
        raw_required = ()
    if isinstance(raw_required, str) or not isinstance(raw_required, (list, tuple)):
        raise ScorecardError(
            f"{origin}: input.required must be a list of field names, got {raw_required!r}"
        )
    if not all(isinstance(r, str) and r.strip() for r in raw_required):
        raise ScorecardError(f"{origin}: input.required entries must be non-empty strings")
    required = tuple(raw_required)
    missing = [r for r in required if r not in fields]
    if missing:
        raise ScorecardError(
            f"{origin}: input.required names {missing} which are not in input.fields"
        )

    limits = raw.get("known_limitations") or ()
    if isinstance(limits, str) or not all(isinstance(x, str) for x in limits):
        raise ScorecardError(f"{origin}: known_limitations must be a list of strings")

    return Scorecard(
        card_id=raw["id"].strip(),
        version=raw["version"].strip(),
        questions=questions,
        scope=scope,
        description=str(raw.get("description") or "").strip(),
        fields={str(k): str(v) for k, v in fields.items()},
        required=required,
        known_limitations=tuple(limits),
    )


def load_card(path: str | Path) -> Scorecard:
    """Read and validate a scorecard YAML file.

    Uses yaml.safe_load: a card can carry data, never Python objects.
    """
    p = Path(path)
    try:
        raw = yaml.load(p.read_text(encoding="utf-8"), Loader=_StrictLoader)  # noqa: S506
    except FileNotFoundError:
        raise ScorecardError(f"scorecard not found: {p}") from None
    except ScorecardError as e:
        raise ScorecardError(f"{p}: {e}") from None
    except yaml.YAMLError as e:
        raise ScorecardError(f"{p}: not valid YAML — {e}") from None
    if raw is None:
        raise ScorecardError(f"{p}: file is empty")
    return parse_card(raw, origin=str(p))
