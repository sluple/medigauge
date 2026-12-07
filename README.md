# 메디게이지 (MediGauge) · AI 병원 재무진단

병원 회계 공시 데이터를 모아 비교하고, 상급종합병원 기준과의 차이를 계산한 뒤 AI가 원인과 개선 방향을 설명해 주는 웹 서비스입니다.

[시연 영상 보기](demo_video/medigauge_demo.mp4) · 2026년 12월 현재 배포는 중지한 상태입니다.

## 왜 만들었나

병원 회계 자료는 공시되어 있지만 병원마다 하나씩 찾아봐야 하고, 숫자만으로는 "우리 병원이 어디가 약한지" 알기 어렵습니다. 자료 수집, 비교, 해석을 한 흐름으로 묶었습니다.

## 주요 기능

- **데이터 수집:** [HASPA(의료기관 회계정보 공시시스템)](https://haspa.khidi.or.kr)의 공개 자료를 내려받아 SQLite에 저장. 병원 하나, 일괄, 전체 연도 수집과 진행 상태·중지 지원
- **재무제표 조회:** 병원별 재무상태표, 손익계산서
- **비교:** 병원 간 비교, 한 병원의 연도별 추이, 엑셀 내보내기
- **3중 기준 진단:** 재무비율을 세 기준과 비교해 위험·주의·안전으로 표시
- **AI 진단 리포트:** 계산 결과를 Gemini에 전달해 원인 해석과 개선 방향을 받고, 이어서 질문 가능

## 3중 기준 진단

| 기준 | 의미 |
|---|---|
| ① 상급종합병원 중앙값 | 지금 상급종합병원은 어느 수준인가 |
| ② 승격 그룹 T-1 | 승격한 병원들은 승격 1년 전에 어땠는가 |
| ③ 탈락 그룹 T-1 | 탈락한 병원들은 탈락 1년 전에 어땠는가 |

승격·탈락 병원은 보건복지부 고시의 상급종합병원 지정 이력으로 가려냅니다. 별도의 머신러닝 모델은 학습하지 않습니다. **수치는 통계 비교로 계산하고 AI는 해석만 맡습니다.**

### 분석에 쓰는 재무비율
유동비율, 부채비율, 자기자본비율, 의료이익률, 당기순이익률, 인건비율, 총자산회전율, 병상당 의료수익, 자산총계, 연구수익 비율, 의료외수익 비율, 비유동자산 비율, 병상 규모(로그). 전년·2년 전 대비 변화량도 함께 계산합니다.

## 화면

| 재무제표 조회 | 병원 간 비교 |
|---|---|
| ![재무제표 조회](docs/screenshots/statement.png) | ![병원 간 비교](docs/screenshots/compare.png) |

| 연도별 추이 | 3중 기준 진단 |
|---|---|
| ![연도별 추이](docs/screenshots/trend.png) | ![3중 기준 진단](docs/screenshots/diagnosis.png) |

## 실행 방법

```bash
pip install -r requirements.txt
python app.py          # http://127.0.0.1:5002
```

| 환경변수 | 용도 |
|---|---|
| `GEMINI_API_KEY` | AI 진단 리포트에 필요 (`.env` 파일에 넣어도 됨) |
| `DB_PATH` | SQLite 파일 위치 (기본: 프로젝트 폴더의 `medigauge.db`) |
| `PORT` | 접속 포트 (기본 5002) |

저장소에는 데이터베이스가 들어 있지 않습니다. 처음 실행한 뒤 "데이터 수집" 화면에서 내려받아야 합니다.

## 주요 API

| 경로 | 내용 |
|---|---|
| `/api/hospitals/search` | 병원 검색 |
| `/api/download`, `/api/download/bulk`, `/api/download/all-years` | 공시 자료 수집 |
| `/api/hospitals/<코드>/balance-sheet`, `/income-statement` | 재무제표 |
| `/api/hospitals/<코드>/ratios` | 재무비율 |
| `/api/compare/...` | 병원 간·연도 간 비교 |
| `/api/diagnose/<코드>`, `/followup` | AI 진단과 추가 질문 |
| `/api/export/excel` | 엑셀 내보내기 |

## 구성

| 파일 | 역할 |
|---|---|
| `app.py` | Flask 서버와 API |
| `haspa_client.py` | HASPA 공시 자료 수집 |
| `database.py` | SQLite 저장 |
| `features.py` | 재무비율 계산 |
| `tier_history.py` | 상급종합병원 지정 이력 |
| `gap.py` | 3중 기준 Gap 분석 |
| `ai_diagnosis.py` | AI 리포트 생성(Gemini, OpenAI 호환 API) |
| `templates/`, `static/` | 화면 |
| `demo_video/` | 시연 영상과 생성 스크립트 |

## 한계

- 공시 자료의 정확도와 갱신 시점에 의존합니다.
- AI 리포트는 참고용 해석이며 경영·회계 자문이 아닙니다.
