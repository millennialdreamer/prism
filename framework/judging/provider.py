#!/usr/bin/env python3
"""
provider.py — Who answers a scorecard's questions.

Two implementations ship:

  * ``JevProvider``    — TypeSafe's System One API over stdlib urllib. No SDK
    dependency: the service is a single POST endpoint, and the official SDK has
    been churning (Score's parameter shape changed mid-September 2026), so a
    thin local client is both lighter and steadier than pinning a moving target.
  * ``ReplayProvider`` — replays recorded responses. Lets anyone run the engine,
    the tests and the demo with no API key and no spend.

Everything a caller needs to trust the result is checked here: question ids
must match what was asked, types must match what was requested, probabilities
must be real numbers in range. A response that fails any of these raises
``ProviderError`` rather than returning a half-parsed dict — the failure mode
this whole module exists to replace is silently dropping rows that did not
parse.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import math
import os
import re
import time
import urllib.error
import urllib.request
import warnings
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

DEFAULT_ENDPOINT = "https://api.typesafe.ai/v1/systemone"
DEFAULT_MODEL = "jev-latest"
CREDENTIALS_PATH = "~/.config/typesafe/credentials"

_TOLERANCE = 0.02  # probability sums drift a little through float rounding


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """Refuse to follow redirects, because urllib would carry the key along.

    urllib's default handler re-sends every original header — including
    ``Authorization`` — to whatever ``Location`` says, even on a different host.
    (``requests`` strips credentials on cross-host redirects for exactly this
    reason; urllib does not.) So one bad ``Location`` — a misconfigured edge, a
    hijacked DNS answer — hands the user's API key to a third party.

    A JSON API POST has no business redirecting, so the safe reading is that a
    redirect is an error. Returning None here makes urllib raise the 3xx as an
    HTTPError instead of chasing it.
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
        return None


class ProviderError(RuntimeError):
    """The provider could not return a trustworthy answer."""


class AuthError(ProviderError):
    """Missing or rejected credentials. Never retried — retrying cannot help."""


@dataclass(frozen=True)
class ProviderResult:
    """One validated response: answers keyed by question id, plus provenance."""

    answers: dict[str, dict[str, Any]]
    model: str
    usage: dict[str, int] = field(default_factory=dict)
    latency_ms: int = 0


