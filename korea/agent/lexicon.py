"""Small Korean lexicon for reading the person's own documents. Every list names the opened official source it comes
from (spec research list K1..K8, docs/superpowers/specs/2026-12-11-real-agent-prep-and-freetext-design.md); nothing
here is general food or medical knowledge, and nothing here decides what is allowed."""
from __future__ import annotations

import dataclasses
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
# The two cross-contact phrases themselves (K1 above); what they name stands before them, see split_cross_contact.
CROSS_CONTACT = (re.compile(r"\s*(?:을|를)?\s*사용한\s*제품과\s*같은\s*제조\s*시설에서\s*제조(?:\s*하고\s*있습니다|\s*합니다|\s*함)?\.?"),
                 re.compile(r"\s*혼입\s*가능(?:성\s*(?:이\s*)?있(?:음|습니다))?\.?"))
# The same two phrases said the other way round (… 혼입 가능성 없음, … 제조하지 않습니다): they name nothing, so the words
# before them are neither declared nor may-contain (R115). Plain grammar, no K source.
CROSS_NEGATED = (re.compile(r"\s*(?:을|를)?\s*사용한\s*제품과\s*같은\s*제조\s*시설에서\s*(?:제조\s*(?:하지\s*(?:않|아니)|하고\s*있지\s*않|안\s*함)\S*|제조하지\s*않\S*)\.?"),
                 re.compile(r"\s*혼입\s*(?:가능성?\s*(?:이\s*|은\s*)?없(?:음|습니다|어요)?|(?:되?지|될\s*수\s*있지)\s*않(?:음|습니다|아요)?)\.?"))
_OPENING = re.compile(r"(?:이|본)\s*제품은")

# R120: label fields (K1) that are not about ingredients: a line whose label (the text before the first : or ：, spaces
# removed) starts with one of these is not read for allergen words (제조원: 밀양식품, 보관방법: 우유 코너). Closed list.
NON_INGREDIENT_LABELS = ("제조원", "제조사", "제조업소", "제조일", "제조연월일", "판매원", "판매사", "판매업소", "유통전문판매원",
                         "수입원", "수입판매원", "수입자", "수입업소", "업소명", "소재지", "주소", "보관", "유통기한", "소비기한",
                         "품질유지기한", "반품", "교환", "고객", "소비자상담", "상담", "문의", "전화", "내용량", "중량", "용량",
                         "식품유형", "품목보고번호", "영양")
# R122: a word that says the allergen word right before it is absent (우유 무첨가, 땅콩 없음, 밀 프리, 우유불포함). It
# cancels only that word, and only when it follows it directly: optional spaces, the absence word, then a boundary (the
# end of the item, whitespace, or one of , . ) ] } / · ; : and the full-width ， 、 ） ：). An absence word before an
# allergen word (무첨가 우유) or inside a longer word (프리미엄, 프리믹스, 프리터) cancels nothing. Plain grammar, no K source.
ABSENCE_WORDS = ("무첨가", "없음", "프리", "불포함", "미포함", "무함유", "미함유", "미사용", "不使用")
_ABSENT_AFTER = re.compile(r"\s*(?:" + "|".join(map(re.escape, ABSENCE_WORDS)) + r")(?=$|[\s,.)\]}/·;:，、）：])")


def read_text_of(line: str) -> str:
    """The line as read for allergen words: "" when its label is a non-ingredient field (NON_INGREDIENT_LABELS), else the
    printed line, same length, with every allergen word that an absence word directly follows blanked together with that
    absence word (R122: 땅콩버터(우유 무첨가) still holds 땅콩). Both the notification path (labels.parse_food) and the photo
    path (glasses.read_lines) read a label line through this."""
    from korea.agent.sources._common import allergen_spans    # here: sources/labels.py imports this module (no cycle)
    head = re.split(r"[:：]", line, maxsplit=1)
    if len(head) == 2 and re.sub(r"\s+", "", head[0]).startswith(NON_INGREDIENT_LABELS):
        return ""
    out = list(line)
    for start, end in allergen_spans(line):
        absent = _ABSENT_AFTER.match(line, end)
        if absent:
            out[start:absent.end()] = " " * (absent.end() - start)
    return "".join(out)


