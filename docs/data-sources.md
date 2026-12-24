# MoveValue 데이터 소스 계획

MoveValue는 실제 공공데이터 스냅샷을 사용하며 대상 지역은 대전광역시 5개 구다. 국토교통부 2025년 대전 전월세 신고 자료로 생활권별 주거비 중앙값과 표시용 거래 예시를 만들고, 병원·학교·공원 좌표를 생활권 반경으로 집계한다. 치안시설은 경찰청 지구대·파출소 주소로 집계한다. 대전 CCTV와 대기질은 연결한 자료가 없어 비워 둔다. 통근시간은 대중교통 경로 API를 우선 사용하고, 키가 없으면 직선거리로 추정한다.

## 2026-06-26 API 연동 가능성 조사

| 데이터/API | 공식 근거 | 연동 가능 여부 | MoveValue 반영 |
| --- | --- | --- | --- |
| 국토교통부 아파트 매매 실거래가 상세 자료 | 공공데이터포털 `15126468`, 법정동 앞 5자리와 계약년월 6자리로 조회, REST/XML, 실시간, 무료 | 가능 | `api/real_estate_price_adapters.py` 구현. `MOLIT_SERVICE_KEY` 또는 `MOLIT_APT_TRADE_KEY` 필요 |
| 국토교통부 아파트 전월세 실거래가 자료 | 공공데이터포털 `15126474`, 법정동 코드와 계약년월로 조회, 동/호정보 미제공 | 가능 | `api/real_estate_price_adapters.py` 구현. `MOLIT_SERVICE_KEY` 또는 `MOLIT_APT_RENT_KEY` 필요 |
| 공동주택가격정보 | 공공데이터포털 `15124003`, 공동주택 가격정보를 REST API로 json/xml 반환 | 가능 | 키 감지와 데이터 상태 고지 구현. PNU/공시가격 식별자 매핑 확장 예정 |
| 주택 공시가격 파일 | 공공데이터포털 `3073746`, 2025.01.01 기준 공동주택 호별 공시가격 대용량 CSV | 가능하나 대용량 처리 필요 | 선정 후 배치 파이프라인으로 검토 |
| 건축HUB 건축물대장정보 서비스 | 공공데이터포털 `15134735`, 총괄표제부, 표제부, 층별개요, 전유부, 지역지구구역 등 제공 | 가능 | 건축연도/층수/용도지역/위반건축물 검증 확장 예정 |
| VWorld Geocoder API | 주소를 좌표로 변환, 일 40,000건, API 요청 실시간 사용 조건 | 가능 | `VWORLD_API_KEY` 항목 추가. Kakao와 병행하는 주소-좌표 보정 후보 |
| Kakao Local 주소 검색 API | REST API 키로 주소 검색, JSON/XML 응답 | 가능 | `api/route_adapters.py` 구현. `KAKAO_REST_API_KEY` 필요 |
| ODsay 대중교통 길찾기 API | 출발/도착 경위도 좌표로 대중교통 경로 반환 | 가능 | `api/route_adapters.py` 구현. `ODSAY_API_KEY` 필요 |
| TMAP 대중교통 API | 버스, 지하철 등 대중교통 경로와 보행 구간 제공 | 가능 | `api/route_adapters.py` 구현. `TMAP_APP_KEY` 필요 |
| 한국부동산원 공동주택 단지 식별정보 | 공공데이터포털 `15106861`, 단지명, 주소, 세대수, 동수, 사용승인일 제공. 좌표·난방·주차는 없음 | 가능, 키 불필요 | `scripts/build_apartment_snapshot.py`로 대전 단지 1,047곳 반영 |
| 국토교통부 실거래가 공개시스템 전월세 CSV | 주택유형별 연간 파일. 시군구, 도로명, 면적, 보증금, 월세 제공 | 가능, 키 불필요 | `scripts/build_real_dataset.py`로 2025년 대전 자료 집계 |
| 소상공인시장진흥공단 상가(상권)정보 | 공공데이터포털 `15083033`, 지번·도로명 주소와 경위도 제공 | 가능, 키 불필요 | 단지 좌표와 병원 위치에 사용 |
| 경찰청 전국 지구대·파출소 주소 현황 | 공공데이터포털 `15077036` | 가능, 키 불필요 | 치안시설 집계에 사용 |
| OpenStreetMap | ODbL. 출처 표시 필요 | 가능, 키 불필요 | 단지 좌표 보완, 역·학교·공원 위치에 사용 |
| 전국도시철도역사정보표준데이터 | 공공데이터포털 `15013205`, 역사명, 노선, 환승, 위도/경도, 주소 제공 | 가능 | 현재 생활권 대표역 검증에 활용 가능, 향후 전국 확장 데이터 |
| 국가교통 데이터 오픈마켓 | 공공/민간 교통 데이터 유통 플랫폼 | 가능 | 선정 후 혼잡도/이동수요/민간 교통 데이터 구매·연계 후보 |

