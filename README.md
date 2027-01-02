# 오늘 환율 (exchange-tool)

`https://exchange.modudot.com/` — 미국 달러·일본 엔(100엔당)·중국 위안·유로 등 주요 통화의 환율과 기준일을 한눈에 보고, 3개월 흐름 차트·환율 계산·목표 환율을 브라우저에서 바로 쓰는 무료 환율 정보 도구입니다. 빌드 도구·프레임워크·외부 차트 라이브러리 없이 HTML/CSS/바닐라 JS로 동작하며 GitHub Pages에 그대로 배포할 수 있습니다.

- 배포 주소(예정): <https://exchange.modudot.com/>
- 저장소: <https://github.com/kmu0201/exchange-tool>
- 기준일: 2026-12-28

## 주요 기능

| 영역 | 내용 |
| --- | --- |
| 관심 통화 환율 카드 | 기본 USD·JPY(100엔당)·CNY·EUR 4개, 14개 통화 중 추가 가능. 카드마다 📌 고정(고정한 통화가 맨 위, localStorage) · 현재 환율 · 기준일 · 전일 대비 등락(▲/↓/–) |
| 환율 계산 | 외화→원 / 원→외화 방향 전환, 통화 선택(기본 USD), 금액 프리셋 칩(10·100·1,000 / 1만·10만·50만·100만), JPY는 100엔당 기준 설명 |
| 환전 우대율 절약액 계산 | 통화·환전 금액(외화/원화)·매매기준율(시장 환율 자동 또는 직접 입력)·스프레드(통화별 대표 참고치, 수정 가능)로 우대율 0·50·80·90·100%별 실제 수수료와 0% 대비 절약액 비교 |
| 해외결제 카드 수수료 비교 | 결제 금액·외화·국제브랜드 수수료(기본 1.0%)·카드사 해외서비스 수수료(기본 0.25%)로 일반 카드와 수수료 0% 트래블카드의 예상 원화 청구액·차액 비교 |
| 환율 흐름 차트 | 통화 선택, 최근 3개월(영업일) ECB 기준 일별 선그래프를 SVG로 직접 그림. 최근값·최고·최저·평균·기간 표시, 실패 시 안내 문구만(가짜 그래프 없음) |
| 함께 보면 좋은 정보 | 화면에 표시 중인 현재 환율(또는 저장 환율)과 3개월 평균(ECB 영업일)의 높낮이(%) + 환전 우대·해외 카드 수수료·주말 기준일·과세환율 팁 4줄(공식 출처·기준일) |
| 목표 환율 | 통화·조건(이상/이하)·목표값 저장(최대 10개, localStorage), 현재 환율과 비교해 도달/미도달/기준일 데이터 없음 배지 |
| 전체 통화 환율 | 14개 통화 목록(8개 표시 + ‘더 보기’ 6개) |

## 환율 데이터와 폴백

1. **1차**: `https://open.er-api.com/v6/latest/KRW` (ExchangeRate-API 무료 엔드포인트, CORS `*`, KRW 기준, `time_last_update_utc`로 기준일 확인) — 14개 통화 모두 제공.
2. **2차(1차 실패 시)**: `https://api.frankfurter.dev/v1/latest?base=KRW` (유럽중앙은행 ECB 기준, CORS `*`) — TWD·VND는 제공되지 않아 해당 카드는 ‘–’로 표시.
3. **둘 다 실패**: `localStorage`(`modudot-exchange-cache-v1`)에 저장해 둔 마지막 성공 환율을 **기준일과 함께** 보여 주고 `실시간 아님` 배지·안내 배너를 붙입니다. 저장된 값도 없으면 숫자를 만들지 않고 오류 안내만 표시합니다.
4. **전일 대비**: `api.frankfurter.dev`의 최근 10일 KRW 기준 시계열에서 직전 영업일 값을 받아 비교합니다(기준은 카드 툴팁·문구에 명시). 가져오지 못하면 이전 저장 스냅샷(기준일이 다를 때)을 쓰고, 그것도 없으면 ‘전일 대비 –’.
5. **3개월 차트·평균**: `https://api.frankfurter.dev/v1/{start}..{end}?base={CODE}&symbols=KRW` (최근 92일). ECB는 토·일·공휴일에 고시하지 않아 그날은 점이 없습니다.

## 구성