def split_cross_contact(line: str) -> tuple[list[tuple[int, int]], list[tuple[int, int, int]]]:
    """Read one label line in two kinds of span: ([declaration spans (start, end)], [cross-contact word spans (start, end,
    which phrase: index in CROSS_CONTACT)]). The words of a cross-contact phrase start after the last 함유, `:` (outside
    parentheses), sentence end (`.` then a space or the line's end) or opening `이/본 제품은` that comes before them, and end
    where the phrase begins. `(` and `,` never start them: K1's group names carry parentheses (알류(가금류), 조개류(굴,
    전복, 홍합 포함)) and commas separate the list. What stands after a phrase is a declaration again. A span is read as
    one or the other, never both, so one allergen on one line is declared or may-contain, not both."""
    depth, level = [], 0
    for ch in line:
        depth.append(level)
        level += (ch in "(（") - (ch in ")）")
    found = sorted(((m.start(), m.end(), i) for i, p in enumerate(CROSS_CONTACT + CROSS_NEGATED) for m in p.finditer(line)),
                   key=lambda x: (x[0], -x[1], x[2]))
    declared, cross, taken = [], [], 0
    for ps, pe, which in found:
        if ps < taken:
            continue
        start = taken
        for m in re.finditer(r"함유|:|\.(?=\s|$)", line[taken:ps]):
            if m.group() == "함유" or depth[taken + m.start()] == 0:
                start = max(start, taken + m.end())
        for m in _OPENING.finditer(line[taken:ps]):
            if depth[taken + m.start()] == 0:
                start = max(start, taken + m.end())
        while start < ps and not line[start].isalnum():   # no leading space, comma, bracket or symbol (; ※ • …)
            start += 1
        if start < taken:
            continue
        declared.append((taken, start))
        if start < ps and which < len(CROSS_CONTACT):    # a negated phrase names nothing
            cross.append((start, ps, which))
        taken = pe
    declared.append((taken, len(line)))
    return [(a, b) for a, b in declared if a < b], cross


def split_list(text: str, seps: str = ",，、·/") -> list[str]:
    """The items of a printed list: split on , ， 、 · / outside parentheses (조개류(굴, 전복) stays one item)."""
    return [text[a:b] for a, b in split_spans(text, 0, len(text), seps)]


def split_spans(text: str, start: int, end: int, seps: str = ",，、·/") -> list[tuple[int, int]]:
    """(start, end) in `text` of each item of the list text[start:end], split as split_list splits it, spaces stripped,
    empty items left out."""
    cuts, level = [start], 0
    for i in range(start, end):
        level += (text[i] in "(（") - (text[i] in ")）")
        if text[i] in seps and level <= 0:
            cuts += [i, i + 1]
    out = []
    for a, b in zip(cuts[::2], [*cuts[1::2], end]):
        while a < b and text[a].isspace():
            a += 1
        while b > a and text[b - 1].isspace():
            b -= 1
        if a < b:
            out.append((a, b))
    return out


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
                     "라는", "과는", "와는", "보다", "마다", "씩", "밖에", "뿐")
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


def vocabulary_of(texts: Iterable[str]) -> tuple[set[str], set[str]]:
    """(words, stems) of the texts, lower-cased: each word as written and minus up to two trailing particles, and
    every stem those can be (_stems), the words included."""
    words = {b for t in texts for w in _WORD.findall(t.lower()) for b in _bare(w)} - {""}
    return words, words | {s for w in words for s in _stems(w)}


def _prefix(part: str, words: set[str]) -> bool:
    """R80.3: `part` (two syllables or more) is the start of a longer word whose rest does not start with a negator:
    내시경 is the start of 내시경검사, not of 대장내시경; 필요 is never taken from 필요없음."""
    return len(part) >= 2 and any(len(w) > len(part) and w.startswith(part) and not negating(w[len(part):])
                                  for w in words)


def supported(token: str, words: set[str], stems: set[str]) -> bool:
    """Whether a vocabulary (vocabulary_of) supports one word. The word is taken as itself and minus up to two
    trailing particles; it is supported when one of those forms is empty (a bare particle), is a vocabulary word, or is
    the start of one (_prefix). Failing that, each form is taken as a predicate: it is supported when a stem it can be
    (_stems) is a vocabulary word or stem, or the start of a vocabulary word (_prefix). A one-syllable form or stem must
    match whole: 물 is supported by 물이나, never by 물질."""
    forms = _bare(token.lower())
    if any(f == "" or f in words or _prefix(f, words) for f in forms):
        return True
    return any(s in stems or _prefix(s, words) for f in forms for s in _stems(f))


