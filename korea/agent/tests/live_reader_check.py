"""Manual check against a local Ollama model. Not collected by pytest.

Run: .venv-agent/Scripts/python.exe -m korea.agent.tests.live_reader_check
"""
from korea.agent.reader import default_reader_model, extract

TEXT = (
    "합성병원 병리 검사 보고서 (합성 문서, 실제 환자 아님)\n"
    "검체: 대장 용종 절제 조직\n"
    "병리 결론: 관상 선종, 저등급 이형성\n"
    "추적 계획: 3년 후 대장내시경\n"
)
FIELDS = {"path.conclusion": "병리 결론에 인쇄된 문장", "path.plan": "추적 계획에 인쇄된 문장",
          "path.margin": "절제 경계 소견"}


def main() -> None:
    model = default_reader_model()
    facts = extract(TEXT, FIELDS, model)
    for f in facts:
        print(f.key, f.kind, repr(f.value), (f.quote.start, f.quote.end))
    print(f"kept {len(facts)} of {len(FIELDS)}; dropped {len(FIELDS) - len(facts)} (null or not printed)")


if __name__ == "__main__":
    main()
