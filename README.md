# 핏홈 · 대전 아파트 매칭과 전세 위험 점검

`fithome` 브랜치를 내려받아 저장소 폴더에서 아래 명령을 실행합니다.

```bash
python3 api/movevalue_api.py --port 5175
```

실행 후 브라우저에서 [핏홈 추천 화면](http://127.0.0.1:5175/#recommend)을 엽니다. 기본 주소로 접속해도 추천 화면이 열립니다.

## 웹 서비스 구성

예산과 통근 목적지를 입력하거나 지도에서 대전 아파트를 바로 찾습니다. 이미 계약할 집을 정했다면 **주소로 전세 점검하기**에서 아파트·빌라·다가구·오피스텔 중 주택 유형을 선택하세요.

- **나의 주거 조건**에 어떻게 살고 싶은지 적으면 필수·선호 조건표로 바꿔 줍니다. 예산, 통근 수단, 목적지가 있으면 기존 입력칸에 채웁니다. 중요도와 기준 거리는 고칠 수 있고, 표에 보이는 조건만 추천에 씁니다. 역·편의점·슈퍼마켓·카페·약국·병원·동물병원·세탁소·헬스장·독서실·학교·공원과 준공 연차는 단지별 자료로 계산합니다. 채광·소음·관리비처럼 공개 자료가 없는 조건은 점수에 넣지 않고 방문 질문으로 바꿉니다. 입력한 문장은 저장하지 않습니다.
- **추천 근거**에서 통근 수단과 주거비, 생활 조건, 공원 접근성이 순위에 미친 영향을 확인합니다. 가중치는 조정할 수 있습니다. 필수 조건에 맞는 단지, 자료가 있는 비중이 높은 단지, 종합점수가 높은 단지 순으로 보여 줍니다. 나머지 후보도 10개씩 볼 수 있습니다.
- **생활·안전**에서 주변 시설과 대전 5개 구별 인구 10만 명당 범죄 발생 건수를 확인합니다. CCTV·경찰서 수와 범죄 통계는 주거 추천 점수에서 제외합니다.
- **매물·중개사**에서 전세 매물을 선택하면 해당 보증금으로 점검합니다. [제휴 매물 및 사진 설정](docs/listing-feed.md)이 없으면 시연용 매물로 표시됩니다. 공급 파일을 설정하면 매물 탭을 보고 있는 동안 60초마다 변경 사항을 확인합니다.
- **전세 점검**에서 계약 전 확인할 서류와 판정 근거를 봅니다. 리포트의 **상세 점검**과 **서류·인증**이 기본 탭이고, 정보 입력·계약 일정·보증 및 지원 제도는 **더보기**에 있습니다.
- **전세 점검 기록**에서 이 탭에서 열어 본 매물의 등급을 비교합니다. 직접 체크한 진행률은 근거에 따른 등급과 별도로 보관됩니다.

[발표 원고와 산정 근거](docs/fithome-evidence-and-pitch.md)에 기존 서비스와의 차이, 피해 유형별 확인 서류, 가중치 산식과 한계를 정리했습니다.

## 현재 산출물

- `api/`: 추천 계산과 정적 웹앱 제공을 담당하는 Python API 서버
- `api/life_profile.py`: 문장을 주거 조건으로 바꾸는 규칙, 조건 목록과 기준 거리, 방문 질문
- `api/route_adapters.py`: Kakao 주소 검색, ODsay/TMAP 대중교통 경로, 거리 기반 폴백 어댑터
- `api/apartment_adapters.py`: 대전 아파트 단지 스냅샷 기반 지도 레이어 어댑터
- `api/real_estate_price_adapters.py`: 국토교통부 매매·전월세 실거래가 live 보정 어댑터. 키 없으면 추정값 유지
- `api/property_model.py`, `api/property_adapters.py`: 부동산 상세 대시보드, 전세 위험 신호, AI Agent 응답 모델
- `app/`: API를 호출하는 브라우저 실행 프로토타입 (Leaflet 지도 포함)
- `data/areas.actual.json`: 대전 2025년 전월세 신고 자료 기반 생활권 50곳의 주거비·생활시설 데이터
- `data/apartments.daejeon.snapshot.json`: 대전 아파트 단지 1,047곳의 주소·좌표·세대수·사용승인일과 시설 12종까지의 직선거리
- `scripts/build_real_dataset.py`: 실제 공공데이터 다운로드·정규화 파이프라인
- `scripts/build_apartment_snapshot.py`: 한국부동산원 단지 식별정보에 공개 좌표를 붙이는 단지 스냅샷 생성기
- `scripts/public_files.py`: 키 없이 받는 공개 파일의 다운로드·캐시·읽기
- `scripts/verify_live_integrations.py`: Kakao/ODsay/TMAP/국토부 실거래가 키 기반 live 여부 검증 스크립트
- `scripts/movevalue_adapters.py`: 대중교통 경로 API와 직선거리 추정, 생활시설·치안시설 좌표 집계
- `docs/competition-brief.md`: 공모전 공고·양식 확인 요약
- `docs/data-sources.md`: 실제 연계 가능한 공공데이터 근거
- `docs/api-development.md`: API 구조, 실행 방법, 지도 제공자 교체 가이드
- `docs/real-estate-dashboard.md`: 부동산 지도 대시보드 설계, 레퍼런스 조사, 데이터 진실성 구분
- `docs/service-model.md`: 사업모델, 밸류체인, 구현계획
- `docs/product-roadmap.md`: 선정 후 구체화 단계 개발 순서
- `docs/worklog.md`: 작업 일지, 다음 작업 우선순위, 이어서 작업용 프롬프트
- `docs/verification.md`: 실행·브라우저·데이터 검증 로그
- `docs/trustworthy-ai.md`: 신뢰성 AI 7개 자료 학습 요약, FitHome 평가 기준과 해외 확장 적용 계획
- `docs/application-draft.md`: 참가신청서 및 기획서 작성 초안
- `docs/github-latest-analysis.md`: 최신 GitHub 커밋 기준 구현 현황과 미완성 항목 분석
- `docs/system-flow-summary.md`: 사용자 입력, 지도 추천, 상세 대시보드, 위험 점검, AI Agent 흐름 요약
- `docs/mermaid-diagrams.md`: 참가신청서 삽입용 Mermaid 다이어그램 9종
- `docs/submission-screenshots.md`: 제출용 스크린샷 10종 설명 문구
- `docs/submission-checklist.md`: 제출 전 수정 필요 체크리스트
- `architecture/`: 시스템 아키텍처, 데이터 흐름, 사용자 플로우, API 시퀀스, 배포·보안 다이어그램
- `deliverables/`: 제출용 문서 산출물 저장 위치

## AI Agent (Claude API / 로컬 Ollama 연동)

AI Agent는 세 가지 엔진으로 동작하며, 실행 환경에 따라 자동으로 선택됩니다.
우선순위는 Claude → Ollama → 규칙 기반이고, 설정 스위치는 없습니다.

| 엔진 | 동작 조건 | 특징 |
|---|---|---|
| **Claude API** (`claude-haiku-4-5`) | `anthropic` 설치 + `ANTHROPIC_API_KEY` 설정 | 자유로운 질문에 답변. 공공 도메인 한정 웹 검색으로 제도·법령까지 확인합니다. 토큰 과금이 있습니다. |
| **로컬 Ollama** (`gemma4:latest`) | 키가 없고 `ollama serve`가 떠 있을 때 | 과금 없음. 같은 도구 6개를 쓰지만 웹 검색이 없고, 응답에 20~40초 걸립니다. |
| **규칙 기반** (기본) | 위 둘 다 안 될 때 | 정해진 6개 질문 갈래에만 답변. 아무 설정 없이도 데모가 동작합니다. |

Claude로 쓰려면:

```bash
pip install anthropic
echo 'ANTHROPIC_API_KEY=sk-ant-...' >> .env
python3 api/movevalue_api.py --port 5175
```

Ollama로 쓰려면 (키 불필요, 무료):

```bash
ollama pull gemma4                       # 또는 OLLAMA_MODEL로 다른 모델 지정
python3 api/movevalue_api.py --port 5175
```

`GET /api/agent-status`로 현재 엔진을 확인할 수 있고, 대화 패널 상단에도 표시됩니다.
어느 엔진이 죽어도 다음 순위로 자동 전환되어 대화가 끊기지 않습니다.

열어준 도구는 6개입니다 — 단지 조회, 가격·위험 신호, 전세사기 안전장치,
계약 체크리스트, 더 안전한 대안, 통근 경로. 모두 이 저장소의 데이터를 읽으며,
등기부 권리관계처럼 데이터에 없는 항목은 모른다고 답하도록 시스템 프롬프트에 명시했습니다.

### 로컬 모델 검증 (`api/eval_agent_ollama.py`)

8B급 모델은 도구가 돌려준 숫자를 옮겨 적다가 틀립니다. 루프가 완벽해도 그렇습니다.
그래서 "모델이 사실을 지어내지 않는가"를 재는 평가 하네스를 따로 뒀습니다.
답변 속 모든 수치를 도구 출력·시스템 프롬프트와 대조하고, 판정 반전 표현과
도구 미호출을 함께 잡습니다.

```bash
python3 api/eval_agent_ollama.py                              # 기본 모델
OLLAMA_MODEL=llama3.1:8b python3 api/eval_agent_ollama.py     # 바꾸기 전 비교
```

실측 결과 — **모델을 바꾸려면 반드시 먼저 돌려보세요.**

| 모델 | 결과 | 잡힌 결함 |
|---|---|---|
| `gemma4:latest` | **6/6** | 없음 (기본값) |
| `qwen2.5:7b-instruct` | 4/6 | 전세가율 62.7%를 59.0%로 지어냄, 도구 미호출 |
| `llama3.1:8b` | 4/6 | "62.7%로 80%를 넘으므로 깡통주택"으로 판정 반전, 제도 답변 조작 |

`llama3.1:8b`가 제일 빠르지만(5~11초) 위험 판정을 뒤집습니다. 속도로 상쇄되지 않습니다.

> 정적 배포(GitHub Pages)는 서버가 없어 API 키도 Ollama도 쓸 수 없으므로 항상 규칙 기반으로 동작합니다.
> 라이브 데모에서 LLM 연동을 보려면 위 명령으로 로컬 실행하세요.

## 계약 전 서류 점검

매물의 **전세 안심 판정 리포트 → 서류·인증**에서 등기부와 건축물대장을 대조하고 필요한 임대인 서류를 요청합니다. 발급 기관과 연결된 서비스만 인증할 수 있으며 별도 승인과 수수료가 필요할 수 있습니다. 보증금·선순위채권 비율은 은행 대출 LTV와 구분합니다. 근저당 또는 선순위 보증금이 빠지면 최종 비율과 예상 회수액 계산을 보류합니다.

```bash
python3 -m pip install PyMuPDF
python3 api/movevalue_api.py --host 127.0.0.1 --port 5175
```

| 항목 | 리포트에서 하는 일 | 운영 연결 |
| --- | --- | --- |
| 등기부 | 주소 검색, 대상 부동산 선택, 유료 열람 동의, 채권최고액과 원문 대조. 보유한 PDF도 제출할 수 있습니다. | [하이픈 등기 조회 설정](docs/registry-lookup.md) |
| 신청자 본인확인 | 신청자가 인증창에서 승인하고 리포트로 돌아오면 서버가 인증 결과를 대조합니다. | [포트원 운영 채널과 도메인 설정](docs/identity-verification.md) |
| 건축물대장 | 주소와 일치하는 표제부의 건물명·주용도·사용승인일을 조회합니다. 위반건축물 표기는 대장 PDF의 원문 줄을 확인합니다. | 카카오 주소 변환 키와 표제부 사용 승인을 받은 `BUILDING_HUB_API_KEY`가 필요합니다. [국토교통부 건축HUB](https://www.data.go.kr/data/15134735/openapi.do) |
| 임대인 서류 | 확정일자 자료·전입세대확인서·국세 및 지방세 납세증명서를 한 링크로 요청하고, 같은 매물의 접수함에서 제출·보완 여부와 근거를 확인합니다. | 집주인이 발급받은 서류를 제출합니다. 전입세대확인서는 방문 발급 대상입니다. [정부24 민원 안내](https://www.gov.kr/mw/AA020InfoCappView.do?CappBizCD=13100000305) |
| 중개·가격·보증 | 중개대상물 확인·설명서 PDF, 가격 출처, 반환보증 사전점검 항목을 확인합니다. 보증 가입의 최종 결정은 보증기관이 합니다. | PDF 대조는 발급기관의 진위확인과 별개입니다. |

제출 링크는 7일 동안 유효하며, 두 기기에서 이용하려면 양쪽 모두 접속할 수 있는 HTTPS 서비스 주소에서 링크를 생성합니다. 집주인 서류와 PDF 대조에는 파일당 4 MiB, 25쪽 이하의 텍스트 PDF를 사용합니다. 다가구 선순위 총액 자료는 핏홈의 최신성 기준인 발급 후 30일을 적용합니다. 서버는 집주인 제출 자료에서 추출한 근거를 공개 디렉터리 밖의 `FITHOME_DOCUMENT_STORE`에 보관합니다. 기본 경로는 `~/.fithome/document-requests`이며 요청 만료 후 다음 접근 때 정리합니다.

정부 전자증명서를 기관에서 직접 수신하려면 핏홈의 기관 승인, 전자문서지갑 발급, SDK 연동과 운영 키가 필요합니다. 현재 임대인 접수함은 PDF 제출을 지원합니다. [정부 전자문서지갑 API 이용 안내](https://dpaper.kr/ewp/smm/intrcn.do)

## 지도

Leaflet과 OpenStreetMap으로 대전 아파트의 위치를 표시합니다. 단지 자료는 저장소의 스냅샷을 쓰며 API 키가 필요 없습니다. 1,047개 단지 중 288개는 같은 도로의 건물번호로 추정한 대략 위치이고, 단지 상세에 그 사실을 표시합니다. 지도 핀의 색과 글자는 현재 탭에서 최근 24시간 안에 확인한 매물의 등급을 나타냅니다. 한 단지에서 여러 매물을 점검했다면 가장 높은 위험 등급을 표시합니다. 직접 입력한 별도 주소의 결과는 단지에 연결하지 않습니다. 지도 기록을 지워도 저장한 체크리스트는 남습니다.

## 실제 데이터 갱신

공개 파일을 내려받아 대전 아파트 단지와 생활권별 월세·보증금·전세 중앙값을 다시 계산합니다. API 키는 필요 없습니다. 원천 파일 약 400MB는 `data/raw/daejeon/`에 저장되며 Git에는 포함하지 않습니다. 생활권 중심을 단지 위치로 계산하므로 아래 순서대로 실행합니다.

```bash
python3 scripts/build_apartment_snapshot.py
python3 scripts/build_real_dataset.py
```

통근시간은 `ODSAY_API_KEY` 또는 `MOVEVALUE_ODSAY_API_KEY`가 있으면 대중교통 경로 API를 호출하고, 키가 없거나 실패하면 직선거리로 추정합니다. 생활시설은 병원급 의료기관·초중고·공원 좌표를 생활권 중심 반경 1.6km로, 치안시설은 지구대·파출소 좌표를 반경 1.8km로 집계합니다. 단지 추천에 쓰는 거리는 이 집계가 아니라 단지마다 가장 가까운 시설까지 잰 직선거리입니다. 대전 CCTV와 대기질 자료는 연결하지 않아 비워 둡니다. 각 생활권에는 지번·건물명을 뺀 전월세 실거래 예시도 최대 4건 포함됩니다.

실제 주소 검색과 통근 루트 검증은 서버 환경변수로 API 키를 주입합니다. 기본 생활권·목적지 대표 주소는 API 키 없이 로컬 좌표로 변환되며, 사용자가 입력한 상세 주소는 Kakao 키가 있을 때 검색합니다. 키를 코드에 직접 쓰지 않습니다.

```bash
export KAKAO_REST_API_KEY="카카오 REST API 키"
export ODSAY_API_KEY="ODsay API 키"
export TMAP_APP_KEY="TMAP 대중교통 appKey"
export TMAP_GENERAL_APP_KEY="TMAP 일반 appKey"
export MOLIT_SERVICE_KEY="공공데이터포털 일반 인증키"
python3 api/movevalue_api.py --port 5175
```

필요한 키 목록은 `.env.example`에 정리되어 있습니다. 실제 키는 `.env`에만 넣고 Git에 커밋하지 않습니다.

키 주입 후 live 연동 상태만 먼저 확인하려면 아래 스크립트를 사용합니다. 출력에는 키 값이 나오지 않고, `mode=live_api` 또는 폴백 상태만 표시됩니다.

```bash
KAKAO_REST_API_KEY=... ODSAY_API_KEY=... TMAP_APP_KEY=... TMAP_GENERAL_APP_KEY=... MOLIT_SERVICE_KEY=... \
  python3 scripts/verify_live_integrations.py
```

## 주요 API

- `GET /api/apartment-recommendations`에서 단지별 점수, 적용 가중치, 자료가 있는 비중과 전체 후보 수를 반환합니다.
- `GET /api/listing-feed?id=단지ID`에서 공급이 허용된 현재 매물과 촬영일이 포함된 사진 목록을 반환합니다.
- `POST /api/jeonse-verdict`에서 위험·주의·안심 등급과 판단 근거 및 관련 서류 목록을 반환합니다.

- `GET /api/health`: 데이터 로딩 상태 확인
- `GET /api/areas`: 실제 기반 생활권 데이터 전체 조회
- `GET /api/recommendations`: 예산, 목적지, 가구 유형, 가중치 기반 추천 랭킹 조회
- `GET /api/geocode`: 주소·후보지명·좌표 입력을 좌표 객체로 변환
- `GET /api/commute-route`: 집 주소와 회사 주소를 받아 ODsay/TMAP 경로 또는 폴백 통근 루트 반환
- `GET /api/apartments`: 대전 아파트 단지·클러스터 지도 레이어 반환
- `GET /api/property-detail`: 선택 단지의 기본 정보, 가격, 거래 추이, 전세 위험 신호, 생활권 정보, AI 요약 반환
- `GET /api/property-agent`: 선택 단지에 대한 전세 안전성·추천 이유·대안 탐색 질문에 데이터 근거 기반 답변 반환

## 데이터 기반과 한계

저장소의 대전 아파트 단지 1,068곳 중 좌표를 확인한 1,047곳을 추천에 사용합니다. 네 가지 비교 기준이 모두 있습니다. 단지의 구·동이 포함된 2025년 대전 전월세 신고 자료 63,313건의 생활권별 중앙값과 단지별 시설 거리를 씁니다. 중앙값에는 아파트·연립다세대·단독다가구·오피스텔과 공공임대 거래가 함께 들어가므로 아파트만의 시세와 다를 수 있습니다. 보증금이 월세 240개월치를 넘는 준전세는 월세 중앙값에서 뺐습니다. 추천에 쓰는 시설 거리는 단지에서 잰 직선거리입니다. 생활·안전 탭의 시설 수는 생활권 중심 기준이며, 중심에서 1.6km를 벗어난 단지에는 표시하지 않습니다. 난방·주차·관리방식은 원천 자료에 없어 비워 둡니다.

추천 시간은 이동 수단별 직선거리 환산값이며, 상세 통근 경로는 연결한 교통 서비스의 자료에 따라 달라집니다. 추천 가중치와 시간 환산식은 시범 기준입니다. 지역별 범죄 발생 건수는 2025년 경찰청 강력·절도·폭력 범죄와 같은 해 말 행정안전부 주민등록인구를 함께 사용합니다. `python3 scripts/build_district_statistics.py --check`로 공식 파일과 대조할 수 있습니다.

자료 출처와 이용 조건은 `docs/data-sources.md`에 정리했습니다. 지도·역·학교·공원과 일부 단지 좌표는 © OpenStreetMap contributors(ODbL) 자료입니다.

## 제출 전 확인 필요

신청서에는 개인정보, 전화번호, 서명, 개인정보 수집·이용 동의가 포함됩니다. 이 항목은 사용자가 직접 확인하고 서명해야 하므로 초안에서는 `제출 전 기재`로 표시했습니다.