def unsupported_words(text: str, vocabulary: Iterable[str]) -> list[str]:
    """The words of `text` that the vocabulary texts (the cited quotes and the cited sources' labels) and CONNECTORS do
    not support, by `supported`: as written or minus its particles, a word of theirs or the start of one whose rest
    starts no negator (내시경 from 내시경검사, never from 대장내시경; 가능 never from 불가능, 필요 never from 필요없음);
    else a stem it can be that is a stem of theirs or the start of a word of theirs. So 드시라고 is supported by
    드십시오 (stem 드), and a predicate whose stem no quote has (마시세요, 거르세요) is not. Polarity, clauses, numbers,
    quoted spans and contacts are the caller's (verify.support_problems)."""
    words, stems = vocabulary_of(list(vocabulary) + list(CONNECTORS))
    return [t for t in _WORD.findall(text.lower()) if not supported(t, words, stems)]


# ---- R80: clauses, and the negation each word carries ----------------------------------------------------------------
# Connective endings a clause ends after (으며, 으면서 and 으니까 end in 며, 면서 and 니까); never 면 (라면, 냉면 are
# foods). A quotative (…라고, …다고) ends no clause. Plain grammar, no K source.
CONNECTIVES = ("지만", "는데", "은데", "면서", "니까", "고", "며")
QUOTATIVES = ("라고", "다고", "자고", "냐고")
_STOPS = ".?!;\n"
# Negators. A word starting with one of these turns over the word before it (씨 없는, 검사는 불가능합니다, 무증상이
# 아니라); a word ending in one does the same to itself (필요없음, 복용금지).
_NEG_STARTS = ("없", "금지", "금물", "불가", "제외")
_ANI = "니닌닐님닙"  # 아니, 아닌, 아닐, 아님, 아닙…
_HA, _DOE = "하한할함합해했", "되된될됨됩돼됐"
# 말다 as the auxiliary after …지: 마십시오, 마세요, 마시고, 말라고, 말고, 말아야, 맙시다, 말 (것) …
_MAL = re.compile(r"마(?:십시오|십시요|세요|시고|시며|시기|시길|시오|시면|셔야|셔요|라|라고|요)?"
                  r"|말(?:고|라|라고|아|아야|아요|자|기|도록|게)?|맙시다")
# R102: the 지 forms a negating auxiliary follows. 지, 지는 and 지도 take 않, 마/말, 못하 or 아니; 지를, 질 (지를), 진
# (지는) and 지만 take 않, 마/말 or 못하 only. The auxiliary is the guard: no noun is followed by one (검진, 품질), and 지만
# without one is "but" (드시지만 식사는). Plain grammar, no K source.
_JI_MORE = ("지를", "질", "진", "지만")
_JI_FORM = re.compile(r"지(?:는|도|를|만)?|질|진")
_JI_TAIL = re.compile(r"(?:지(?:는|도|를|만)?|질|진)(않|못[하한할함합해했])|지(?:는|도)?(아니)")


def _neg_start(s: str) -> str:
    """The negator `s` starts with: 없, 금지, 금물, 불가, 제외, or 아니 (아니, 아닌, 아닐, 아님, 아닙); else ""."""
    if len(s) >= 2 and s[0] == "아" and s[1] in _ANI:
        return "아니"
    return next((n for n in _NEG_STARTS if s.startswith(n)), "")


def _ji_aux(s: str, more: bool = False) -> str:
    """The negating auxiliary a word after …지 is: 않 (않습니다), 마 (마십시오, 말라고), 못 (못합니다), 아니
    (아니합니다); else "". After 지를, 질, 진 or 지만 (`more`, R102) never 아니."""
    if s.startswith("않"):
        return "않"
    if _MAL.fullmatch(s):
        return "마"
    if s[:1] == "못" and s[1:2] and s[1] in _HA:
        return "못"
    return "아니" if not more and _neg_start(s) == "아니" else ""


