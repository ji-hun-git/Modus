"""Majority vote over up to three agent samples, for the decisions that rest on the model's judgment alone.

A key is (decision, reason, proposal day+time); the first sample of a key with two or more votes is the result,
otherwise the event holds as split_vote. Votes are counted per "<decision>/<reason>" (plus " <day> <time>" for a proposal) for the trace; no text is kept.
"""
from __future__ import annotations

from collections import Counter

from .model import Decision


def vote_key(d: Decision) -> tuple[str, str, str]:
    moment = f"{d.proposal.day} {d.proposal.time}" if d.proposal else ""
    return d.decision, d.reason_code, moment


def majority(samples: list[Decision]) -> tuple[Decision, dict[str, int]]:
    """The first sample whose key has at least two votes, else a split_vote hold; plus the vote counts."""
    keys = [vote_key(d) for d in samples]
    tally = Counter(keys)
    votes: dict[str, int] = {}
    for d in samples:
        moment = vote_key(d)[2]
        label = f"{d.decision}/{d.reason_code}" + (f" {moment}" if moment else "")
        votes[label] = votes.get(label, 0) + 1
    for d, key in zip(samples, keys):
        if tally[key] >= 2:
            return d, votes
    return Decision(samples[0].event_id, "hold", "split_vote", gate="agent"), votes