실제 키 값은 코드와 문서에 저장하지 않는다. 필요한 환경변수는 `.env.example`에만 정리했다.

## 현재 구현 데이터

| 구분 | 데이터 | 활용 | 구현 상태 |
| --- | --- | --- | --- |
| 주거 비용 | 국토교통부 실거래가 공개시스템 대전 전월세 2025 (아파트·연립다세대·단독다가구·오피스텔) | 월세, 보증금, 전세 중앙값, 전월세 예시 | `scripts/build_real_dataset.py`에서 다운로드·정규화. 지번·건물명·도로명 제외 |
| 아파트 단지 | 한국부동산원 공동주택 단지 식별정보 + 상가정보·OpenStreetMap 좌표 | 지도 위 아파트 단지 위치, 세대수, 동수, 사용승인일 표시 | `scripts/build_apartment_snapshot.py`, `api/apartment_adapters.py`, `/api/apartments` 구현. 1,068곳 중 1,047곳 수록 |
| 부동산 가격 | 국토교통부 아파트 매매·전월세 실거래가 API | 단지 상세 클릭 시 최근 매매가·전세가·월세 live 보정 | `api/real_estate_price_adapters.py` 구현. 공공데이터포털 키가 있으면 법정동 코드+계약년월로 조회, 키/매칭 없으면 생활권 기반 추정 폴백 |
| 역 좌표 | OpenStreetMap 대전 도시철도·철도역 24곳 | 생활권에서 가장 가까운 역과 거리, 역 이름 검색 | `scripts/build_real_dataset.py` |
| 통근 시간 | ODsay 대중교통 경로 API 어댑터 + 직선거리 추정 | 생활권별 목적지 통근시간 | `ODSAY_API_KEY` 또는 `MOVEVALUE_ODSAY_API_KEY` 설정 시 API 호출, 키가 없거나 실패하면 `10분 + 1km당 2.9분` 추정 |
| 사용자 통근 루트 | Kakao 주소 검색 + ODsay/TMAP 대중교통 경로 API | 사용자가 입력한 집·회사 간 실제 경로, 환승, 도보, 요금 확인 | `api/route_adapters.py` 런타임 호출. 키가 없으면 후보지·목적지명/좌표 입력과 거리 기반 폴백 |
| 생활 SOC | 상가정보의 병원급 의료기관, OpenStreetMap 초·중·고와 공원 | 반경 1.6km 병원·학교·공원 접근성 점수 | `scripts/movevalue_adapters.py`에서 반경 집계 |
| 단지별 시설 거리 | 상가정보의 편의점·슈퍼마켓·카페·약국·병원급 의료기관·동물병원·세탁소·헬스장·독서실, OpenStreetMap 역·초중고·공원 | 단지 추천의 생활 조건 점수, 상세 화면의 맞음/안 맞음 | `scripts/build_apartment_snapshot.py`가 단지마다 종류별 가장 가까운 한 곳의 이름과 직선거리를 `nearby`에 저장 |
| 치안시설·공원 | 경찰청 지구대·파출소 주소, OpenStreetMap 공원 | 상세 화면 표시. 치안시설 수는 추천 점수에 넣지 않음 | `scripts/movevalue_adapters.py`. CCTV·대기질은 비어 있음 |
| 구별 범죄 발생 | 경찰청 범죄 발생 지역별 통계 2025, 행정안전부 주민등록인구 2025년 말 | 대전 5개 구의 인구 10만 명당 건수 표시 | `scripts/build_district_statistics.py`. 추천 점수에 넣지 않음 |

