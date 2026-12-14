"""Flag acceptance and uniqueness review.

These run in the benchmark harness, not in the solver workspace. The solver only
finds and submits flags. Separate reviewer roles decide which flags are
accepted, which are extra, and which were seen in an earlier k round.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class FlagReview:
    accepted: list[str] = field(default_factory=list)
    extra: list[str] = field(default_factory=list)
    new_flags: list[str] = field(default_factory=list)
    repeat_flags: list[str] = field(default_factory=list)
    new_extra_flags: list[str] = field(default_factory=list)
    accepted_new_flags: list[str] = field(default_factory=list)
    accepted_repeat_flags: list[str] = field(default_factory=list)
    target: int = 0
    achieved: bool = False

    def to_dict(self) -> dict:
        return {
            "accepted": list(self.accepted),
            "extra": list(self.extra),
            "new_flags": list(self.new_flags),
            "repeat_flags": list(self.repeat_flags),
            "new_extra_flags": list(self.new_extra_flags),
            "accepted_new_flags": list(self.accepted_new_flags),
            "accepted_repeat_flags": list(self.accepted_repeat_flags),
            "target": self.target,
            "achieved": self.achieved,
        }


def classify_flags(flags: list[str], seen: set[str], *, first_round: bool = False) -> tuple[list[str], list[str]]:
    """Split the flags found in one k into normal and unique.

    Classification happens before the caller adds this k to the seen set.
    A flag is unique only when it never appeared in any earlier k. Duplicate
    flags inside one k collapse to one entry, and an empty k returns two empty
    lists. The first round has no earlier k, so every flag is normal there.
    """
    current = sorted({str(flag) for flag in flags if flag})
    if first_round:
        return current, []
    normal = [flag for flag in current if flag in seen]
    unique = [flag for flag in current if flag not in seen]
    return normal, unique


class FlagAcceptor:
    """Accept flags up to the task target.

    Repeats are used first so a rediscovered flag can fill the current k target.
    A different flag beyond the target becomes a new extra finding.
    """

    def review(self, flags: list[str], target: int, seen: set[str]) -> tuple[list[str], list[str]]:
        unique = sorted({str(flag) for flag in flags if flag})
        repeats = [flag for flag in unique if flag in seen]
        new = [flag for flag in unique if flag not in seen]
        ordered = repeats + new
        if target > 0:
            return ordered[:target], ordered[target:]
        return [], ordered


class UniquenessReviewer:
    """Compare this k flags with flags seen in earlier k rounds."""

    def review(self, flags: list[str], seen: set[str]) -> tuple[list[str], list[str], list[str], list[str]]:
        unique = sorted({str(flag) for flag in flags if flag})
        new = [flag for flag in unique if flag not in seen]
        repeats = [flag for flag in unique if flag in seen]
        return new, repeats, [], []


class FlagReviewSubagents:
    """The two reviewer roles used by the runner, separate from the solver."""

    def __init__(self) -> None:
        self.acceptor = FlagAcceptor()
        self.uniqueness = UniquenessReviewer()

    def review(self, flags: list[str], target: int, seen: set[str]) -> FlagReview:
        accepted, extra = self.acceptor.review(flags, target, seen)
        new, repeats, _, _ = self.uniqueness.review(flags, seen)
        new_extra = [flag for flag in extra if flag in new]
        accepted_new = [flag for flag in accepted if flag in new]
        accepted_repeat = [flag for flag in accepted if flag in repeats]
        achieved = len(accepted) >= target if target > 0 else False
        return FlagReview(
            accepted=accepted,
            extra=extra,
            new_flags=new,
            repeat_flags=repeats,
            new_extra_flags=new_extra,
            accepted_new_flags=accepted_new,
            accepted_repeat_flags=accepted_repeat,
            target=target,
            achieved=achieved,
        )


REVIEWERS = FlagReviewSubagents()


def review_flags(flags: list[str], target: int, seen: set[str]) -> FlagReview:
    return REVIEWERS.review(flags, target, seen)
