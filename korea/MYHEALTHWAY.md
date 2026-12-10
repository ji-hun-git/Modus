# 모두스 한국판 건강정보 고속도로 테스트 준비

2026년 12월 6일 확인. 8046의 **내 건강 → 합성 응답 받아보기**에서 발급 PDF와 합성 의료정보를 함께 보관할 수 있다. 이미 대장검진 카드가 있으면 카드 아래 **건강정보 고속도로 합성 수신**을 누른다. 연결 주체는 이 기기의 테스트 수신기다. 기관 승인, 본인인증, 동의, 운영기관 자료 조회는 후속 단계다.

## 신청 전에 준비할 것

| 시점 | 내가 준비할 내용 | 확인한 근거 |
|---|---|---|
| 자격 확인 | 신청 주체와 지정 여부를 확인한다. 테스트베드는 특수전문기관 지정 이후 이용 가능하다고 안내한다. 지정 여부가 불분명하면 한국보건산업진흥원에 문의하고, 협력기관을 통한 신청은 그 기관이 담당할 역할과 권한부터 확인한다. | [공식 테스트베드 이용방법](https://tb.myhealthway.go.kr/portal/index?page=MediMyData%2FTestbedManual) |
| 계정과 이용신청 | 자격을 확인한 기관이 활용기관으로 가입하고 이용신청서를 작성한다. 신청 화면의 실제 요구 항목과 첨부물을 기관 담당자가 확인한다. | [활용서비스 이용신청](https://www.myhealthway.go.kr/portal/index?page=Organization%2FPortal%2FPortalFunction%2FOrFunctionServiceUse) |
| 모두스 설명 준비 | 서비스 목적, 개발·정보보호 담당자, 필요한 제공기관과 데이터 항목, 동의·철회, 보관·삭제 방법을 한 장에 적는다. 아래 설명을 출발점으로 쓸 수 있다. 이 줄은 내부 준비 제안이다. | [인증·동의·의료데이터 API 구분](https://www.myhealthway.go.kr/portal/index?page=Organization%2FPortal%2FMediMyData%2FMydataApi) |
| 승인 뒤 테스트 | 지정한 테스터로 테스트 케이스를 수행하고 로그를 확인한다. 기관이 받은 명세로 인증 방식, 대상자 식별, 제공기관별 식별자 체계, 검색·페이지 처리, 동의 철회 시 처리를 확인한다. | [테스트·적합성 검사 절차](https://tb.myhealthway.go.kr/portal/index?page=MediMyData%2FTestbedManual) |
| 운영 전환 | 테스트 결과서를 제출해 적합성 검사를 받는다. 운영 신청에는 공식 안내에 따라 테스트 결과서와 보안 취약점 점검 결과서를 준비한다. | [운영 신청 및 첨부 안내](https://www.myhealthway.go.kr/portal/index?page=Organization%2FPortal%2FPortalFunction%2FOrFunctionServiceUse) |

**신청 설명 초안**

모두스는 이용자가 동의한 대장검진 정보를 기존 결과지와 함께 볼 수 있도록 돕는다. 분변잠혈검사 결과, 내시경 시행 기록, 병리 원문을 보관하고 각 정보의 발급기관과 시점을 보여준다. 검사 식별자와 원문이 일치하면 한 기록에서 두 출처를 열 수 있다. 근거가 모자라면 이용자가 원문을 대조하고 연결을 보류하거나 채택할 수 있다.

## 합성 수신기의 범위

공개된 **MyHealthWay IG 1.0.1 Trial-Implementation, FHIR R4 4.0.1**의 리소스를 사용한다. 개발용 검색 응답은 FHIR `Bundle.type=searchset`으로 묶었다. 제공기관 전용 게이트웨이의 인증·암호화 봉투와 승인 뒤 제공될 테스트 URL은 아직 확인 대상이다. [한국보건의료정보원 구현가이드](https://www.hins.or.kr/fhir/MyHealthWay/index.html) · [공식 프로파일별 예제](https://www.hins.or.kr/fhir/MyHealthWay/examples.html)

| 로컬 응답 | 보관하는 근거 | 시험 범위 |
|---|---|---|
| [Observation](fixtures/myhealthway/Observation.json) | 분변잠혈검사 식별자, 검사일, 발행 시각, 정성 결과 문구 | 최종 결과, D0319, `valueString` |
| [Procedure](fixtures/myhealthway/Procedure.json) | 시술 식별자, 시행일, 기관이 적은 `note.text` | 완료된 결장경검사, E7660 |
| [DiagnosticReport](fixtures/myhealthway/DiagnosticReport.json) | 병리 접수번호, 검사 유효일, 발행 시각, 검체 채취일, `conclusion` | 최종 외부 판독, C1561, 응답 내부의 검체 참조 |

브라우저는 사용자가 수신 버튼을 누르면 같은 8046 서버의 고정 경로 세 개를 조회한다. 세 응답 모두 검토 화면까지 도착해야 저장할 수 있다. 외부 참조 URL은 열지 않는다. 파일과 수신 리소스는 기존 암호화 보관 공간에 남으며 PDF를 다시 렌더링하거나 덮어쓰지 않는다. 지원하지 않는 프로파일, 다른 대상자, 정정·취소 상태, 불완전한 검색 페이지는 이번 수신 범위에서 보류한다. 지원 범위와 실제 기관별 제공 항목은 별도로 확인해야 한다. [플랫폼 제공 데이터 종류](https://www.myhealthway.go.kr/portal/index?page=Individual%2FPortal%2FMediMyData%2FMydataType)

두 가지 판단이 있다.

1. **같은 발급 기록인가?** 같은 기관·번호·해당 결과 및 날짜가 한 PDF에서 일치하면 그 PDF에 수신 원문을 추가한다. 검진번호가 없는 자료나 후보가 여러 개인 경우 기본 선택은 보류다. 원문 값이 충돌하면 같은 기록으로 합치는 선택을 제공하지 않는다. 이미 받은 리소스의 내용이 바뀌면 이전 판본을 보존한다.
2. **다른 기록이 같은 검사 건에 속하는가?** 별도로 발행된 병리 결과는 하나의 기록이다. 앞선 내시경을 특정할 수 없으면 대조 화면에서 사용자가 고른다. 같은 날 두 번 검사한 것만으로 병리 결과를 어느 쪽에도 붙이지 않는다.

재현하려면 `npm --prefix frontend run build:korea`로 빌드한 뒤 기존 8046에서 `node korea/check_myhealthway.cjs`를 실행한다. 로컬 테스트 환경에는 Playwright와 Edge가 필요하다. [브라우저 검증 결과](runs/myhealthway.json) · [화면 검토와 근거](MYHEALTHWAY_UX.md)

## 규격 검증 기록

세 응답 모두 HL7 R4 JSON 스키마 오류 0건이었다. HL7 Validator 7.0.9에 HINS 패키지 1.0.1과 R4 용어서버를 지정한 결과 오류 0건, 경고 7건이었다. 6건은 한국 EDI 코드 목록을 검증기가 완전히 확인하지 못한 경고다. 나머지 1건은 병리 프로파일이 요구하는 두 번째 분류인 SNOMED CT 코딩과 기본 분류 값집합 사이의 경고다. 테스트베드의 기관 적합성 검사는 별도로 받아야 한다. [원본별 해시·경고 전문](runs/myhealthway-profiles.json)

동일한 검사를 재현하려면 Java와 Python의 `jsonschema` 패키지를 준비하고 아래를 실행한다. `--ig`에는 HINS 배포본 `package.tgz`, `--schema-zip`에는 HL7 R4 배포본 `fhir.schema.json.zip`을 지정한다. 스크립트는 저장소의 합성 파일 세 개만 읽는다. 앱의 합성 수신은 기기 안에서 동작하며, 이 별도의 개발 검증 명령은 공개 용어서버로 코드 확인 질의를 보낸다. [HINS 배포 자료](https://www.hins.or.kr/fhir/MyHealthWay/downloads.html) · [HL7 R4 배포 자료](https://hl7.org/fhir/R4/downloads.html)

```text
python korea/check_myhealthway_profiles.py --java <java> --jar <validator_cli.jar> --ig <package.tgz> --schema-zip <fhir.schema.json.zip>
```