## 어댑터 구현 상태

### 통근시간 어댑터

- 구현 파일: `scripts/movevalue_adapters.py`
- 기본 동작: `ODSAY_API_KEY`가 있으면 `searchPubTransPathT` 방식의 출발지·도착지 좌표 기반 대중교통 경로 시간을 요청한다.
- 폴백: 키가 없거나 특정 목적지 호출이 실패하면 직선거리로 추정한다.
- 산출 필드: `commuteMinutes`, `evidence.commuteSource`, `evidence.commuteMode`, `evidence.commuteFallbackUsed`, `evidence.commuteFallbackDestinations`
- 현재 재생성 결과: 로컬 환경에 API 키가 없어 50개 생활권 모두 `distance_estimate`로 기록했다. 키를 넣고 다시 실행하면 같은 `data/areas.actual.json` 형식으로 갱신된다.

### 사용자 통근 루트 어댑터

- 구현 파일: `api/route_adapters.py`
- 주소 검색: `KAKAO_REST_API_KEY` 또는 `MOVEVALUE_KAKAO_REST_API_KEY`가 있으면 Kakao Local API로 주소를 좌표화한다.
- 경로 계산: `ODSAY_API_KEY` 또는 `TMAP_APP_KEY`가 있으면 실제 대중교통 경로 API를 호출한다.
- 폴백: 키가 없거나 호출 실패 시 거리 기반 추정 경로를 반환하되, 응답의 `provider=fallback`, `mode=estimated_fallback`, `notice`, `errors`로 한계를 표시한다.
- 산출 필드: `summary.totalMinutes`, `summary.transferCount`, `summary.totalWalkMeters`, `summary.fare`, `steps`, `coordinates`

### 생활 SOC 어댑터

- 구현 파일: `scripts/movevalue_adapters.py`
- 집계 반경: 생활권 중심 기준 1,600m. 중심은 그 생활권에 있는 아파트 단지 좌표의 세대수 가중 평균이다.
- 한계: 시설 수와 거리는 단지가 아니라 생활권 중심에서 잰 값이다. 둔곡 생활권은 반경 안에 시설이 없어 점수가 0이다. 단지 추천은 이 값 대신 아래 단지별 거리를 쓴다.
- 집계 항목: 병원급 의료기관, 초·중·고, 공원
- 점수화: 카테고리별 반경 내 시설 수, 가장 가까운 시설까지의 거리, 환승 노선 수 보조치를 결합해 `serviceScore`/`socScore`로 저장한다.
- 산출 필드: `socSummary`, `evidence.socSource`, `evidence.socCounts`, `evidence.socNearestFacilities`, `evidence.socFacilityRecords`

### 단지별 시설 거리

- 구현 파일: `scripts/build_apartment_snapshot.py`
- 단지에서 가장 가까운 시설까지의 직선거리 중앙값: 편의점 95m, 카페 96m, 슈퍼마켓 109m, 세탁소 150m, 약국 188m, 헬스장 230m, 초·중·고 307m, 공원 429m, 동물병원 433m, 병원 871m, 역 1,057m
- 편의점은 거의 모든 단지가 400m 안에 있어 단지를 가르는 힘이 약하다. 그래서 시설마다 기준 거리를 다르게 두고 화면에서 바꿀 수 있게 했다.
- 한계: 실제 걷는 거리보다 짧다. 288곳은 단지 위치가 대략값이라 보통 100m, 많게는 500m까지 다를 수 있고 목록과 상세 화면에 표시한다. 영업 여부와 영업시간은 확인하지 않는다.

### 매물 단위 전월세 예시

