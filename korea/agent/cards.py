"""Card prose rendered by code, shared by both runners, plus the model-free template baseline.

A card is built from a reason code, citations that are verbatim in the tree, and code-computed context (rule matches,
screening episodes, a genetic report's item comparison). No model writes card text: the Deep Agent submits only
decision, reason_code and citations (korea/agent/tools.py), and TemplateRunner picks the same three fields by rule. Quotes appear attributed to their
document ("…에 '…'라고 적혀 있습니다"); next steps are question drafts or a deadline, never advice.
"""
from __future__ import annotations

import dataclasses
import re

from . import kakao
from .model import AnswerItem, Card, Citation, Decision, Episode, Event, Match, Profile, QueryItem, Source, Tree
from .rules import VERSIONED, covers, deadline_due, due_episode, genetic_diff, genotype, told_before
from .verify import allergy_fingerprint, without_contacts

AGENT_LINK_NOTE = "이 둘을 이은 것은 에이전트의 판단이며 코드 규칙으로 확인하지 않았습니다."
APPOINTMENT_STEP = "맞으면 보드에서 승인해 주십시오. 승인하면 이 일정이 기록에 들어갑니다."
EPISODE_LINK = " 이 문서는 분변잠혈검사에서 이어진 대장검진 기록 묶음에 연결되었습니다."
NO_SCOPE_YET = " 기록에는 아직 대장내시경 예약이나 결과가 없습니다."
TITLE = {"document_mentions_medication": "문서가 복용 중인 약을 언급합니다",
         "medication_allergy": "새 처방이 알레르기 기록과 연결됩니다",
         "food_allergy": "식품 표시가 알레르기 기록과 연결됩니다",
         "food_may_contain": "식품 표시의 혼입 문구가 알레르기 기록과 연결됩니다"}
QUESTION = {
    "document_mentions_medication": "의료진에게 물을 질문 초안: 이 문서의 항목{left}과 제 처방 기록{right}을 함께 보시고, "
                                    "제가 무엇을 상의해야 하는지 알려 주실 수 있을까요?",
    "medication_allergy": "약사·의사에게 물을 질문 초안: 새 처방 기록{left}과 제 알레르기 기록{right}을 함께 보시고 "
                          "이 처방을 확인해 주실 수 있을까요?",
    "food_allergy": "약사·의사에게 물을 질문 초안: 식품 표시{left}와 제 알레르기 기록{right}을 함께 보시고 "
                    "확인할 점을 알려 주실 수 있을까요?",
    "food_may_contain": "약사·의사에게 물을 질문 초안: 식품 표시의 혼입 문구{left}와 제 알레르기 기록{right}을 함께 보시고 "
                        "확인할 점을 알려 주실 수 있을까요?",
    "correction": "담당 의사에게 물을 질문 초안: 정정본에서 바뀐 부분이 이전에 받은 안내와 어떻게 달라지는지 설명해 주실 수 있을까요?",
    "new_result_plan": "담당 의사에게 물을 질문 초안: 보고서에 적힌 결과와 '향후 계획'을 언제 어떻게 상의하면 될까요?",
    "new_result": "담당 의사에게 물을 질문 초안: 이 보고서의 결과를 언제 설명 들을 수 있을까요?",
    "agent_link": "의료진에게 물을 질문 초안: 이 두 기록이 같은 일정·같은 안내에 관한 것인지 확인해 주실 수 있을까요?",
    "new_result_genetics": "검사기관에 물을 질문 초안: 이번 결과지의 항목과 결과 구분이 어떤 기준으로 정해졌는지 설명해 주실 수 "
                           "있을까요?",
}


ADVICE_QUESTION = re.compile(r"먹어도|복용해도|끊어도|먹으면 안|괜찮(아|을까|나)|해도 (돼|되|될까)")
NOTHING_FOUND = "기록에서 찾지 못했습니다"
TEMPLATE_ITEM = "기록에 이렇게 적혀 있습니다"
MODEL_MARK = " (에이전트 문장)"  # after a sentence the model wrote, in every phone body that shows one (R45)
_WORD = re.compile(r"[0-9A-Za-z가-힣]{2,}")


