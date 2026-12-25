# MoveValue API 개발 메모

## 현재 구현

MoveValue는 웹 화면과 추천 계산 API를 같은 Python 서버에서 제공한다. 외부 패키지 없이 실행되므로 공모전 심사·데모 환경에서 재현성이 높다.

```bash
python3 api/movevalue_api.py --port 5173
```

접속 URL은 `http://127.0.0.1:5173/`이다.

실제 주소 검색과 대중교통 경로는 서버 환경변수로 API 키를 주입한다. 키는 코드, 문서, 커밋에 저장하지 않는다.

```bash
export KAKAO_REST_API_KEY="카카오 REST API 키"
export ODSAY_API_KEY="ODsay API 키"
export TMAP_APP_KEY="TMAP 대중교통 appKey"
export TMAP_GENERAL_APP_KEY="TMAP 일반 appKey"
export MOLIT_SERVICE_KEY="공공데이터포털 일반 인증키"
python3 api/movevalue_api.py --port 5173
```

실제 키가 주입됐는지, 어느 항목이 live API이고 어느 항목이 폴백인지 한 번에 확인하는 검증 스크립트도 제공한다. 이 스크립트는 키 값을 출력하지 않는다.

```bash
KAKAO_REST_API_KEY=... ODSAY_API_KEY=... TMAP_APP_KEY=... TMAP_GENERAL_APP_KEY=... MOLIT_SERVICE_KEY=... \
  python3 scripts/verify_live_integrations.py
```

## 데이터 파이프라인

`scripts/build_real_dataset.py`는 국토교통부 실거래가 공개시스템의 2025년 대전 전월세 파일을 내려받고, 15~85㎡ 거래를 생활권 법정동 기준으로 집계한다. 통근시간, 생활 SOC, 치안시설·공원은 `scripts/movevalue_adapters.py`가 채운다. 생활권 중심을 단지 위치로 계산하므로 `scripts/build_apartment_snapshot.py`를 먼저 실행한다.

```bash
python3 scripts/build_real_dataset.py
```

산출물은 `data/areas.actual.json`이며, 원천 파일은 `data/raw/daejeon/`에 보관한다. `data/raw/`는 용량과 원천 데이터 재배포 이슈를 줄이기 위해 Git에서 제외한다.

통근시간은 `ODSAY_API_KEY` 또는 `MOVEVALUE_ODSAY_API_KEY`가 설정되어 있으면 대중교통 경로 API를 호출하고, 키가 없거나 호출이 실패한 목적지는 직선거리로 추정한다.

```bash
ODSAY_API_KEY=발급키 python3 scripts/build_real_dataset.py
```

생활 SOC는 병원급 의료기관·초중고·공원 좌표를 생활권 중심 기준 반경 1.6km로 집계해 `serviceScore`, `socSummary`, `evidence.socCounts`에 저장한다. 치안시설과 공원은 반경 1.8km로 집계해 `safetyEnvSummary`, `evidence.safetyEnvCounts`에 저장한다. 대전 CCTV와 대기질은 자료를 연결하지 않아 `null`로 둔다.

주거 데이터는 생활권별 중앙값뿐 아니라 `rentExamples`도 만든다. 각 생활권은 월세 중앙값에 가까운 월세 예시 최대 3건과 전세 중앙값에 가까운 전세 예시 1건을 포함하며, 지번·건물명·도로명 없이 계약월·법정동·면적·보증금·월세·주택유형·층만 제공한다.

웹 실행 중 사용자가 입력하는 집/회사 경로 검증은 `api/route_adapters.py`가 담당한다. 이 런타임 어댑터는 Kakao 주소 검색, ODsay 대중교통 경로, TMAP 대중교통 경로, 거리 기반 폴백을 같은 응답 형식으로 정규화한다.

대전 아파트 단지 지도 레이어는 `api/apartment_adapters.py`가 담당한다. `data/apartments.daejeon.snapshot.json`을 읽으며 API 키가 필요 없다. 스냅샷은 한국부동산원 단지 식별정보에 상가정보와 OpenStreetMap의 좌표를 붙여 만든다. 1,068곳 중 1,047곳을 담았고, 이 중 288곳은 같은 도로의 건물번호로 추정한 대략 위치(`coordinatePrecision: street`)다.