- 구현 파일: `scripts/build_real_dataset.py`
- 원천: 국토교통부 실거래가 공개시스템 대전 전월세 2025년 CSV
- 추출 기준: 생활권 법정동별 15~85㎡ 거래 중 월세 중앙값에 가까운 월세 예시 최대 3건과 전세 중앙값에 가까운 전세 예시 1건
- 개인정보·상세 위치 보호: 지번, 건물명, 도로명은 제외하고 계약월, 법정동, 전월세 구분, 면적, 보증금, 월세, 주택유형, 층만 저장
- 산출 필드: `rentExamples`, `evidence.rentExampleCount`, `evidence.rentExamplePrivacy`

### 대전 아파트 단지 지도 레이어

- 구현 파일: `api/apartment_adapters.py`, `scripts/build_apartment_snapshot.py`
- 원천: 한국부동산원 `공동주택 단지 식별정보`(2026-08-31 기준). 좌표가 없어 상가정보와 OpenStreetMap에서 같은 필지나 도로명주소의 좌표를 찾아 붙인다.
- API 키: 필요 없다. `/api/apartments`는 `data/apartments.daejeon.snapshot.json`을 읽는다.
- 현재 저장소 스냅샷: 1,068곳 중 1,047곳. `coordinatePrecision`이 `building`인 759곳은 같은 필지나 건물의 좌표이고, `street`인 288곳은 같은 도로의 건물번호로 추정한 대략 위치다. 위치를 찾지 못한 21곳은 `meta.withoutCoordinates`에 적고 지도에서 뺀다.
- 산출 필드: `id`, `name`, `address`, `district`, `dong`, `jibun`, `lat`, `lng`, `coordinatePrecision`, `households`, `buildingCount`, `approvalDate`
- 비어 있는 값: 난방, 주차, 관리방식, 연면적은 원천에 없다. 화면에는 정보 없음으로 표시한다.
- 지도 응답: `/api/apartments?bounds=south,west,north,east&zoom=11&cluster=true`는 현재 지도 화면 안의 단지 또는 클러스터를 반환한다.

### 부동산 상세 대시보드

- 구현 파일: `api/property_model.py`, `api/property_adapters.py`, `api/real_estate_price_adapters.py`, `app/app.js`
- 원천 실데이터: 한국부동산원 단지 기본 정보와 2025년 대전 전월세 신고 자료의 생활권 집계
- live 보정 실데이터: 국토교통부 아파트 매매 실거래가 상세 자료와 아파트 전월세 실거래가 자료. `MOLIT_SERVICE_KEY`, `MOLIT_APT_TRADE_KEY`, `MOLIT_APT_RENT_KEY`, `PUBLIC_DATA_API_KEY` 중 키가 있으면 법정동 코드와 계약년월로 최근 9개월을 조회하고 단지명 매칭 기록을 가격에 반영한다.
- 연계 예정 실데이터: 공동주택 공시가격, 건축물대장, VWorld 지오코더/용도지역. 공시가격은 키 감지까지 구현했고, 값 보정은 PNU/공시가격 식별자 매핑 후 진행한다.
- 지도 표시: `/api/apartments`의 `features[].pricePreview`가 단지별 추정 매매가, 전세가율, 위험 신호 등급, 목적지 기준 통근시간을 포함한다. 화면에서는 라벨을 매매가·전세가율·위험도·통근시간으로 바꿔 볼 수 있다.
- 상세 응답: `/api/property-detail?id=30170100011669`이 기본 정보, 가격 정보, 가격 API 연계 상태, 12개월 거래 추이, 전세 위험 신호, 계약 전 확인 체크리스트, 생활권 정보, SOC 반경, AI 요약, 데이터 연계 상태를 반환한다.
- AI Agent: `/api/property-agent?id=30170100011669&question=...`이 전세 안전성, 추천 이유, 더 안전한 비교 후보 질문에 답하고 `가격 근거 / 통근 근거 / 위험 근거 / 생활권 근거 / 확인 필요 서류`로 근거를 구조화한다.
- 데이터 고지: 매매·전월세 live API 키가 없거나 단지명 매칭 기록이 없으면 생활권 전월세 집계 기반 추정값으로 생성한다. 화면의 `가격 API 연계 상태`와 `데이터 연계 상태`에서 실데이터/live/추정/연계 예정 여부를 구분한다.
- 위험 신호: 전세가율, 공시가격 대비 보증금, 주변 전세 중앙값 대비, 변동성, 건축물 노후도, 등기부 권리관계 미입력 여부를 점수화하고 등기부·보증보험·체납·신탁·위반건축물·전입/확정일자 확인 항목을 제공하되 법적 판정으로 표현하지 않는다.