```
index.html                     오늘 환율 홈 (관심 통화·환율 계산·우대율·카드 수수료·차트·인사이트·목표 환율·전체 통화·FAQ)
guide-exchange-rate.html       가이드 — 환율 읽는 법·100엔당·환전 우수·해외 카드 수수료·주말 기준일·과세환율
about.html / privacy.html / terms.html / 404.html
styles.css                     모두닷 공통 스타일 + 오늘 환율 컴포넌트 (320~1280px 반응형)
core.js                        순수 계산 코어 — API 응답 파싱, 환산, 우대율·카드 수수료 계산, 통계, 차트 좌표, 목표 판정 (DOM·fetch·저장소 없음)
app.js                         화면 동작 — 환율 로딩·폴백, 카드·차트(SVG)·계산·목표 환율·보드
pwa.js / sw.js                 오프라인 캐시 서비스 워커(v1)·등록 스크립트 (앱 설치는 모두닷 통합 앱)
favicon.svg · icon-*.png · apple-touch-icon.png
CNAME robots.txt sitemap.xml ads.txt _config.yml   (GitHub Pages Jekyll exclude: tests/·README.md 등 개발 파일 미배포)
portable/duty-calc/            격리 폴더 — 해외직구 관세·부가세 계산(규정표·출처·calc.js·fragment.html·가이드). 사이트에서 링크하지 않음
tests/
  check-site.py                정적 검사 (메타·SEO·드롭다운 8개·FAQ JSON-LD 일치·금지어·격리 폴더·포트 잔재 0)
  browser-check.py             Playwright Chromium 실동작 검사 (API 모의·차단 폴백·계산·차트·목표·반응형·스크린샷)
```

## 상단 이동 바 (3그룹 9개 서비스)

1. 💰 생활·금융 — 생활·금융 계산기 (`calculator.modudot.com`), 계약·서류 점검 (`doccheck.modudot.com`), **오늘 환율(현재 페이지)**
2. 📁 문서·이미지 — 이미지 편집기 · PDF 생성·편집기 · 엑셀·CSV 변환기
3. 💼 비즈니스 — QR 생성기 · SEO·마케팅 도구 · 네트워크·보안 도구

## 광고 슬롯 사전 예약 · 문맥 상호 링크 (2027-01-02)

- 콘텐츠 페이지(`index.html` 3개, `guide-exchange-rate.html` 2개)에 표준 `.ad-slot` 빈 컨테이너를 미리 둡니다. `:empty{display:none}`이라 애드센스 승인 전에는 빈 칸이 전혀 보이지 않고, 광고를 넣으면 `min-height:90px`·상단 `광고` 라벨과 26px 여백이 자동으로 붙습니다(인쇄 시 숨김). 정책 3종(`about`·`privacy`·`terms`)에는 넣지 않습니다.
- `index`·가이드 하단에 `함께 쓰면 좋은 도구` 1줄 카드로 계산기의 **해외주식 양도세·연말정산 카드 25%·해외직구 관부가세** 계산기를 연결합니다(이 사이트에서 직구 세금을 직접 계산하지는 않습니다).
- 전 페이지 푸터는 `© 2027 모두닷.` + `최종 검토일 2027-01-02`, 캐시 버스팅은 `?v=11`·`sw v11`입니다.

## 보안·개인정보 위생

- DOM 렌더링은 `createElement` / `createElementNS` + `textContent`로만 하며 `innerHTML`·`document.write`를 쓰지 않습니다.
- `app.js`의 `fetch`는 환율 API 2곳(`open.er-api.com`, `api.frankfurter.dev`)에만 사용합니다. 입력한 금액은 서버로 전송하지 않습니다.
- `localStorage`는 관심 통화·고정(`modudot-exchange-interests-v1`), 목표 환율(`modudot-exchange-targets-v1`, 최대 10개), 마지막 환율 캐시(`modudot-exchange-cache-v1`)에만 사용합니다.
- 외부 스크립트는 Google AdSense 하나뿐이며, `target="_blank"` 링크에 `rel="noopener noreferrer"`를 붙였습니다.
- 환율 API·AdSense 외의 외부 요청은 없습니다(차트·아이콘 모두 로컬).

## 검증 실행

```bash
# 정적 검사
python3 tests/check-site.py

# 로컬 서버 + Playwright(Chromium) 실동작 검사 (서버는 스크립트가 직접 띄우고 내립니다)
PLAYWRIGHT_BROWSERS_PATH=/workspace/.cache/ms-playwright \
LD_LIBRARY_PATH=/workspace/.browser-libs/usr/lib/x86_64-linux-gnu \
python3 tests/browser-check.py
```

브라우저 검사는 실제 API 대신 고정 응답을 모의해 결정적으로 검증하고(환율 카드·기준일·등락·고정·환율 계산·우대율 절약액·카드 수수료 비교·차트 SVG·평균 대비 인사이트·목표 환율 도달/미도달·전체 보드), API 차단 시 폴백(저장 환율 ‘실시간 아님’ / 캐시 없음 오류)과 차트 실패 안내를 확인합니다. 마지막에 실제 API 2곳에 한 번씩 요청해 응답·기준일을 확인합니다. 스크린샷은 `/workspace/modudot-verify/exchange-desktop.png`, `exchange-mobile390.png`, `exchange-convert.png`, `exchange-insights.png`로 저장합니다.

## 배포

`main` 브랜치에 푸시한 뒤 GitHub Pages를 켜면 `https://exchange.modudot.com/`로 배포됩니다(저장소 루트의 `CNAME` 파일에 `exchange.modudot.com` 한 줄). Cloudflare DNS에 `exchange` CNAME → `kmu0201.github.io`(DNS only) 레코드가 필요합니다. 주소를 바꿀 때는 `CNAME`·`sitemap.xml`·`robots.txt`·`canonical`·`og:url`을 함께 수정하세요.
