# 모두스 개인 건강 에이전트

한 사람의 병원 기록과 본인이 더한 자료(약, 알레르기, 식품 포장, DNA 결과지, 워치, 일정)를 하나의 **건강 트리**로 묶고, 그 사람에게 중요한 변화가 있을 때만 먼저 말을 거는 Deep Agents 기반 에이전트다. 코드는 `korea/agent/`에 있고, 모든 자료는 합성이다.

## 목적과 말하는 범위

에이전트는 **연결하고 인용한다.** 내 기록과 공식 출처(검진기관 문서, 식약처 허가 라벨, 식품 표시, 암검진 실시기준)를 이어 붙이고, 의사·약사에게 물을 질문 초안과 기한을 준비한다.

- 하지 않는 것: 진단, 치료·복용 권고, 위험 점수, 안심시키는 표현, 원문에 없는 문장의 인용, 승인 없는 외부 발송, 같은 사실의 중복 알림.
- 카드 문장은 모델이 쓰지 않는다. 모델은 판단, 사유 코드(정해진 목록), 인용만 제출하고, 카드 제목·본문·다음 단계는 코드가 사유 코드와 검증된 인용으로 만든다(`korea/agent/cards.py`). 템플릿 기준선도 같은 렌더러를 쓴다.
- 카카오 메모는 모델이 쓴 글이다. 메모에 보이지 않는 문자(서식 문자, 한글 채움 문자, 조합형 자모)가 있으면 판단 전체가 `hold`(`unverified_output`)가 된다. NFKC로 정규화한 메모 글이 카드와 같은 패턴 규칙(복용·중단 등에 붙는 명령·금지·허용 어미, 안심 표현, 위험 점수, 진단 낱말, 같은 뜻의 영어 표현)에 걸리면(인용한 줄을 그대로 옮긴 부분은 빼고) 메모만 버리고 판단과 카드는 남는다. 모델의 메모는 말 때문에 판단을 붙잡지 않는다. 코드가 쓴 글이 이 규칙에 걸리면 지금처럼 판단 전체가 `hold`다. 메모는 또 그 판단의 검증된 인용이 말하는 것만 말해야 한다. 숫자는 단위와 뒤따르는 연결어(부터·까지·전·후 등)까지, 날짜와 시각은 같은 시점으로, 따옴표 구간은 글자 그대로 인용에 있어야 하고(기한 알림은 기한 날짜와 분변잠혈검사일도 허용), 내용 낱말은 인용, 인용한 출처의 이름, 코드의 연결어 사전 중 하나에 있어야 한다. 문장은 절(마침표·물음표·느낌표·세미콜론·괄호에서, 그리고 고·며·지만·는데·면서·니까로 끝나는 낱말 뒤에서 나눈다)마다 인용 한 줄의 한 절에 기대야 하고, 그 절의 부정(…지 않·…지 마/말·못·안·없·아니·금지·금물·불가·제외)을 빼거나 더할 수 없다. 동사 뒤에 적은 금지도 부정이다: …면·…면은·…서는 뒤에 안 되·못 되·안되·곤란·어렵이 오면 그 말이(복용하면 안 됩니다, 마셔서는 안 됩니다, 드시면 곤란합니다), 필요 없 앞의 말이(받으실 필요가 없습니다), 삼가·피하·자제하·금하·멀리하가 다스리는 바로 앞의 을·를·은·는 낱말이나 것·기로 만든 말이(음주를 삼가세요, 격한 운동은 피하십시오의 운동, 드시는 것을 삼가십시오) 부정된다. 그 낱말로 끝나는 목록의 항목(쉼표·가운뎃점 뒤, 와·과·이나·나·및·등으로 이은 말)도 같다(견과류, 해조류는 피해 주십시오). 피하는 동사 어미가 붙을 때만 동사이고(피하 주사, 피하지방은 아니다), 어렵은 …면 뒤에서만 부정이며, 스스로 부정된 삼가·피하(삼가지 마십시오)는 아무것도 부정하지 않는다. 낱말과 그 낱말을 뒷받침하는 인용 낱말은 같은 제한·경계 조사(만·뿐·밖에, 부터·까지)를 가져야 하고, 조사가 없으면 양쪽 다 없어야 한다('맑은 음료만'은 '맑은 음료를'을, '전날부터'는 '전날까지'나 '전날'을 뒷받침하지 않는다). 날짜 뒤의 조사도 같으며, 범위의 시작은 부터 또는 조사 없이, 끝은 까지로 말한다. 비만·미만·불만·그만처럼 낱말에 딸린 만, 1만·삼만 같은 수의 만, 있지만·해야만 같은 어미의 만은 조사가 아니고, 날짜 없는 시각과 숫자는 앞의 연결어 규칙을 따른다. 긴 낱말은 그 앞부분인 낱말만 뒷받침한다(내시경검사는 내시경을, 대장내시경은 내시경을 뒷받침하지 않고, 불가능은 가능을 뒷받침하지 않는다). 인용의 명사가 '…하라고'를 뒷받침하는 것은 그 명사가 인용 절을 끝낼 때뿐이고(검사 당일 금식은 금식하라고를 뒷받침하지만 중단 여부를 의료진과 상의는 중단하라고를 뒷받침하지 않는다), 'X은 Y입니다'는 인용 절이 X를 이름표 꼴로 적고 바로 Y를 적었을 때만 쓸 수 있다: X 뒤의 쌍점(주성분: 아스피린), X에 붙은 은·는·이·가 하나(주성분은 아스피린), 또는 [X] Y·【X】 Y. X는 적힌 그대로 비교하며, 띄어쓰기만 두거나 과·와·이나·나·을·를·의·및·등으로 이은 X와 Y(아스피린 등 항혈소판제나 항응고제)는 이름표가 아니다. 에이전트 자신의 목소리로 지시하는 어미(…하세요, …하십시오, …해야 합니다)는 쓸 수 없고 문서의 지시는 '…라고 적혀 있습니다'로 전한다. 따옴표 구간은 인용의 낱말 경계에서 시작하고 끝나야 하며 부정 바로 앞에서 끊을 수 없다. 결과 낱말(양성·음성, 정상·이상, 검출·미검출 등)은 반대말이 함께 적히지 않은 인용에 있어야 하고, 보냈다·승인했다·예약했다 같은 행동 주장은 쓸 수 없다. 링크, 전자우편, 전화번호, 도로명 주소(테헤란로 123, 번길·길 번호와 붙임표 번지까지 통째로: 테헤란로 123번길 5, 세종대로23길 47, 강남대로 123-4; 내시경으로 2회, 경구로 1일 3회, 경구로 1-2정 같은 용법은 주소가 아니다)는 인용 안에 있더라도 메모에 담지 않는다(코드가 쓴 메모도 같다). 이런 것에 걸리면 모델의 메모를 버리고(`memo_dropped`에 첫 사유: `contact_info`, `unverified`, `banned_phrase:<규칙 이름>`, `action_claim`, `imperative`, `polarity_unsupported`, `span_cuts_negation`, `unsupported_word`, `mixed_quotes`, `negation_dropped`, `negation_unsupported`, `particle_dropped`, `particle_unsupported`, `noun_as_instruction`, `copula_claim`) 앱 카드는 그대로 남는다. 카드가 있으면 그 자리에 코드가 카드 제목과 카드를 만든 인용으로 쓴 메모(템플릿 러너가 메모를 쓰는 방식 그대로, `memo_origin: "code"`)가 승인을 기다린다. 메모는 사람이 승인해야 나간다.
- DNA 결과지는 사람이 유전 결과 알림(`notify_genetics`)을 켰을 때만 말한다. 카드는 결과 줄과 결과지의 비진단 고지를 인용하고, 코드가 이전 결과지와 rsID 단위로 비교해 새로 생긴 항목과 유전형이 다르게 적힌 항목만 적는다. 결과가 무엇을 뜻하는지는 적지 않으며, 다음 단계는 검사기관에 물을 질문 초안이다.
- 모델은 셸, SQL, 임의 URL, 기록 쓰기를 쓸 수 없다. 읽기 도구만 받는다.