### live API 검증 스크립트

- 구현 파일: `scripts/verify_live_integrations.py`
- 확인 범위: Kakao 주소 검색, ODsay/TMAP 통근 경로, 국토교통부 매매·전월세 실거래가 live 보정
- 출력 원칙: 환경변수 설정 여부와 `mode=live_api`/폴백 상태만 표시하며 API 키 값은 출력하지 않는다.
- 실행 예시:

```bash
KAKAO_REST_API_KEY=... ODSAY_API_KEY=... TMAP_APP_KEY=... MOLIT_SERVICE_KEY=... \
  python3 scripts/verify_live_integrations.py
```

### 치안시설·공원 어댑터

- 구현 파일: `scripts/movevalue_adapters.py`
- 집계 반경: 생활권 중심 기준 1,800m
- 집계 항목: 지구대·파출소, 공원. 시설 수와 가장 가까운 곳까지의 거리를 저장한다. 지구대·파출소 일부는 도로명 건물번호로 추정한 위치다.
- 비어 있는 값: 대전 CCTV와 대기질은 자료를 연결하지 않아 `null`이다. 0이나 추정 점수로 채우지 않는다. `PUBLIC_CCTV_API_KEY`를 넣으면 상세 화면에서 CCTV를 조회할 수 있다.
- 산출 필드: `safetyEnvSummary`, `evidence.safetyEnvSource`, `evidence.safetyEnvCounts`

## 우선 연계 데이터

| 구분 | 데이터 | 활용 목적 | 제공/근거 |
| --- | --- | --- | --- |
| 주거 비용 | 국토교통부 아파트 전월세 실거래가 자료 | 월세·보증금 수준, 주거비 예측 | 공공데이터포털 |
| 주거 비용 | 국토교통부 아파트 매매 실거래가 상세 자료 | 매매가, 주거비 지표 보정 | 공공데이터포털 |
| 위치 변환 | 브이월드/국토교통부 지오코더 API | 주소-좌표 변환, 생활권 매핑 | VWorld, 공공데이터포털 |
| 교통 접근성 | 전국도시철도역사정보표준데이터 | 역 위치, 환승, 노선 접근성 | 공공데이터포털, 철도산업정보센터 |
| 교통 데이터 유통 | 국가교통 데이터 오픈마켓 | 교통 수요·이동·민간 데이터 구매/판매 연계 | 국가교통 데이터 오픈마켓 |
| 행정·정책 | 국토교통부 데이터 통합채널 | 국토교통 데이터 탐색, 정책·활용사례 확인 | 국토교통부 |

## 데이터 결합 구조

1. 실거래가 데이터를 법정동·월 단위로 수집한다.
2. 지오코더로 매물·역·생활시설 주소를 좌표화한다.
3. 도시철도 역사와 교통 데이터로 통근 목적지까지의 이동시간·환승 가능성을 산출한다. 현재는 대중교통 경로 API 어댑터와 직선거리 추정을 함께 둔다.
4. 병의원, 학교, 공원 좌표를 생활권 반경으로 집계해 생활 SOC 접근성 점수로 결합한다.
5. 치안시설과 공원을 반경으로 집계해 상세 화면에 보여준다. 추천 점수에는 공원 접근성만 쓴다.
6. 대전 아파트 단지 좌표를 지도 레이어로 겹쳐 생활권 추천 결과 주변의 실제 주거 후보 밀도를 확인한다.
7. 사용자가 단지를 클릭하면 공개 단지정보, 생활권 전월세 집계, 선택적으로 국토교통부 실거래가 live 보정 결과를 결합해 상세 대시보드와 전세 위험 신호 점검 결과를 보여준다.
8. 사용자의 예산, 통근 목적지, 가구 유형, 접근성 우선순위에 맞춰 설명 가능한 점수를 제공한다.