def _ji_tail(s: str) -> str:
    """The negator of a tail written together with …지: 지않는, 지마십시오, 지못해요, 지도아니…, and (R102) 지를마십시오,
    질않습니다, 진못합니다, 지만않으면; else ""."""
    m = _JI_TAIL.match(s)
    if m:
        return "않" if m.group(1) == "않" else "아니" if m.group(2) else "못"
    form = _JI_FORM.match(s)
    rest = s[form.end():] if form else ""
    return "마" if rest and _MAL.fullmatch(rest) else ""


def negating(rest: str) -> bool:
    """Whether the rest of a word starts with a negator (없음, 금지, 아니…, 않…, 지않…, 지마…)."""
    return bool(_neg_start(rest) or rest.startswith("않") or _ji_tail(rest))


def _ends_ji(word: str) -> bool:
    return word.endswith(("지", "지는", "지도")) and not word.endswith(("까지", "까지는", "까지도"))


def _ends_ji_more(word: str) -> bool:
    """R102: the word ends in 지를, 질, 진 or 지만 after something (never 까지를, 까질, 까진, 까지만)."""
    return any(word.endswith(e) and len(word) > len(e) for e in _JI_MORE) and \
        not word.endswith(("까지를", "까질", "까진", "까지만"))


def _ji_negator(prev: str, w: str, nxt: str = "") -> str:
    """The negating auxiliary the word `w` is after the word `prev`, `nxt` being the word after it: after 지, 지는 or
    지도, 않…, 마…/말…, 못하… or 아니…; after 지를, 질, 진 or 지만 (R102), 않…, 마…/말… or 못하…; after any of them, 못
    standing before a word that starts with 하 (못 합니다, R102); else ""."""
    if not (_ends_ji(prev) or _ends_ji_more(prev)):
        return ""
    if w == "못":
        return "못" if nxt[:1] and nxt[0] in _HA else ""
    return _ji_aux(w, more=not _ends_ji(prev))


# ---- R86: prohibitions written after the verb, and the avoidance verbs -----------------------------------------------
# (a) A conditional (…면, …면은, …서는: 복용하면, 마셔서는) is turned over by a negated 되다 after it (안 되…, 못 되…, 안되…),
# by 곤란 or by 어렵 (어려워…); 금지 after it is a negator already. (b) The predicate before 필요 없 (받으실 필요가 없습니다).
# (c) An avoidance verb (삼가, 피하, 자제하, 금하, 멀리하) turns over what it governs. 피하 is that verb only with a
# verbal ending; alone or before 지방, 에, 로, 주사 … it is the noun 皮下, and 피해 alone is the verb only before 주…
# (피해 주십시오). Plain grammar, no K source.
_CONDITIONAL = ("면", "면은", "서는")
_HARD = re.compile(r"곤란|어렵|어려[워웠운울우]")
_NEED = ("필요", "필요가", "필요는", "필요도")
_AVOID = re.compile(r"삼[가갑간갈감]|(?:자제|금|멀리)[하해합한할했]|피(?:할|한|합|했|해(?:야|서|요|라|주)"
                    r"|하(?:세|셔|시|신|실|십|라|란|고|는|니|므|며|면|도록|여|였|자|게|려|거나|든|던|다|냐|지(?!방)"
                    r"|기(?:[를는가도만로에]|위해)?$))")
# A list's items: one joined to the next by a particle (견과류와 해조류는), or followed by a word between them.
_JOINED = ("와", "과", "이나", "나")
_JOINERS = ("및", "또는", "혹은")
_LIST_MARKS = ",、/·"


def _after_conditional(raw: list[str], n: int) -> bool:
    """R86 (a): whether the word at n turns a conditional right before it over: 안/못 before 되…, 안되…, 곤란, 어렵."""
    w = raw[n]
    if w in ("안", "못"):
        return n + 1 < len(raw) and raw[n + 1][:1] in _DOE
    return (len(w) >= 2 and w[0] in "안못" and w[1] in _DOE) or bool(_HARD.match(w))


def _avoids(raw: list[str], k: int) -> bool:
    """R86 (c): whether the word at k is an avoidance verb (피해 alone only before 주…: 피해 주십시오)."""
    if raw[k] == "피해":
        return k + 1 < len(raw) and raw[k + 1].startswith(("주", "줘"))
    return bool(_AVOID.match(raw[k]))