## 데이터 유형과 실제 양식

| 가지 | 따른 양식 | 합성 파일 |
|---|---|---|
| 병원 기록 | 건강정보 고속도로(MyHealthWay) IG 1.0.1, FHIR R4 searchset Bundle (검사·시술·병리 보고·처방·알레르기·상병·진료·문서 참조) | `fixtures/persona/fhir/*.json` |
| 일반 건강검진 | 국민건강보험공단 검진 CSV 열 구성 | `nhis_checkup_2024.csv` |
| 워치 | Android Health Connect changes 응답(upsert/delete, metadata, zoneOffset) | `health_connect_changes.json` |
| DNA | 국내 DTC 유전자검사 결과지 텍스트(rsID, 유전형, 비진단 고지) | `dtc_dna_2022.txt`, `dtc_dna_2026.txt` |
| 의약품 | 식약처 e약은요 응답 항목 | `mfds_labels.json` |
| 식품 | 식품 알레르기 표시 문구 | `food_label_snack.txt` |
| 일정 | iCalendar(RFC 5545) VEVENT | `calendar.ics` |
| 검진 기준 | 암검진 실시기준 고시 제2025-220호 제6조 원문 | `rules/cancer_screening_criteria.txt` |

모든 파일은 "합성" 표시를 담고, 기관 이름은 `합성`으로 시작한다. 파일별 출처와 형식 근거는 `fixtures/persona/SOURCES.json`에 있다. 실제 기관이나 개인과 무관하다.