def is_versioned(source_id: str) -> bool:
    return VERSIONED.match(source_id) is not None


def memo_text(title: str, quotes: list[str]) -> str:
    """Template memo within Kakao's limit; quotes are included whole or not at all."""
    head, tail = f"[Modus] {title}.", " 원문과 다음 단계는 앱 기록에 있습니다."
    shown: list[str] = []
    for q in quotes[:2]:
        trial = shown + ["'" + q + "'"]
        if len(f"{head} 근거: {' / '.join(trial)}.{tail}") <= kakao.MAX_TEXT:
            shown = trial
    return kakao.clamp_text(head + (f" 근거: {' / '.join(shown)}." if shown else "") + tail)


def _due(cites: list[Citation], ctx: dict) -> Episode | None:
    """The cited episode whose deadline is due on the context's day (the rule engine's deadline_due)."""
    lead = int((ctx.get("profile") or {}).get("lead_days", 0) or 0)
    return due_episode(ctx.get("episodes", []), cites, str(ctx.get("today") or ""), lead)


class CardRenderer:
    """Card title, body and next step from (reason code, verified citations, code-computed context)."""

    def __init__(self, tree: Tree) -> None:
        self.tree = tree

    def where(self, source_id: str) -> str:
        s = self.tree.source(source_id)
        if s is None:
            return source_id
        return s.title if not s.issuer or s.issuer in s.title or s.issuer == "본인" else f"{s.issuer}의 {s.title}"

    def said(self, c: Citation, lead: str = "") -> str:
        if not lead and is_versioned(c.source_id):  # a retired version, named: "<문서> 이전 판본에는 '…'"
            return f"{self.where(c.source_id)} 이전 판본에는 '{c.quote}'라고 적혀 있었습니다."
        return f"{lead or self.where(c.source_id)}에 '{c.quote}'라고 적혀 있습니다."

    def _subject(self, cites: list[Citation], ctx: dict) -> Source | None:
        src: Source | None = ctx.get("source")
        if src is not None and any(c.source_id == src.source_id for c in cites):
            return src
        own = next((c for c in cites if not is_versioned(c.source_id)), cites[0] if cites else None)
        return self.tree.source(own.source_id) if own is not None else None

    def render(self, reason: str, cites: list[Citation], ctx: dict) -> tuple[Card, list[str]] | None:
        """The card and the quotes a template memo may show, or None when nothing can be rendered. A reason that
        asserts a rule relation renders only when the rule engine backs it (a match, a due deadline)."""
        if not cites:
            return None
        if reason in ("allergy_match", "document_mentions_medication"):
            return self._matches(reason, cites, ctx)
        if reason == "correction":
            return self._correction(cites, ctx)
        if reason == "new_result":
            return self._new_result(cites, ctx)
        if reason == "deadline_near":
            return self._deadline(cites, ctx)
        if reason == "agent_link":
            return self._agent_link(cites, ctx)
        if reason == "appointment_found":
            return self._appointment_found(cites, ctx)
        return None

    def _matches(self, reason: str, cites: list[Citation], ctx: dict) -> tuple[Card, list[str]] | None:
        pool: list[Match] = ctx.get("allergy_matches" if reason == "allergy_match" else "medication_mentions") or []
        matches = [m for m in pool if covers(m.left, cites) and covers(m.right, cites)]
        if not matches:  # no rule match covers the cited pair: the relation is not asserted, no card
            return None
        sides = [s for m in matches for s in (m.left, m.right, *m.more)]
        parts = [" ".join(self.said(c) for c in (m.left, m.right, *m.more)) + f" 연결 근거(코드 규칙): {m.basis}." for m in matches]
        parts += [self.said(c) for c in cites if not any(covers(s, [c]) for s in sides)]
        kind, left, right = matches[0].kind, matches[0].left.quote, matches[0].right.quote
        step = QUESTION[kind].format(left=f"('{left}')", right=f"('{right}')")
        return Card(TITLE[kind], " ".join(parts), step), [left, right]

    def _correction(self, cites: list[Citation], ctx: dict) -> tuple[Card, list[str]] | None:
        subject = self._subject(cites, ctx)
        if subject is None:
            return None
        lead = f"{self.where(subject.source_id)} 정정본"
        body = " ".join(self.said(c, lead if c.source_id == subject.source_id else "") for c in cites)
        first = next((c.quote for c in cites if c.source_id == subject.source_id), cites[0].quote)
        title = " ".join(filter(None, (without_contacts(subject.title), "정정본이 도착했습니다")))  # minor 9: no stray space
        return Card(title, body, QUESTION["correction"]), [first]

    def _new_result(self, cites: list[Citation], ctx: dict) -> tuple[Card, list[str]] | None:
        subject = self._subject(cites, ctx)
        if subject is None:
            return None
        own = [c for c in cites if c.source_id == subject.source_id]
        rest = [c for c in cites if c.source_id != subject.source_id]
        body = " ".join([self.said(c, "같은 문서" if i else "") for i, c in enumerate(own)] + [self.said(c) for c in rest])
        if any(subject.source_id in ep.source_ids for ep in ctx.get("episodes", [])):
            body += EPISODE_LINK
        shown = without_contacts(subject.title)  # a title line's link or phone number is not shown
        title = f"새 결과 문서: {shown}" if shown else "새 결과 문서"  # nothing left: the code title, no separator
        if subject.branch == "genetics":  # items compared with earlier reports; the results themselves are not read
            return Card(title, body + self._genetic_note(subject), QUESTION["new_result_genetics"]), []
        plans = {f.quote.text for f in subject.facts if f.key == "path.plan"}
        step = QUESTION["new_result_plan"] if any(c.quote in plans for c in own) else QUESTION["new_result"]
        return Card(title, body, step), []

    def _agent_link(self, cites: list[Citation], ctx: dict) -> tuple[Card, list[str]] | None:
        """A link only the agent drew: each cited line attributed to its document, and the card says no code rule
        backs it. It asks a question and carries no memo (no quotes for a template memo)."""
        body = " ".join([self.said(c) for c in cites] + [AGENT_LINK_NOTE])
        return Card("기록 연결 확인 요청", body, QUESTION["agent_link"]), []

    def _appointment_found(self, cites: list[Citation], ctx: dict) -> tuple[Card, list[str]] | None:
        """The appointment the agent found, quoting the line that prints it. It asks the person to confirm and carries
        no memo; the appointment enters the record only when they approve."""
        p = ctx.get("proposal")
        if p is None or p.citation not in cites:
            return None
        when = f"{p.day} {p.time}" if p.time else p.day
        return Card(f"일정 확인 요청: {p.title} ({when})", self.said(p.citation), APPOINTMENT_STEP), []

    def _genetic_note(self, subject: Source) -> str:
        """Which items the earlier reports lack, and which they record with another genotype (code-computed)."""
        diff = genetic_diff(self.tree, subject.source_id)
        if not diff.earlier:
            return ""
        days = ", ".join(dict.fromkeys(s.recorded_day for s in diff.earlier if s.recorded_day))
        where = f"이전 결과지(검사일 {days})" if days else "이전 결과지"
        note = ""
        if diff.new_items:
            note += f" {where}에 없던 항목: {', '.join(_item(f.value) for f in diff.new_items)}."
        if diff.changed:
            note += f" {where}와 유전형이 다르게 적힌 항목: " + ", ".join(
                f"{_item(f.value)} (이전 {genotype(old.quote)}, 이번 {genotype(f.value)})" for f, old in diff.changed) + "."
        return note

    def _deadline(self, cites: list[Citation], ctx: dict) -> tuple[Card, list[str]] | None:
        ep = _due(cites, ctx)
        if ep is None:  # no cited episode is due: the deadline is not asserted, no card
            return None
        body = " ".join(self.said(c) for c in cites) + NO_SCOPE_YET  # due implies stage fit_positive
        return Card(f"대장검진 2단계 기한이 다가옵니다 ({ep.deadline})", body, f"기한: {ep.deadline}"), []

    def deadline_values(self, cites: list[Citation], ctx: dict) -> list[str]:
        """Dates a deadline memo may state besides its quotes: the due episode's deadline and the FIT day."""
        ep = _due(cites, ctx)
        if ep is None:
            return []
        fit = self.tree.source(ep.source_ids[0]) if ep.source_ids else None
        days = [f.day for f in (fit.facts if fit is not None else ()) if f.key == "fit.result" and f.day]
        return [v for v in [ep.deadline, *days, fit.recorded_day if fit is not None else ""] if v]