```bash
python3 scripts/build_apartment_snapshot.py
```

부동산 상세 대시보드는 `api/property_model.py`, `api/property_adapters.py`, `api/real_estate_price_adapters.py`가 담당한다. 단지 기본 정보와 2025년 대전 전월세 생활권 집계를 결합해 단지 상세, 가격 추정, 전세 위험 신호, AI 요약을 생성한다. `MOLIT_SERVICE_KEY`, `MOLIT_APT_TRADE_KEY`, `MOLIT_APT_RENT_KEY`, `PUBLIC_DATA_API_KEY` 중 사용 가능한 키가 있으면 국토교통부 아파트 매매·전월세 실거래가 API를 법정동 코드와 계약년월로 호출해 단지명 매칭 가격을 live 보정한다. 키가 없거나 최근 9개월 내 매칭 기록이 없으면 기존 생활권 기반 추정값을 유지하고, 상세 화면의 `가격 API 연계 상태`에 폴백 사유를 표시한다. 공동주택 공시가격은 PNU/공시가격 식별자 매핑 전 단계라 키 감지만 표시하고 값은 추정으로 유지한다.

## 엔드포인트

### `GET /api/health`

데이터 파일 로딩 상태, 후보 생활권 수, 경로·주소·국토교통부 가격 API 키 설정 여부를 확인한다. 키 값은 반환하지 않고 `true/false`만 반환한다.

### `GET /api/areas`

정규화된 생활권 후보 전체를 반환한다. 웹앱은 초기 지도 범위와 데이터 출처 표시를 위해 이 엔드포인트를 먼저 호출한다.

주요 추가 필드:

| 필드 | 설명 |
| --- | --- |
| `rentExamples` | 생활권 안의 실제 전월세 공개파일 기반 후보 거래 예시 |
| `socSummary` | 병원·학교·공원 반경 집계 |
| `safetyEnvSummary` | 치안시설·공원 집계. CCTV와 대기질은 대전 자료가 없어 `null` |
| `representativeAddress` | 통근 루트 검증 기본값으로 쓰는 생활권 대표 주소 |

### `GET /api/recommendations`

사용자 조건을 기반으로 생활권 추천 랭킹을 반환한다.

쿼리 파라미터:

| 이름 | 예시 | 설명 |
| --- | --- | --- |
| `budget` | `70` | 월 주거 예산, 만원 단위 |
| `destination` | `dunsan` | 주요 목적지. `dunsan`(둔산·시청), `daejeonStation`(대전역·원도심), `daedeok`(대덕연구단지), `technoValley`(대덕테크노밸리), `yuseong`(유성온천·충남대) 지원 |
| `persona` | `single` | 가구 유형. `single`, `newlywed`, `family`, `senior` 지원 |
| `commuteWeight` | `35` | 통근 점수 가중치 |
| `costWeight` | `30` | 주거비 점수 가중치 |
| `serviceWeight` | `20` | 생활 SOC 점수 가중치 |
| `safetyWeight` | `15` | 공원 접근성 점수 가중치. 이름은 예전 값을 그대로 쓴다 |
| `limit` | `9` | 반환 개수 (기본 8, 웹앱은 9 요청) |

예시:

```bash
curl 'http://127.0.0.1:5173/api/recommendations?budget=70&destination=dunsan&persona=single&commuteWeight=35&costWeight=30&serviceWeight=20&safetyWeight=15&limit=9'
```

응답의 각 결과에는 `reasonText`가 포함된다. 예: `자동차 약 6분 · 탄방·용문 생활권 중앙값 45만원`

### `GET /api/geocode`

주소, 후보 생활권명, 목적지명, 직접 좌표 입력을 좌표 객체로 변환한다. 웹앱 기본값으로 쓰는 생활권 대표 주소와 주요 목적지 주소는 API 키 없이 로컬 좌표로 매칭된다.

쿼리 파라미터:

| 이름 | 예시 | 설명 |
| --- | --- | --- |
| `query` | `대전 유성구 봉명동` | 후보 생활권명, 역명, 목적지명, 대표 주소, 상세 주소, 또는 `36.3514,127.3866` 좌표 |

동작:

- 후보 생활권명·역명·목적지명·대표 주소는 로컬 데이터에서 즉시 매칭한다.
- 좌표 문자열은 API 키 없이 파싱한다.
- 사용자가 입력한 상세 주소는 `KAKAO_REST_API_KEY` 또는 `MOVEVALUE_KAKAO_REST_API_KEY`가 있을 때 Kakao Local API로 변환한다.

예시:

```bash
curl 'http://127.0.0.1:5173/api/geocode?query=대전%20유성구%20봉명동'
```

### `GET /api/commute-route`

집 위치와 회사 위치를 받아 통근 경로를 계산한다. `provider=auto`이면 ODsay를 먼저 시도하고 실패하면 TMAP을 시도한다. 둘 다 사용할 수 없으면 거리 기반 추정 폴백을 반환한다.

쿼리 파라미터:

| 이름 | 예시 | 설명 |
| --- | --- | --- |
| `origin` | `대전 유성구 봉명동` | 집 위치. 주소, 후보 생활권명, 역명, 좌표 가능 |
| `destination` | `dunsan` | 기본 목적지 ID. `dunsan`, `daejeonStation`, `daedeok`, `technoValley`, `yuseong` 지원 |
| `destinationQuery` | `대전 서구 둔산로 ...` | 회사 주소 또는 좌표. 있으면 기본 목적지 대신 사용 |
| `provider` | `auto` | `auto`, `odsay`, `tmap` |

응답 핵심 필드:

| 필드 | 설명 |
| --- | --- |
| `provider` | 실제 사용된 제공자. `odsay`, `tmap`, `fallback` |
| `mode` | `live_api` 또는 `estimated_fallback` |
| `summary.totalMinutes` | 총 소요시간 |
| `summary.transferCount` | 환승 횟수 |
| `summary.totalWalkMeters` | 총 도보 거리 |
| `summary.fare` | 예상 요금 |
| `steps` | 도보·버스·지하철 등 단계별 이동 요약 |
| `coordinates` | 지도 경로선 표시용 좌표 |

예시:

```bash
curl 'http://127.0.0.1:5173/api/commute-route?origin=대전%20유성구%20봉명동&destinationQuery=대전%20서구%20둔산동&provider=auto'
```

### `GET /api/apartment-recommendations`

아파트 단지 추천 순위를 반환한다. 웹 화면의 "추천 단지 보기"가 부르는 엔드포인트다. 생활 조건은 `conditions`로 받는다.

| 이름 | 예시 | 설명 |
| --- | --- | --- |
| `conditions` | `station:must:800,cafe:prefer:300` | `조건:중요도:기준` 목록. 중요도는 `must`(필수)와 `prefer`(선호), 기준은 m이고 `newness`만 연 단위다. 비우면 병원·학교로 계산한다 |
| `offset`, `limit` | `0`, `10` | 페이지 위치와 개수. 최대 50개 |

- 조건 점수는 `100 × (1 − 값 ÷ 기준)`이고 0~100으로 자른다. 생활 조건 점수는 고른 조건의 평균이다.
- 정렬은 어긋난 필수 조건 수, 자료가 없는 필수 조건 수, 자료가 있는 비중, 종합점수 순이다. 필수 조건에 안 맞는 단지도 빼지 않고 뒤에 둔다.
- 결과의 `fitItems`에 조건별 시설 이름, 거리, 점수, `pass`/`fail`/`unknown`이 있다. `meta.mustMatched`는 필수 조건에 모두 맞는 단지 수다.
- 전세 위험 등급은 이 순위와 점수에 들어가지 않는다.

### `GET /api/life-conditions`

고를 수 있는 조건 목록, 기준값, 방문 질문을 반환한다. `kind`가 `ask`인 조건은 공개 자료가 없어 질문으로만 쓴다.

### `POST /api/life-profile`

문장을 조건으로 바꾼다. 본문은 `{"text": "최대 500자", "ai": ""}`다. 문장은 저장하거나 로그에 남기지 않는다.