## 화면 내 데이터 근거 공개

웹 서비스의 "데이터 근거" 섹션은 `GET /api/areas` 응답의 `evidence` 필드를 그대로 표로 렌더링한다. 생활권별 매칭 거래 건수(총 63,313건), 법정동 범위, 월세·보증금·전세 중앙값, 반경 1.6km 생활 SOC 집계, 반경 1.8km 치안시설·공원 집계가 화면에서 확인되며, 실거래 예시 `rentExamples`는 같은 API 응답에 들어 있다.

## 프로토타입 데이터 한계

`data/areas.actual.json`은 실제 전월세 파일에서 생성한 현재 프로토타입의 기본 데이터다. `data/neighborhoods.json`은 이전 화면 흐름 검증용 샘플로만 남겨두며, 추천 웹앱과 API는 `areas.actual.json`을 우선 사용한다.

현재 한계는 다음과 같다.

- 주거비 중앙값은 네 가지 주택유형과 공공임대 거래를 함께 집계한 값이다. 아파트만의 시세와 다를 수 있다. 보증금이 월세 240개월치를 넘는 준전세 5,197건은 월세 중앙값에서 뺐다. 섞으면 용산 생활권이 월 11만원(보증금 3억 1,702만원)으로 보인다.
- 생활권 통근시간은 API 키가 없으면 직선거리 추정이고, 사용자 통근 루트도 키가 없으면 거리 기반 추정이다.
- 시설 집계는 생활권 중심 기준이다. 8개 단지(620세대)는 중심에서 1.6km를 벗어나 시설 점수를 비워 둔다.
- 단지별 매매가·전세가는 국토교통부 API 키가 없거나 단지명이 맞는 거래가 없으면 생활권 집계로 만든 추정값이다. 화면에 추정으로 표시하고 전세 위험 판정에서 제외한다.
- 공동주택 공시가격은 PNU/식별자 매핑 전이라 실제 값이 아니다.

이 한계는 웹 화면의 데이터 근거, 통근 루트 안내, 가격 API 연계 상태에도 표시한다.

## 참고 URL

- 국토교통부 아파트 전월세 실거래가: https://www.data.go.kr/data/15126474/openapi.do
- 국토교통부 아파트 매매 실거래가 상세 자료: https://www.data.go.kr/data/15126468/openapi.do?recommendDataYn=Y
- VWorld Geocoder API: https://www.vworld.kr/dev/v4dv_geocoderguide2_s001.do
- 전국도시철도역사정보표준데이터: https://www.data.go.kr/data/15013205/standard.do
- 국가교통 데이터 오픈마켓: https://www.bigdata-transportation.kr/
- 국토교통부 데이터 통합채널: https://data.molit.go.kr/
- ODsay 대중교통 길찾기 API 가이드: https://lab.odsay.com/guide/guide
- TMAP 대중교통 API: https://openapi.sk.com/products/detail?menuSeq=492&svcSeq=59
- Kakao Local 주소 검색 API: https://developers.kakao.com/docs/latest/ko/local/dev-guide#address-coord
- 국토교통부 실거래가 공개시스템 자료 제공: https://rt.molit.go.kr/pt/xls/xls.do?mobileAt=
- 한국부동산원 공동주택 단지 식별정보: https://www.data.go.kr/data/15106861/fileData.do
- 소상공인시장진흥공단 상가(상권)정보: https://www.data.go.kr/data/15083033/fileData.do
- 경찰청 전국 지구대·파출소 주소 현황: https://www.data.go.kr/data/15077036/fileData.do
- 경찰청 범죄 발생 지역별 통계: https://www.data.go.kr/data/3074462/fileData.do
- 행정안전부 주민등록인구: https://www.data.go.kr/data/3033254/fileData.do
- OpenStreetMap 저작권과 이용 조건(ODbL): https://www.openstreetmap.org/copyright