def state_digest(state: dict[str, Any]) -> str:
    """Stable fingerprint of the exact input that was judged.

    Lets a later calibration step prove a judgment and an outcome refer to the
    same content.
    """
    blob = json.dumps(state, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def request_digest(
    state: dict[str, Any], questions: dict[str, dict[str, Any]], model: str
) -> str:
    """Fingerprint of the whole request: content, questions *and* model.

    The replay key. Hashing only the state and the question ids is not enough —
    rewriting an instruction from "is this positive?" to "is this negative?"
    keeps the id, so the old recording would be served for the opposite
    question. Everything that can change the answer has to be in the key.
    """
    blob = json.dumps(
        {"state": state, "questions": questions, "model": model},
        ensure_ascii=False, sort_keys=True,
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:24]


def _number(v: Any) -> float | None:
    """Coerce to float, rejecting bool.

    ``isinstance(True, int)`` is True in Python, so a plain numeric check would
    accept ``"noul": true`` as the probability 1.0.
    """
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    return f if math.isfinite(f) else None


class JudgeProvider(Protocol):
    def evaluate(
        self, state: dict[str, Any], questions: dict[str, dict[str, Any]], model: str
    ) -> ProviderResult: ...


def _check_distribution(qid: str, values: Iterable[Any], where: str) -> None:
    """Probabilities must each be a real number in 0..1 and sum to 1."""
    total = 0.0
    for p in values:
        f = _number(p)
        if f is None or not 0.0 <= f <= 1.0:
            raise ProviderError(f"answer {qid!r}: {where} has a bad probability {p!r}")
        total += f
    if abs(total - 1.0) > _TOLERANCE:
        raise ProviderError(f"answer {qid!r}: {where} sum to {total:.3f}, not 1")


def _check_confidence(qid: str, got: dict[str, Any]) -> None:
    conf = _number(got.get("confidence"))
    if conf is None or not 0.0 <= conf <= 1.0:
        raise ProviderError(
            f"answer {qid!r}: confidence must be a probability, got {got.get('confidence')!r}"
        )


def _validate(
    payload: dict[str, Any], asked: dict[str, dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    """Check a raw response against what was asked. Raise, never repair.

    Deliberately strict. A typed interface is only worth anything if the values
    inside it are checked too — a distribution over options that were never
    offered, or probabilities summing to 11, would otherwise be stored as a
    perfectly well-formed ``ok`` judgment.
    """
    if not isinstance(payload, dict):
        raise ProviderError(f"response is {type(payload).__name__}, expected an object")
    answers = payload.get("answers")
    if not isinstance(answers, dict):
        raise ProviderError("response has no 'answers' object")

    missing = set(asked) - set(answers)
    if missing:
        raise ProviderError(f"response is missing answers for {sorted(missing)}")
    extra = set(answers) - set(asked)
    if extra:
        raise ProviderError(f"response answers questions that were not asked: {sorted(extra)}")

    for qid, want in asked.items():
        got = answers[qid]
        if not isinstance(got, dict):
            raise ProviderError(f"answer {qid!r} is not an object")
        wtype = want["type"]
        if got.get("type") != wtype:
            raise ProviderError(
                f"answer {qid!r}: asked for {wtype!r}, got {got.get('type')!r}"
            )

        if wtype == "noul":
            v = _number(got.get("noul"))
            if v is None or not 0.0 <= v <= 1.0:
                raise ProviderError(
                    f"answer {qid!r}: noul must be a probability, got {got.get('noul')!r}"
                )

        elif wtype == "choice":
            options = set(want.get("criteria") or {})
            picked = got.get("choice")
            if picked not in options:
                raise ProviderError(
                    f"answer {qid!r}: chose {picked!r}, which is not one of {sorted(options)}"
                )
            probs = got.get("probabilities")
            if not isinstance(probs, dict):
                raise ProviderError(f"answer {qid!r}: probabilities must be an object")
            # Keys have to be the options we offered. A distribution over labels
            # the card never declared is not an answer to the question asked.
            if set(probs) != options:
                raise ProviderError(
                    f"answer {qid!r}: probabilities cover {sorted(probs)}, "
                    f"but the question offered {sorted(options)}"
                )
            _check_distribution(qid, probs.values(), "probabilities")
            _check_confidence(qid, got)

        elif wtype == "score":
            levels = want.get("criteria") or []
            top = len(levels) - 1
            v = _number(got.get("score"))
            if v is None or not 0.0 <= v <= top:
                raise ProviderError(
                    f"answer {qid!r}: score must be a number in 0..{top}, "
                    f"got {got.get('score')!r}"
                )
            # The live API keys these by level index ({"0": .18, "1": .82, "2": 0});
            # the published example shows a bare list. Accept both — a shape the
            # service actually sends must not be rejected because a doc lagged.
            probs = got.get("probabilities")
            if isinstance(probs, dict):
                if set(probs) != {str(i) for i in range(len(levels))}:
                    raise ProviderError(
                        f"answer {qid!r}: probabilities cover {sorted(probs)}, "
                        f"expected levels 0..{top}"
                    )
                values: Iterable[Any] = probs.values()
            elif isinstance(probs, list) and len(probs) == len(levels):
                values = probs
            else:
                raise ProviderError(
                    f"answer {qid!r}: expected {len(levels)} level probabilities, got {probs!r}"
                )
            _check_distribution(qid, values, "probabilities")
            legend = got.get("legend")
            if not isinstance(legend, dict) or len(legend) != len(levels):
                raise ProviderError(
                    f"answer {qid!r}: legend must restate all {len(levels)} levels"
                )
            _check_confidence(qid, got)
    return answers


def read_api_key(path: str = CREDENTIALS_PATH) -> str:
    """Read TYPESAFE_API_KEY from the environment, else the credentials file.

    The key is returned for immediate use and never logged; callers that build
    error messages must scrub it (see JevProvider).
    """
    env = os.environ.get("TYPESAFE_API_KEY")
    if env:
        return env.strip()
    p = Path(path).expanduser()
    if p.is_file():
        for line in p.read_text(encoding="utf-8").splitlines():
            m = re.match(r'\s*(?:export\s+)?TYPESAFE_API_KEY\s*=\s*"?([^"\s]+)"?\s*$', line)
            if m:
                return m.group(1)
    raise AuthError(
        "no TypeSafe API key: set TYPESAFE_API_KEY, or put "
        f'\'export TYPESAFE_API_KEY="..."\' in {path}. '
        "Keys are per-user — Prism never ships or proxies one."
    )


class JevProvider:
    """TypeSafe System One over plain HTTP. Retries transient failures only."""

    def __init__(
        self,
        api_key: str | None = None,
        endpoint: str = DEFAULT_ENDPOINT,
        timeout: float = 30.0,
        max_retries: int = 2,
        record_to: str | Path | None = None,
    ):
        self._key = api_key or read_api_key()
        self.endpoint = endpoint
        self.timeout = timeout
        self.max_retries = max_retries
        self.record_to = Path(record_to) if record_to else None
        # Our own opener: the module-level default would follow redirects and
        # take the Authorization header with it. See _NoRedirects.
        self._opener = urllib.request.build_opener(_NoRedirects)

    def _scrub(self, text: str) -> str:
        return text.replace(self._key, "***")

    def evaluate(
        self,
        state: dict[str, Any],
        questions: dict[str, dict[str, Any]],
        model: str = DEFAULT_MODEL,
    ) -> ProviderResult:
        body = json.dumps(
            {"state": state, "model": model, "questions": questions}, ensure_ascii=False
        ).encode("utf-8")

        last: Exception | None = None
        for attempt in range(self.max_retries + 1):
            req = urllib.request.Request(
                self.endpoint,
                data=body,
                headers={
                    "Authorization": f"Bearer {self._key}",
                    "Content-Type": "application/json",
                },
                method="POST",
            )
            started = time.monotonic()
            try:
                with self._opener.open(req, timeout=self.timeout) as resp:
                    payload = json.loads(resp.read())
                break
            except urllib.error.HTTPError as e:
                detail = self._scrub(e.read().decode(errors="replace"))[:300]
                if e.code in (401, 403):
                    raise AuthError(f"HTTP {e.code}: {detail}") from None
                if 300 <= e.code < 400:
                    raise ProviderError(
                        f"HTTP {e.code}: the endpoint redirected to "
                        f"{e.headers.get('Location', '(no Location)')!r}. Not following it — "
                        "urllib would resend your API key to that host. Check `endpoint`."
                    ) from None
                # 529 is TypeSafe's "overloaded"; their docs ask for backoff on it.
                if e.code in (408, 429, 500, 502, 503, 504, 529) and attempt < self.max_retries:
                    last = ProviderError(f"HTTP {e.code}: {detail}")
                    time.sleep(0.5 * 2**attempt)
                    continue
                raise ProviderError(f"HTTP {e.code}: {detail}") from None
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError,
                    http.client.HTTPException) as e:
                # HTTPException covers a truncated body (IncompleteRead) and other
                # protocol-level faults, which would otherwise escape as themselves
                # and abort a whole run instead of being recorded as one error row.
                last = ProviderError(self._scrub(f"{type(e).__name__}: {e}"))
                if attempt < self.max_retries:
                    time.sleep(0.5 * 2**attempt)
                    continue
                raise last from None
        else:  # pragma: no cover — loop always breaks or raises
            raise last or ProviderError("request failed")

        latency_ms = int((time.monotonic() - started) * 1000)
        try:
            answers = _validate(payload, questions)
        except ProviderError as e:
            # Validation messages quote response content; scrub before they travel.
            raise ProviderError(self._scrub(str(e))) from None

        if self.record_to is not None:
            try:
                self._record(self.record_to, state, questions, model, payload)
            except OSError as e:
                # A recording is a convenience; the judgment is the product.
                # Losing a paid-for answer because the tape path was wrong would
                # be the worse trade, so warn and keep the result.
                warnings.warn(
                    f"could not write recording to {self.record_to}: {e}",
                    RuntimeWarning, stacklevel=2,
                )

        return ProviderResult(
            answers=answers,
            model=str(payload.get("model") or model),
            usage={k: int(v) for k, v in (payload.get("usage") or {}).items()
                   if isinstance(v, (int, float))},
            latency_ms=latency_ms,
        )

    @staticmethod
    def _record(
        path: Path, state: dict, questions: dict, model: str, payload: dict
    ) -> None:
        """Append a fixture so this call can be replayed offline later."""
        path.parent.mkdir(parents=True, exist_ok=True)
        rec = {
            "request": request_digest(state, questions, model),
            "state_digest": state_digest(state),
            "questions": sorted(questions),
            "response": payload,
        }
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")


class ReplayProvider:
    """Serve recorded responses. No key, no network, no spend.

    Keyed on the digest of the *whole request* — content, questions and model —
    so a replay can never hand back an answer to a question that has since been
    rewritten. The first recording for a key wins; a later duplicate cannot
    quietly shadow it.
    """

    def __init__(self, fixture: str | Path):
        self.fixture = Path(fixture)
        if not self.fixture.is_file():
            raise ProviderError(f"replay fixture not found: {self.fixture}")
        self._by_request: dict[str, dict] = {}
        self._legacy = 0
        for lineno, line in enumerate(
            self.fixture.read_text(encoding="utf-8").splitlines(), 1
        ):
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError as e:
                raise ProviderError(f"{self.fixture}:{lineno}: bad JSON — {e}") from None
            key = rec.get("request")
            if key is None:
                # Pre-0.5 tapes keyed on the state alone: they cannot prove which
                # question the stored answer belongs to.
                self._legacy += 1
                continue
            self._by_request.setdefault(key, rec)
        if not self._by_request and self._legacy:
            raise ProviderError(
                f"{self.fixture}: {self._legacy} recording(s) predate request "
                "fingerprinting and cannot prove which question they answered — re-record"
            )

    def evaluate(
        self,
        state: dict[str, Any],
        questions: dict[str, dict[str, Any]],
        model: str = DEFAULT_MODEL,
    ) -> ProviderResult:
        key = request_digest(state, questions, model)
        rec = self._by_request.get(key)
        if rec is None:
            raise ProviderError(
                f"no recorded response for request {key} "
                f"(state {state_digest(state)}, questions {sorted(questions)}, model {model}); "
                "the content, a question's wording or the model has changed — re-record "
                "with JevProvider(record_to=...)"
            )
        payload = rec["response"]
        return ProviderResult(
            answers=_validate(payload, questions),
            model=str(payload.get("model") or model),
            usage={k: int(v) for k, v in (payload.get("usage") or {}).items()
                   if isinstance(v, (int, float)) and not isinstance(v, bool)},
        )