- `ai`가 비어 있으면 규칙으로만 읽는다. 화면이 `/api/agent-status`에서 확인해 사용자에게 알린 엔진 이름(`claude`, `ollama`)을 보내면, 서버의 엔진이 그것과 같을 때만 묻는다. AI에는 규칙이 못 읽은 말(`unread`)만 보내고, 그런 말이 없으면 부르지 않는다. Claude를 쓰면 그 말이 외부로 나가며, 화면에 먼저 표시한다.
- AI는 조건 이름과 근거 문장만 낸다. 목록에 없는 조건, 못 읽은 말에 그대로 있지 않은 인용, 사용자가 필요 없다고 한 조건은 버린다. AI가 찾은 조건은 항상 선호로 들어가고, 필수는 규칙이나 사용자만 정한다. 기준값과 점수는 코드가 정한다.
- 규칙은 조건 낱말마다 거기에 걸린 말만 보고 읽는다. 뜻이 애매하거나 반대를 원하는 말은 조건으로 만들지 않고 `unread`로 돌려준다.
- 응답: `conditions`, `skipped`(필요 없다고 한 조건), `budget`, `commuteMode`, `destination`, `outside`(보증금·도서관·희망 지역처럼 아직 추천에 쓰지 못하는 내용), `unread`(조건으로 바꾸지 못한 말)

### `GET /api/apartments`

대전 아파트 단지 지도 레이어를 반환한다. 지도 화면은 현재 지도 bounds와 zoom을 넘겨 받아 단지 개별 마커 또는 클러스터 마커를 렌더링한다.

쿼리 파라미터:

| 이름 | 예시 | 설명 |
| --- | --- | --- |
| `bounds` | `36.20,127.25,36.50,127.56` | `south,west,north,east` 순서의 지도 화면 범위 |
| `zoom` | `11` | Leaflet 현재 줌. 낮은 줌에서는 클러스터링 |
| `cluster` | `true` | `false`이면 개별 단지만 반환 |
| `limit` | `5000` | 반환 전 필터링 최대 건수 |
| `district` | `유성구` | 선택한 구만 필터링 |
| `q` | `크로바` | 단지명·주소·동 검색 |

응답 핵심 필드:

| 필드 | 설명 |
| --- | --- |
| `meta.sourceMode` | `snapshot` |
| `meta.complete` | 전체 데이터 여부. 현재 스냅샷은 `true` |
| `meta.totalRecords` | 원천 자료의 대전 단지 수(1,068) |
| `meta.availableRecords` | 좌표와 함께 보유한 단지 수(1,047) |
| `features[].type` | `apartment` 또는 `cluster` |
| `features[].households` | 단지 또는 클러스터 총 세대수 |
| `features[].pricePreview` | 지도 라벨용 추정 매매가, 전세가율, 위험 신호 등급, 목적지 기준 통근시간 |

예시:

```bash
curl 'http://127.0.0.1:5173/api/apartments?bounds=36.20,127.25,36.50,127.56&zoom=11&cluster=true'
```

### `GET /api/property-detail`

지도에서 선택한 단지의 상세 대시보드 데이터를 반환한다.

쿼리 파라미터:

| 이름 | 예시 | 설명 |
| --- | --- | --- |
| `id` | `30170100011669` | 한국부동산원 단지 고유번호 |
| `q` | `수정타운` | 단지명·주소 검색. `id`가 없을 때 사용 |

응답 핵심 필드:

| 필드 | 설명 |
| --- | --- |
| `detail.name`, `detail.address` | 단지명과 주소 |
| `detail.approvalYear`, `detail.households`, `detail.areaOptions` | 사용승인연도, 세대수, 면적 옵션 |
| `detail.price` | 최근 매매가·전세가·월세·공시가격·주변 평균·전세가율 |
| `detail.price.liveStatus` | 국토교통부 매매·전월세·공시가격 API 키 설정, 조회 모드, 매칭 건수, 폴백 사유 |
| `detail.transactions` | 최근 12개월 매매/전세 추이 |
| `detail.risk` | 전세 위험 신호 점수, 등급, 항목별 근거 |
| `detail.risk.contractChecklist` | 등기부, 보증보험, 체납·신탁, 위반건축물, 전입·확정일자 확인 체크리스트 |
| `detail.lifestyle` | 생활권 교통/SOC/안전/환경 정보 |
| `detail.socRadius` | 선택 단지 주변 생활 SOC 반경 지도 표시용 중심 좌표와 반경 |
| `detail.aiSummary` | 장점, 단점, 주의사항, 추천 여부 |
| `detail.dataStatus` | 실데이터, 추정, 연계 예정 필드 구분 |