def _governed(words: list[Word], text: str, k: int) -> list[int]:
    """R86 (c): what the avoidance verb at k governs. The word right before it carrying 을, 를, 은 or 는: a
    nominalised predicate (드시기를) or a noun (음주를; 격한 운동은: 운동은), and with 것 (드시는 것을) the predicate before
    it too, with 등 (해조류 등은) the item before it; then the other items of the list that noun ends: each word before
    it followed by a comma, a middle dot or a slash (and the word after a middle dot), joined to the next item by 와,
    과, 이나 or 나, or followed by 및, 또는 or 혹은. A word describing an item is no item (씨가 있는 과일: 씨가); the list
    ends at a negator, a sentence mark or a connective ending (CONNECTIVES)."""
    j = k - 1
    head = words[j].text if j >= 0 else ""
    if len(head) < 2 or words[j].negator or not head.endswith(("을", "를", "은", "는")):
        return []
    if head[:-1] == "것":
        return [j, j - 1] if j >= 1 else [j]
    out = [j]
    if head[:-1] == "등" and j >= 1 and not words[j - 1].negator:
        j -= 1
        out.append(j)
    cur = j
    for i in range(j - 1, -1, -1):
        w, sep = words[i].text, text[words[i].end:words[i + 1].start]
        if words[i].negator or w.endswith(CONNECTIVES) or any(ch in sep for ch in _STOPS):
            break
        if w in _JOINERS:
            continue
        if (any(ch in sep for ch in _LIST_MARKS) or words[i + 1].text in _JOINERS
                or (i == cur - 1 and len(w) > 1 and w.endswith(_JOINED))):
            out.append(i)
            if "·" in sep and i + 1 not in out:
                out.append(i + 1)
            cur = i
    return out


# ---- R84: the particles that change what a word says -----------------------------------------------------------------
# Restriction (만, 뿐, 밖에) and boundary (부터, 까지) marks. Plain grammar, no K source.
MARKS = ("만", "뿐", "밖에", "부터", "까지")
# Words 만 belongs to (비만, 미만 …), and the copula a mark can carry (물뿐입니다, 전날까지입니다).
_OWN_MAN = ("비만", "미만", "불만", "충만", "자만", "그만", "이만", "만만")
_MARK_COPULA = ("이지만", "입니다", "이에요", "예요", "이며", "이고", "이다", "인", "임")
# A number 만 counts in: 1만, 1,000만, 3천5백만, 삼만, 오십만, 수십만 (never 1일 or 오이: a digit after a digit).
_NUMERAL = re.compile(r"(?:\d[\d,.]*[십백천]?)+|[수몇]?(?:[일이삼사오육칠팔구]?[십백천])*[일이삼사오육칠팔구]?")


def _a_eo(syllable: str) -> bool:
    """A syllable an -아/-어 ending ends in: 아, 어, 여, or one it is contracted into (가, 해, 셔, 와, 줘, 돼)."""
    n = ord(syllable) - 0xAC00
    return 0 <= n < 11172 and n % 28 == 0 and n // 28 % 21 in (0, 1, 4, 6, 9, 10, 14)


def particle_marks(word: str, nominal: bool = False) -> tuple[str, ...]:
    """R84: the marks (MARKS) the particles at a word's end carry, in written order, read through up to three particles
    and a copula after them (저녁까지만: 까지, 만; 전날부터는: 부터; 물뿐입니다: 뿐). 만 is no mark in a verb ending
    (있지만, 해야만; 까지만 is two marks), where it belongs to the word (비만, 미만, 불만, 충만, 자만, 그만, 이만, 만만)
    or in a number (1만, 삼만, 십만); a word that is only particles has none (뿐, 만, 밖에), unless `nominal`: the
    particles written after a date (11월 20일만), which all count."""
    return read_particles(word, nominal)[0]


def read_particles(word: str, nominal: bool = False) -> tuple[tuple[str, ...], str]:
    """(particle_marks, what is left of the word before the particles and copula read: "" when it is only those)."""
    w = word
    for c in _MARK_COPULA:
        if w.endswith(c) and w[:-len(c)].endswith(MARKS):
            w = w[:-len(c)]
            break
    marks: list[str] = []
    for _ in range(3):
        p = next((p for p in _ALL_PARTICLES if w.endswith(p)), None)
        if p is None or (p == w and not nominal):
            break
        rest = w[:-len(p)]
        if p == "만" and not nominal and ((w.endswith("지만") and not w.endswith("까지만"))
                                         or (w.endswith("야만") and len(w) > 2 and _a_eo(w[-3]))
                                         or w in _OWN_MAN or _NUMERAL.fullmatch(rest)):
            break
        if p in MARKS:
            marks.insert(0, p)
        w = rest
        if not w:
            break
    return tuple(marks), w


