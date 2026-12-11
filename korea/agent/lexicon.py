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


# ---- support of a model-written sentence by the lines it cites (verify.support_problems, R45) ---------------------
# Code dictionaries: plain grammar, and the few words code itself uses to attribute a line or put a question. No K
# source; none of them is a food, a medicine or a judgement.
# Particles longer than PARTICLES' own or stacked on them ("에서는", "이라고"); up to two are taken off a word's end.
STACKED_PARTICLES = ("에서는", "으로는", "에서", "에게", "에는", "에도", "로는", "까지", "부터", "이라고", "라고", "이라는",
                     "라는", "과는", "와는", "보다", "마다", "씩")
# Verb and copula endings. A leading final consonant (ㄴ ㄹ ㅁ ㅂ ㅆ) sits on the stem's last syllable: 드실 = 드시 + ㄹ,
# 합니다 = 하 + ㅂ니다.
ENDINGS = ("입니다", "습니다", "ㅂ니다", "십시오", "시라고", "라고", "다고", "ㄴ다고", "시고", "시며", "시면", "세요", "셔도",
           "셔야", "는지", "ㄴ지", "ㄹ지", "ㄹ까요", "까요", "는데", "지만", "으면", "면", "고", "며", "서", "도", "야", "지",
           "게", "기", "는", "은", "을", "ㄴ", "ㄹ", "ㅁ", "다", "요", "ㅆ다", "ㅆ습니다", "ㅆ고", "이며", "이고", "이다",
           "이라", "인")
# A stem's last syllable written together with its ending: 해 = 하 + 여, 셔 = 시 + 어, 돼 = 되 + 어.
CONTRACTED = {"해": "하", "셔": "시", "돼": "되"}
# Words a faithful sentence may use besides its quotes' and its sources' own: how code attributes a line (기록, 적혀,
# 안내문, 처방, 예약, 일정) and how a question for the doctor is put (여쭤봐도 될까요, 어떻게 해야 하는지).
CONNECTORS = ("기록", "기록된", "기록되어", "적혀", "적힌", "있습니다", "입니다", "안내문", "처방", "예약", "일정", "질문",
              "의료진", "의사", "약사", "여쭤봐도", "될까요", "어떻게", "해야", "하는지", "수", "것")

_FINALS = "ㄱㄲㄳㄴㄵㄶㄷㄹㄺㄻㄼㄽㄾㄿㅀㅁㅂㅄㅅㅆㅇㅈㅊㅋㅌㅍㅎ"  # a syllable's final consonant, in Unicode order
_ALL_PARTICLES = sorted(set(PARTICLES + STACKED_PARTICLES), key=len, reverse=True)
_WORD = re.compile(r"\w+")


def _final(syllable: str) -> str:
    n = ord(syllable) - 0xAC00
    return _FINALS[n % 28 - 1] if 0 <= n < 11172 and n % 28 else ""


def _bare(word: str) -> list[str]:
    """The word, then the word minus one and minus two trailing particles (as far as they go)."""
    out = [word]
    for _ in range(2):
        p = next((p for p in _ALL_PARTICLES if out[-1].endswith(p)), None)
        if p is None:
            break
        out.append(out[-1][:-len(p)])
    return out


def _stems(word: str) -> set[str]:
    """The stems the word can be: minus each ending it ends in, a fused final consonant taken off the stem's last
    syllable (드실 -> 드시, 합니다 -> 하; a one-syllable word is never a stem plus a bare final: 물 is not 무 + ㄹ), and
    with a contracted last syllable restored (해 -> 하)."""
    out = set()
    for e in ENDINGS:
        fused = e[0] in _FINALS
        tail = e[1:] if fused else e
        if not word.endswith(tail) or len(word) <= len(tail) or (fused and not tail and len(word) < 2):
            continue
        stem = word[:len(word) - len(tail)]
        if fused:
            if _final(stem[-1]) != e[0]:
                continue
            stem = stem[:-1] + chr(ord(stem[-1]) - (ord(stem[-1]) - 0xAC00) % 28)
        out.add(stem)
    return out | {s[:-1] + CONTRACTED[s[-1]] for s in out | {word} if s and s[-1] in CONTRACTED}


def unsupported_words(text: str, vocabulary: Iterable[str]) -> list[str]:
    """The words of `text` that the vocabulary texts (the cited quotes and the cited sources' labels) and CONNECTORS do
    not support. The matching rule, on lower-cased words: a word is first taken as itself and minus up to two trailing
    particles. It is supported when one of those forms is empty (a bare particle), is a word of the vocabulary (also
    taken minus its particles) or, at two syllables or more, is part of one (검사 in 분변잠혈검사). Failing that, each
    form is taken as a predicate: it is supported when a stem it can be (_stems: an ending removed) is a vocabulary
    word, a stem of one or, at two syllables or more, part of one. So 드시라고 is supported by 드십시오 (stem 드), and a
    predicate whose stem no quote has (마시세요, 거르세요) is not. A one-syllable word must match whole: 물 is supported
    by 물이나, never by 물질. Numbers, quoted spans and contacts are the caller's to take out first."""
    texts = [t.lower() for t in vocabulary] + list(CONNECTORS)
    joined = "\n".join(texts)
    words = {b for t in texts for w in _WORD.findall(t) for b in _bare(w)}
    stems = words | {s for w in words for s in _stems(w)}
    out = []
    for token in _WORD.findall(text.lower()):
        forms = _bare(token)
        if any(f == "" or f in words or (len(f) >= 2 and f in joined) for f in forms):
            continue
        if not any(s in stems or (len(s) >= 2 and s in joined) for f in forms for s in _stems(f)):
            out.append(token)
    return out