예시:

```bash
curl 'http://127.0.0.1:5173/api/property-detail?id=30170100011669'
```

### `GET /api/property-agent`

선택 단지와 질문을 받아 데이터 근거 기반 답변을 반환한다. 외부 LLM 호출 없이 프로토타입 내부 규칙으로 전세 안전성, 추천 이유, 더 안전한 비교 후보를 설명한다.

쿼리 파라미터:

| 이름 | 예시 | 설명 |
| --- | --- | --- |
| `id` | `30170100011669` | 한국부동산원 단지 고유번호 |
| `question` | `비슷한 가격대의 더 안전한 지역을 찾아줘` | 사용자 질문 |

예시:

```bash
curl 'http://127.0.0.1:5173/api/property-agent?id=30170100011669&question=비슷한%20가격대의%20더%20안전한%20지역을%20찾아줘'
```

응답은 `agent.answer`, `agent.basis`, `agent.basisGroups`, `agent.suggestedComparisons`, `agent.disclaimer`를 포함한다. `basisGroups`는 가격 근거, 통근 근거, 위험 근거, 생활권 근거, 확인 필요 서류로 나뉘며, 전세 위험 신호 결과는 법적 판정이 아니라 계약 전 확인 체크리스트로 표현한다.

## 지도 구현과 제공자 교체

웹앱 지도는 API 키가 필요 없는 **Leaflet 1.9.4 + OpenStreetMap 타일**을 사용한다. 구현 위치는 `app/app.js`의 `initializeLeafletMap()`이며, 타일 레이어 한 줄만 바꾸면 다른 제공자로 교체할 수 있다. 대전 아파트 단지 레이어는 별도 `apartmentLayer`에 그려지므로, 지도 제공자를 바꿔도 `/api/apartments` 응답 구조는 유지할 수 있다.

- **VWorld**: `L.tileLayer("https://api.vworld.kr/req/wmts/1.0.0/{API_KEY}/Base/{z}/{y}/{x}.png")` — 국토교통부 제공, 발급 키 필요. 공공 서비스 신뢰도 측면에서 1순위 교체 후보.
- **카카오/네이버 지도**: 자체 JS SDK를 사용하므로 Leaflet 마커 로직을 SDK 마커 API로 옮겨야 한다. `renderLeafletMap()`의 마커 데이터(좌표·점수·선택 상태)는 그대로 재사용 가능하다.
- 타일 로딩이 실패하거나 Leaflet 스크립트가 차단된 환경에서는 좌표 비례 분포도 폴백(`renderFallbackMap()`)이 자동으로 동작한다.

API 키가 필요한 제공자는 키를 코드에 하드코딩하지 않고 환경 변수 또는 서버 측 프록시로 주입한다.

## 확장 방향

- 교통: 현재는 ODsay/TMAP 경로 API 어댑터와 집-회사 통근 루트 검증 UI를 구현했다. API 키가 없으면 직선거리 추정으로 동작한다. 배포 단계에서는 키 운영, 호출 캐시, 혼잡도, 첫차·막차, GTFS 기반 라우팅 옵션을 추가한다.
- 생활 시설: 단지 추천은 시설 12종까지의 단지별 직선거리를 쓴다. 다음 단계에서는 직선거리를 도보 경로 시간으로 바꾼다.
- 안전·환경: 현재는 지구대·파출소와 공원 집계만 있다. 다음 단계에서는 대전 CCTV와 대기질 자료를 연결한다.
- 주거: 현재는 2025년 대전 전월세 신고 자료 기반 중앙값과 후보 거래 예시를 제공한다. 다음 단계에서는 월별 증분 갱신과 국토교통부 실거래가 API를 병행한다.
- 주거 지도 레이어: 현재는 대전 아파트 단지 스냅샷을 표시한다. 운영 단계에서는 갱신 배치와 건축물대장·공간데이터 기반 건물 폴리곤 타일을 검토한다.
- 클라이언트: iOS Swift 앱은 `/api/areas`와 `/api/recommendations`를 그대로 소비하는 구조로 확장한다.
- 수익화: 부동산·교통 플랫폼에는 추천 점수 API, 지자체에는 생활권 취약지 리포트 API로 제공한다.