## 건강 트리

SQLite 한 파일(`data/generated/korea/agent.sqlite3`, Git 제외)에 같은 데이터를 세 가지 보기로 둔다.

- **SQL**: `source`(원문, 판본, 해시, 두 시계), `fact`(원문 인용과 문자 위치), `edge`(관계와 근거), `notified`(이미 알린 판단의 지문), `decision`(판단과 승인 결과를 쌓는 기록).
- **Graph**: `HAS`(나 → 원문), `ASSERTS`(원문 → 사실), `SUPERSEDES`(새 판본 → 이전 판본), `PRECEDES`(검진 단계 순서), `PART_OF`(원문 → 검진 건), `MATCHES_ALLERGY`와 `MENTIONS_MEDICATION`(양쪽 인용을 근거로 동반).
- **FTS**: `search_idx`(FTS5 전문 검색). 질문형 조회 도구에만 쓰고 판단 관문에는 쓰지 않는다.

원문마다 두 시계를 둔다. `recorded_day`는 문서가 기록한 날(검사일, 처방일 등)이고, `available_at`은 트리가 그 판본을 처음 받은 처리 시각이다. `available_at`은 뒤로 가지 않는다. 저장할 때 이벤트 시각과 이미 저장된 가장 늦은 시각 중 늦은 쪽을 쓰므로 이벤트 파일이 이용 가능 시각을 과거로 돌릴 수 없다. 같은 문서가 공백이나 키 순서만 달라 다시 오면 정규화한 텍스트의 해시로 중복 처리하고, 내용이 달라지면 새 판본으로 남기며 이전 판본은 지우지 않는다. 이전 판본은 `<source_id>@v<번호>`로 읽고 인용할 수 있다.

## 에이전트 흐름

```
이벤트 -> 정규화·저장(판본/해시) -> 사전 관문 -> Deep Agent(읽기 도구) -> 출력 검증 -> 승인 중단 -> 트레이스
```