@dataclasses.dataclass(frozen=True)
class Word:
    """One word of a clause and the negation it carries (R80.4). `negator` is the negator a word that only negates is
    (없, 아니, 금지, 금물, 불가, 제외, 않, 마, 못, 안); `tail` the negator written at its own end (필요없음: 없), `head`
    the word without that tail; `negated` whether a negator turns it over, `by` the index of the word that turns it
    (a negator, or R86's 곤란, 어렵 or avoidance verb; its own index for a tail; -1 when not negated); `marks` the
    restriction and boundary marks of its head (R84, particle_marks; none on a negator)."""
    text: str
    start: int
    end: int
    head: str
    negator: str = ""
    tail: str = ""
    negated: bool = False
    by: int = -1
    marks: tuple[str, ...] = ()


def read_words(text: str) -> list[Word]:
    """The words of a clause, each with its negation (R80.4). A word is negated when it ends in 지 (지는, 지도; not
    까지) and the next word is 않…, 마…/말… (the auxiliary 말다), 못하… or 아니…; when it ends in 지를, 질, 진 or 지만
    and the next word is 않…, 마…/말… or 못하… (R102; 지만 alone is "but"); when, after any of those, the next words
    are 못 and a word starting with 하 (못 합니다: both are negators, R102); when the word before it is a
    standalone 안 or 못; when the next word starts with 없, 아니, 금지, 금물, 불가 or 제외, or is 말고 (and, through a
    bound noun, the word before 수 or 것: 드실 수 없습니다); or when its own tail is one of those (필요없음, 복용금지,
    드시지마십시오, 드시진않습니다). 안되…/안하… and 못하… on their own are negators that turn nothing over; 못지않… is no
    negation.
    R86: a conditional (…면, …면은, …서는) before 안/못 되…, 안되…, 곤란 or 어렵 is negated (복용하면 안 됩니다), so is
    the predicate before 필요 없 (받으실 필요가 없습니다), and what an avoidance verb that is not turned over itself
    governs (음주를 삼가세요; _governed). Each word carries the marks of its particles (R84, particle_marks)."""
    found = list(_WORD.finditer(text))
    raw = [m.group() for m in found]
    words: list[Word] = []
    turns: list[int] = []  # -1: the word before, 1: the word after, 0: none
    for i, w in enumerate(raw):
        aux = _ji_negator(raw[i - 1] if i else "", w, raw[i + 1] if i + 1 < len(raw) else "")
        negator, turn, tail, head = "", 0, "", w
        if aux:
            negator, turn = aux, -1
        elif i >= 2 and raw[i - 1] == "못" and _ji_negator(raw[i - 2], "못", w):  # R102: the 하 of 드시지 못 합니다
            negator = "못"
        elif w in ("안", "못"):
            negator, turn = w, 1
        elif w == "말고" or _neg_start(w):
            negator, turn = _neg_start(w) or "마", -1
        elif w.startswith("않"):
            negator = "않"
        elif len(w) >= 2 and ((w[0] == "안" and w[1] in _HA + _DOE) or (w[0] == "못" and w[1] in _HA)):
            negator = w[0]
        elif not w.startswith("못지않"):
            for k in range(1, len(w)):
                tail = _neg_start(w[k:]) or _ji_tail(w[k:])
                if tail:
                    head = w[:k]
                    break
        words.append(Word(w, found[i].start(), found[i].end(), head, negator, tail,
                          marks=() if negator else particle_marks(head)))
        turns.append(turn)
    by = [i if w.tail else -1 for i, w in enumerate(words)]

    def mark(j: int, i: int) -> None:
        if 0 <= j < len(words) and not words[j].negator and by[j] < 0:
            by[j] = i

    for i, turn in enumerate(turns):
        if turn:
            mark(i + turn, i)
        if turn == -1 and i >= 2 and not words[i - 1].negator and (
                {"수", "것"} & set(_bare(words[i - 1].text)) or words[i - 1].text in _NEED):  # R86 (b): 필요가 없
            mark(i - 2, i)
        if words[i].tail == "없" and words[i].head in _NEED:  # R86 (b), written together: 받으실 필요없습니다
            mark(i - 1, i)
    for i in range(len(words) - 1):  # R86 (a): 복용하면 안 됩니다, 마셔서는 안 됩니다, 드시면 곤란합니다
        if not words[i].negator and raw[i].endswith(_CONDITIONAL) and _after_conditional(raw, i + 1):
            mark(i, i + 1)
    for k in range(len(words)):  # R86 (c), last: an avoidance verb turned over itself (삼가지 마십시오) governs nothing
        if not words[k].negator and by[k] < 0 and _avoids(raw, k):
            for j in _governed(words, text, k):
                mark(j, k)
    return [dataclasses.replace(w, negated=by[i] >= 0, by=by[i]) for i, w in enumerate(words)]


