"""Small Korean lexicon for reading the person's own documents. Every list names the opened official source it comes
from (spec research list K1..K8, docs/superpowers/specs/2026-12-11-real-agent-prep-and-freetext-design.md); nothing
here is general food or medical knowledge, and nothing here decides what is allowed."""
from __future__ import annotations

import re
from typing import Iterable

# Korean postpositions, longest first so "으로" wins over "로". Plain grammar, no K source (not a food or health list).
PARTICLES = ("으로", "이나", "처럼", "을", "를", "이", "가", "은", "는", "과", "와", "로", "나", "도", "만", "의", "에")

# [K5] words the Korea Disease Control and Prevention Agency's colonoscopy diet guide names (3일 전부터 피할 것, 전날 흰죽/미음),
# https://health.kdca.go.kr/healthinfo/biz/health/gnrlzHealthInfo/gnrlzHealthInfo/gnrlzHealthInfoView.do?cntnts_sn=5254
# Other hospitals differ (Severance adds 사과·김치류·나물), so those are deliberately absent: the code reads the person's own sentences.
PREP_FOODS = ("잡곡", "흑미", "깨죽", "김", "미역", "옥수수", "견과류", "수박", "참외", "키위", "흰죽", "미음")

# [K5] same KDCA guide: from 18시 on the day before, "물이나 맑은 음료"; words that may stand before "만" in such a phrase.
# URL as for PREP_FOODS.
ALLOWED_DRINKS = ("물", "맑은", "음료")

# [K5] sentence endings in the KDCA guide and in the other hospitals' guides it is compared with (Severance
# https://sev.severance.healthcare/sev/patient-carer/appointment/checkup/health-ready02.do , Seoul Asan
# https://www.amc.seoul.kr/asan/healthinfo/management/managementDetail.do?managementId=45 for 금식).
RESTRICT = ("피해", "피하", "드시지 마", "금지", "삼가")
ONLY = ("만 드실 수", "만 드십시오", "만 드세요")
FAST = ("금식",)
SUGGEST = ("드십시오", "드세요", "드시되", "가볍게")

# [K1] food-label cross-contact wording: "…을 사용한 제품과 같은 제조 시설에서 제조하고 있습니다" and "… 혼입 가능성 있음/혼입 가능"
# (Ministry of Government Legislation interpretation 2026-03-09,
# https://www.law.go.kr/LSW/cgmExpcInfoP.do?cgmExpcDatSeq=2406627&mode=2&ofiClsCd=350123).
CROSS_CONTACT = (re.compile(r"(?P<w>.+?)\s*(?:을|를)?\s*사용한 제품과 같은 제조 시설에서 제조"),
                 re.compile(r"(?P<w>.+?)\s*혼입\s*가능"))

# Glasses-only words the agent never says (project rule in the plan's global constraints; no K source).
GLASSES_BANNED = ("안전", "먹어도", "괜찮")

# Code dictionary (not an official list, no K source): the drink and milk names a printed menu line can carry, keyed by the
# word a drug label's own text uses (음주, 알코올, 술, 우유). A label word counts when a token of the label line starts with it
# (음주하지, 술을 yes; 수술, 기술 no); a menu item counts when a whole token of its line is one of the names.
_DRINKS = ("소주", "맥주", "생맥주", "막걸리", "와인")
LABEL_FOOD_WORDS = {"음주": _DRINKS, "알코올": _DRINKS, "술": _DRINKS, "우유": ("우유", "라떼")}

_SPLIT = re.compile(r"[\s,·/():—]+")


def tokens(text: str) -> list[str]:
    """Whole tokens: split on whitespace and `, · / ( ) :` and `—`."""
    return [t for t in _SPLIT.split(text) if t]


def norm(token: str, vocab: Iterable[str]) -> str:
    """The token if it is in the vocabulary; else the token minus one trailing particle if that remainder is; else the token."""
    vocab = set(vocab)
    if token in vocab:
        return token
    for p in PARTICLES:
        if token.endswith(p) and token[: -len(p)] in vocab:
            return token[: -len(p)]
    return token
