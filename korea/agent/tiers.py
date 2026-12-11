"""Which notification tier a settled decision belongs to; decided in code from the reason code, never by the model.

interrupt: shown when it happens (rule-backed acts, a new result, a correction, a visit-prep note, any allergy_match).
digest:    collected into the evening digest (every other ask, and the digest itself).
"":        not a notification (silent, hold, and the answers to a question the person asked).
"""
from __future__ import annotations

from datetime import datetime

from . import kakao
from .gates import in_quiet_hours, zone
from .model import RULE_BACKED_REASONS, Card, Citation, Decision, Event, Profile, Tier, Tree
from .prep import appointment_day
from .rules import _iso, episode_cited, screening_episodes

INTERRUPT_REASONS = RULE_BACKED_REASONS + ("new_result", "correction", "visit_prep")
DIGEST_REASONS = ("agent_link", "appointment_found", "digest")


def tier_of(d: Decision) -> Tier:
    if d.decision in ("silent", "hold"):
        return ""
    if d.reason_code == "allergy_match":  # always shown when it happens, whatever the decision kind
        return "interrupt"
    if d.decision == "ask":  # an ask never carries its own Kakao draft: the evening digest is how the person hears
        return "digest"
    if d.reason_code in INTERRUPT_REASONS:
        return "interrupt"
    if d.reason_code in DIGEST_REASONS:
        return "digest"
    return ""


def _instant(at: str, tz: str) -> datetime:
    t = datetime.fromisoformat(at)
    where = zone(tz)
    return t.replace(tzinfo=where) if t.tzinfo is None else t.astimezone(where)


def _day(at: str, profile: Profile) -> str:
    return _instant(at, profile.timezone).date().isoformat()


def over_cap(tree: Tree, d: Decision, at: str, profile: Profile) -> bool:
    """True when one more interrupt would pass the profile's daily allowance. The local day's count is its committed
    interrupt rows that wait for or got an answer (an approval row is the same draft answered, never a second one);
    allergy_match neither counts nor is ever capped, and neither is what is due today (a visit-prep note for a booking
    today, a deadline_near whose deadline day is today): both still count."""
    if d.reason_code == "allergy_match":
        return False
    today = _day(at, profile)
    if d.reason_code == "visit_prep" and appointment_day(tree, d) == today:
        return False
    if d.reason_code == "deadline_near" and any(ep.deadline and _iso(ep.deadline) == today and episode_cited(ep, d.citations)
                                                 for ep in screening_episodes(tree, today)):
        return False
    used = sum(1 for r in tree.decisions()
               if r["type"] != "approval" and r["decision"].get("tier") == "interrupt"
               and r["decision"].get("approval", "") != "" and r["decision"].get("reason_code") != "allergy_match"
               and _day(r["at"], profile) == today)
    return used >= profile.max_interrupts_per_day


def digest_due(at: str, profile: Profile, pending: list[dict] | None = None) -> bool:
    """The evening digest goes out once the local clock reaches digest_time, never in quiet hours. A slot that fell
    in quiet hours is not lost: pending rows from an earlier local day make the next quiet-free moment due."""
    if in_quiet_hours(at, profile.quiet_hours, profile.timezone):
        return False
    t = _instant(at, profile.timezone)
    if f"{t.hour:02d}:{t.minute:02d}" >= profile.digest_time:
        return True
    return any(_day(r["at"], profile) < t.date().isoformat() for r in pending or [])


ANSWERED = ("approved", "edited", "rejected", "sending", "send_unknown", "superseded")


def _answered(d: dict) -> bool:
    """The row is a draft or a proposal the person has answered (or that was refused as stale): nothing is left to ask."""
    proposal = d.get("proposal")
    return d.get("approval", "") in ANSWERED or bool(proposal and proposal.get("status", "pending") != "pending")


def pending_digest(tree: Tree, at: str, tz: str = "Asia/Seoul") -> list[dict]:
    """Verified act/ask rows of the digest tier up to `at` that no digest has listed yet. Approval rows and the
    digest itself are never collected, nor is a subject whose latest row (by its stored subject key) has been answered."""
    limit = _instant(at, tz)
    rows: dict[tuple, dict] = {}
    all_rows = tree.decisions()
    latest = {r["decision"]["event_id"]: r["decision"] for r in all_rows}
    for r in all_rows:
        d = r["decision"]
        if _answered(latest[d["event_id"]]):
            continue
        if (r["type"] != "approval" and d.get("verified") and d.get("decision") in ("act", "ask")
                and d.get("tier") == "digest" and d.get("reason_code") != "digest"
                and _instant(r["at"], tz) <= limit and not tree.was_notified(f"digest:{d['trace_id']}")):
            # a row of its own whatever it shares with another: the trace id alone once collapsed a multi-document event
            rows[(d["trace_id"], r["event_id"], tuple((c["source_id"], c["quote"]) for c in d["citations"]))] = r
    return list(rows.values())


def build_digest(event: Event, rows: list[dict], profile: Profile) -> Decision:
    titles = [r["decision"]["card"]["title"] for r in rows]
    cites = list(dict.fromkeys((c["source_id"], c["quote"]) for r in rows for c in r["decision"]["citations"]))
    n = len(rows)
    card = Card(f"오늘 모아 둔 알림 {n}건", "\n".join(f"- {t}" for t in titles), "앱에서 항목마다 확인해 주세요.")
    on_kakao = profile.channel == "kakao"
    draft = kakao.clamp_text(f"모아 둔 알림 {n}건: " + " / ".join(titles)) if on_kakao else ""
    subject = f"{event.event_id}:digest"  # its own id, so an approval on the clock id never answers the digest
    return Decision(subject, "act", "digest", gate="digest", trace_id=subject, citations=[Citation(s, q) for s, q in cites],
                    card=card, kakao_draft=draft, verified=True, approval="pending" if on_kakao else "",
                    tier="digest")
