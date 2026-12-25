# 개발 기록을 어디에 띄울까 (2026-12-25 조사)

**서버를 띄우는 것이 맞다.** 팀원의 프롬프트와 개발 시간은 각자 PC에만 있어서, 한곳에 모으려면 항상 켜진 받는 곳이 필요하다.
다만 순서는 **이 PC로 1~2주 써 보고 → 팀원이 실제로 쓰면 월 $7 서버로 옮기기**를 권한다. 아직 배포·가입·결제는 하지 않았다.

## 비교

금액은 공식 요금표에서 확인한 달러 기준이며 세금·도메인은 별도다.

| 방법 | 월 비용 | 이 PC를 꺼도 되나 | 기록 보존 | 우리에게 맞나 |
|---|---|---|---|---|
| **지금처럼 이 PC만** | $0 | 아니요 | 이 PC | 이 PC 기록과 커밋만 보임. 팀원 프롬프트·시간은 안 들어옴 |
| **이 PC + Cloudflare 임시 주소** | $0 | 아니요 | 이 PC | **시험용 추천.** 가입·도메인 없이 https 주소가 생김. 켤 때마다 주소가 바뀌어 팀원이 다시 입력해야 함. Cloudflare도 시험·개발용이라고 안내 |
| 이 PC + Cloudflare 고정 주소 | $0(50명까지) + 도메인 | 아니요 | 이 PC | 도메인이 있으면 좋음 |
| 이 PC + Tailscale | 비상업용 $0(6명까지), 업무용 1인당 $8 | 아니요 | 이 PC | 팀원 모두 앱 설치 필요. 창업팀 업무는 무료 조건(비상업용)에 맞지 않을 수 있음 |
| **AWS Lightsail 1GB** | **$7** | 예 | 서버 디스크 40GB | **계속 쓸 때 추천.** 지금 구조를 고치지 않고 그대로 옮길 수 있음 |
| Fly.io 512MB + 디스크 3GB | 약 $4.1 | 예 | 볼륨(자동 백업 없음) | 가장 쌈. 컨테이너로 다시 꾸려야 함 |
| Railway Hobby | 최소 $5, 쓴 만큼 | 예 | 볼륨 | 컨테이너로 다시 꾸려야 함 |
| Render 512MB + 디스크 3GB | 약 $7.75 | 예 | 디스크 | 컨테이너로 다시 꾸려야 함. 무료는 파일이 지워져 쓸 수 없음 |
| Azure App Service B1(리눅스, 한국 중부) | 약 $13 | 예 | 네트워크 폴더 | **맞지 않음.** 공식 문서가 SQLite 같은 파일 DB를 지원하지 않는다고 적음. 쓰려면 DB를 바꿔야 함 |

확인하지 못한 것: Hetzner 최저 요금, 1GB 메모리로 충분한지(옮긴 뒤 실제로 재야 함).

## 띄우기 전에 정할 것

1. **프롬프트 원문이 인터넷에 있는 서버로 올라간다.** 비밀값은 보내기 전에 가리지만 완벽하지 않다. 팀원에게 무엇이 기록되는지 알리고 동의를 받는다.
2. **리얼리티뷰는 비공개 저장소다.** 이 화면을 여는 사람은 리얼리티뷰의 바뀐 코드도 보게 된다. 새 서버에는 읽기만 되는 GitHub 토큰도 따로 넣어야 한다.
3. 밖에서 들어오는 사람은 각자 로그인한다. 관리자가 프로젝트를 주기 전에는 아무것도 보이지 않는다.

## 방법 1. 이 PC + 임시 주소 (시험용)

아직 이 PC에서 실행해 보지 않았다. 명령은 공식 문서의 것이다.

1. WSL에 cloudflared를 설치한다: https://pkg.cloudflare.com/index.html
2. `개발 기록 열기.bat`으로 서버를 켠다.
3. 터미널에서 주소를 만든다. 이 주소로 들어온 사람은 이 PC에서 열어도 로그인해야 한다. `--http-host-header` 같은 선택지는 붙이지 않는다.
   ```bash
   cloudflared tunnel --url http://127.0.0.1:8791
   ```
4. 이 PC에서 http://127.0.0.1:8791 의 '관리'를 열어 팀원을 추가하고, 초대 링크 앞부분을 나온 `https://….trycloudflare.com` 주소로 바꿔 보낸다.

이 PC가 꺼지거나 절전에 들어가면 화면도 멈춘다. 그동안 팀원 PC에 쌓인 기록은 다시 켜면 이어서 들어온다.

## 방법 2. Lightsail (계속 쓸 때)

1. Lightsail에서 Ubuntu 24, IPv4 포함 1GB($7)를 만든다.
2. 이 PC에서 관리자 두 명의 비밀번호를 초대 링크로 먼저 정한 뒤, `devboard` 폴더를 `data/repos`만 빼고 옮긴다. 사용자와 권한은 `data/devboard.db`에 있다. 옮긴 뒤 `chmod -R go= devboard/data`로 다른 계정이 못 읽게 한다.
3. 비공개 저장소를 읽을 GitHub 토큰(읽기 전용, realityview-ai 한 개만)을 서버의 git에 등록한다.
4. `--no-local`을 꼭 붙여 켠다. 서버에는 읽을 대화가 없고, 이 선택지가 있어야 누구든 로그인을 받는다. 빼면 앞에 둔 프로그램의 설정에 따라 바깥사람이 관리자로 들어올 수 있다. 이 PC도 다른 팀원처럼 `collect.py`로 보낸다.
5. https는 Cloudflare 고정 주소나 Caddy로 붙인다. 서버 포트를 인터넷에 바로 열지 않는다.

## 출처

[Lightsail](https://aws.amazon.com/lightsail/pricing/) · [Cloudflare Zero Trust](https://www.cloudflare.com/plans/zero-trust-services/) · [Cloudflare 임시 주소](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/) · [Tailscale](https://tailscale.com/pricing) · [Railway](https://docs.railway.com/pricing) · [Fly.io](https://docs.fly.io/about/pricing) · [Render](https://render.com/pricing) · [Azure 가격 API](https://prices.azure.com/api/retail/prices) · [Azure SQLite 안내](https://github.com/Azure/app-service-linux-docs/blob/master/Things_You_Should_Know/things_you_should_know.md)

조사 원문: `orchestra/runs/2026-12-25-devboard-hosting/sol.md`