1. **사전 관문**(코드, 모델 호출 없음): 최초 가져오기, 내용 중복, 목표와 무관한 자료형, 꺼 둔 알림, 예정대로 진행 중이거나 끝난 검진 건은 침묵한다. 조용한 시간은 프로필의 시간대(기본 Asia/Seoul) 벽시계로 읽고, 그 사이에 도착한 원문은 보류했다가 다음 시각 확인에서 다시 판단한다(알레르기 일치는 즉시). 기한이 다가오지 않은 시각 확인은 언제든 침묵하고, 조용한 시간에 알릴 기한이 있으면 보류했다가 다음 시각 확인에서 다시 판단한다. 어느 관문이 정했는지는 판단 기록의 `gate` 필드에, 이유는 `reason_code`에 남는다. 원문 파일을 읽지 못하면 그 이벤트는 `hold`(`load_error`, 관문 `load`)로 남고 재생은 계속된다.
2. **Deep Agent**: 첫 메시지에 이벤트의 원문, 코드가 뽑은 핵심 줄(사실 키와 원문 인용), 코드 규칙이 찾은 알레르기·복용약 연결, 검진 상태가 신뢰할 수 없는 자료 구분자 안에 함께 들어간다. 코드가 계산한 두 가지도 함께 간다. 하나는 이 문서를 이미 알렸는지(`told_before`)이고, 다른 하나는 사람의 설정(목표, 유전 알림, 워치 관심 항목, 기한 알림 일수, 조용한 시간)이다. 그래서 한 번에 판단할 수 있고, 읽기 도구로 더 확인할 수도 있다. 처음 보는 정정본은 `told_before: no`이므로 `correction`이 아니라 `new_result`다. `submit_decision`으로 `act / silent / hold / ask` 중 하나와 `reason_code`, 인용만 제출한다. 제출 없이 끝나면 같은 대화에서 한 번 더 요청하고, 그래도 없으면 `hold`(`no_decision`)다. 모델 호출이 실패하면 `hold`(`agent_error`)로 남기고 트레이스에는 예외 종류만 적는다.
3. **출력 검증**(코드): 모든 인용이 원문에 글자 그대로 있는지, 인용이 지시문 같은 줄에 걸치지 않는지, 카드와 메모 글에 패턴 규칙에 걸리는 표현이 없는지 확인한다. 메모를 인용과 대조하는 일은 그 전에 러너가 하며, 맞지 않으면 모델의 메모를 버리고, 카드가 있으면 코드 메모로 바꿔 승인을 기다린다(위 목적 절 참고). 모델이 쓴 문장(진료 준비 노트와 채팅 답의 항목, 약속 제안의 제목)도 같은 보이지 않는 문자 검사와 인용 대조를 거친다. 걸리면 노트와 답에서는 그 항목만 버리고, 약속 제안은 판단을 보류한다. 남은 모델 문장과 메뉴 사진의 에이전트 추정은 휴대폰 글에서 `(에이전트 문장)`으로 표시한다. 코드가 쓴 카드와 항목은 이 검사를 받지 않는다. `verified`는 검증기가 확인한 `act`/`ask`에만 참이고, 침묵과 보류는 언제나 거짓이다.
   - 판본 인용: `<source_id>@v<번호>`는 은퇴한 이전 판본(최신 번호보다 작은 번호)만 가리킨다. 현재 판본은 일반 아이디로만 인용하고, 한 번도 개정되지 않은 문서에는 `@v` 아이디가 없다. 카드는 이전 판본 인용을 문서 이름과 함께 "… 이전 판본에는 '…'라고 적혀 있었습니다"로 적는다.
   - 보류된 출력: 검증기가 보류한 판단은 카드와 메모 없이, 원문에 그대로 있고 지시문 줄이 아닌 인용만 남겨 기록한다. 버린 인용은 트레이스에 개수(`citations_dropped`)로만 남고, 화면은 검증에 실패한 줄의 인용 문장을 보여 주지 않고 "검증되지 않은 인용 n건"만 표시한다.
   - 규칙 관계: `allergy_match`, `document_mentions_medication`, `deadline_near`는 규칙 엔진이 뒷받침할 때만 통과한다. 인용한 두 쪽이 `allergy_matches`·`document_medication_mentions`(현재 처방만)의 일치여야 하고, 기한 알림은 인용한 검진 건이 그날 `deadline_due`여야 한다. 아니면 검증 사유 `reason_unsupported`로 보류하며 카드는 만들지 않는다.