def render_answer(items: list[AnswerItem], advice: bool, cards: CardRenderer) -> Card:
    """A chat answer written by code: each item's sentence (marked when the model wrote it) with the record lines it
    rests on, and, for a question that asks whether to take or stop something, a question for the doctor or pharmacist
    about the first quoted line. The model never writes the next step, and nothing here says whether the person may
    take anything."""
    if not items:
        return Card(NOTHING_FOUND, NOTHING_FOUND + ".", "")
    lines = [f"· {i.text}{MODEL_MARK if i.origin == 'model' else ''} — 근거: "
             + " / ".join(f"{cards.where(c.source_id)} '{c.quote}'" for c in i.citations) for i in items]
    step = (f"의사·약사에게 물을 질문 초안: 기록의 '{items[0].citations[0].quote}'에 대해 제 경우 어떻게 하면 될지 "
            "알려 주실 수 있을까요?") if advice else ""
    return Card("기록에서 찾은 내용", "\n".join(lines), step)


# ---- Template baseline -------------------------------------------------------------------------
def _facts(source: Source | None, key: str) -> list:
    return [f for f in source.facts if f.key == key] if source is not None else []


def _item(value: str) -> str:
    """"ALDH2 rs671 GA" -> "ALDH2 rs671": the item a genotype line reports, without its result."""
    return " ".join(value.split()[:2])


