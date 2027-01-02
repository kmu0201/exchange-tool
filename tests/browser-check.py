#!/usr/bin/env python3
"""로컬 HTTP 서버 + Playwright(Chromium)로 '오늘 환율' 전체 동작을 검증한다.

- 환율 API 응답을 고정 픽스처로 모의해 결정적으로 검증 (1차 open.er-api / 2차 frankfurter)
- 관심 통화 카드·고정, 환율 계산(양방향·프리셋·JPY 100엔당), SVG 차트, 평균 대비 인사이트,
  목표 환율(도달/미도달/데이터 없음·최대 10개), 전체 통화 보드, 3그룹 9개 서비스 드롭다운
- API 차단 시: 1차 실패 → 2차 폴백 / 둘 다 실패+캐시 있음 → '실시간 아님' / 캐시 없음 → 오류 안내
- 차트 실패 시 가짜 그래프 없이 안내만 표시
- 포터블 격리 폴더의 calc.js 단위 테스트 (DutyCalc.calcDuty)
- 390×844 첫 화면: 관심 통화 숫자 ≤650px, 환율 계산 입력 ≤844px
- 마지막에 실제 API 2곳에 1회씩 요청해 응답·기준일 확인
- 스크린샷: exchange-desktop.png, exchange-mobile390.png, exchange-convert.png, exchange-insights.png

실행:
  PLAYWRIGHT_BROWSERS_PATH=/workspace/.cache/ms-playwright \
  LD_LIBRARY_PATH=/workspace/.browser-libs/usr/lib/x86_64-linux-gnu \
  python3 tests/browser-check.py
"""
import datetime as dt
import json
import math
import os
import pathlib
import socket
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request

from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parents[1]
TMP = pathlib.Path(tempfile.mkdtemp(prefix="exchange-test-"))
VERIFY = pathlib.Path(os.environ.get("VERIFY_DIR", "/workspace/modudot-verify"))
VERIFY.mkdir(parents=True, exist_ok=True)

errors = []
console_errors = []
blocked_external = []
api_mocked = []
checks = 0

SERVICE_NAMES = ["생활·금융 계산기", "계약·서류 점검", "오늘 환율", "이미지 편집기", "PDF 생성·편집기", "엑셀·CSV 변환기", "QR 생성기", "SEO·마케팅 도구", "네트워크·보안 도구"]
SERVICE_URLS = ["https://calculator.modudot.com/", "https://doccheck.modudot.com/", "https://exchange.modudot.com/",
                "https://imagetool.modudot.com/", "https://pdftool.modudot.com/", "https://sheettool.modudot.com/",
                "https://qrtool.modudot.com/", "https://seotool.modudot.com/", "https://networktool.modudot.com/"]
GROUP_TITLES = ["💰 생활·금융", "📁 문서·이미지", "💼 비즈니스"]

# ---------------------------------------------------------------- fixtures
# 1 KRW = r[CODE] 형식 (API 원본). per_unit = 1/r → 1단위당 원.
ER_PER_UNIT = {
    "USD": 1333.33, "JPY": 8.2447, "CNY": 199.56, "EUR": 1428.57, "GBP": 1706.48, "AUD": 868.06,
    "CAD": 930.23, "CHF": 1547.99, "HKD": 170.33, "SGD": 1027.75, "TWD": 40.36, "THB": 39.28,
    "VND": 0.0515, "NZD": 718.39,
}
FR_PER_UNIT = {
    "USD": 1340.00, "JPY": 8.10, "CNY": 202.00, "EUR": 1420.00, "GBP": 1706.48, "AUD": 868.06,
    "CAD": 930.23, "CHF": 1547.99, "HKD": 170.33, "SGD": 1027.75, "THB": 39.28, "NZD": 718.39,
}
PREV_PER_UNIT = {
    "USD": 1340.00, "JPY": 8.20, "CNY": 200.00, "EUR": 1420.00, "GBP": 1706.48, "AUD": 868.06,
    "CAD": 930.23, "CHF": 1547.99, "HKD": 170.33, "SGD": 1027.75, "THB": 39.28, "NZD": 718.39,
}
ER_FIXTURE = {
    "result": "success", "provider": "https://www.exchangerate-api.com", "documentation": "https://www.exchangerate-api.com/docs/free",
    "time_last_update_unix": 1798416151, "time_last_update_utc": "Mon, 28 Dec 2026 00:02:31 +0000",
    "time_next_update_unix": 1798502781, "base_code": "KRW",
    "rates": {k: 1.0 / v for k, v in ER_PER_UNIT.items()},
}
ER_FIXTURE["rates"]["KRW"] = 1
FR_LATEST_FIXTURE = {
    "amount": 1.0, "base": "KRW", "date": "2026-12-24",
    "rates": {k: 1.0 / v for k, v in FR_PER_UNIT.items()},
}
FR_PREV_FIXTURE = {
    "amount": 1.0, "base": "KRW", "start_date": "2026-12-23", "end_date": "2026-12-24",
    "rates": {
        "2026-12-23": {k: 1.0 / v for k, v in PREV_PER_UNIT.items()},
        "2026-12-24": {k: 1.0 / v for k, v in FR_PER_UNIT.items()},
    },
}


def business_days(start, end):
    d = dt.date.fromisoformat(start)
    e = dt.date.fromisoformat(end)
    out = []
    while d <= e:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += dt.timedelta(days=1)
    return out


CHART_DATES = business_days("2026-09-28", "2026-12-24")


def chart_values(code):
    """display 단위 기준 시계열. 마지막 값 = 현재 표시 환율과 동일."""
    cur1 = ER_PER_UNIT[code]
    n = len(CHART_DATES) - 1
    s_end = math.sin(n / 7.0)
    out = []
    for i in range(len(CHART_DATES)):
        factor = 1.0 + 0.03 * (math.sin(i / 7.0) - s_end)
        out.append(cur1 * factor)
    return out


CHART_STATS = {}
for _c in ["USD", "JPY", "CNY", "EUR", "GBP", "AUD", "CAD", "CHF", "HKD", "SGD", "THB", "NZD"]:
    _vals = chart_values(_c)
    _unit = 100 if _c in ("JPY", "VND") else 1
    _disp = [v * _unit for v in _vals]
    _avg = sum(_disp) / len(_disp)
    CHART_STATS[_c] = {
        "points": len(_disp), "last": _disp[-1], "avg": _avg,
        "max": max(_disp), "maxDate": CHART_DATES[_disp.index(max(_disp))],
        "min": min(_disp), "minDate": CHART_DATES[_disp.index(min(_disp))],
        "vsAvgPct": (_disp[-1] - _avg) / _avg * 100,
    }


def fmt(n, d=2):
    return f"{n:,.{d}f}"


# ---------------------------------------------------------------- helpers
def check(cond, label):
    global checks
    checks += 1
    if cond:
        print("  ✓", label)
    else:
        errors.append(label)
        print("  ✗", label)