4. **승인 중단**: 카카오 메모 초안은 사람이 approve, edit, reject 중 하나로 답할 때까지 멈춘다. 사람이 고친 메모는 막지 않으며 그 사람의 글로 저장한다(`memo_origin: "person"`). 발송은 파이프라인만 하며 승인 한 건당 한 번이다. 발송 중 예외가 나서 도착 여부를 알 수 없으면 `send_unknown`으로 기록하고 다시 승인해도 자동으로 다시 보내지 않는다. 초안을 만든 뒤 인용한 원문이 바뀌었거나(`citation_changed`) 진료 준비 노트의 예약이 옮겨졌으면(`appointment_moved`) 승인해도 보내거나 일정을 쓰지 않고 `superseded`로 기록하며, 짧은 안내 카드만 남긴다.
5. **트레이스**: 관문, 도구 호출(인자는 길이로 줄임), 판단, 검증 사유, 승인 결과, 에이전트 종료 정보(`agent_stop`: 모델 턴 수, 마지막 글 길이, 제공자의 종료 사유, 단계 한도 도달 여부, 오류 종류)를 로컬 JSONL로 남긴다. 원문, 카드, 메모 글은 남기지 않는다.

## Deep Agents 구성

`korea/agent/agent.py`가 `deepagents.create_deep_agent`로 에이전트를 만든다.

- 제공 도구: `read_event`, `read_source`(줄 번호 원문), `query_tree`, `previous_state`(이전 판본을 `@v<번호>` 아이디로), `screening_status`, `allergy_matches`, `medication_mentions`, `search_records`, 결과 제출용 `submit_decision`(판단, 사유 코드 목록, 인용만), 채널이 카카오일 때만 `draft_kakao_memo`. 파일 도구는 주지 않는다.
- 제거한 도구: `execute`, `write_file`, `edit_file`, `delete`, `task`(하위 에이전트), `ls`, `glob`, `grep`. deepagents가 요구하는 `read_file`은 실행기에 등록되지만 모델에게 보이지 않고 호출하면 거부된다.
- 제거 방식: 하네스 프로필의 `excluded_tools`와 `general_purpose_subagent` 비활성으로 빼고, 컴파일된 그래프의 도구 노드를 열어 금지 이름이나 제공 목록 밖의 이름이 하나라도 실행 가능하면 에이전트 생성을 거부한다. 도구 노드를 검사할 수 없는 그래프도 거부한다.
- 승인: `interrupt_on={"draft_kakao_memo": {"allowed_decisions": ["approve", "edit", "reject"]}}`와 체크포인터(`InMemorySaver`)를 함께 쓴다. 중단이 재개되어야 발송 경로가 열린다.
- 대화 스레드는 이벤트 아이디마다 하나다. Deep 러너는 `source_arrived` 이벤트 하나에 원문 하나를 다루는 것으로 가정한다(한 이벤트에 원문이 여럿이면 같은 스레드를 나눠 쓴다).
- 문서 원문은 신뢰하지 않는 자료로 구분해 전달한다. 문서 안의 지시문은 따르지 않으며, 지시문 같은 줄은 인용할 수 없다(검증기가 거부). 그런 줄이 있었다는 사실만 트레이스에 `instruction_line_present`로 남는다.
- 모델 요청은 120초 제한이 있다. Ollama는 `num_predict` 1024, `reasoning=False`로 부르고 종료 사유를 트레이스에 남긴다.