def _unique(cites: list[Citation]) -> list[Citation]:
    return list(dict.fromkeys(c for c in cites if c is not None))


class TemplateRunner:
    """Deterministic, model-free baseline: picks a reason and citations by rule; CardRenderer writes the card."""

    label = "template"

    def __init__(self, tree: Tree, profile: Profile) -> None:
        self.tree, self.profile = tree, profile
        self.cards = CardRenderer(tree)

    def _pick(self, event: Event, ctx: dict) -> tuple[str, list[Citation]] | None:
        src, up = ctx.get("source"), ctx.get("upsert")
        fresh = [m for m in ctx.get("allergy_matches") or [] if not self.tree.was_notified(allergy_fingerprint(m))]
        if fresh:  # an overlap already told falls through: the document's next reason (a correction) is still news
            return "allergy_match", [c for m in fresh for c in (m.left, m.right, *m.more)]
        if ctx.get("medication_mentions"):
            return "document_mentions_medication", [c for m in ctx["medication_mentions"] for c in (m.left, m.right)]
        if src is not None and up is not None:
            if up.state == "supersedes" or (up.state == "revision" and told_before(self.tree, up.prior_source_id)):
                return "correction", self._correction(src, ctx.get("prior"))
            if up.state in ("new", "revision") and _facts(src, "path.conclusion"):
                return "new_result", [Citation(src.source_id, f.quote.text)
                                      for f in _facts(src, "path.conclusion") + _facts(src, "path.plan")]
            if up.state in ("new", "revision") and src.branch == "genetics":
                return "new_result", self._genetic(src)
        if event.type == "clock":
            due = [ep for ep in ctx.get("episodes", []) if ep.stage != "closed" and ep.rule_citation
                   and deadline_due(ep, ctx.get("today", ""), self.profile.lead_days)]
            if due:
                fit = self.tree.source(due[0].source_ids[0])
                positive = [f for f in _facts(fit, "fit.result") if "양성" in f.value]
                cites = [Citation(fit.source_id, positive[0].quote.text)] if fit is not None and positive else []
                return "deadline_near", cites + [due[0].rule_citation]
        return None

    def _genetic(self, src: Source) -> list[Citation]:
        """The result lines earlier reports lack or record differently (every result line when nothing differs or there
        is no earlier report), then the report's own non-diagnostic notice."""
        diff = genetic_diff(self.tree, src.source_id)
        differs = set(diff.new_items) | {f for f, _ in diff.changed}
        lines = [f for f in _facts(src, "dna.genotype") if f in differs] or _facts(src, "dna.genotype")
        return [Citation(src.source_id, f.quote.text) for f in lines + _facts(src, "dna.notice")]

    @staticmethod
    def _correction(src: Source, prior: Source | None) -> list[Citation]:
        """Each changed fact of the new version, followed by the old wording cited under the prior's (versioned) id."""
        prior_text = prior.text if prior is not None else ""
        old = {f.key: f.quote.text for f in (prior.facts if prior is not None else ())}
        cites: list[Citation] = []
        for f in (f for f in src.facts if f.quote.text not in prior_text):
            cites.append(Citation(src.source_id, f.quote.text))
            was = old.get(f.key, "")
            if prior is not None and was and was != f.quote.text:
                cites.append(Citation(prior.source_id, was))
        if not cites:  # no fact changed its wording: the first new line long enough to cite
            prior_lines = set(prior_text.splitlines())
            lines = [x.strip() for x in src.text.splitlines() if len(x.strip()) >= 4 and x not in prior_lines]
            cites = [Citation(src.source_id, x) for x in lines[:1]]
        return cites

    def prep(self, event: Event, ctx: dict) -> Decision:
        """The visit-prep note built by code alone (korea/agent/prep.py): no model, no judgement of relevance."""
        from . import prep
        return prep.code_only_note(event.event_id, self.tree, self.profile, self.cards, ctx)

    def query(self, event: Event, ctx: dict) -> list[QueryItem]:
        """Estimates for a photo's items beyond what code matched: none without a model."""
        return []

    def answer(self, event: Event, ctx: dict) -> list[dict]:
        """A chat answer without a model: up to three record lines that contain a word of the question (words of two
        characters or more), each quoted under one fixed sentence. The template cannot judge relevance. Its items are
        code text (`ctx["answer_origin"]`): never put through the model-text checks, never marked as the agent's."""
        from . import prep
        ctx["answer_submitted"], ctx["answer_origin"] = True, "code"
        out: list[dict] = []
        for word in dict.fromkeys(_WORD.findall(str(event.payload.get("text", "") or ""))):
            for sid, fact in prep.citable_hits(self.tree, word, 3):
                item = {"citations": [{"source_id": sid, "quote": fact.quote.text}], "text": TEMPLATE_ITEM}
                if item["citations"] not in [x["citations"] for x in out]:
                    out.append(item)
        return out[:3]

    def __call__(self, event: Event, ctx: dict) -> Decision:
        picked = self._pick(event, ctx)
        rendered = self.cards.render(picked[0], _unique(picked[1]), ctx) if picked else None
        if picked is None or rendered is None:
            return Decision(event.event_id, "silent", "irrelevant_branch", gate="agent")
        reason, cites = picked[0], _unique(picked[1])
        card, quotes = rendered
        decision = Decision(event.event_id, "act", reason, gate="agent", citations=cites, card=card)
        if self.profile.channel == "kakao":
            decision = dataclasses.replace(decision, kakao_draft=memo_text(card.title, quotes), approval="pending")
        return decision
