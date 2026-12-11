"""Which notification tier a settled decision belongs to; decided in code from the reason code, never by the model.

interrupt: shown when it happens (rule-backed acts, a new result, a correction, a visit-prep note).
digest:    collected into the evening digest (every ask, and the digest itself).
"":        not a notification (silent, hold, and the answers to a question the person asked).
"""
from __future__ import annotations

from .model import RULE_BACKED_REASONS, Decision, Tier

INTERRUPT_REASONS = RULE_BACKED_REASONS + ("new_result", "correction", "visit_prep")
DIGEST_REASONS = ("agent_link", "appointment_found", "digest")


def tier_of(d: Decision) -> Tier:
    if d.decision in ("silent", "hold"):
        return ""
    if d.decision == "ask":  # an ask never carries its own Kakao draft: the evening digest is how the person hears
        return "digest"
    if d.reason_code in INTERRUPT_REASONS:
        return "interrupt"
    if d.reason_code in DIGEST_REASONS:
        return "digest"
    return ""