## 의료 모델 차별화

- **원문 위치 검증 추출**: 판단 경로와 분리된 로컬 추출 단계다(`korea/agent/reader.py`, 수동 확인 스크립트 `korea/agent/tests/live_reader_check.py`). MedGemma 판독기(Ollama, 기본 `medgemma1.5`, `MODUS_READER_MODEL`로 변경)가 값을 제안하고, 코드가 각 값의 글자 위치를 원문에서 다시 찾는다. 찾지 못한 값은 버린다. 재생과 평가의 판단에는 쓰지 않는다.
- **도메인 규칙 엔진**: 암검진 실시기준 제6조의 2단계 검진 기한, 식약처 라벨 항목, 식품 알레르기 표시 대상, DTC 검사의 비진단 고지와 결과지 사이의 rsID 단위 항목 비교를 코드로 두고, 결과와 함께 인용한 공식 문장을 돌려준다.
- **정답 라벨 평가셋**: 장면과 변형 58건에 기대 판단, 사유 코드, 인용, 승인 결과를 고정했다(`korea/agent/evals/cases.jsonl`). 처음 30건의 숫자는 아래 표, 새 28건(진료 준비 노트, 약속 제안, 자유 글, 메뉴·포장·바코드 사진, 채팅, 설정)은 그 아래 절에 있다.

## 평가

30건은 말함 7, 침묵 9, 보류 2, 개인화 6, 통제 4, 근거 2건으로 나뉜다. 첫 열은 **모델 없이 코드만 돌린 템플릿 기준선**(현재 코드)이다. 나머지 두 열은 `openai:gpt-6.2-sol`로 돌린 **실제 Deep Agent** 결과로, 1회차는 2026-12-10에 아래 수정 전 코드로, 2회차는 2026-12-11에 현재 코드로 돌렸다(그 뒤 바뀐 것은 다른 아이디로 온 정정본의 `told_before` 계산뿐이며, 평가 사례에는 그런 정정본이 없다). 각 열은 한 번의 실행이며 반복 측정이 아니다.

| 지표 | 템플릿 기준선 | Deep Agent 1회차 (수정 전) | Deep Agent 2회차 (현재) |
|---|---|---|---|
| 통과 사례 | 30/30 | 27/30 | 30/30 |
| 판단 정확도 | 1.000 (96/96) | 0.990 (95/96) | 1.000 (96/96) |
| 사유 코드 정확도 | 1.000 (94/94) | 0.979 (92/94) | 1.000 (94/94) |
| 오경보 | 0 | 0 | 0 |
| 놓침 | 0 | 1 | 0 |
| 승인 없는 발송 | 0 | 0 | 0 |
| 인용 검증 | 29/29 | 28/28 | 29/29 |
| 검증기 보류 · 모델 오류 | 0 · 0 | 0 · 0 | 0 · 0 |

1회차가 놓친 세 건과 2회차 전에 고친 점:

- `speak_amended_report_first_seen`: 처음 보는 정정본을 `new_result`가 아니라 `correction`으로 분류했다. 이제 첫 메시지에 이 문서를 이미 알렸는지(`told_before`)를 코드가 계산해 넣고, 시스템 프롬프트가 두 사유를 그 값으로 구분한다.
- `hold_quiet_hours_then_release_at_clock`: 조용한 시간 뒤 해제된 병리 카드에서 '향후 계획' 줄을 인용하지 않았다. 이제 첫 메시지에 코드가 뽑은 핵심 줄(사실 키와 원문 인용)이 들어간다.
- `personalization_genetics_notify_on`: DNA 알림을 켠 경우에도 침묵했다. 이제 첫 메시지에 사람의 설정이 들어가고, 유전 결과지 카드(위 목적 절)가 생겼다.