def start_server():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    proc = subprocess.Popen(
        [sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1", "--directory", str(ROOT)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.3):
                break
        except OSError:
            time.sleep(0.1)
    return proc, f"http://127.0.0.1:{port}"


def attach(page, tag):
    page.on("pageerror", lambda exc: console_errors.append(f"[{tag}] pageerror: {exc}"))
    page.on("console", lambda msg: console_errors.append(f"[{tag}] console.{msg.type}: {msg.text}")
            if msg.type == "error" and "ERR_FAILED" not in msg.text and "status of 404" not in msg.text else None)


class Mode:
    def __init__(self, primary="ok", secondary="ok", series="ok", prev="ok"):
        self.primary = primary
        self.secondary = secondary
        self.series = series
        self.prev = prev


def make_router(base, mode, tag):
    def route(r):
        url = r.request.url
        if url.startswith(base):
            return r.continue_()
        q = urllib.parse.urlparse(url)
        if q.netloc == "open.er-api.com":
            api_mocked.append(f"{tag}:primary")
            if mode.primary == "ok":
                return r.fulfill(status=200, content_type="application/json",
                                 headers={"access-control-allow-origin": "*"}, body=json.dumps(ER_FIXTURE))
            return r.abort()
        if q.netloc == "api.frankfurter.dev":
            if q.path.endswith("/latest"):
                api_mocked.append(f"{tag}:secondary")
                if mode.secondary == "ok":
                    return r.fulfill(status=200, content_type="application/json",
                                     headers={"access-control-allow-origin": "*"}, body=json.dumps(FR_LATEST_FIXTURE))
                return r.abort()
            params = urllib.parse.parse_qs(q.query)
            base_cur = (params.get("base") or ["KRW"])[0]
            if base_cur == "KRW":
                api_mocked.append(f"{tag}:prev")
                if mode.prev == "ok":
                    return r.fulfill(status=200, content_type="application/json",
                                     headers={"access-control-allow-origin": "*"}, body=json.dumps(FR_PREV_FIXTURE))
                return r.abort()
            api_mocked.append(f"{tag}:chart:{base_cur}")
            if mode.series != "ok":
                return r.abort()
            vals = chart_values(base_cur)
            body = {"amount": 1.0, "base": base_cur, "start_date": CHART_DATES[0], "end_date": CHART_DATES[-1],
                    "rates": {d: {"KRW": v} for d, v in zip(CHART_DATES, vals)}}
            return r.fulfill(status=200, content_type="application/json",
                             headers={"access-control-allow-origin": "*"}, body=json.dumps(body))
        blocked_external.append(url)
        return r.abort()
    return route


def wait_rates(page, state, timeout=8000):
    page.wait_for_function("s => document.documentElement.dataset.ratesState === s", arg=state, timeout=timeout)


def wait_ready(page, timeout=9000):
    page.wait_for_function(
        """() => {
            const d = document.documentElement.dataset;
            const done = v => v === 'ok' || v === 'empty';
            return d.ratesState === 'live' && d.chartState === 'ok' && done(d.convertState)
                && done(d.discountState) && done(d.cardfeeState);
        }""", timeout=timeout)


def overflow_ok(page):
    d = page.evaluate("() => ({doc: document.documentElement.scrollWidth, body: document.body.scrollWidth, w: window.innerWidth})")
    return d, d["doc"] <= d["w"] and d["body"] <= d["w"]


def card_order(page):
    return page.evaluate("() => Array.from(document.querySelectorAll('#rate-cards .rate-card')).map(c => c.dataset.code)")


def set_input(page, sel, val):
    page.fill(sel, val)


# ---------------------------------------------------------------- main
def main():
    proc, base = start_server()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, args=["--no-sandbox"])

            # ================= A. 데스크톱 1280×900 · API 정상 =================
            print("== A. 데스크톱 1280×900 · API 정상(픽스처) ==")
            ctx = browser.new_context(viewport={"width": 1280, "height": 900}, locale="ko-KR")
            page = ctx.new_page()
            attach(page, "desktop")
            mode = Mode()
            page.route("**/*", make_router(base, mode, "desktop"))
            page.goto(f"{base}/index.html", wait_until="load")
            wait_ready(page)

            check(page.title() == "오늘 환율 계산기 · 환전 우대율 80%·90% 절약액, 해외결제 카드 수수료 비교 | 모두닷", f"title ({page.title()})")
            check(page.locator("h1").inner_text().strip() == "오늘 환율", "h1 '오늘 환율'")
            hdr = page.evaluate("""() => { const h = document.querySelector('.site-header'); const c = getComputedStyle(h); const r = h.getBoundingClientRect(); const inner = document.querySelector('.header-inner').getBoundingClientRect(); return {bg: c.backgroundColor, h: Math.round(r.height), inner: Math.round(inner.height), bf: c.backdropFilter || c.webkitBackdropFilter}; }""")
            check(hdr["bg"] == "rgba(11, 37, 69, 0.92)" and "blur(14px)" in hdr["bf"], f"헤더 유리 네이비 rgba(11,37,69,.92)·blur(14px) ({hdr['bg']}, {hdr['bf']})")
            check(hdr["inner"] == 60 and hdr["h"] <= 61, f"헤더 1줄 60px (inner {hdr['inner']} · hairline 포함 {hdr['h']})")
            toggle = page.locator('.nav-tools > summary[aria-controls="modudot-menu-life"]')
            style = toggle.evaluate("el => { const c = getComputedStyle(el); return {bg: c.backgroundColor, color: c.color}; }")
            check(style["bg"] == "rgba(255, 255, 255, 0.1)", f"전체 도구 버튼 무채색 유리 rgba(255,255,255,.10) ({style['bg']})")
            check(style["color"] == "rgb(255, 255, 255)", f"전체 도구 버튼 흰 글씨 ({style['color']})")
            nav_html = page.locator(".site-nav").inner_html()
            order = [nav_html.find('class="pwa-install-btn" href="https://modudot.com/install"'), nav_html.find('<details class="nav-tools">'),
                     nav_html.find('class="nav-link" href="./guide-exchange-rate.html"'),
                     nav_html.find('class="nav-link" href="https://modudot.com/about"'), nav_html.find('id="navMoreToggle"')]
            check(-1 not in order and order == sorted(order), f"헤더 순서 [↓ 설치]·전체 도구·가이드·소개·≡ ({order})")
            inst = page.locator(".site-nav a.pwa-install-btn")
            check(inst.count() == 1 and inst.is_visible() and inst.get_attribute("href") == "https://modudot.com/install",
                  "헤더 [↓ 설치] 항상 보이는 https://modudot.com/install 링크")
            check(inst.evaluate("el => getComputedStyle(el).height") == "32px", "설치 링크 높이 32px")
            toggle.click()
            titles = page.locator("#modudot-menu-life .modudot-menu-title").all_inner_texts()
            check(titles == GROUP_TITLES, f"카테고리 제목 3개 {titles}")
            group_links = page.evaluate("""() => Array.from(document.querySelectorAll('#modudot-menu-life .modudot-menu-group')).map(g => Array.from(g.querySelectorAll('a')).map(a => [a.textContent.trim(), a.getAttribute('href')]))""")
            check(group_links == [
                [["생활·금융 계산기", "https://calculator.modudot.com/"], ["계약·서류 점검", "https://doccheck.modudot.com/"], ["오늘 환율", "https://exchange.modudot.com/"]],
                [["이미지 편집기", "https://imagetool.modudot.com/"], ["PDF 생성·편집기", "https://pdftool.modudot.com/"], ["엑셀·CSV 변환기", "https://sheettool.modudot.com/"]],
                [["QR 생성기", "https://qrtool.modudot.com/"], ["SEO·마케팅 도구", "https://seotool.modudot.com/"], ["네트워크·보안 도구", "https://networktool.modudot.com/"]],
            ], f"3그룹 9개 서비스 링크 구조 {[(g[0][0], len(g)) for g in group_links]}")
            check(page.locator("#modudot-menu-life a:visible").count() == 9, "열린 드롭다운에 9개 항목 표시")
            check(page.locator('#modudot-menu-life a[aria-current="page"]').inner_text().strip() == "오늘 환율", "현재 페이지 '오늘 환율' 표시")
            check(page.locator("#modudot-menu-life a").last.inner_text().strip() == "네트워크·보안 도구", "네트워크·보안 도구 맨 끝 유지")
            page.keyboard.press("Escape")
            check(not page.locator("#modudot-menu-life").is_visible(), "Escape로 드롭다운 닫힘")

            # 상태·출처·기준일
            status_txt = page.locator("#rate-status").inner_text()
            check("실시간 환율" in status_txt and "2026-12-28" in status_txt and "open.er-api.com" in status_txt, f"상태 문구: {status_txt}")
            check(page.locator("#source-badge").inner_text().strip() == "실시간", "배지 '실시간'")
            check(page.locator("#rate-date").inner_text().strip() == "2026-12-28 기준", "기준일 2026-12-28 기준")
            check(page.locator("#rate-banner").is_hidden(), "정상일 때 폴백 배너 숨김")

            # 관심 통화 카드
            check(card_order(page) == ["USD", "JPY", "CNY", "EUR"], f"기본 관심 통화 4개 순서 {card_order(page)}")
            def num_text(code):
                return page.locator(f"#card-{code} .rate-num").inner_text().strip()
            check(num_text("USD") == "1,333.33", f"USD 환율 표시 {num_text('USD')}")
            check(num_text("JPY") == "824.47", f"JPY 100엔당 표시 {num_text('JPY')}")
            check("100엔당" in page.locator("#card-JPY .rate-sub").inner_text(), "JPY 카드 '100엔당' 표기")
            check(num_text("CNY") == "199.56" and num_text("EUR") == "1,428.57", f"CNY {num_text('CNY')} · EUR {num_text('EUR')}")
            check("2026.12.28 기준" in page.locator("#card-USD .rate-date").inner_text(), "카드 기준일 표시")
            usd_ch = page.locator("#card-USD .rate-change")
            check(usd_ch.get_attribute("data-change") == "down" and "0.50%" in usd_ch.inner_text() and "↓" in usd_ch.inner_text(), f"USD 전일 대비 하락 {usd_ch.inner_text()}")
            jpy_ch = page.locator("#card-JPY .rate-change")
            check(jpy_ch.get_attribute("data-change") == "up" and "1.79%" in jpy_ch.inner_text() and "▲" in jpy_ch.inner_text(), f"JPY 전일 대비 상승 {jpy_ch.inner_text()}")
            check(page.locator("#card-CNY .rate-change").get_attribute("data-change") == "down" and "1.21%" in page.locator("#card-CNY .rate-change").inner_text(), f"CNY 하락 {page.locator('#card-CNY .rate-change').inner_text()}")
            check(page.locator("#card-EUR .rate-change").get_attribute("data-change") == "up" and "0.60%" in page.locator("#card-EUR .rate-change").inner_text(), f"EUR 상승 {page.locator('#card-EUR .rate-change').inner_text()}")
            check(page.locator("#card-USD .rate-change").get_attribute("title") == "직전 영업일(2026.12.24) 대비", "등락 기준(ECB 직전 고시일 12.24) 툴팁")

            # 고정
            page.locator('#card-EUR .pin-btn').click()
            check(card_order(page) == ["EUR", "USD", "JPY", "CNY"], f"EUR 고정 → 맨 위 {card_order(page)}")
            stored = page.evaluate("() => JSON.parse(localStorage.getItem('modudot-exchange-interests-v1'))")
            check(stored["pinned"] == ["EUR"], f"고정 순서 localStorage 저장 {stored['pinned']}")
            check(page.locator('#card-EUR .pin-btn').get_attribute("aria-pressed") == "true", "고정 버튼 aria-pressed=true")
            page.locator('#card-EUR .pin-btn').click()
            check(card_order(page) == ["USD", "JPY", "CNY", "EUR"], "고정 해제 → 원래 순서")
            # 통화 추가/제거
            page.locator(".add-cur > summary").click()
            page.locator('#picker-chips .pick-chip[data-pick="GBP"]').click()
            check("GBP" in card_order(page) and num_text("GBP") == "1,706.48", f"GBP 관심 통화 추가 {num_text('GBP')}")
            page.locator('#picker-chips .pick-chip[data-pick="GBP"]').click()
            check("GBP" not in card_order(page), "GBP 다시 눌러 관심 통화에서 제거")

            # 전체 통화 보드
            check(page.locator("#board-main .board-row").count() == 8 and page.locator("#board-more .board-row").count() == 6, "전체 보드 8 + 더 보기 6 = 14 통화")
            page.locator("#more-rates > summary").click()
            check(page.locator("#board-more .board-row").first.is_visible(), "'더 보기' 펼치면 나머지 통화 표시")
            check(page.locator('#board-main .board-row[data-code="USD"] .board-rate strong').inner_text() == "1,333.33", "보드 USD 값")

            # 환율 계산
            check(page.locator("#convert-currency").input_value() == "USD", "환율 계산 기본 통화 USD(관심 통화 첫 번째)")
            check(page.locator("#convert-amount").input_value() == "", "환율 계산 금액 입력칸 기본 공백 (샘플 값 없음)")
            check(page.locator("#convert-amount").get_attribute("placeholder") == "금액", "환율 계산 금액 placeholder 유지")
            check(" ".join(page.locator("#convert-result").inner_text().split()) == "금액을 입력하면 자동 계산됩니다."
                  and page.evaluate("() => document.documentElement.dataset.convertState") == "empty", f"빈 금액 깔끔한 안내 {page.locator('#convert-result').inner_text()!r}")
            check("NaN" not in page.locator("#convert").inner_text() and "undefined" not in page.locator("#convert").inner_text(), "빈 상태 NaN·undefined 없음")
            check(page.locator("#convert-detail").inner_text().strip() == "" and page.locator("#convert-jpy-note").is_hidden(), "빈 상태 상세 줄·JPY 안내 없음")
            page.fill("#convert-amount", "100")
            check(" ".join(page.locator("#convert-result").inner_text().split()) == "$100.00 = 133,333원", f"100달러 환산 {page.locator('#convert-result').inner_text()!r}")
            detail = page.locator("#convert-detail").inner_text()
            check("1달러 = 1,333.33원 · 2026-12-28 기준" in detail, f"환산 기준 설명 ({detail})")
            check(page.locator("#convert-jpy-note").is_hidden(), "USD일 때 JPY 안내 숨김")
            page.locator('#convert-presets [data-preset="1000"]').click()
            check(page.locator("#convert-amount").input_value() == "1000" and "1,333,330원" in page.locator("#convert-result").inner_text(), f"프리셋 1,000 → {page.locator('#convert-result').inner_text()!r}")
            page.locator("#convert-swap").click()
            check(page.locator("#convert-swap").inner_text().strip() == "⇄ 원 → 외화", "방향 전환 → 원 → 외화")
            check(page.locator("#convert-amount").input_value() == "" and page.evaluate("() => document.documentElement.dataset.convertState") == "empty",
                  "방향 전환 시 금액은 비워 둔다 (샘플 금액 자동 채움 없음)")
            presets = page.locator("#convert-presets .chip").all_inner_texts()
            check(presets == ["10,000", "100,000", "500,000", "1,000,000"], f"원 금액 프리셋 {presets}")
            page.locator('#convert-presets [data-preset="100000"]').click()
            res = page.locator("#convert-result").inner_text().replace("\n", " ").strip()
            check("100,000원" in res and "$75.00" in res, f"원 → 외화 결과 {res!r}")
            page.locator('#convert-presets [data-preset="10000"]').click()
            check("$7.50" in page.locator("#convert-result").inner_text(), "프리셋 10,000원 → $7.50")
            page.locator("#convert-swap").click()
            page.select_option("#convert-currency", "JPY")
            page.locator('#convert-presets [data-preset="10000"]').click() if page.locator('#convert-presets [data-preset="10000"]').count() else None
            page.fill("#convert-amount", "10000")
            res = page.locator("#convert-result").inner_text().replace("\n", " ").strip()
            check("¥10,000" in res and "82,447원" in res, f"JPY 10,000엔 환산 {res!r}")
            check(page.locator("#convert-jpy-note").is_visible() and "100엔당 824.47원" in page.locator("#convert-jpy-note").inner_text(), f"JPY 100엔당 기준 설명 {page.locator('#convert-jpy-note').inner_text()}")
            page.fill("#convert-amount", "abc!")
            check(page.locator("#convert-amount").input_value() == "" and page.evaluate("() => document.documentElement.dataset.convertState") == "empty", "숫자 아닌 입력 → 정리 후 빈 상태 안내")
            check("금액을 입력하면 자동 계산됩니다" in page.locator("#convert-result").inner_text(), "빈 금액 안내 문구")
            page.fill("#convert-amount", "-100")
            check(page.locator("#convert-amount").input_value() == "-100" and page.evaluate("() => document.documentElement.dataset.convertState") == "invalid", "음수 금액을 조용히 지우지 않고 그대로 오류 처리")
            check("0 이상 숫자를 입력해 주세요" in page.locator("#convert-result").inner_text(), f"음수 금액 안내 {page.locator('#convert-result').inner_text()!r}")
            page.select_option("#convert-currency", "USD")
            page.fill("#convert-amount", "100")
            check(page.evaluate("() => document.documentElement.dataset.convertState") == "ok", "USD·100 복귀 정상")

            # 환전 우대율 절약액 계산기 · 해외결제 카드 수수료 비교기
            print("== A-2. 환전 우대율 절약액 · 해외결제 카드 수수료 계산 ==")
            check(page.locator("#discount-currency").input_value() == "USD", "우대율 계산기 기본 통화 USD")
            check(page.locator("#discount-amount").input_value() == "", "우대율 계산기 금액 기본 공백 (샘플 1000 없음)")
            check(page.locator("#discount-amount").get_attribute("placeholder") == "금액", "우대율 금액 placeholder 유지")
            check(page.evaluate("() => document.documentElement.dataset.discountState") == "empty" and "환전 금액을 입력하면" in page.locator("#discount-result").inner_text()
                  and page.locator("#discount-table-wrap").is_hidden(), f"빈 금액 안내·표 숨김 {page.locator('#discount-result').inner_text()!r}")
            check("NaN" not in page.locator("#fx-discount").inner_text(), "빈 상태 NaN 없음")
            check(page.locator("#discount-rate").input_value() == "1,333.33", f"매매기준율 자동 연동 {page.locator('#discount-rate').input_value()!r}")
            check(page.locator("#discount-spread").input_value() == "1.75", f"USD 기본 스프레드 1.75% ({page.locator('#discount-spread').input_value()!r})")
            check(page.locator("#discount-rate-unit").inner_text().strip() == "원 / 1달러", "매매기준율 단위 '원 / 1달러'")
            page.fill("#discount-amount", "1000")
            check(page.evaluate("() => document.documentElement.dataset.discountState") == "ok", "discountState ok")
            res_txt = " ".join(page.locator("#discount-result").inner_text().split())
            check("$1,000.00" in res_txt and "우대율 90%" in res_txt and "수수료 2,333원" in res_txt, f"우대율 90% 결과 {res_txt!r}")
            det_txt = page.locator("#discount-detail").inner_text()
            check("0% 우대 수수료 23,333원 대비 21,000원 절약" in det_txt and "적용 환율 1,335.66원" in det_txt and "매매기준율 1,333.33원 (시장 환율 2026.12.28 기준)" in det_txt, f"우대율 상세 {det_txt!r}")
            drows = page.evaluate("""() => Array.from(document.querySelectorAll('#discount-rows tr')).map(tr => ({
                p: tr.dataset.prefer, cls: tr.className,
                fee: tr.children[1].querySelector('strong').textContent,
                small: tr.children[1].querySelector('small').textContent,
                save: tr.children[2].textContent.trim() }))""")
            check([r["p"] for r in drows] == ["0", "50", "80", "90", "100"], f"우대율 5단계 {[r['p'] for r in drows]}")
            check([r["fee"] for r in drows] == ["23,333원", "11,667원", "4,667원", "2,333원", "0원"], f"우대율별 실제 수수료 {[r['fee'] for r in drows]}")
            check([r["save"] for r in drows] == ["–", "11,667원", "18,667원", "21,000원", "23,333원"], f"우대율별 절약액 {[r['save'] for r in drows]}")
            check(drows[0]["small"] == "환율 1,356.66원" and drows[3]["small"] == "환율 1,335.66원", f"행별 적용 환율 {drows[0]['small']} / {drows[3]['small']}")
            check(drows[3]["cls"] == "is-primary" and all(r["cls"] == "" for i, r in enumerate(drows) if i != 3), "90% 행 강조")
            check(page.locator("#discount-rate-reset").is_visible(), "시장 환율 되돌리기 버튼 표시")

            page.fill("#discount-rate", "1300")
            det_txt = page.locator("#discount-detail").inner_text()
            check("0% 우대 수수료 22,750원 대비 20,475원 절약" in det_txt and "적용 환율 1,302.27원" in det_txt and "매매기준율 1,300.00원 (직접 입력)" in det_txt, f"매매기준율 직접 입력(1,300원) {det_txt!r}")
            check("수수료 2,275원" in page.locator("#discount-result").inner_text(), "직접 입력 시 90% 수수료 2,275원")
            page.locator("#discount-rate-reset").click()
            check(page.locator("#discount-rate").input_value() == "1,333.33" and "시장 환율 2026.12.28 기준" in page.locator("#discount-detail").inner_text(), "시장 환율로 되돌리기")

            page.locator('#discount-mode [data-mode="krw"]').click()
            check(page.locator("#discount-amount").input_value() == "" and page.locator("#discount-amount-unit").inner_text() == "KRW" and page.locator("#discount-amount-label").inner_text() == "환전 금액 (원화)", "원화 입력 전환: 금액 비움·KRW")
            check(page.locator('#discount-mode [data-mode="krw"]').get_attribute("aria-pressed") == "true" and page.locator('#discount-mode [data-mode="foreign"]').get_attribute("aria-pressed") == "false", "원화 입력 칩 aria-pressed")
            page.fill("#discount-amount", "1000000")
            res_txt = " ".join(page.locator("#discount-result").inner_text().split())
            det_txt = page.locator("#discount-detail").inner_text()
            check("1,000,000원" in res_txt and "수수료 1,747원" in res_txt, f"원화 입력 90% 수수료 {res_txt!r}")
            check("0% 우대 수수료 17,199원 대비 15,452원 절약" in det_txt and "받는 금액 $748.69" in det_txt, f"원화 입력 상세 {det_txt!r}")
            krw_rows = page.evaluate("() => Array.from(document.querySelectorAll('#discount-rows tr')).map(tr => tr.children[1].querySelector('small').textContent)")
            check(krw_rows[0] == "받는 금액 $737.10" and krw_rows[4] == "받는 금액 $750.00", f"원화 입력 시 행별 받는 외화 {krw_rows}")
            page.locator('#discount-mode [data-mode="foreign"]').click()
            check(page.locator("#discount-amount").input_value() == "" and page.locator("#discount-amount-unit").inner_text() == "USD", "외화 입력 복귀 (금액 비움)")

            page.select_option("#discount-currency", "JPY")
            check(page.locator("#discount-rate").input_value() == "824.47" and page.locator("#discount-rate-unit").inner_text() == "원 / 100엔", f"JPY 자동 매매기준율·단위 {page.locator('#discount-rate').input_value()!r} / {page.locator('#discount-rate-unit').inner_text()!r}")
            check(page.locator("#discount-spread").input_value() == "1.75", "JPY 기본 스프레드 1.75%")
            page.fill("#discount-amount", "10000")
            det_txt = page.locator("#discount-detail").inner_text()
            check("0% 우대 수수료 1,443원 대비 1,299원 절약" in det_txt and "적용 환율 825.91원" in det_txt, f"JPY 10,000엔 우대율 계산 {det_txt!r}")
            check("수수료 144원" in page.locator("#discount-result").inner_text(), "JPY 90% 수수료 144원")

            page.select_option("#discount-currency", "EUR")
            check(page.locator("#discount-spread").input_value() == "1.99" and page.locator("#discount-rate").input_value() == "1,428.57" and page.locator("#discount-rate-unit").inner_text() == "원 / 1유로", f"EUR 스프레드 1.99%·매매기준율 자동 {page.locator('#discount-spread').input_value()!r}")
            page.fill("#discount-spread", "abc")
            check(page.locator("#discount-spread").input_value() == "" and page.evaluate("() => document.documentElement.dataset.discountState") == "invalid" and "스프레드를 0~50 사이" in page.locator("#discount-result").inner_text(), "잘못된 스프레드 → 안내")
            page.fill("#discount-spread", "-5")
            check(page.locator("#discount-spread").input_value() == "-5" and page.evaluate("() => document.documentElement.dataset.discountState") == "invalid" and "0 이상 숫자를 입력해 주세요" in page.locator("#discount-result").inner_text(), f"음수 스프레드 → 0 이상 안내 {page.locator('#discount-result').inner_text()!r}")
            page.fill("#discount-amount", "-5")
            check(page.locator("#discount-amount").input_value() == "-5" and page.evaluate("() => document.documentElement.dataset.discountState") == "invalid" and "0 이상 숫자를 입력해 주세요" in page.locator("#discount-result").inner_text(), f"음수 환전 금액 → 0 이상 안내 {page.locator('#discount-result').inner_text()!r}")
            page.fill("#discount-amount", "abc")
            page.fill("#discount-spread", "1.99")
            check(page.locator("#discount-amount").input_value() == "" and page.evaluate("() => document.documentElement.dataset.discountState") == "empty" and "환전 금액을 입력하면" in page.locator("#discount-result").inner_text(), "잘못된 금액 → 정리 후 빈 상태 안내")
            page.select_option("#discount-currency", "USD")
            page.fill("#discount-amount", "1000")
            check(page.evaluate("() => document.documentElement.dataset.discountState") == "ok" and page.locator("#discount-rate").input_value() == "1,333.33", "USD 복귀 정상")

            check(page.locator("#cardfee-currency").input_value() == "USD" and page.locator("#cardfee-amount").input_value() == "", "카드 수수료 기본 USD·금액 공백 (샘플 100 없음)")
            check(page.locator("#cardfee-brand").input_value() == "1.0" and page.locator("#cardfee-issuer").input_value() == "0.25", "기본 수수료 1.0% + 0.25% (요율 기본값 유지)")
            check(page.evaluate("() => document.documentElement.dataset.cardfeeState") == "empty" and "결제 금액을 입력하면" in page.locator("#cardfee-result").inner_text()
                  and page.locator("#cardfee-grid").is_hidden() and page.locator("#cardfee-diff").is_hidden(), f"빈 금액 안내·비교 상자 숨김 {page.locator('#cardfee-result').inner_text()!r}")
            check("NaN" not in page.locator("#card-fee").inner_text(), "빈 상태 NaN 없음")
            page.fill("#cardfee-amount", "100")
            check(page.evaluate("() => document.documentElement.dataset.cardfeeState") == "ok", "cardfeeState ok")
            check(page.locator("#cardfee-general").inner_text() == "135,000원" and page.locator("#cardfee-travel").inner_text() == "133,333원", f"일반 카드 {page.locator('#cardfee-general').inner_text()} vs 트래블카드 {page.locator('#cardfee-travel').inner_text()}")
            check(page.locator("#cardfee-general-sub").inner_text() == "수수료 1,667원 (1.25%)", f"일반 카드 수수료 {page.locator('#cardfee-general-sub').inner_text()!r}")
            check(page.locator("#cardfee-travel-sub").inner_text() == "수수료 0원", "트래블카드 수수료 0원")
            check(page.locator("#cardfee-diff").inner_text() == "차이 1,667원 · 수수료 0% 트래블카드가 유리해요", f"차액 {page.locator('#cardfee-diff').inner_text()!r}")
            cf_det = page.locator("#cardfee-detail").inner_text()
            check("$100.00 기준 환산 133,333원" in cf_det and "1달러 = 1,333.33원 · 2026.12.28 기준" in cf_det and "국제브랜드 1.00%(1,333원)" in cf_det and "카드사 0.25%(333원)" in cf_det, f"카드 수수료 상세 {cf_det!r}")
            page.fill("#cardfee-brand", "1.1")
            check(page.locator("#cardfee-general").inner_text() == "135,133원" and page.locator("#cardfee-diff").inner_text().startswith("차이 1,800원") and "(1.35%)" in page.locator("#cardfee-general-sub").inner_text(), f"국제브랜드 1.1% → 일반 {page.locator('#cardfee-general').inner_text()} · {page.locator('#cardfee-diff').inner_text()}")
            page.fill("#cardfee-brand", "1.0")
            page.select_option("#cardfee-currency", "EUR")
            check(page.locator("#cardfee-amount-unit").inner_text() == "EUR" and page.locator("#cardfee-general").inner_text() == "144,643원" and page.locator("#cardfee-travel").inner_text() == "142,857원" and page.locator("#cardfee-diff").inner_text().startswith("차이 1,786원"), f"EUR 100 결제 → 일반 {page.locator('#cardfee-general').inner_text()} · 차이 {page.locator('#cardfee-diff').inner_text()}")
            page.fill("#cardfee-issuer", "abc")
            check(page.evaluate("() => document.documentElement.dataset.cardfeeState") == "invalid" and "카드사 해외서비스 수수료를 0~20 사이" in page.locator("#cardfee-result").inner_text(), "잘못된 카드사 수수료 → 안내")
            check(page.locator("#cardfee-grid").is_hidden() and page.locator("#cardfee-diff").is_hidden(), "오류 시 비교 상자 숨김")
            page.select_option("#cardfee-currency", "USD")
            page.fill("#cardfee-brand", "1.0")
            page.fill("#cardfee-issuer", "0.25")
            page.fill("#cardfee-amount", "100")
            check(page.evaluate("() => document.documentElement.dataset.cardfeeState") == "ok" and page.locator("#cardfee-general").inner_text() == "135,000원", "카드 비교기 USD 100 복귀")
            page.fill("#cardfee-brand", "0")
            page.fill("#cardfee-issuer", "0")
            check(page.evaluate("() => document.documentElement.dataset.cardfeeState") == "ok" and page.locator("#cardfee-diff").inner_text() == "차이 0원 · 두 결제 방식의 수수료가 같습니다", f"수수료 0%면 두 방식 동일 문구 {page.locator('#cardfee-diff').inner_text()!r}")
            page.fill("#cardfee-brand", "-5")
            check(page.locator("#cardfee-brand").input_value() == "-5" and page.evaluate("() => document.documentElement.dataset.cardfeeState") == "invalid" and "0 이상 숫자를 입력해 주세요" in page.locator("#cardfee-result").inner_text(), f"음수 카드 수수료 → 0 이상 안내 {page.locator('#cardfee-result').inner_text()!r}")
            page.fill("#cardfee-brand", "1.0")
            page.fill("#cardfee-issuer", "0.25")
            check(page.evaluate("() => document.documentElement.dataset.cardfeeState") == "ok" and "트래블카드가 유리해요" in page.locator("#cardfee-diff").inner_text(), "카드 비교기 기본값 복귀 2")

            # 코어 순수 함수 단위 테스트
            print("== B. ExchangeCore 단위 테스트 ==")
            core = page.evaluate(
                """() => {
                    const C = window.ExchangeCore;
                    const R = {};
                    const er = C.parseErApi(%s);
                    R.erOk = er.ok; R.erDate = er.date; R.erUsd = er.perUnit.USD; R.erCount = Object.keys(er.perUnit).length;
                    const fr = C.parseFrankfurterLatest(%s);
                    R.frOk = fr.ok; R.frDate = fr.date; R.frUsd = fr.perUnit.USD; R.frMissing = fr.missing.sort();
                    R.erBad = C.parseErApi({result: 'error'}).ok;
                    const ser = C.parseFrankfurterKrwSeries(%s);
                    const prev = C.prevMapFromSeries(ser);
                    R.prevDate = prev.date; R.prevUsd = prev.perUnit.USD;
                    const prevSame = C.prevForDate(ser, '2026-12-24');
                    const prevEr = C.prevForDate(ser, '2026-12-28');
                    R.prevSameDate = prevSame.date; R.prevErDate = prevEr.date; R.prevErUsd = prevEr.perUnit.USD;
                    R.prevForNone = C.prevForDate(null, '2026-12-28');
                    const chart = C.parseFrankfurterChartSeries(%s, 'JPY');
                    R.chartOk = chart.ok; R.chartN = chart.points.length; R.chartLast = chart.points[chart.points.length - 1].value;
                    R.chartBad = C.parseFrankfurterChartSeries({}, 'USD').ok;
                    const pu = {USD: 1333.33, JPY: 8.2447};
                    R.toKrw = C.convert(pu, 'USD', 'toKrw', 100);
                    R.toForeign = C.convert(pu, 'USD', 'toForeign', 100000);
                    R.badAmt = C.convert(pu, 'USD', 'toKrw', -1);
                    R.noRate = C.convert(pu, 'EUR', 'toKrw', 100);
                    R.fmtKrw = C.formatKrw(133333.3);
                    R.fmtUsd = C.formatForeign(100, 'USD');
                    R.fmtJpy = C.formatForeign(10000, 'JPY');
                    R.fmtNum = C.formatNumber(1234567.891, 2);
                    R.dispJpy = C.displayRate(pu, 'JPY');
                    R.unitJpy = C.unitLabel(C.currencyByCode('JPY'));
                    R.chDown = C.changePct(1333.33, 1340);
                    R.chUp = C.changePct(824.47, 820);
                    R.chNone = C.changePct(100, null);
                    const st = C.computeSeriesStats([{date: '2026-01-01', value: 100}, {date: '2026-01-02', value: 110}, {date: '2026-01-03', value: 130}]);
                    R.stAvg = st.avg; R.stVsAvg = st.vsAvgPct; R.stMin = st.min; R.stMax = st.max; R.stLast = st.last; R.stPos = st.position;
                    R.stMinDate = st.minDate; R.stMaxDate = st.maxDate; R.stCount = st.count;
                    R.stNull = C.computeSeriesStats([]);
                    const geo = C.buildChartGeometry([{date: 'd1', value: 100}, {date: 'd2', value: 130}, {date: 'd3', value: 80}], 640, 250, {top: 18, right: 16, bottom: 28, left: 62});
                    R.geoN = geo.coords.length; R.geoX0 = geo.coords[0].x; R.geoX2 = geo.coords[2].x;
                    R.geoSegs = geo.polyline.split(' ').length; R.geoLastVal = geo.last.value; R.geoMax = geo.maxPoint.value; R.geoMin = geo.minPoint.value;
                    R.geoYOk = geo.coords.every(p => p.x >= 0 && p.x <= 640 && p.y >= 0 && p.y <= 250);
                    R.tgBelowNot = C.evaluateTarget({code: 'USD', op: 'below', value: 1300}, pu);
                    R.tgBelowYes = C.evaluateTarget({code: 'USD', op: 'below', value: 1400}, pu);
                    R.tgAboveYes = C.evaluateTarget({code: 'USD', op: 'above', value: 1300}, pu);
                    R.tgNoData = C.evaluateTarget({code: 'EUR', op: 'above', value: 1000}, pu);
                    let list = [];
                    let addRes;
                    for (let i = 0; i < 10; i++) { addRes = C.addTarget(list, {code: 'USD', op: 'below', value: 1200 + i}); list = addRes.list; }
                    R.tgCount10 = list.length;
                    R.tgEleven = C.addTarget(list, {code: 'EUR', op: 'above', value: 1500});
                    R.tgDup = C.addTarget(list, {code: 'USD', op: 'below', value: 1200});
                    R.tgInvalid = C.addTarget(list, {code: 'USD', op: 'below', value: 0});
                    R.tgNormalize = C.normalizeTarget({code: 'JPY', op: 'weird', value: '900'});
                    R.order = C.orderInterests(['USD', 'JPY', 'CNY', 'EUR'], ['EUR', 'CNY']);
                    R.orderUnknown = C.orderInterests(['USD', 'JPY'], ['XXX', 'JPY']);
                    R.fmtDate = C.formatDate('2026-12-28');
                    const dq = C.exchangeDiscount({code: 'USD', baseRate: '1,300', spreadPct: 1.75, amount: '1000', amountMode: 'foreign'});
                    R.dqOk = dq.ok; R.dqN = dq.rows.length; R.dqFee0 = dq.fee0;
                    R.dqP90 = dq.rows[3]; R.dqP100 = dq.rows[4]; R.dqP0 = dq.rows[0]; R.dqHi = dq.highlight.preferPct;
                    const dqK = C.exchangeDiscount({code: 'USD', baseRate: 1300, spreadPct: 1.75, amount: 1000000, amountMode: 'krw'});
                    R.dqKFee0 = dqK.fee0; R.dqKP90 = dqK.rows[3];
                    const dqJ = C.exchangeDiscount({code: 'JPY', baseRate: 824.47, spreadPct: 1.75, amount: 10000, amountMode: 'foreign'});
                    R.dqJFee0 = dqJ.fee0; R.dqJP90 = dqJ.rows[3].feeKrw;
                    const dqZ = C.exchangeDiscount({code: 'USD', baseRate: 1300, spreadPct: 0, amount: 1000});
                    R.dqZOk = dqZ.ok; R.dqZFee = dqZ.highlight.feeKrw;
                    R.dqBadRate = C.exchangeDiscount({code: 'USD', baseRate: '', spreadPct: 1.75, amount: 1000}).reason;
                    R.dqBadSpread = C.exchangeDiscount({code: 'USD', baseRate: 1300, spreadPct: 60, amount: 1000}).reason;
                    R.dqBadAmt = C.exchangeDiscount({code: 'USD', baseRate: 1300, spreadPct: 1.75, amount: ''}).reason;
                    R.dqBadCode = C.exchangeDiscount({code: 'XXX', baseRate: 1300, spreadPct: 1.75, amount: 1}).reason;
                    R.spreadUsd = C.defaultSpread('USD'); R.spreadEur = C.defaultSpread('EUR'); R.spreadCny = C.defaultSpread('CNY'); R.spreadX = C.defaultSpread('XYZ');
                    R.preferRates = C.PREFER_RATES;
                    const cf = C.cardFeeCompare({code: 'USD', perUnit: {USD: 1333.33}, amount: 100, brandPct: 1.0, issuerPct: 0.25});
                    R.cfOk = cf.ok; R.cfBase = cf.baseKrw; R.cfBrand = cf.brandKrw; R.cfIssuer = cf.issuerKrw;
                    R.cfGen = cf.generalKrw; R.cfTravel = cf.travelKrw; R.cfDiff = cf.diffKrw; R.cfTotal = cf.totalPct;
                    const cfT = C.cardFeeCompare({code: 'USD', perUnit: {USD: 1333.33}, amount: 100, brandPct: 1.0, issuerPct: 0.25, travelPct: 0.5});
                    R.cfTravelKrw = cfT.travelKrw; R.cfDiffT = cfT.diffKrw;
                    R.cfNoRate = C.cardFeeCompare({code: 'USD', perUnit: null, amount: 100, brandPct: 1, issuerPct: 0.25}).reason;
                    R.cfBadAmt = C.cardFeeCompare({code: 'USD', perUnit: {USD: 1333.33}, amount: '', brandPct: 1, issuerPct: 0.25}).reason;
                    R.cfBadBrand = C.cardFeeCompare({code: 'USD', perUnit: {USD: 1333.33}, amount: 100, brandPct: 30, issuerPct: 0.25}).reason;
                    R.cfBadIssuer = C.cardFeeCompare({code: 'USD', perUnit: {USD: 1333.33}, amount: 100, brandPct: 1, issuerPct: -1}).reason;
                    return R;
                }""" % (json.dumps(ER_FIXTURE), json.dumps(FR_LATEST_FIXTURE), json.dumps(FR_PREV_FIXTURE), json.dumps({"amount": 1.0, "base": "JPY", "rates": {d: {"KRW": v} for d, v in zip(CHART_DATES, chart_values("JPY"))}}))
            )
            check(core["erOk"] and core["erDate"] == "2026-12-28" and abs(core["erUsd"] - 1333.33) < 0.01 and core["erCount"] == 14, f"parseErApi 14종·기준일·USD {core['erUsd']:.2f}")
            check(core["frOk"] and core["frDate"] == "2026-12-24" and abs(core["frUsd"] - 1340.00) < 0.01 and core["frMissing"] == ["TWD", "VND"], f"parseFrankfurterLatest missing={core['frMissing']}")
            check(core["erBad"] is False, "잘못된 응답 거부")
            check(core["prevDate"] == "2026-12-23" and abs(core["prevUsd"] - 1340.00) < 0.01, f"prevMapFromSeries 직전 영업일 {core['prevDate']}")
            check(core["prevSameDate"] == "2026-12-23" and core["prevErDate"] == "2026-12-24" and abs(core["prevErUsd"] - 1340.00) < 0.01 and core["prevForNone"] is None, f"prevForDate: ECB 1차→12.23 / er-api 1차(12.28)→ECB 마지막 고시일 12.24")
            check(core["chartOk"] and core["chartN"] == len(CHART_DATES) and abs(core["chartLast"] - 824.47) < 0.01, f"차트 시계열 JPY {core['chartN']}점·마지막 {core['chartLast']:.2f} (100엔당)")
            check(core["chartBad"] is False, "잘못된 차트 응답 거부")
            check(core["toKrw"]["ok"] and abs(core["toKrw"]["krw"] - 133333) < 0.01 and core["toKrw"]["foreign"] == 100, "convert 외화→원")
            check(core["toForeign"]["ok"] and abs(core["toForeign"]["foreign"] - 75.0) < 0.01, "convert 원→외화")
            check(core["badAmt"]["ok"] is False and core["badAmt"]["reason"] == "invalid_amount", "음수 금액 거부")
            check(core["noRate"]["ok"] is False and core["noRate"]["reason"] == "no_rate", "환율 없으면 계산 불가")
            check(core["fmtKrw"] == "133,333원" and core["fmtUsd"] == "$100.00" and core["fmtJpy"] == "¥10,000" and core["fmtNum"] == "1,234,567.89", f"포맷 {core['fmtKrw']} / {core['fmtUsd']} / {core['fmtJpy']} / {core['fmtNum']}")
            check(abs(core["dispJpy"] - 824.47) < 0.01 and core["unitJpy"] == "100엔당", f"displayRate JPY {core['dispJpy']} · {core['unitJpy']}")
            check(core["chDown"]["dir"] == "down" and abs(core["chDown"]["pct"] + 0.4978) < 0.01 and core["chUp"]["dir"] == "up" and core["chNone"] is None, f"changePct {core['chDown']['pct']:.3f}% / {core['chUp']['pct']:.3f}%")
            check(abs(core["stAvg"] - 113.3333) < 0.01 and abs(core["stVsAvg"] - 14.7059) < 0.01 and core["stMin"] == 100 and core["stMax"] == 130 and core["stLast"] == 130 and abs(core["stPos"] - 1.0) < 0.001 and core["stMinDate"] == "2026-01-01" and core["stMaxDate"] == "2026-01-03" and core["stCount"] == 3, f"computeSeriesStats 평균·등락률·최고·최저 {core['stAvg']:.2f} / {core['stVsAvg']:.2f}%")
            check(core["stNull"] is None, "빈 시계열 → null")
            check(core["geoN"] == 3 and core["geoX0"] == 62 and core["geoX2"] == 624 and core["geoSegs"] == 3 and core["geoLastVal"] == 80 and core["geoMax"] == 130 and core["geoMin"] == 80 and core["geoYOk"], "buildChartGeometry 좌표·polyline·최고/최저")
            check(core["tgBelowNot"]["status"] == "not" and core["tgBelowYes"]["status"] == "reached" and core["tgAboveYes"]["status"] == "reached" and core["tgNoData"]["status"] == "nodata", "evaluateTarget 도달/미도달/데이터 없음")
            check(core["tgCount10"] == 10 and core["tgEleven"]["ok"] is False and core["tgEleven"]["reason"] == "limit", "목표 최대 10개 제한")
            check(core["tgDup"]["reason"] == "duplicate" and core["tgInvalid"]["reason"] == "invalid", "중복·잘못된 목표 거부")
            check(core["tgNormalize"] == {"id": "", "code": "JPY", "op": "above", "value": 900}, f"normalizeTarget {core['tgNormalize']}")
            check(core["order"] == ["EUR", "CNY", "USD", "JPY"] and core["orderUnknown"] == ["JPY", "USD"], f"orderInterests 고정 맨 위 {core['order']}")
            check(core["fmtDate"] == "2026.12.28", "formatDate")
            check(core["dqOk"] and core["dqN"] == 5 and abs(core["dqFee0"] - 22750) < 0.01 and core["dqHi"] == 90, f"exchangeDiscount 기준 1,300원: 0% 수수료 {core['dqFee0']:.1f}원")
            check(abs(core["dqP90"]["feeKrw"] - 2275) < 0.01 and abs(core["dqP90"]["savingKrw"] - 20475) < 0.01 and abs(core["dqP90"]["effectiveRate"] - 1302.275) < 0.01, f"USD 1,000 · 90% 우대 수수료 {core['dqP90']['feeKrw']:.1f} · 절약 {core['dqP90']['savingKrw']:.1f} · 적용 환율 {core['dqP90']['effectiveRate']:.3f}")
            check(abs(core["dqP0"]["feeKrw"] - 22750) < 0.01 and core["dqP0"]["savingKrw"] == 0 and abs(core["dqP100"]["feeKrw"]) < 1e-9 and abs(core["dqP100"]["savingKrw"] - 22750) < 0.01, "0% 수수료 22,750·절약 0 / 100% 우대 수수료 0·절약 22,750")
            check(abs(core["dqKFee0"] - 1000000 * 0.0175 / 1.0175) < 0.01 and abs(core["dqKP90"]["foreign"] - 1000000 / (1300 * 1.00175)) < 0.01 and abs(core["dqKP90"]["feeKrw"] - 1000000 * (1 - 1 / 1.00175)) < 0.01, f"원화 입력 1,000,000원: 90% 수수료 {core['dqKP90']['feeKrw']:.1f}원 · 받는 외화 {core['dqKP90']['foreign']:.2f}")
            check(abs(core["dqJFee0"] - 1442.82) < 0.01 and abs(core["dqJP90"] - 144.28) < 0.01, f"JPY 100엔당 10,000엔: 0% {core['dqJFee0']:.2f} · 90% {core['dqJP90']:.2f}")
            check(core["dqZOk"] and core["dqZFee"] == 0, "스프레드 0% → 수수료 0")
            check(core["dqBadRate"] == "invalid_rate" and core["dqBadSpread"] == "invalid_spread" and core["dqBadAmt"] == "invalid_amount" and core["dqBadCode"] == "unknown_currency", "우대율 계산 잘못된 입력 거부")
            check(core["spreadUsd"] == 1.75 and core["spreadEur"] == 1.99 and core["spreadCny"] == 5.0 and core["spreadX"] == 1.99 and core["preferRates"] == [0, 50, 80, 90, 100], f"스프레드 참고치·우대율 {core['spreadUsd']}/{core['spreadEur']}/{core['spreadCny']}/{core['spreadX']}")
            check(core["cfOk"] and abs(core["cfBase"] - 133333) < 0.01 and abs(core["cfBrand"] - 1333.33) < 0.01 and abs(core["cfIssuer"] - 333.33) < 0.01, "cardFeeCompare 기준 환산·브랜드·카드사 수수료")
            check(abs(core["cfGen"] - 134999.66) < 0.01 and abs(core["cfTravel"] - 133333) < 0.01 and abs(core["cfDiff"] - 1666.66) < 0.01 and abs(core["cfTotal"] - 1.25) < 1e-9, f"일반카드 {core['cfGen']:.2f} vs 트래블카드 {core['cfTravel']:.2f} 차액 {core['cfDiff']:.2f}")
            check(abs(core["cfTravelKrw"] - 133333 * 1.005) < 0.01 and abs(core["cfDiffT"] - (134999.66 - 133333 * 1.005)) < 0.01, "트래블카드 수수료율 지정 시 반영")
            check(core["cfNoRate"] == "no_rate" and core["cfBadAmt"] == "invalid_amount" and core["cfBadBrand"] == "invalid_brand" and core["cfBadIssuer"] == "invalid_issuer", "카드 비교 잘못된 입력 거부")

            # 차트
            print("== C. 3개월 차트(SVG) · 평균 대비 인사이트 ==")
            check(page.evaluate("() => document.documentElement.dataset.chartState") == "ok", "chartState ok")
            check(page.locator("#chart-svg polyline").count() == 1, "SVG polyline 1개")
            pts_attr = page.locator("#chart-svg polyline").get_attribute("points")
            pts = [tuple(map(float, s.split(","))) for s in pts_attr.split(" ")]
            st = CHART_STATS["USD"]
            check(len(pts) == st["points"], f"차트 점 수 {len(pts)} = 영업일 {st['points']}개")
            vb = [float(v) for v in page.locator("#chart-svg").get_attribute("viewBox").split(" ")]
            check(vb[0] == 0 and vb[1] == 0 and vb[2] >= 280 and vb[3] == 240, f"차트 viewBox = 실제 픽셀 폭 ({vb})")
            check(all(0 <= x <= vb[2] and 0 <= y <= vb[3] for x, y in pts), "차트 좌표가 viewBox 안")
            fsz = page.evaluate("() => Array.from(document.querySelectorAll('#chart-svg text')).map(t => parseFloat(getComputedStyle(t).fontSize))")
            check(all(s >= 13 for s in fsz), f"차트 라벨 글씨 13px 이상 ({sorted(set(fsz))})")
            check(page.locator("#chart-svg circle").count() == 3, "최고·최저·마지막 점 3개")
            check(page.locator("#chart-svg text").count() >= 8, f"축·라벨 텍스트 {page.locator('#chart-svg text').count()}개")
            range_txt = page.locator("#chart-range").inner_text()
            check("2026.09.28 ~ 2026.12.24" in range_txt and f"{st['points']}개 영업일" in range_txt, f"차트 기간·점 수 {range_txt}")
            stats_values = page.locator("#chart-stats .chart-stat-value").all_inner_texts()
            stats_dates = page.locator("#chart-stats .chart-stat-date").all_inner_texts()
            check(stats_values == [fmt(st["last"]) + "원", fmt(st["max"]) + "원", fmt(st["min"]) + "원", fmt(st["avg"]) + "원"], f"차트 통계 값 {stats_values}")
            check(stats_dates[1] == dt.date.fromisoformat(st["maxDate"]).strftime("%Y.%m.%d") and stats_dates[2] == dt.date.fromisoformat(st["minDate"]).strftime("%Y.%m.%d") and f"영업일 {st['points']}일" in stats_dates[3], f"차트 최고·최저 날짜 {stats_dates}")
            check("유럽중앙은행(ECB)" in page.locator("#chart-note").inner_text() and "토·일·공휴일" in page.locator("#chart-note").inner_text(), "차트 ECB·주말 안내")
            aria = page.locator("#chart-svg").get_attribute("aria-label")
            check("미국 달러" in aria and fmt(st["last"]) + "원" in aria, f"차트 aria-label ({aria[:50]}…)")

            ins = page.locator("#insight-grid").inner_text().replace("\n", " ")
            pct = (ER_PER_UNIT["USD"] - st["avg"]) / st["avg"] * 100
            exp_word = f"{abs(pct):.1f}% 낮아요" if pct < 0 else f"{abs(pct):.1f}% 높아요"
            check(page.locator("#insight-grid").get_attribute("data-insight-state") == "ok" and exp_word in ins, f"평균 대비 인사이트(현재 환율 vs 3개월 평균): {exp_word} ({ins[:80]}…)")
            check("3개월 평균 " + fmt(st["avg"]) + "원" in ins and "현재 " + fmt(ER_PER_UNIT["USD"]) + "원" in ins and f"흐름 데이터 {st['points']}영업일" in ins and "ECB 2026.12.24까지" in ins, "인사이트 평균·현재 환율·영업일·ECB 기준일 표시")
            check(abs(float(page.locator(".insight-verdict").get_attribute("data-vs-avg")) - pct) < 0.01, "인사이트 등락률 data 속성 일치")
            check(page.locator(".insight-verdict").get_attribute("data-direction") == ("down" if pct < 0 else "up"), "인사이트 방향 표시")
            check(page.locator("#tip-list .tip-item").count() == 4, "팁 4줄")
            tips = page.locator("#tip-list").inner_text()
            check("환전 수수료 우대" in tips and "해외 카드 결제" in tips and "주말·공휴일" in tips and "관세청 고시 환율" in tips and "기준일 2026-12-28" in page.locator("#insights").inner_text(), "팁 4가지 주제·기준일")
            check('href="./duty-calc.html"' not in page.content() and "portable/duty-calc" not in page.content()
                  and 'id="panel-' not in page.content() and "guide-direct-buy-duty" not in page.content(),
                  "직구 관세 자체 계산기 잔재 0건 (라이브 DOM)")
            check(page.locator('.context-links a[href="https://calculator.modudot.com/duty-calc.html"]').count() == 1
                  and "해외직구 관부가세 계산기" in page.locator(".context-links").inner_text(),
                  "해외직구 관부가세는 calculator 문맥 링크로만 연결")

            # 차트 통화 변경 → JPY
            page.select_option("#chart-currency", "JPY")
            page.wait_for_function("() => document.documentElement.dataset.chartState === 'ok' && document.getElementById('insight-grid').innerText.includes('일본 엔')", timeout=8000)
            jst = CHART_STATS["JPY"]
            jstats = page.locator("#chart-stats .chart-stat-value").all_inner_texts()
            check(jstats[0] == fmt(jst["last"]) + "원", f"JPY 차트 최근값(100엔당) {jstats[0]}")
            jpct = (ER_PER_UNIT["JPY"] * 100 - jst["avg"]) / jst["avg"] * 100
            jword = f"{abs(jpct):.1f}% 낮아요" if jpct < 0 else f"{abs(jpct):.1f}% 높아요"
            check(jword in page.locator("#insight-grid").inner_text(), f"JPY 인사이트(100엔당 현재 824.47원 vs 평균) {jword}")
            check("100엔당" in page.locator(".insight-title").inner_text(), "JPY 인사이트 제목 100엔당")
            page.select_option("#chart-currency", "USD")
            page.wait_for_function("() => document.getElementById('insight-grid').innerText.includes('미국 달러')", timeout=8000)

            # 목표 환율
            print("== D. 목표 환율 저장·도달/미도달 ==")
            check(page.locator("#target-empty").is_visible() and page.evaluate("() => document.documentElement.dataset.targetsState") == "empty", "초기 목표 없음 안내")
            page.select_option("#target-currency", "USD")
            page.select_option("#target-op", "below")
            page.fill("#target-value", "1300")
            page.click("#target-add")
            item = page.locator("#target-list .target-item").nth(0)
            check(item.get_attribute("data-status") == "not" and item.locator(".target-badge").inner_text().strip() == "미도달", "USD 1,300원 이하 → 미도달")
            check("USD 1,300.00원 이하" in item.locator(".target-goal").inner_text() and "현재 1,333.33원" in item.locator(".target-current").inner_text(), f"목표·현재 문구 {item.inner_text().replace(chr(10), ' ')}")
            page.select_option("#target-op", "above")
            page.fill("#target-value", "1300")
            page.click("#target-add")
            item2 = page.locator("#target-list .target-item").nth(1)
            check(item2.get_attribute("data-status") == "reached" and item2.locator(".target-badge").inner_text().strip() == "도달", "USD 1,300원 이상 → 도달")
            check(page.evaluate("() => document.documentElement.dataset.targetsState") == "reached" and "2 / 10개" in page.locator("#target-count").inner_text(), "목표 2개·도달 상태")
            page.select_option("#target-currency", "JPY")
            page.select_option("#target-op", "below")
            page.fill("#target-value", "900")
            page.click("#target-add")
            item3 = page.locator("#target-list .target-item").nth(2)
            check(item3.get_attribute("data-status") == "reached" and "100엔당 900.00원 이하" in item3.locator(".target-goal").inner_text() and "824.47원" in item3.locator(".target-current").inner_text(), "JPY 100엔당 900원 이하 → 도달")
            stored_t = page.evaluate("() => JSON.parse(localStorage.getItem('modudot-exchange-targets-v1'))")
            check(len(stored_t) == 3 and stored_t[0]["code"] == "USD" and stored_t[0]["value"] == 1300, "목표 localStorage 저장")
            page.fill("#target-value", "abc")
            page.click("#target-add")
            check("숫자로 입력" in page.locator("#target-msg").inner_text() and page.locator("#target-list .target-item").count() == 3, "잘못된 목표값 거부")
            page.select_option("#target-currency", "USD")
            page.select_option("#target-op", "below")
            page.fill("#target-value", "1300")
            page.click("#target-add")
            check("이미 저장된" in page.locator("#target-msg").inner_text() and page.locator("#target-list .target-item").count() == 3, "중복 목표 거부")
            # 최대 10개
            for v in range(1101, 1108):
                page.select_option("#target-currency", "USD")
                page.select_option("#target-op", "below")
                page.fill("#target-value", str(v))
                page.click("#target-add")
            check(page.locator("#target-list .target-item").count() == 10 and "10 / 10개" in page.locator("#target-count").inner_text(), "목표 10개 상한 도달")
            page.fill("#target-value", "999")
            page.click("#target-add")
            check("최대 10개" in page.locator("#target-msg").inner_text() and page.locator("#target-list .target-item").count() == 10, "11번째 목표 거부(최대 10개)")
            # 정리: 삭제
            page.locator("#target-list .target-item").nth(0).locator(".target-del").click()
            check(page.locator("#target-list .target-item").count() == 9, "목표 삭제")
            for _ in range(4):
                page.locator("#target-list .target-item").nth(0).locator(".target-del").click()
            stored_t = page.evaluate("() => JSON.parse(localStorage.getItem('modudot-exchange-targets-v1'))")
            check(len(stored_t) == 5, f"삭제 후 localStorage 5개 ({len(stored_t)})")

            # 스크린샷 전: 목표 목록에 '도달'과 '미도달' 배지가 함께 보이도록 하나 더 추가
            page.select_option("#target-currency", "USD")
            page.select_option("#target-op", "above")
            page.fill("#target-value", "1300")
            page.click("#target-add")
            check(page.locator('#target-list .target-item[data-status="reached"]').count() >= 1 and page.locator('#target-list .target-item[data-status="not"]').count() >= 1,
                  f"목표 목록에 도달·미도달 배지 함께 표시 (도달 {page.locator('#target-list .target-item[data-status=\"reached\"]').count()} · 미도달 {page.locator('#target-list .target-item[data-status=\"not\"]').count()})")
            ov, ok = overflow_ok(page)
            check(ok, f"데스크톱 1280px 가로 넘침 0 ({ov})")
            page.evaluate("() => { window.scrollTo(0, 0); const h = document.querySelector('.site-header'); if (h) h.style.position = 'static'; }")
            page.wait_for_timeout(100)
            page.screenshot(path=str(VERIFY / "exchange-desktop.png"), full_page=True)
            check(not console_errors, f"데스크톱 콘솔 오류 없음 ({console_errors[:3]})")
            ctx.close()

            # ================= E. 폴백 =================
            print("== E. API 차단·폴백 (1차 실패 → 2차 / 둘 다 실패 + 캐시 / 캐시 없음) ==")
            # E1: 1차 실패 → 2차 frankfurter(ECB) 사용
            ctx = browser.new_context(viewport={"width": 1280, "height": 900}, locale="ko-KR")
            page = ctx.new_page()
            attach(page, "fallback-secondary")
            page.route("**/*", make_router(base, Mode(primary="abort"), "secondary"))
            page.goto(f"{base}/index.html", wait_until="load")
            wait_ready(page)
            st2 = page.locator("#rate-status").inner_text()
            check(page.evaluate("() => document.documentElement.dataset.ratesState") == "live", "1차 실패 → 2차로 live 상태")
            check("ECB · frankfurter.dev" in st2 and "2026-12-24" in st2, f"2차 출처·기준일 표시 ({st2})")
            check(page.locator("#card-USD .rate-num").inner_text() == "1,340.00" and "2026.12.24 기준" in page.locator("#card-USD .rate-date").inner_text(), "2차 환율·기준일이 카드에 표시")
            page.locator(".add-cur > summary").click()
            page.locator('#picker-chips .pick-chip[data-pick="TWD"]').click()
            check(page.locator("#card-TWD .rate-num").inner_text().strip() == "–" and "환율 데이터 없음" in page.locator("#card-TWD .rate-sub").inner_text(), "2차에 없는 TWD → '–'·환율 데이터 없음")
            check(page.locator("#card-TWD .rate-change").get_attribute("data-change") == "none", "TWD 등락 '전일 대비 –'")
            check(page.locator("#chart-svg polyline").count() == 1, "2차 폴백에서도 차트 표시")
            ctx.close()

            # E2: 둘 다 실패 + 캐시 없음 → 오류 안내 (가짜 숫자 없음)
            ctx = browser.new_context(viewport={"width": 1280, "height": 900}, locale="ko-KR")
            page = ctx.new_page()
            attach(page, "fallback-none")
            page.route("**/*", make_router(base, Mode(primary="abort", secondary="abort", series="abort", prev="abort"), "none"))
            page.goto(f"{base}/index.html", wait_until="load")
            wait_rates(page, "none")
            page.wait_for_function("() => document.documentElement.dataset.chartState === 'error'", timeout=8000)
            check(page.locator("#source-badge").inner_text().strip() == "불러오기 실패", "배지 '불러오기 실패'")
            check("환율을 불러오지 못했어요" in page.locator("#rate-banner").inner_text() and "임의로 보여 드리지 않아요" in page.locator("#rate-banner").inner_text(), "오류 배너 문구")
            check(page.locator("#rate-banner").is_visible(), "오류 배너 표시")
            check(all(page.locator("#rate-cards .rate-num").nth(i).inner_text().strip() == "–" for i in range(4)), "환율 카드 숫자 없음(–)")
            check(page.evaluate("() => document.documentElement.dataset.convertState") == "empty" and "금액을 입력하면 자동 계산됩니다" in page.locator("#convert-result").inner_text(), "환율 없을 때·빈 금액은 빈 상태 안내")
            page.fill("#convert-amount", "100")
            page.fill("#cardfee-amount", "100")
            page.fill("#discount-amount", "1000")
            check(page.evaluate("() => document.documentElement.dataset.convertState") == "nodata" and "환율 데이터가 없어 계산할 수 없어요" in page.locator("#convert-result").inner_text(), "환율 없을 때 계산 결과 대신 안내")
            check(page.evaluate("() => document.documentElement.dataset.cardfeeState") == "nodata" and "환율 데이터가 없어 계산할 수 없어요" in page.locator("#cardfee-result").inner_text() and page.locator("#cardfee-grid").is_hidden(), "환율 없을 때 카드 비교기 안내·비교 상자 숨김")
            check(page.evaluate("() => document.documentElement.dataset.discountState") == "invalid" and "매매기준율을 숫자로 입력" in page.locator("#discount-result").inner_text(), "환율 없을 때 우대율 계산기 → 매매기준율 직접 입력 안내")
            page.fill("#discount-rate", "1300")
            check(page.evaluate("() => document.documentElement.dataset.discountState") == "ok" and "수수료 2,275원" in page.locator("#discount-result").inner_text(), "환율 없어도 매매기준율 직접 입력하면 우대율 계산 동작")
            check(page.locator("#chart-error").is_visible() and "지금은 흐름 데이터를 가져올 수 없어요" in page.locator("#chart-error").inner_text(), "차트 실패 안내 문구")
            check(page.locator("#chart-svg-wrap").is_hidden() and page.locator("#chart-svg polyline").count() == 0, "차트 실패 시 가짜 그래프 없음")
            check(page.locator("#chart-stats").inner_text().strip() == "", "차트 통계 비어 있음")
            check(page.locator("#insight-grid").get_attribute("data-insight-state") == "none" and "흐름 데이터 없음" in page.locator("#insight-grid").inner_text(), "인사이트 '흐름 데이터 없음'")
            page.select_option("#target-currency", "USD")
            page.select_option("#target-op", "below")
            page.fill("#target-value", "1400")
            page.click("#target-add")
            ti = page.locator("#target-list .target-item").nth(0)
            check(ti.get_attribute("data-status") == "nodata" and ti.locator(".target-badge").inner_text().strip() == "기준일 데이터 없음", "환율 없을 때 목표 → '기준일 데이터 없음'")
            check(not console_errors, f"폴백(캐시 없음) 콘솔 오류 없음 ({console_errors[:3]})")
            ctx.close()

            # E3: 캐시 있음 → '실시간 아님' 표시 + 계산·목표는 캐시로 동작
            ctx = browser.new_context(viewport={"width": 1280, "height": 900}, locale="ko-KR")
            page = ctx.new_page()
            attach(page, "fallback-cache")
            page.route("**/*", make_router(base, Mode(), "cache-seed"))
            page.goto(f"{base}/index.html", wait_until="load")
            wait_ready(page)
            # 목표 하나 저장(도달) 후 모두 차단 상태로 새로고침
            page.select_option("#target-currency", "USD")
            page.select_option("#target-op", "below")
            page.fill("#target-value", "1400")
            page.click("#target-add")
            page.unroute("**/*")
            page.route("**/*", make_router(base, Mode(primary="abort", secondary="abort", series="abort", prev="abort"), "cache-hit"))
            page.reload(wait_until="load")
            wait_rates(page, "cache")
            check(page.locator("#source-badge").inner_text().strip() == "실시간 아님", "캐시 폴백 배지 '실시간 아님'")
            banner = page.locator("#rate-banner").inner_text()
            check("실시간 환율이 아니에요" in banner and "2026-12-28" in banner and "저장해 둔 마지막 환율" in banner, f"캐시 배너 문구 ({banner[:70]}…)")
            check(page.locator("#rate-status").inner_text().startswith("저장된 환율(실시간 아님)"), "상태 줄 '저장된 환율(실시간 아님)'")
            check(page.locator("#card-USD .rate-num").inner_text() == "1,333.33" and "2026.12.28 기준(저장)" in page.locator("#card-USD .rate-date").inner_text(), "캐시 환율·기준일 표시")
            page.fill("#convert-amount", "100")
            page.fill("#discount-amount", "1000")
            page.fill("#cardfee-amount", "100")
            check(page.evaluate("() => document.documentElement.dataset.convertState") == "ok" and "133,333원" in page.locator("#convert-result").inner_text(), "캐시 환율로 계산 동작 + 기준일 표시")
            check("저장된 환율" in page.locator("#convert-detail").inner_text(), "계산 상세에 '저장된 환율' 표시")
            check(page.locator("#discount-rate").input_value() == "1,333.33" and "저장 환율 2026.12.28 기준" in page.locator("#discount-detail").inner_text(), "캐시 환율로 우대율 계산기 동작(저장 환율 표기)")
            check(page.locator("#cardfee-general").inner_text() == "135,000원" and "저장 환율" in page.locator("#cardfee-detail").inner_text(), "캐시 환율로 카드 수수료 비교 동작")
            check(page.locator("#target-list .target-item").nth(0).get_attribute("data-status") == "reached", "캐시 환율로 목표 도달 배지")
            check(page.locator("#chart-error").is_visible() and page.locator("#chart-svg-wrap").is_hidden(), "차트는 실패 안내만(캐시 그래프 없음)")
            ctx.close()

            # E4: 환율은 정상, 차트만 실패
            ctx = browser.new_context(viewport={"width": 1280, "height": 900}, locale="ko-KR")
            page = ctx.new_page()
            attach(page, "chart-fail")
            page.route("**/*", make_router(base, Mode(series="abort"), "chart-fail"))
            page.goto(f"{base}/index.html", wait_until="load")
            wait_rates(page, "live")
            page.wait_for_function("() => document.documentElement.dataset.chartState === 'error'", timeout=8000)
            check(page.locator("#card-USD .rate-num").inner_text() == "1,333.33", "차트 실패해도 환율 카드는 정상")
            check("지금은 흐름 데이터를 가져올 수 없어요" in page.locator("#chart-error").inner_text(), "차트 실패 안내")
            check("흐름 데이터 없음" in page.locator("#insight-grid").inner_text() and page.locator("#insight-grid").get_attribute("data-insight-state") == "none", "인사이트도 '흐름 데이터 없음'")
            # 차트 통화 다시 선택해 재시도 경로 확인(여전히 실패 → 안내 유지)
            page.select_option("#chart-currency", "EUR")
            page.wait_for_function("() => document.documentElement.dataset.chartState === 'error'", timeout=8000)
            check(page.locator("#chart-svg polyline").count() == 0, "재시도 실패에도 가짜 그래프 없음")
            ctx.close()

            # ================= F. 모바일 390×844 =================
            print("== F. 모바일 390×844 — 첫 화면 위치·넘침·스크린샷 ==")
            mctx = browser.new_context(viewport={"width": 390, "height": 844}, locale="ko-KR", device_scale_factor=2, is_mobile=True, has_touch=True,
                                       user_agent="Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Mobile Safari/537.36")
            mp = mctx.new_page()
            attach(mp, "mobile")
            mp.route("**/*", make_router(base, Mode(), "mobile"))
            mp.goto(f"{base}/index.html", wait_until="load")
            wait_ready(mp)
            layout = mp.evaluate("""() => {
                const num = document.querySelector('#card-USD .rate-num').getBoundingClientRect();
                const card = document.querySelector('#card-USD').getBoundingClientRect();
                const amt = document.getElementById('convert-amount').getBoundingClientRect();
                const conv = document.getElementById('convert').getBoundingClientRect();
                const hero = document.querySelector('.hero').getBoundingClientRect();
                return {numTop: Math.round(num.top + scrollY), numBottom: Math.round(num.bottom + scrollY), cardTop: Math.round(card.top + scrollY),
                        amtTop: Math.round(amt.top + scrollY), convTop: Math.round(conv.top + scrollY), heroH: Math.round(hero.height),
                        cardsCols: getComputedStyle(document.getElementById('rate-cards')).gridTemplateColumns.split(' ').length,
                        barW: document.querySelector('.site-header').scrollWidth, winW: innerWidth};
            }""")
            check(layout["numTop"] <= 650, f"390×844 관심 통화 환율 숫자 위치 ≤650px ({layout['numTop']}px)")
            check(layout["amtTop"] <= 844, f"390×844 환율 계산 입력란 위치 ≤844px ({layout['amtTop']}px)")
            check(layout["cardsCols"] == 2, f"모바일 카드 2열 ({layout['cardsCols']})")
            check(layout["heroH"] <= 110, f"모바일 히어로 컴팩트 ({layout['heroH']}px)")
            d, ok = overflow_ok(mp)
            check(ok, f"모바일 390px 가로 넘침 0 ({d})")
            check(mp.locator(".site-header").is_visible() and mp.locator("#rate-status").is_visible(), "모바일 상단 헤더·상태 표시")
            # 13px 미만 글씨 0
            small = mp.evaluate("""() => {
                const bad = [];
                const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
                let n;
                while ((n = walker.nextNode())) {
                    if (!n.textContent.trim()) continue;
                    const el = n.parentElement;
                    if (!el || el.closest('[hidden]') || el.closest('.sr-only')) continue;
                    const cs = getComputedStyle(el);
                    if (cs.display === 'none' || cs.visibility === 'hidden') continue;
                    const r = el.getBoundingClientRect();
                    if (r.width === 0 || r.height === 0) continue;
                    if (parseFloat(cs.fontSize) < 13) bad.push(el.tagName + ':' + n.textContent.trim().slice(0, 12) + ':' + cs.fontSize);
                }
                return bad.slice(0, 8);
            }""")
            check(not small, f"390px 13px 미만 글씨 0 ({small[:4]})")
            mp.screenshot(path=str(VERIFY / "exchange-mobile390.png"))
            mp.locator(".nav-tools > summary").click()
            check(mp.locator("#modudot-menu-life").is_visible() and mp.locator("#modudot-menu-life a:visible").count() == 9, "모바일 드롭다운 9개 항목")
            d, ok = overflow_ok(mp)
            check(ok, f"모바일 390px 드롭다운 열림 가로 넘침 0 ({d})")
            mp.keyboard.press("Escape")
            mhdr = mp.evaluate("() => { const h = document.querySelector('.site-header').getBoundingClientRect(); const inner = document.querySelector('.header-inner').getBoundingClientRect(); return {h: Math.round(h.height), inner: Math.round(inner.height)}; }")
            check(mhdr["inner"] == 54 and mhdr["h"] <= 55, f"모바일 헤더 1줄 54px (inner {mhdr['inner']} · hairline 포함 {mhdr['h']})")
            mp.locator("#navMoreToggle").click()
            check(mp.locator("#navMoreMenu").is_visible(), "모바일 ≡ 시트 열림")
            drows, dok = overflow_ok(mp)
            check(dok, f"모바일 390px ≡ 시트 열림 가로 넘침 0 ({drows})")
            mp.keyboard.press("Escape")

            # 목표 배지 2개(도달·미도달) 저장 → 환율 계산 결과 스크린샷
            mp.select_option("#target-currency", "USD")
            mp.select_option("#target-op", "below")
            mp.fill("#target-value", "1400")
            mp.click("#target-add")
            mp.select_option("#target-currency", "EUR")
            mp.select_option("#target-op", "above")
            mp.fill("#target-value", "1500")
            mp.click("#target-add")
            badges = mp.locator("#target-list .target-badge").all_inner_texts()
            check(badges == ["도달", "미도달"], f"모바일 목표 배지 도달·미도달 {badges}")
            mp.fill("#convert-amount", "500")
            check("666,665원" in mp.locator("#convert-result").inner_text(), f"모바일 환율 계산 결과 {mp.locator('#convert-result').inner_text()!r}")
            mp.evaluate("() => { document.documentElement.style.scrollBehavior = 'auto'; const h = document.querySelector('.site-header').getBoundingClientRect().height; window.scrollTo(0, document.getElementById('convert').getBoundingClientRect().top + window.scrollY - h - 4); }")
            mp.wait_for_timeout(200)
            mp.screenshot(path=str(VERIFY / "exchange-convert.png"))
            d, ok = overflow_ok(mp)
            check(ok, f"모바일 390px 환율 계산 섹션 넘침 0 ({d})")
            # 인사이트·팁 스크린샷
            ins_rect = mp.evaluate("() => { const h = document.querySelector('.site-header').getBoundingClientRect().height; const el = document.getElementById('insights'); window.scrollTo(0, el.getBoundingClientRect().top + window.scrollY - h - 4); const r = el.getBoundingClientRect(); return {top: Math.round(r.top), h: Math.round(r.height), head: Math.round(h)}; }")
            mp.wait_for_timeout(200)
            check(ins_rect["h"] <= 844 - ins_rect["head"], f"모바일 인사이트+팁 영역이 헤더 아래 한 화면 안 ({ins_rect['h']}px / {844 - ins_rect['head']}px)")
            mp.screenshot(path=str(VERIFY / "exchange-insights.png"))
            d, ok = overflow_ok(mp)
            check(ok, f"모바일 390px 인사이트 섹션 넘침 0 ({d})")
            check(not console_errors, f"모바일 콘솔 오류 없음 ({console_errors[:3]})")
            mctx.close()

            # 320 / 1280 넘침
            print("== G. 320 / 1280px 가로 넘침 0 ==")
            for w in (320, 1280):
                sctx = browser.new_context(viewport={"width": w, "height": 900}, locale="ko-KR")
                sp = sctx.new_page()
                attach(sp, f"w{w}")
                sp.route("**/*", make_router(base, Mode(), f"w{w}"))
                sp.goto(f"{base}/index.html", wait_until="load")
                wait_ready(sp)
                d, ok = overflow_ok(sp)
                check(ok, f"{w}px index 가로 넘침 0 ({d})")
                if w == 320:
                    pos = sp.evaluate("() => Math.round(document.querySelector('#card-USD .rate-num').getBoundingClientRect().top + scrollY)")
                    amt = sp.evaluate("() => Math.round(document.getElementById('convert-amount').getBoundingClientRect().top + scrollY)")
                    check(pos <= 650, f"320px 관심 통화 숫자 위치 ≤650px ({pos}px)")
                sctx.close()

            # ================= H. 격리 폴더 calc.js 단위 테스트 =================
            if not (ROOT / "portable" / "duty-calc" / "calc.js").exists():
                print("== H. portable/duty-calc/calc.js 단위 테스트 (건너뜀 — 저장소에 없음) ==")
            else:
                print("== H. portable/duty-calc/calc.js 단위 테스트 ==")
                dctx = browser.new_context(viewport={"width": 900, "height": 700}, locale="ko-KR")
                dp = dctx.new_page()
                attach(dp, "duty")
                dp.route("**/*", make_router(base, Mode(primary="abort", secondary="abort", series="abort", prev="abort"), "duty"))
                dp.goto(f"{base}/404.html", wait_until="load")
                dp.add_script_tag(url=f"{base}/portable/duty-calc/calc.js")
                duty = dp.evaluate("""() => {
                    const DC = window.DutyCalc;
                    const R = {};
                    const c = (o) => DC.calcDuty(Object.assign({currency: 'USD', shipping: 0, insurance: 0, method: 'express', origin: 'general', category: 'apparel', exchangeRate: 1350}, o));
                    R.free150 = c({price: 150});
                    R.over150 = c({price: 150.01});
                    R.us200 = c({price: 200, origin: 'us'});
                    R.us200postal = c({price: 200, origin: 'us', method: 'postal'});
                    R.us200expressOver = c({price: 200.01, origin: 'us'});
                    const ex = c({price: 180, shipping: 20});
                    R.ex = ex;
                    const po = c({price: 180, shipping: 20, method: 'postal'});
                    R.po = po;
                    const po8 = c({price: 180, shipping: 20, method: 'postal', category: 'goods8'});
                    R.po8 = po8;
                    R.pozero = c({price: 180, shipping: 20, method: 'postal', category: 'zero'});
                    R.exzero = c({price: 180, shipping: 20, category: 'zero'});
                    R.minCol = c({price: 151, category: 'zero', exchangeRate: 500});
                    R.krw = c({price: 270000, currency: 'KRW', exchangeRate: 1350});
                    R.expressBig = c({price: 2500});
                    R.postalBig = c({price: 1200, method: 'postal'});
                    R.badCat = c({price: 180, category: 'nope'}).ok;
                    R.badRate = c({price: 180, exchangeRate: 0}).ok;
                    R.badAmt = c({price: -5}).ok;
                    R.limitUS = DC.freeLimitFor('express', 'us');
                    R.limitGeneral = DC.freeLimitFor('postal', 'us');
                    R.ruleAsOf = DC.RULES.asOf;
                    R.catN = DC.CATEGORIES.length;
                    return R;
                }""")
                check(duty["free150"]["exempt"] and duty["free150"]["total"] == 0, "물품가격 150달러 이하 → 면세")
                check(not duty["over150"]["exempt"], "150.01달러 → 과세")
                check(duty["us200"]["exempt"] and duty["us200"]["freeLimitUsd"] == 200, "미국산 특송 200달러 → 면세(한미 FTA 특례)")
                check(not duty["us200postal"]["exempt"] and duty["us200postal"]["freeLimitUsd"] == 150, "미국산 우편 200달러 → 150 기준으로 과세")
                check(not duty["us200expressOver"]["exempt"], "미국산 특송 200.01달러 → 과세")
                ex = duty["ex"]
                check(ex["taxableValueKrw"] == 270000 and ex["duty"] == 35100 and ex["vat"] == 30510 and ex["total"] == 65610 and ex["collected"] == 65610, f"특송 의류 13%: 관세 {ex['duty']}·부가세 {ex['vat']}·총 {ex['total']}")
                check(ex["dutyRate"] == 0.13 and ex["vatRate"] == 0.10, "특송 세율(기본관세 13% + 부가세 10%)")
                po = duty["po"]
                check(po["taxableValueKrw"] == 270000 and po["duty"] == 48600 and po["vat"] == 0 and po["total"] == 48600, f"우편 의류 간이세율 18%: {po['duty']}원 (VAT 별도 0)")
                check(po["dutyRate"] == 0.18, "우편 간이세율 18% 적용")
                check(duty["po8"]["duty"] == 40500 and duty["po8"]["dutyRate"] == 0.15, f"우편 잡화 간이세율 15%: {duty['po8']['duty']}")
                check(duty["pozero"]["duty"] == 0 and duty["pozero"]["vat"] == 27000 and duty["pozero"]["total"] == 27000, "우편 무세 품목 → 부가세 10%만")
                check(duty["exzero"]["duty"] == 0 and duty["exzero"]["vat"] == 27000, "특송 무세 품목 → 부가세 10%만")
                check(duty["minCol"]["total"] == 7550 and duty["minCol"]["collected"] == 0 and any("1만원 미만" in w for w in duty["minCol"]["warnings"]), f"세액 1만원 미만 → 징수 제외 (total {duty['minCol']['total']}, collected {duty['minCol']['collected']})")
                check(duty["krw"]["taxableValueKrw"] == 270000 and duty["krw"]["total"] == 65610, "원화 입력 동일 결과")
                check(duty["expressBig"]["generalDeclaration"] and duty["postalBig"]["generalDeclaration"], "2,000/1,000달러 초과 → 일반수입신고 경고")
                check(duty["badCat"] is False and duty["badRate"] is False and duty["badAmt"] is False, "잘못된 입력 거부")
                check(duty["limitUS"] == 200 and duty["limitGeneral"] == 150 and duty["ruleAsOf"] == "2026-12-28" and duty["catN"] == 6, "규정 상수·품목군 6개")

                # fragment.html 이 참조하는 calc.js 로드·계산 확인(조각 안에 script 가 있으므로 조합해 실행)
                frag_html = (ROOT / "portable" / "duty-calc" / "fragment.html").read_text(encoding="utf-8")
                calc_src = (ROOT / "portable" / "duty-calc" / "calc.js").read_text(encoding="utf-8")
                dp.set_content("<!doctype html><html><body>" + frag_html + "<script>" + calc_src + "</script></body></html>")
                dp.wait_for_timeout(200)
                frag_verdict = dp.locator("#dc-verdict").inner_text()
                frag_rows = dp.locator("#dc-tbody tr").all_inner_texts()
                check("과세" in frag_verdict and "65,610원" in frag_verdict, f"fragment.html 기본값(180+20, 의류, 특송) 계산 {frag_verdict!r}")
                check(any("270,000원" in r for r in frag_rows) and any("35,100원" in r for r in frag_rows) and any("30,510원" in r for r in frag_rows), "fragment.html 과세가격·관세·부가세 행")
                dp.select_option("#dc-price", index=None) if False else None
                dp.fill("#dc-price", "120")
                dp.fill("#dc-shipping", "10")
                dp.wait_for_timeout(100)
                check("면세" in dp.locator("#dc-verdict").inner_text(), "fragment.html 면세 결과")
                check(dp.locator("#dc-basis li").count() >= 1 and "면책" in dp.locator(".dc-disclaimer").inner_text(), "fragment.html 부과 기준·면책 표시")
                dctx.close()

            # ================= I. 외부 요청 기록 =================
            print("== I. 차단된 외부 요청 ==")
            hosts = sorted(set(urllib.parse.urlparse(u).netloc for u in blocked_external))
            allowed_hosts = [h for h in hosts if h.endswith("googlesyndication.com") or h.endswith("google.com") or "doubleclick" in h]
            check(hosts == allowed_hosts, f"차단된 외부 요청은 광고 도메인뿐 ({hosts})")
            print(f"  · 차단된 요청 {len(blocked_external)}건: {hosts}")
            check(any(x.endswith(":chart:USD") for x in api_mocked) and any(x.endswith(":prev") for x in api_mocked), f"모의 응답 호출 기록: [{len(api_mocked)}건]")

            # ================= J. 실제 API 1회 확인 (브라우저 CORS 포함) =================
            print("== J. 실제 환율 API 확인 (1회) ==")
            live = {}
            try:
                req = urllib.request.Request("https://open.er-api.com/v6/latest/KRW", headers={"Origin": "https://exchange.modudot.com", "User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=20) as res:
                    hdr = res.headers.get("access-control-allow-origin")
                    data = json.loads(res.read().decode("utf-8"))
                live["er_ok"] = data.get("result") == "success"
                live["er_date"] = dt.datetime.fromtimestamp(data["time_last_update_unix"], dt.timezone.utc).strftime("%Y-%m-%d")
                live["er_usd"] = 1 / data["rates"]["USD"]
                live["er_jpy100"] = 100 / data["rates"]["JPY"]
                live["er_cors"] = hdr
                live["er_count"] = len(ER_PER_UNIT) - sum(1 for c in ER_PER_UNIT if c not in data["rates"])
                req2 = urllib.request.Request("https://api.frankfurter.dev/v1/2026-09-28..2026-12-28?base=USD&symbols=KRW", headers={"Origin": "https://exchange.modudot.com", "User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req2, timeout=20) as res2:
                    hdr2 = res2.headers.get("access-control-allow-origin")
                    data2 = json.loads(res2.read().decode("utf-8"))
                live["fr_cors"] = hdr2
                live["fr_dates"] = sorted(data2["rates"].keys())
                live["fr_last"] = data2["rates"][live["fr_dates"][-1]]["KRW"]
                req3 = urllib.request.Request("https://api.frankfurter.dev/v1/latest?base=KRW", headers={"Origin": "https://exchange.modudot.com", "User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req3, timeout=20) as res3:
                    data3 = json.loads(res3.read().decode("utf-8"))
                live["fr_latest_date"] = data3["date"]
                live["fr_usd_latest"] = 1 / data3["rates"]["USD"]
            except Exception as exc:  # noqa
                live["error"] = str(exc)
            check(live.get("er_ok") is True and live.get("er_cors") == "*", f"실제 open.er-api.com 응답·CORS ({live.get('er_cors')})")
            check(live.get("er_date") and live.get("er_usd"), f"실제 open.er-api 기준일 {live.get('er_date')} · USD {live.get('er_usd', 0):,.2f}원 · 100엔 {live.get('er_jpy100', 0):,.2f}원 · 14종 중 {live.get('er_count')}종")
            check(live.get("fr_cors") == "*" and len(live.get("fr_dates", [])) >= 30, f"실제 frankfurter 시계열 {len(live.get('fr_dates', []))}점 ({live.get('fr_dates', [''])[0]}~{live.get('fr_dates', [''])[-1]}) · 마지막 {live.get('fr_last')}원 · CORS {live.get('fr_cors')}")
            check(live.get("fr_latest_date") and live.get("fr_usd_latest"), f"실제 frankfurter latest 기준일 {live.get('fr_latest_date')} · USD {live.get('fr_usd_latest', 0):,.2f}원")
            print(f"  · 실제 API 요약: open.er-api {live.get('er_date')} USD {live.get('er_usd', 0):.2f} / frankfurter {live.get('fr_latest_date')} USD {live.get('fr_usd_latest', 0):.2f}, 시계열 {len(live.get('fr_dates', []))}점")

            # 실제 네트워크로 페이지 1회 로드 (브라우저 CORS 실동작 확인)
            lctx = browser.new_context(viewport={"width": 1280, "height": 900}, locale="ko-KR")
            lp = lctx.new_page()
            attach(lp, "live")
            blocked_live = []
            def live_router(r):
                u = r.request.url
                if u.startswith(base) or u.startswith("https://open.er-api.com/") or u.startswith("https://api.frankfurter.dev/"):
                    return r.continue_()
                blocked_live.append(u)
                return r.abort()
            lp.route("**/*", live_router)
            lp.goto(f"{base}/index.html", wait_until="load")
            try:
                wait_ready(lp, timeout=20000)
                live_browser = lp.evaluate("() => ({state: document.documentElement.dataset.ratesState, chart: document.documentElement.dataset.chartState, status: document.getElementById('rate-status').innerText, usd: document.querySelector('#card-USD .rate-num').innerText, poly: document.querySelectorAll('#chart-svg polyline').length, points: (document.querySelector('#chart-svg polyline')?.getAttribute('points') || '').split(' ').length})")
            except Exception as exc:  # noqa
                live_browser = {"error": str(exc)}
            check(live_browser.get("state") == "live" and live_browser.get("chart") == "ok", f"실제 네트워크 브라우저 로드: {live_browser}")
            if live_browser.get("state") == "live":
                check("실시간 환율" in live_browser.get("status", "") and "open.er-api.com" in live_browser.get("status", ""), f"실제 로드 상태 문구 {live_browser.get('status')}")
                check(live_browser.get("poly") == 1 and live_browser.get("points", 0) >= 30, f"실제 데이터 차트 점 {live_browser.get('points')}개")
                lp.screenshot(path=str(VERIFY / "exchange-live-desktop.png"), full_page=False)
            # ================= 광고 슬롯 사전 예약 · 문맥 상호 링크 · 최종 검토일 =================
            print("== K. 광고 슬롯·문맥 링크·최종 검토일 (데스크톱 1280 · 모바일 390) ==")
            SLOT_PAGES = {"index.html": 3, "guide-exchange-rate.html": 2, "about.html": 0, "privacy.html": 0, "terms.html": 0}
            CONTEXT_HREFS = {
                "index.html": ["https://calculator.modudot.com/overseas-stock-tax.html", "https://calculator.modudot.com/yearend-card.html", "https://calculator.modudot.com/duty-calc.html"],
                "guide-exchange-rate.html": ["https://calculator.modudot.com/overseas-stock-tax.html", "https://calculator.modudot.com/yearend-card.html", "https://calculator.modudot.com/duty-calc.html"],
            }
            for vw, vh, vtag in [(1280, 900, "데스크톱"), (390, 844, "모바일")]:
                sctx = browser.new_context(viewport={"width": vw, "height": vh}, locale="ko-KR")
                spg = sctx.new_page()
                attach(spg, f"adslot-{vw}")
                spg.route("**/*", make_router(base, Mode(), f"adslot-{vw}"))
                for pg, n_slots in SLOT_PAGES.items():
                    spg.goto(f"{base}/{pg}", wait_until="load")
                    spg.wait_for_timeout(150)
                    ov = spg.evaluate("() => ({doc: document.documentElement.scrollWidth, body: document.body.scrollWidth, w: window.innerWidth})")
                    check(ov["doc"] <= ov["w"] and ov["body"] <= ov["w"], f"{vtag} {pg}: 가로 넘침 0 ({ov['doc']}/{ov['body']}/{ov['w']})")
                    check("최종 검토일 2027-01-02" in spg.locator(".footer-bottom").inner_text() and "© 2027 모두닷." in spg.locator(".footer-bottom").inner_text(),
                          f"{vtag} {pg}: 푸터 © 2027 · 최종 검토일 2027-01-02")
                    n = spg.locator(".ad-slot").count()
                    check(n == n_slots, f"{vtag} {pg}: 광고 슬롯 {n_slots}개 ({n})")
                    if n_slots:
                        state = spg.evaluate("""() => Array.from(document.querySelectorAll('.ad-slot')).map(el => {
                            const cs = getComputedStyle(el);
                            return {id: el.dataset.adSlot, display: cs.display, h: el.getBoundingClientRect().height, marginTop: cs.marginTop};
                        })""")
                        check(all(s["display"] == "none" and s["h"] == 0 for s in state), f"{vtag} {pg}: 빈 광고 슬롯은 display:none · 높이 0 (빈 칸 노출 0)")
                        check(all(s["marginTop"] == "26px" for s in state), f"{vtag} {pg}: 광고 슬롯 여백 26px (≥24px)")
                        styled = spg.evaluate("""() => {
                            const el = document.querySelector('.ad-slot');
                            el.textContent = '광고 테스트';
                            const cs = getComputedStyle(el);
                            const before = getComputedStyle(el, '::before');
                            return {display: cs.display, minH: cs.minHeight, h: Math.round(el.getBoundingClientRect().height), label: before.content};
                        }""")
                        check(styled["display"] != "none" and styled["minH"] == "90px" and styled["h"] >= 90, f"{vtag} {pg}: 광고 삽입 시 표시·min-height 90px ({styled})")
                        check(styled["label"] == '"광고"', f"{vtag} {pg}: 광고 삽입 시 상단 '광고' 라벨")
                        spg.evaluate("() => { document.querySelector('.ad-slot').textContent = ''; }")
                        check(spg.evaluate("() => getComputedStyle(document.querySelector('.ad-slot')).display") == "none", f"{vtag} {pg}: 광고 다시 비우면 숨김")
                    if pg in CONTEXT_HREFS:
                        links = spg.evaluate("""() => Array.from(document.querySelectorAll('.context-links a')).map(a => ({href: a.getAttribute('href'), vis: a.offsetParent !== null, h: Math.round(a.getBoundingClientRect().height), text: a.textContent.trim()}))""")
                        check([l["href"] for l in links] == CONTEXT_HREFS[pg], f"{vtag} {pg}: 문맥 상호 링크 {[l['text'] for l in links]}")
                        check(all(l["vis"] and l["h"] >= 28 for l in links), f"{vtag} {pg}: 상호 링크 모두 보임·터치 28px+")
                        cl = spg.evaluate("() => { const n = document.querySelector('.context-links'); const r = n.getBoundingClientRect(); return {one: Math.round(r.height), w: Math.round(r.width), title: n.querySelector('.context-links-title').textContent.trim()}; }")
                        check(cl["title"] == "함께 쓰면 좋은 도구" and cl["w"] > 0, f"{vtag} {pg}: 상호 링크 1줄 카드 제목·표시 ({cl})")
                sctx.close()
            check(not console_errors, f"광고 슬롯·상호 링크 페이지 콘솔 오류 0 ({console_errors[:3]})")

            lctx.close()

            browser.close()

    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()

    print(f"\n결과: {checks - len(errors)}/{checks} 통과")
    print(f"스크린샷: {VERIFY}")
    if errors:
        for e in errors:
            print(" -", e)
        sys.exit(1)


if __name__ == "__main__":
    main()
