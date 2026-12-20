"""Validate an existing speaker-name candidate without generating or splicing text.

Use this at arbitration time, with unmodified same-interval candidates only.
An enrolment score nominates a name; it cannot authorize an edit by itself.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from math import isfinite

from rapidfuzz.distance import LCSseq

from .captions import letters

_PLURAL = re.compile(r"(?:他|她|它)们")
_GROUP = re.compile(
    r"[他她它]们(?:俩|仨|几个|[两二三四五六七八九十0-9]+[个位名人]|全都|都|一起|各自|互相|之间|这群|这些|那群)"
)


@dataclass(frozen=True)
class NameEvidence:
    # The exact candidate must have been proposed by a listener or a context
    # judge for this same interval. Do not construct a replacement by regex.
    text: str
    context_support: bool = False
    acoustic_delta: float | None = None
    audio_families: tuple[str, ...] = ()
    # At least one other native family heard the same predicate, with a
    # different subject. The text-only reviewer never counts as a family.
    same_predicate: tuple[str, ...] = ()


@dataclass(frozen=True)
class SpeakerCandidates:
    source: str
    name: str
    strength: float
    strong: float
    candidates: tuple[NameEvidence, ...]
    minimum: float = 0.20


def predicate_witnesses(name: str, proposal: str, readings: dict[str, str]):
    """Keep the predicate intact, ignoring only one competing plural subject."""
    key, text = letters(name), letters(proposal)
    if not key or text.count(key) != 1:
        return ()
    left, right = text.split(key)
    if len(right) < 2:
        return ()
    return tuple(
        sorted(
            {
                family
                for family, candidate in readings.items()
                if family
                and letters(candidate)
                in {left + p + right for p in ("他们", "她们", "它们")}
            }
        )
    )


def choose_speaker(
    original: str,
    selected: str,
    name: str,
    candidates: list[NameEvidence] | tuple[NameEvidence, ...],
    *,
    strength: float,
    strong: float,
    terms=(),
    minimum: float = 0.20,
) -> tuple[str, str]:
    """Return a complete candidate or keep the winning draft on any ambiguity.

    Use only for a speaker known to refer to themselves in the third person.
    The caller supplies the detection threshold fitted outside this recording.
    The lower threshold opens a narrow check of a pronoun with a clear
    contextual choice plus a strongly preferred acoustic alternative.
    """
    from .meaning_guard import changes

    if not (0 < minimum <= strong <= 1 and 0 <= strength <= 1):
        raise ValueError("Invalid name detection score or thresholds")
    base, winner, person = map(letters, (original, selected, name))
    terms = tuple(terms)
    if len(person) < 2 or not winner or strength < minimum or person in winner:
        return selected, "no_signal"
    if any(_GROUP.search(t) or len(_PLURAL.findall(t)) > 1 for t in (base, winner)):
        return selected, "plural_or_multiple"
    options = {}
    for c in candidates:
        goal = letters(c.text)
        if goal.count(person) != 1 or _PLURAL.search(goal):
            continue
        # The proposer may attach a long neighbour to a short question. A
        # name alert does not authorize copying another clause into this one.
        if abs(len(goal) - len(winner)) > len(person) + 1:
            continue
        # Require a local textual anchor, even for a confident whole-clause
        # proposal. Preserve isolated self-calls without inventing a predicate.
        left, right = goal.split(person)
        anchor_size = min(2, len(left) + len(right))
        if LCSseq.similarity(left + right, winner) < anchor_size:
            continue
        if not anchor_size and not _PLURAL.fullmatch(winner):
            continue
        if any(
            letters(t) and letters(t) in winner and letters(t) not in goal
            for t in terms
        ):
            continue
        if set(changes(selected, c.text, terms)) - {"names"}:
            continue
        delta = c.acoustic_delta
        if delta is not None and not isfinite(delta):
            continue
        alias = any(
            text == goal.replace(person, word)
            for text in (base, winner)
            for word in ("他们", "她们", "它们")
        )
        voices = {s.strip().casefold() for s in c.audio_families if s.strip()}
        predicate = {s.strip().casefold() for s in c.same_predicate if s.strip()}
        parallel = any(a != b for a in voices for b in predicate)
        reason = ""
        if strength >= strong and parallel and (delta is None or delta >= -0.5):
            reason = "native_subject_and_independent_predicate"
        elif c.context_support and delta is not None:
            if alias and delta >= 2.0:
                reason = "context_pronoun_and_pronunciation"
            elif strength >= strong and voices and delta >= -0.5:
                reason = "context_and_native_name"
            # Only a local subject variation is allowed without native support.
            elif (
                strength >= strong
                and delta >= 2.0
                and len(left) + len(right) >= 2
                and winner.startswith(left)
                and winner.endswith(right)
                and 1 <= len(winner) - len(left) - len(right) <= len(person) + 1
            ):
                reason = "localized_name"
        if reason:
            options[goal] = (c.text, reason)
    if len(options) != 1:
        return selected, "ambiguous" if options else "no_corroboration"
    return next(iter(options.values()))