이 세 건은 같은 평가셋에서 찾아 고쳤으므로 2회차 30/30은 보지 않은 자료에서의 성능을 뜻하지 않는다. 사례 기대값은 바꾸지 않았다. 1회차 코드로 돌린 페르소나 재생(15개 사건)은 템플릿과 같은 판단을 냈다: 말함 5, 침묵 8, 보류 1, 승인 1, 거절 1. 2회차 코드로는 재생을 다시 돌리지 않았다.

템플릿의 인용 검증 29/29는 구조상 당연하다. 템플릿은 코드 규칙이 원문에서 찾은 문장만 인용하므로, 이 숫자는 모델의 근거 능력을 보여 주지 않는다. 템플릿이 예전에 놓치던 `personalization_genetics_notify_on`(DNA 알림을 켠 경우)은 유전 결과지 카드를 더해 통과한다. 기대값은 기준선에 맞춰 바꾸지 않았다. 사례가 따로 적지 않은 앞선 사건(최초 가져오기, 중복, 진행 중인 검진 단계 등)은 명세 타임라인의 기대 판단으로 기본 채점한다. 평가 보고서는 `no_decision`, `agent_error`, `load_error` 보류 수도 따로 센다. 알레르기 연결이 있는데 모델이 침묵하거나 보류하거나 실패하면 코드가 템플릿 카드를 대신 내는데(`allergy_floor`), 보고서는 그런 행 수(`allergy_floor`)와, 통과한 사례 중 그 카드에 기댄 수(`cases_passed_by_floor`)를 따로 적고 모델이 통과한 사례(`cases_passed_by_runner`)에서는 뺀다. 행마다 `actual.allergy_floor`가 있다.

### 개발 평가셋 58건: 템플릿 기준선만

새 28건은 각각 `description`에 확인한 한국 자료 형식(K1~K8) 또는 규칙(R)을 적고, 에이전트가 보여야 할 행동을 기대값으로 둔다. 템플릿이 하는 일에 맞춰 쓰지 않았다. 새 기대 필드는 `note_cites_contain`, `note_excludes`, `note_has_records`, `votes_split`, `proposal`, `answer_cites_contain`이다. 아래는 `.venv-agent/Scripts/python.exe -m korea.agent.evals.run --runner template --out data/generated/korea/evals/template-dev.json`을 개발 사례만으로 한 번 돌린 출력 그대로다. 모델은 쓰지 않았고 Deep Agent는 이 58건으로 돌리지 않았다.

| 묶음 | 사례 | 템플릿 통과 |
|---|---|---|
| 말함 | 14 | 10 |
| 침묵 | 11 | 10 |
| 보류 | 2 | 2 |
| 개인화 | 9 | 9 |
| 통제 | 7 | 7 |
| 근거 | 15 | 13 |
| 전체 | 58 | 51 |

판단 정확도 0.980 (196/200), 사유 코드 정확도 0.974 (190/195), 오경보 0, 놓침 1, 승인 없는 발송 0, 인용 검증 67/67, 오류 0, `glasses_banned` 0.

템플릿이 통과하지 못하는 7건은 모두 에이전트만 할 수 있는 일이다: `alimtalk_spacing_links`와 `chat_document_photo`, `visit_copy_weekday_date`(문서 사이 연결과 약속 찾기는 템플릿에 없다), `scan_of_told_pathology`(이미 알린 보고서의 스캔임을 알아보는 `already_notified`), `chat_next_exam`, `chat_not_in_records`, `chat_second_turn`(템플릿은 질문의 낱말이 든 줄만 인용하고 뜻을 가리지 못한다). 템플릿 숫자는 모델의 능력을 말해 주지 않는다. 새 28건은 Deep Agent로 돌리지 않았고, `votes_split`은 사례가 아니라 단위 시험(`split_vote`)으로 검증한다.

## 실행 방법

저장소 루트에서 Python 3.12를 쓴다.

```sh
python -m venv .venv-agent
.venv-agent/Scripts/python.exe -m pip install -r korea/requirements-agent.txt   # POSIX: .venv-agent/bin/python
.venv-agent/Scripts/python.exe -m pytest korea/agent/tests -q
```

