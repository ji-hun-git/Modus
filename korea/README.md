# 모두스 8046 한국판

검진 결과지를 기기의 암호화된 공간에 보관하고, 문서에 적힌 소견과 다음 계획을 검사 건별로 다시 읽는 로컬 앱이다. 대장검진 카드는 분변잠혈검사, 내시경, 조직검사 순서로 원문을 보여준다. 외부 병리 결과의 선행 검사가 모호하면 두 PDF를 직접 대조해 연결하거나 보류한다.

## 실행

저장소 루트에서 Python 3.12와 Node.js 22를 사용해 아래 명령을 실행한다.

```sh
npm --prefix frontend ci
npm --prefix frontend run build:korea
python -m korea.serve --built --offline --port 8046
```

[8046 한국판](http://127.0.0.1:8046/demo.html)을 열고 **내 공간 만들기 → 자료 보관**에서 시작한다. 기록된 후속 계획을 **내 행동에 저장**하면 다음에 공간을 열었을 때 **오늘**에서 확인할 수 있다. 기본 흐름은 오프라인으로 작동한다. 건강정보 고속도로 수신은 공개 규격에 맞춘 합성 응답을 사용한다. [연동 범위와 시험 준비](MYHEALTHWAY.md)

## 확인한 흐름

390px Edge 터치 환경에서 새 합성 PDF 네 장을 입력하고, 같은 날 내시경 두 건 중 하나에 외부 결과를 연결했다. 브라우저를 닫고 다시 열어 해당 검진과 다음 행동을 확인했다. [모바일 화면](runs/screening-card/mobile.jpg) · [연결 보류 화면](runs/screening-card/mobile-review.jpg) · [실행 기록](runs/screening-card/receipt.json)

```sh
node --test korea/colorectal-case.test.cjs korea/myhealthway.test.cjs
```

브라우저 검증은 Edge와 Playwright를 사용할 수 있는 환경에서 8046 서버를 실행한 뒤 `node korea/check_screening_card.cjs`로 재현한다. 테스트는 독립된 합성 공간을 생성한다. 선택 기능인 로컬 모델·스캔 OCR에는 별도 모델 서버 또는 언어 데이터가 필요하다. PDF 표시 라이브러리의 출처와 라이선스는 [PDF.js 배포 기록](vendor/pdfjs/SOURCE.txt)에 있다.

## 개인 건강 에이전트

병원 기록과 본인 자료를 건강 트리로 묶고, 중요한 변화가 있을 때만 근거 원문을 인용해 말을 거는 Deep Agents 에이전트가 `korea/agent/`에 있다. 진단·치료 권고·위험 점수는 없다. 구성, 데이터 양식, 평가, 한계는 [에이전트 문서](AGENT.md)에 있다.

```sh
.venv-agent/Scripts/python.exe -m pytest korea/agent/tests -q
.venv-agent/Scripts/python.exe -m korea.agent replay --persona korea/fixtures/persona --runner template --fresh
```

`.venv-agent`는 `python -m venv .venv-agent` 후 `pip install -r korea/requirements-agent.txt`로 만든다(POSIX는 `bin/python`).

8046 서버의 대화 상자(내 건강 탭)는 에이전트 패키지가 필요하므로 `.venv-agent`의 파이썬으로 서버를 실행한다. 기본 답변기는 오프라인 템플릿이며, 모델은 `--agent-model openai:<모델>` 또는 `ollama:<이름>`을 줄 때만 쓴다. 사진은 로컬 tesserocr와 언어 데이터가 있을 때만 읽는다.

에이전트 트리는 합성 시연 트리 하나이며, 이 컴퓨터의 모든 작업 공간이 함께 쓰고, 암호화된 작업 공간 기록과는 따로 보관된다. 그래서 `/agent/state`와 `/agent/approve`는 작업 공간 토큰이 있어야 하고(잠그면 401), 대화는 작업 공간마다 따로 이어지며(서버 안에서 대화 아이디 앞에 작업 공간 해시 8자를 붙인다), 대화 기억은 서버 프로세스 메모리에만 있어 재시작하면 잊는다. 승인은 보드의 승인·거절 버튼으로 하고, 이 서버는 항상 시험 모드(dry-run)라 카카오로 실제 전송하지 않는다. 이 변경 전에 쌓인, 작업 공간 접두사가 없는 예전 대화 기록은 어느 작업 공간에도 보이지 않는다. LangSmith 추적은 `--agent-model`과 `--trace`를 함께 줄 때만 켜지며(`LANGCHAIN_TRACING_V2=false`처럼 명시적으로 끈 설정이 있으면 꺼진 채로 둔다), 켜면 `LANGSMITH_HIDE_INPUTS`·`LANGSMITH_HIDE_OUTPUTS`를 `true`로 기본 설정한다(사람이 따로 정한 값은 그대로 둔다).