def clauses(text: str, keep: Iterable[tuple[int, int]] = ()) -> list[list[tuple[int, int]]]:
    """R80.1: the clauses of a text, each as the (start, end) ranges it is made of, in text order. A clause ends at . ?
    ! ; or a line break (not a point between digits: 0.1g), at a parenthesis left unmatched, and after a word ending in
    a connective ending (CONNECTIVES; never after a quotative, QUOTATIVES, nor after 까지만, two particles, nor after
    a 지만 that a negating auxiliary follows, R102: 드시지만 않으면). What a matched pair of parentheses holds is a
    clause of its own, taken out of the clause around it (잡곡(흑미)을 섞은 밥: 잡곡을 섞은 밥 and 흑미). Nothing inside
    a `keep` range (a quoted span) ends a clause or opens a parenthesis; a clause without a letter or digit is left
    out."""
    n = len(text)
    kept = [False] * n
    for a, b in keep:
        for i in range(max(a, 0), min(b, n)):
            kept[i] = True
    pairs: dict[int, int] = {}
    stack: list[int] = []
    stray: set[int] = set()
    for i, ch in enumerate(text):
        if kept[i]:
            continue
        if ch == "(":
            stack.append(i)
        elif ch == ")":
            if stack:
                pairs[stack.pop()] = i
            else:
                stray.add(i)
    stray |= set(stack)
    groups: dict[int, list[int]] = {0: []}  # the positions each pair holds (0: outside every pair), by opening
    open_ = [0]
    closes = {c: o for o, c in pairs.items()}
    for i in range(n):
        if i in pairs:
            open_.append(i + 1)
            groups[i + 1] = []
            continue
        if i in closes:
            open_.pop()
            continue
        groups[open_[-1]].append(i)
    out: list[list[tuple[int, int]]] = []
    for positions in groups.values():
        s = "".join(text[p] for p in positions)
        cut_after: set[int] = set()  # indexes into positions
        drop: set[int] = set()
        for j, p in enumerate(positions):
            if kept[p]:
                continue
            ch = text[p]
            if p in stray or (ch in _STOPS and not (ch == "." and 0 < p < n - 1 and text[p - 1].isdigit()
                                                    and text[p + 1].isdigit())):
                drop.add(j)
        found = list(_WORD.finditer(s))
        for k, m in enumerate(found):
            w, last = m.group(), m.end() - 1
            nxt = [f.group() for f in found[k + 1:k + 3]] + ["", ""]
            if w.endswith("지만") and _ji_negator(w, nxt[0], nxt[1]):  # R102: 드시지만 않으면 is one clause
                continue
            if w.endswith(CONNECTIVES) and not w.endswith(QUOTATIVES + ("까지만",)) and not kept[positions[last]]:
                cut_after.add(last)
        run: list[int] = []
        for j, p in enumerate(positions):
            if j in drop:
                out.append(run)
                run = []
                continue
            run.append(p)
            if j in cut_after:
                out.append(run)
                run = []
        out.append(run)
    ranges = []
    for run in out:
        if not any(text[p].isalnum() for p in run):
            continue
        spans: list[tuple[int, int]] = []
        for p in run:
            if spans and spans[-1][1] == p:
                spans[-1] = (spans[-1][0], p + 1)
            else:
                spans.append((p, p + 1))
        ranges.append(spans)
    return sorted(ranges)