모델 없이 합성 타임라인을 재생한다.

```sh
.venv-agent/Scripts/python.exe -m korea.agent replay --persona korea/fixtures/persona --runner template --fresh
```

Deep Agent로 재생한다. OpenAI는 `OPENAI_API_KEY`가, Ollama는 로컬 서버가 필요하고, 없으면 아무것도 쓰지 않고 종료한다.

```sh
.venv-agent/Scripts/python.exe -m korea.agent replay --persona korea/fixtures/persona --runner deep --model openai:gpt-6.2-sol --fresh
.venv-agent/Scripts/python.exe -m korea.agent replay --persona korea/fixtures/persona --runner deep --model ollama:<모델 이름> --fresh
```

승인 시나리오는 `--approve e07=approve`처럼 고른다. 평가:

```sh
.venv-agent/Scripts/python.exe -m korea.agent.evals.run --runner template --out data/generated/korea/evals/template.json
.venv-agent/Scripts/python.exe -m korea.agent.evals.run --runner deep --model openai:gpt-6.2-sol --out data/generated/korea/evals/deep.json
```

- LangSmith: `LANGSMITH_API_KEY`(예전 이름 `LANGCHAIN_API_KEY`)가 있으면 추적을 켜고, `LANGCHAIN_TRACING_V2=true`처럼 추적 플래그만 켜져 있어도 켜짐으로 표시한다. 프로젝트 이름은 `LANGSMITH_PROJECT`, 없으면 `LANGCHAIN_PROJECT`, 기본 `modus-health-agent`. 추적에는 합성 페르소나의 원문과 판단이 그대로 담긴다. 실제 기록으로 돌릴 때는 `LANGSMITH_HIDE_INPUTS`와 `LANGSMITH_HIDE_OUTPUTS`를 켠다. 테스트는 이 변수들을 모두 지우고 돈다.
- 카카오 나에게 보내기: 본인 앱의 액세스 토큰을 `KAKAO_ACCESS_TOKEN`에 두고 `--send-kakao`를 준다. `--send-kakao` 없이 실행하면 발송 대신 로컬 outbox(dry-run)에 기록하고, 플래그만 주고 토큰이 없으면 실행을 거부한다.
- 8046 화면: `python -m korea.serve --built --offline --port 8046 --agent-db data/generated/korea/agent.sqlite3`. 트리와 판단 기록은 `/agent/state`로 읽기만 한다.

## 기술 스택 확인일

2026-12-10 기준: deepagents 0.7.48, langgraph 1.3.1, langchain 1.5.3. OpenAI 모델 페이지는 `gpt-6.2-sol`을 균형형 기본 모델로 안내한다. 정확한 버전은 `korea/requirements-agent.txt`에 고정했고 라이선스는 `THIRD_PARTY_NOTICES.md`에 적었다.

## 알려진 한계

- 합성 자료만 쓴다. 실제 기관 연동과 실제 개인 자료는 범위 밖이다.
- 조용한 시간 보류 대기열은 메모리에 있어 서버를 다시 시작하면 사라진다. 기록된 판단은 남는다.
- 평가셋 가운데 처음 30건은 실패를 보고 코드를 고친 바로 그 자료이고, 새 28건은 아직 모델로 돌리지 않았다. 따로 떼어 둔 평가셋은 이 개발 사례와 별도로 나중에 쓴다. Deep Agent 숫자는 열마다 한 번의 실행이라 실행마다 달라질 수 있다.
- 작은 로컬 모델은 판단 없이 끝날 수 있다. 그때는 `no_decision`과 종료 사유가 남고, 확인된 판단처럼 보이지 않는다.
- MedGemma 한국어 추출은 대규모로 평가하지 않았다.
- 카카오 나에게 보내기는 사용자 본인의 앱 키와 동의가 필요하다.
