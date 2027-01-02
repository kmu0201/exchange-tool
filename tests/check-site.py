#!/usr/bin/env python3
"""오늘 환율 정적 검사 — 메타·SEO·3그룹 9개 서비스·FAQ/JSON-LD 일치·보안 위생·금지어·격리 폴더."""
import html
import json
import pathlib
import re
import sys
import xml.etree.ElementTree as ET

ROOT = pathlib.Path(__file__).resolve().parents[1]
errors = []
checks = 0

SERVICES = [
    ("생활·금융 계산기", "https://calculator.modudot.com/"),
    ("계약·서류 점검", "https://doccheck.modudot.com/"),
    ("오늘 환율", "https://exchange.modudot.com/"),
    ("이미지 편집기", "https://imagetool.modudot.com/"),
    ("PDF 생성·편집기", "https://pdftool.modudot.com/"),
    ("엑셀·CSV 변환기", "https://sheettool.modudot.com/"),
    ("QR 생성기", "https://qrtool.modudot.com/"),
    ("SEO·마케팅 도구", "https://seotool.modudot.com/"),
    ("네트워크·보안 도구", "https://networktool.modudot.com/"),
]
GROUPS = [
    ("💰 생활·금융", ["생활·금융 계산기", "계약·서류 점검", "오늘 환율"]),
    ("📁 문서·이미지", ["이미지 편집기", "PDF 생성·편집기", "엑셀·CSV 변환기"]),
    ("💼 비즈니스", ["QR 생성기", "SEO·마케팅 도구", "네트워크·보안 도구"]),
]
FORBIDDEN = ["미니게임", "오늘뭐먹지", "사다리타기", "menu-roulette", "menupick", "룰렛", "돌림판"]
# 사이트에서 빼서 portable/duty-calc/ 로 격리한 직구 관세 계산 잔재 (사이트 HTML 에 0건이어야 함)
DUTY_REMNANTS = ["직구 관세", "관세 계산", "면세", "과세가격", "간이세율", "guide-direct-buy-duty", "tab-btn", 'id="panel-']
# 해외직구 관부가세는 이 사이트 자체 계산기가 아니라 calculator의 관부가세 계산기로 문맥 상호 링크만 연결한다
CONTEXT_LINKS = [
    ("https://calculator.modudot.com/overseas-stock-tax.html", "해외주식 양도세 계산기"),
    ("https://calculator.modudot.com/yearend-card.html", "연말정산 카드 25% 계산기"),
    ("https://calculator.modudot.com/duty-calc.html", "해외직구 관부가세 계산기"),
]
SITE_HTML = ["index.html", "guide-exchange-rate.html", "about.html", "privacy.html", "terms.html", "404.html"]


def check(cond, label):
    global checks
    checks += 1
    if cond:
        print("  ✓", label)
    else:
        errors.append(label)
        print("  ✗", label)


def extract_div(text, open_re):
    """open_re 로 찾은 <div ...> 부터 중첩 <div> 를 균형 있게 잘라낸다."""
    m = re.search(open_re, text)
    if not m:
        return ""
    i = m.start()
    depth = 0
    for tok in re.finditer(r"<div\b[^>]*>|</div>", text[i:]):
        depth += -1 if tok.group(0).startswith("</") else 1
        if depth == 0:
            return text[i:i + tok.end()]
    return ""


def norm(s):
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    return re.sub(r"\s+", " ", s).strip()


def korean_len(s):
    return len(re.sub(r"\s+", "", s))


def main():
    print("== 파일 · 도메인 메타 ==")
    required = ["index.html", "guide-exchange-rate.html", "about.html", "privacy.html", "terms.html", "404.html",
                "styles.css", "core.js", "app.js", "pwa.js", "sw.js", "favicon.svg", "CNAME", "robots.txt",
                "sitemap.xml", "ads.txt", "_config.yml", "README.md",
                "icon-192.png", "icon-512.png", "icon-maskable-192.png", "icon-maskable-512.png", "apple-touch-icon.png"]
    # portable/duty-calc 는 사이트 밖 작업 자료라 저장소에 없을 수 있다 (있으면 아래에서 검사)
    check(not (ROOT / "portable").exists(), "portable/ 작업 자료 폴더가 저장소에 없음 (공개 사이트 외 자원 제외)")
    for f in required:
        check((ROOT / f).is_file(), f"{f} 존재")
    cfg = (ROOT / "_config.yml").read_text(encoding="utf-8") if (ROOT / "_config.yml").is_file() else ""
    check("exclude:" in cfg and "tests" in cfg and "README.md" in cfg, "_config.yml: tests·README.md 배포 산출물 제외")
    check(not (ROOT / ".nojekyll").exists(), ".nojekyll 없음(Jekyll exclude 적용)")
    check((ROOT / "CNAME").read_text(encoding="utf-8").strip() == "exchange.modudot.com", "CNAME = exchange.modudot.com (한 줄)")
    check(len((ROOT / "CNAME").read_text(encoding="utf-8").splitlines()) == 1, "CNAME 한 줄")
    check((ROOT / "ads.txt").read_text(encoding="utf-8").strip() == "google.com, pub-3354868182171200, DIRECT, f08c47fec0942fa0", "ads.txt 정확히 일치")
    robots = (ROOT / "robots.txt").read_text(encoding="utf-8")
    check("User-agent: *" in robots and "Allow: /" in robots and "Sitemap: https://exchange.modudot.com/sitemap.xml" in robots, "robots.txt 내용")
    check("portable" not in robots and "duty" not in robots.lower(), "robots.txt에 격리 폴더 없음")
    st = ET.parse(ROOT / "sitemap.xml").getroot()
    ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    locs = [e.text.strip() for e in st.findall(".//s:loc", ns)]
    lastmods = [e.text.strip() for e in st.findall(".//s:lastmod", ns)]
    check(locs[0] == "https://exchange.modudot.com/" and lastmods[0] == "2027-01-01", "sitemap 첫 URL·lastmod 2027-01-01")
    check(len(locs) == 5, f"sitemap URL 5개 ({len(locs)})")
    check(all(u.startswith("https://exchange.modudot.com/") for u in locs), "sitemap 모든 URL이 exchange.modudot.com")
    check(all(m == "2026-12-28" for m in lastmods[1:]), "sitemap 나머지 lastmod 2026-12-28")
    check("https://exchange.modudot.com/guide-exchange-rate.html" in locs, "sitemap에 guide-exchange-rate.html 포함")
    check(not any("duty" in u.lower() or "portable" in u.lower() or "guide-direct-buy" in u for u in locs), "sitemap에 직구·격리 폴더 없음")
    sm_txt = (ROOT / "sitemap.xml").read_text(encoding="utf-8")
    check("portable" not in sm_txt and "duty" not in sm_txt.lower(), "sitemap.xml에 portable/duty 흔적 없음")

    index = (ROOT / "index.html").read_text(encoding="utf-8")
    print("== index.html 메타·SEO·보안 위생 ==")
    check('<html lang="ko">' in index and 'name="viewport"' in index, "한국어 문서 + viewport")
    title = re.search(r"<title>(.*?)</title>", index).group(1)
    check(title == "오늘 환율 계산기 · 환전 우대율 80%·90% 절약액, 해외결제 카드 수수료 비교 | 모두닷", f"title '오늘 환율 계산기 · 환전 우대율 80%·90% 절약액, 해외결제 카드 수수료 비교 | 모두닷' ({title})")
    desc = re.search(r'<meta name="description" content="([^"]+)"', index).group(1)
    check(70 <= len(desc) <= 78, f"index description 70~78자 (네이버 80자 제한, {len(desc)}자)")
    check(desc == re.search(r'<meta property="og:description" content="([^"]+)"', index).group(1) == re.search(r'<meta name="twitter:description" content="([^"]+)"', index).group(1), "description = og:description = twitter:description")
    check("환율" in title and "환전 우대율" in title and "해외결제" in title, "title에 환율·환전 우대율·해외결제 포함")
    check('<link rel="canonical" href="https://exchange.modudot.com/">' in index, "canonical = https://exchange.modudot.com/")
    for prop in ["og:type", "og:site_name", "og:title", "og:description", "og:url", "og:image", "og:locale"]:
        check(f'property="{prop}"' in index, f"{prop} 메타 존재")
    check('property="og:url" content="https://exchange.modudot.com/"' in index, "og:url 일치")
    check('name="twitter:card"' in index, "twitter:card 메타")
    check(index.count('name="naver-site-verification"') == 1 and '<meta name="naver-site-verification" content="36eb4d90d951748e21d0219fbfd9220ceeafe987" />' in index, "naver-site-verification 메타 정확히 1회")
    check(index.count("https://exchange.modudot.com/") >= 3, "도메인 메타 반영")
    check("pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client=ca-pub-3354868182171200" in index, "AdSense 스크립트 포함")
    check("ca-pub-3354868182171200" in index and index.count("adsbygoogle.js") == 1, "AdSense 스크립트 index에 1개")
    srcs = re.findall(r'<script[^>]+src="([^"]+)"', index)
    allowed = [s for s in srcs if s.startswith("https://pagead2.googlesyndication.com/") or s.startswith("./")]
    check(srcs == allowed, f"외부 스크립트는 AdSense뿐 ({srcs})")
    check("./core.js" in index and "./app.js" in index and "./pwa.js" in index, "로컬 core·app·pwa 로드")
    check(not re.search(r'<link[^>]+rel="stylesheet"[^>]+href="https?://|href="https?://[^"]+"[^>]*rel="stylesheet"', index), "외부 CSS/CDN 링크 없음")
    check(not re.search(r'\son[a-z]+\s*=\s*"', index), "인라인 이벤트 핸들러 없음")
    h1s = re.findall(r"<h1[^>]*>(.*?)</h1>", index, re.S)
    check(len(h1s) == 1 and norm(h1s[0]) == "오늘 환율", f"h1 '오늘 환율' 1개 ({[norm(h) for h in h1s]})")

    print("== 홈 구성 요소 (관심 통화·환율 계산·차트·인사이트·목표·보드) ==")
    for eid in [
        "rate-dot", "rate-status", "source-badge", "rate-date", "refresh-rates", "rate-banner", "rate-cards",
        "interest-count", "picker-chips", "convert-currency", "convert-swap", "convert-amount", "convert-amount-label",
        "convert-amount-unit", "convert-presets", "convert-result", "convert-detail", "convert-jpy-note",
        "chart-currency", "chart-range", "chart-loading", "chart-error", "chart-svg-wrap", "chart-svg", "chart-stats", "chart-note",
        "insight-grid", "tip-list", "target-currency", "target-op", "target-value", "target-add", "target-msg",
        "target-empty", "target-list", "target-count", "board-main", "more-rates", "board-more", "more-rates-count", "faq",
        "fees", "fx-discount", "discount-currency", "discount-amount", "discount-amount-label", "discount-amount-unit",
        "discount-mode", "discount-rate", "discount-rate-unit", "discount-rate-reset", "discount-spread", "discount-result",
        "discount-detail", "discount-table-wrap", "discount-table", "discount-rows", "card-fee", "cardfee-currency",
        "cardfee-amount", "cardfee-amount-unit", "cardfee-brand", "cardfee-issuer", "cardfee-result", "cardfee-grid",
        "cardfee-general", "cardfee-general-sub", "cardfee-travel", "cardfee-travel-sub", "cardfee-diff", "cardfee-detail",
    ]:
        check(f'id="{eid}"' in index, f"요소 #{eid} 존재")
    check('id="card-USD"' not in index, "카드는 JS가 렌더(정적 카드 없음)")
    order = [index.index(x) for x in ['id="rates"', 'id="convert"', 'id="fees"', 'id="chart"', 'id="insights"', 'id="targets"', 'id="all-rates"']]
    check(order == sorted(order), "섹션 순서: 관심 통화 → 환율 계산 → 우대율·카드 수수료 → 차트 → 함께 보면 좋은 정보 → 목표 환율 → 전체 통화")
    check("환전 우대율 절약액 계산" in index and "해외결제 카드 수수료 비교" in index, "실전 계산 2종 제목")
    check("관심 통화 환율" in index and "환율 계산" in index and "환율 흐름" in index and "함께 보면 좋은 정보" in index and "목표 환율" in index and "전체 통화 환율" in index, "섹션 제목 6개")
    check("고정 버튼" in index and "📌" not in index, "고정 버튼 안내 문구")
    check("3개월 평균 대비" in (ROOT / "app.js").read_text(encoding="utf-8"), "3개월 평균 대비 인사이트")
    tips = re.findall(r'<li class="tip-item">(.*?)</li>', index, re.S)
    check(len(tips) == 4, f"환전·카드 팁 4줄 ({len(tips)})")
    tip_txt = norm(" ".join(tips))
    check("환전" in tip_txt and "카드" in tip_txt and "주말" in tip_txt and "과세환율" in tip_txt, "팁 주제 4가지(환전·카드·주말·과세환율)")
    check("기준일 2026-12-28" in index, "팁 기준일 2026-12-28")
    for url in ["https://portal.kfb.or.kr/compare/foreign_exchange.php",
                "https://customer.crefia.or.kr/common/forward.xx?url=%2Fcustomer%2Fguard%2FguardCreditcardUseGuide5",
                "https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html",
                "https://unipass.customs.go.kr/clip/com/bsopcomn/baseinfo/otsd/COM0101049Q.do"]:
        check(f'href="{url}"' in index, f"팁 공식 출처 링크 {url[:48]}…")
    for m in re.finditer(r'<a\b[^>]*target="_blank"[^>]*>', index):
        check('rel="noopener noreferrer"' in m.group(0), "index _blank 링크 rel=noopener noreferrer")
    check("환율 계산 바로 쓰기" not in index and ">계산기" not in index, "탭·계산기 UI 없음(환율 계산은 화면에 바로)")

    print("== 직구 잔재 0건 (사이트 HTML) ==")
    for f in SITE_HTML:
        text = (ROOT / f).read_text(encoding="utf-8")
        for word in DUTY_REMNANTS:
            check(word not in text, f"{f}: '{word}' 0건")
    for f in SITE_HTML:
        text = (ROOT / f).read_text(encoding="utf-8")
        check('href="./portable' not in text and "guide-direct-buy-duty" not in text and 'href="./guide-direct-buy-duty.html"' not in text,
              f"{f}: 격리 폴더 링크 없음")

    print("== 모든 HTML 페이지 공통 3그룹 9개 서비스 메뉴·링크 위생 ==")
    html_files = sorted(ROOT.glob("*.html"))
    for f in html_files:
        text = f.read_text(encoding="utf-8")
        if f.name == "404.html":
            check('name="robots" content="noindex' in text, "404.html: noindex")
            continue
        for name, url in SERVICES:
            check(f'href="{url}"' in text, f"{f.name}: {url} 링크")
        menu_html = extract_div(text, r'<div class="nav-menu nav-menu-tools" id="modudot-menu-life"[^>]*>')
        check(bool(menu_html), f"{f.name}: 모두닷 서비스 메뉴 존재")
        if menu_html:
            titles = re.findall(r'class="modudot-menu-title"[^>]*>([^<>]+)</span>', menu_html)
            check(titles == [g[0] for g in GROUPS], f"{f.name}: 카테고리 제목 3개 {titles}")
            groups = re.findall(r'<div class="modudot-menu-group"[^>]*>(.*?)</div>', menu_html, re.S)
            check(len(groups) == 3, f"{f.name}: 메뉴 그룹 3개 ({len(groups)})")
            if len(groups) == 3:
                for (gname, expected), gh in zip(GROUPS, groups):
                    names = re.findall(r'>([^<>]+)</a>', gh)
                    check(names == expected, f"{f.name}: {gname} → {names}")
            names_all = re.findall(r'<a href="https://[^"]+"[^>]*>([^<>]+)</a>', menu_html)
            check(names_all == [n for n, _ in SERVICES], f"{f.name}: 전체 9개 서비스 순서 {names_all}")
            check(names_all[-1] == "네트워크·보안 도구", f"{f.name}: 네트워크·보안 도구 맨 끝 유지")
            check(names_all[1] == "계약·서류 점검" and names_all[2] == "오늘 환율", f"{f.name}: 생활·금융 2번 '계약·서류 점검'·3번 '오늘 환율'")
        check(text.count('<header class="site-header">') == 1 and "modudot-bar" not in text and "modudot-toggle" not in text,
              f"{f.name}: 1줄 유리 네이비 헤더 1개 (옛 2단 헤더 없음)")
        nav_html = text.split('class="site-nav"', 1)[1].split("</nav>", 1)[0] if 'class="site-nav"' in text else ""
        order = [nav_html.find('class="pwa-install-btn" href="https://modudot.com/install"'), nav_html.find('<details class="nav-tools">'),
                 nav_html.find('class="nav-link" href="./guide-exchange-rate.html"'),
                 nav_html.find('class="nav-link" href="https://modudot.com/about"'), nav_html.find('id="navMoreToggle"')]
        check(-1 not in order and order == sorted(order),
              f"{f.name}: 헤더 순서 [↓ 설치] · 전체 도구 ▾ · 가이드 · 소개 · ≡ ({order})")
        check('id="navMoreMenu"' in nav_html and 'href="./privacy.html"' in nav_html and 'href="./terms.html"' in nav_html,
              f"{f.name}: 모바일 ≡ 시트에 주요 페이지·가이드·소개·정책 연결")
        check(text.count('aria-current="page"') == 1 and 'href="https://exchange.modudot.com/" aria-current="page">오늘 환율</a>' in text,
              f"{f.name}: 현재 페이지 오늘 환율 표시")
        for m in re.finditer(r'<a\b[^>]*target="_blank"[^>]*>', text):
            check('rel="noopener noreferrer"' in m.group(0), f"{f.name}: _blank 링크 rel=noopener noreferrer")
        check('rel="icon"' in text and 'lang="ko"' in text, f"{f.name}: lang·favicon")
        if f.name != "404.html":
            check("contact@modudot.com" in text, f"{f.name}: 공개 문의 메일 contact@modudot.com")
            check("pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client=ca-pub-3354868182171200" in text, f"{f.name}: AdSense 스크립트 포함")
            s = re.findall(r'<script[^>]+src="([^"]+)"', text)
            al = [x for x in s if x.startswith("https://pagead2.googlesyndication.com/") or x.startswith("./")]
            check(s == al, f"{f.name}: 외부 스크립트는 AdSense뿐 ({s})")
            check(not re.search(r'\son[a-z]+\s*=\s*"', text), f"{f.name}: 인라인 이벤트 핸들러 없음")
            check(f'<link rel="canonical" href="https://exchange.modudot.com/{"" if f.name == "index.html" else f.name}">' in text,
                  f"{f.name}: canonical")
        d = re.search(r'<meta name="description" content="([^"]+)"', text).group(1)
        check(len(d) <= 150, f"{f.name}: description 150자 이내 ({len(d)}자)")
    titles_all = {}
    for f in html_files:
        t = re.search(r"<title>(.*?)</title>", f.read_text(encoding="utf-8")).group(1)
        titles_all.setdefault(t, []).append(f.name)
    dup_t = {k: v for k, v in titles_all.items() if len(v) > 1}
    check(not dup_t, f"중복 title 없음 ({dup_t})")
    descs_all = {}
    for f in html_files:
        d = re.search(r'<meta name="description" content="([^"]+)"', f.read_text(encoding="utf-8")).group(1)
        descs_all.setdefault(d, []).append(f.name)
    dup_d = {k: v for k, v in descs_all.items() if len(v) > 1}
    check(not dup_d, f"중복 description 없음 ({dup_d})")

    print("== guide-exchange-rate.html 가이드 페이지 ==")
    guide_html = (ROOT / "guide-exchange-rate.html").read_text(encoding="utf-8")
    check('<link rel="canonical" href="https://exchange.modudot.com/guide-exchange-rate.html">' in guide_html, "guide canonical")
    check('property="og:url" content="https://exchange.modudot.com/guide-exchange-rate.html"' in guide_html, "guide og:url 일치")
    check('property="og:type" content="article"' in guide_html, "guide og:type article")
    for prop in ["og:site_name", "og:title", "og:description", "og:locale", "og:image"]:
        check(f'property="{prop}"' in guide_html, f"guide {prop} 메타 존재")
    check('name="twitter:card"' in guide_html, "guide twitter:card 메타")
    check('href="./index.html#convert"' in guide_html, "guide → 환율 계산 CTA 버튼")
    check('href="./guide-exchange-rate.html"' in index, "index → guide-exchange-rate.html 링크")
    check("기준일 2026-12-28" in guide_html and "2026-12-28" in guide_html, "guide 기준일 2026-12-28")
    for kw in ["100엔당", "환전 수수료", "우대", "해외 카드", "주말", "과세환율", "면책"]:
        check(kw in guide_html, f"guide: '{kw}' 내용")
    for url in ["https://portal.kfb.or.kr/compare/foreign_exchange.php",
                "https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html",
                "https://unipass.customs.go.kr/clip/com/bsopcomn/baseinfo/otsd/COM0101049Q.do",
                "https://www.law.go.kr/LSW/LsiJoLinkP.do?docType=JO&lsNm=%EA%B4%80%EC%84%B8%EB%B2%95&joNo=001800000&languageType=KO&paras=1"]:
        check(url in guide_html, f"guide 공식 출처 링크 {url[:46]}…")
    gld_scripts = re.findall(r'<script type="application/ld\+json">(.*?)</script>', guide_html, re.S)
    check(len(gld_scripts) == 1, "guide: JSON-LD 스크립트 1개")
    gld = json.loads(gld_scripts[0])
    ggraph = gld.get("@graph", [])
    gtypes = [x.get("@type") for x in ggraph]
    check("Article" in gtypes and "BreadcrumbList" in gtypes and "FAQPage" in gtypes, "guide: JSON-LD Article·BreadcrumbList·FAQPage")
    garticle = next(x for x in ggraph if x.get("@type") == "Article")
    check(garticle.get("datePublished") == "2026-12-28" and garticle.get("dateModified") == "2026-12-30", "guide: Article 날짜 2026-12-28 발행·2026-12-30 수정")
    gfaq = next(x for x in ggraph if x.get("@type") == "FAQPage")
    gqs = gfaq["mainEntity"]
    check(len(gqs) == 4, f"guide: FAQPage 질문 4개 ({len(gqs)})")
    check(all(q["acceptedAnswer"]["text"].strip() for q in gqs), "guide: 모든 FAQ 답변 비어 있지 않음")
    gvisible = re.findall(r'<details class="faq-item">\s*<summary>(.*?)</summary>\s*<div class="faq-a"><p>(.*?)</p></div>', guide_html, re.S)
    check(len(gvisible) == len(gqs), f"guide: 화면 FAQ 개수 == JSON-LD ({len(gvisible)}/{len(gqs)})")
    gmatch = True
    for (vq, va), lq in zip(gvisible, gqs):
        if norm(vq) != lq["name"].strip() or norm(va) != lq["acceptedAnswer"]["text"].strip():
            gmatch = False
            print("    불일치:", norm(vq)[:40], "|", lq["name"][:40])
    check(gmatch, "guide: 화면 FAQ 문구 == FAQPage JSON-LD 문구")
    gart = re.search(r'<article class="prose">.*?</article>', guide_html, re.S)
    gart_body = re.sub(r'<nav class="context-links".*?</nav>', "", gart.group(0) if gart else "", flags=re.S)
    gkorean = korean_len(norm(gart_body))
    check(1800 <= gkorean <= 2500, f"guide: 본문 분량 {gkorean}자 (1,800~2,500)")
    gtable = re.search(r'<article class="prose">.*?</article>', guide_html, re.S).group(0)
    check("<table" in gtable and "<h2" in gtable, "guide: 표·소제목 중심 구성")

    print("== index FAQ · JSON-LD · 본문 분량 ==")
    ld_scripts = re.findall(r'<script type="application/ld\+json">(.*?)</script>', index, re.S)
    check(len(ld_scripts) == 1, "JSON-LD 스크립트 1개")
    ld = json.loads(ld_scripts[0])
    graph = ld.get("@graph", [])
    types = [g.get("@type") for g in graph]
    check("WebApplication" in types and "WebSite" in types and "FAQPage" in types, "JSON-LD WebApplication·WebSite·FAQPage")
    faq_ld = next(g for g in graph if g.get("@type") == "FAQPage")
    qs = faq_ld["mainEntity"]
    check(len(qs) == 11, f"FAQPage 질문 {len(qs)}개")
    check(all(q["acceptedAnswer"]["text"].strip() for q in qs), "모든 FAQ 답변 비어 있지 않음")
    visible_q = re.findall(r'<details class="faq-item"(?: open)?>\s*<summary>(.*?)</summary>\s*<div class="faq-a"><p>(.*?)</p></div>', index, re.S)
    check(index.count('<details class="faq-item" open>') == 2 and index.count('<details class="more-fold" id="faq" open>') == 1,
          "FAQ 상위 2개 기본 open·FAQ 접힘 자체도 open")
    check(len(visible_q) == len(qs), f"화면 FAQ 개수 == JSON-LD ({len(visible_q)}/{len(qs)})")
    match = True
    for (vq, va), lq in zip(visible_q, qs):
        if norm(vq) != lq["name"].strip() or norm(va) != lq["acceptedAnswer"]["text"].strip():
            match = False
            print("    불일치:", norm(vq)[:40], "|", lq["name"][:40])
    check(match, "화면 FAQ 문구 == FAQPage JSON-LD 문구")

    print("== JS 보안 위생 ==")
    core_js = (ROOT / "core.js").read_text(encoding="utf-8")
    app_js = (ROOT / "app.js").read_text(encoding="utf-8")
    for f, js in [("core.js", core_js), ("app.js", app_js)]:
        check(not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write", js), f"{f}: HTML 주입 API 미사용")
        check("eval(" not in js and "new Function" not in js, f"{f}: eval/new Function 없음")
    check("fetch(" not in core_js and "XMLHttpRequest" not in core_js and "sendBeacon" not in core_js, "core.js: 네트워크 API 없음")
    check("localStorage" not in core_js, "core.js: localStorage 미사용")
    check("XMLHttpRequest" not in app_js and "sendBeacon" not in app_js, "app.js: XHR·sendBeacon 없음")
    check("textContent" in app_js and "createElement" in app_js and "createElementNS" in app_js, "app.js: createElement(NS) + textContent")
    check("sessionStorage" not in app_js and "sessionStorage" not in core_js, "sessionStorage 미사용")
    check("localStorage" in app_js and "modudot-exchange-cache-v1" in app_js and "modudot-exchange-interests-v1" in app_js and "modudot-exchange-targets-v1" in app_js, "app.js: localStorage 키 3개")
    check("https://open.er-api.com/v6/latest/KRW" in app_js, "app.js: 1차 API open.er-api.com")
    check("https://api.frankfurter.dev/v1/latest?base=KRW" in app_js, "app.js: 2차 API frankfurter.dev latest")
    check("https://api.frankfurter.dev/v1/" in app_js, "app.js: frankfurter 시계열 base URL")
    urls = set(re.findall(r"https://[a-zA-Z0-9._/-]+", app_js))
    api_ok = {u for u in urls if u.startswith("https://open.er-api.com/") or u.startswith("https://api.frankfurter.dev/")}
    check(urls == api_ok, f"app.js의 외부 URL은 환율 API 2곳뿐 ({sorted(urls - api_ok)})")
    for needle, label in [
        ("renderDiscount", "app.js: 환전 우대율 계산 렌더"),
        ("renderCardFee", "app.js: 해외결제 카드 수수료 비교 렌더"),
        ("exchangeDiscount", "app.js: 우대율 계산 코어 호출"),
        ("cardFeeCompare", "app.js: 카드 수수료 코어 호출"),
        ("실시간 환율이 아니에요", "app.js: 저장 환율 '실시간 아님' 안내"),
        ("fetchPrevSeries", "app.js: 전일 대비 시계열 조회"),
        ("loadChart", "app.js: 차트 로딩 함수"),
        ("지금은 흐름 데이터를 가져올 수 없어요", "app.js: 차트 실패 안내(가짜 그래프 없음)"),
        ("buildChartGeometry", "app.js: SVG 차트 좌표"),
        ("createElementNS", "app.js: SVG 직접 그리기"),
        ("computeSeriesStats", "app.js: 시계열 통계"),
        ("evaluateTarget", "app.js: 목표 환율 판정"),
        ("orderInterests", "app.js: 고정 통화 맨 위 정렬"),
    ]:
        check(needle in app_js, label)
    for needle, label in [
        ("parseErApi", "core.js: open.er-api 파싱"),
        ("parseFrankfurterLatest", "core.js: frankfurter latest 파싱"),
        ("parseFrankfurterKrwSeries", "core.js: frankfurter KRW 시계열 파싱"),
        ("parseFrankfurterChartSeries", "core.js: 차트 시계열 파싱"),
        ("computeSeriesStats", "core.js: 3개월 통계"),
        ("buildChartGeometry", "core.js: 차트 좌표"),
        ("evaluateTarget", "core.js: 목표 판정"),
        ("addTarget", "core.js: 목표 추가(최대 10)"),
        ("TARGET_MAX = 10", "core.js: 목표 최대 10개"),
        ("DEFAULT_INTERESTS = ['USD', 'JPY', 'CNY', 'EUR']", "core.js: 기본 관심 통화 4개"),
        ("unit: 100", "core.js: 100단위 통화(JPY·VND)"),
        ("convert", "core.js: 환율 계산"),
        ("exchangeDiscount", "core.js: 환전 우대율 절약액 계산"),
        ("cardFeeCompare", "core.js: 해외결제 카드 수수료 비교"),
        ("PREFER_RATES = [0, 50, 80, 90, 100]", "core.js: 우대율 5단계(0·50·80·90·100%)"),
        ("DEFAULT_SPREADS", "core.js: 스프레드 대표 참고치"),
        ("defaultSpread", "core.js: 통화별 기본 스프레드"),
        ("CARD_FEE_DEFAULTS", "core.js: 카드 수수료 기본 참고치"),
    ]:
        check(needle in core_js, label)
    cm = re.search(r"var CURRENCIES = \[(.*?)\];", core_js, re.S)
    ncur = len(re.findall(r"code: '", cm.group(1))) if cm else 0
    check(ncur >= 12, f"core.js: 통화 {ncur}종 (12종 이상)")
    check("TWD" in core_js and "VND" in core_js and "JPY" in core_js and "USD" in core_js, "core.js: 주요 통화 포함")

    print("== 보조 페이지 정책 문구 ==")
    privacy = (ROOT / "privacy.html").read_text(encoding="utf-8")
    terms = (ROOT / "terms.html").read_text(encoding="utf-8")
    about = (ROOT / "about.html").read_text(encoding="utf-8")
    check("서버로 전송되거나 자체 서버에 저장되지 않습니다" in privacy and "Google AdSense" in privacy, "privacy: 미전송·AdSense 안내")
    check("localStorage" in privacy and "최대 10개" in privacy and "open.er-api.com" in privacy and "api.frankfurter.dev" in privacy, "privacy: localStorage·외부 API 안내")
    check("면책" in terms and "고의 또는 중대한 과실" in terms and "contact@modudot.com" in terms, "terms: 면책·문의 안내")
    check("exchange-tool" in about and "contact@modudot.com" in about and "3개월" in about, "about: 저장소·문의·기능 안내")
    check("kmu0201/exchange-tool" in about, "about: 저장소 kmu0201/exchange-tool")
    idx_fb = re.search(r'<div class="wrap footer-bottom">(.*?)</div>', index, re.S)
    check(bool(idx_fb) and '<a href="mailto:contact@modudot.com">contact@modudot.com</a>' in idx_fb.group(1),
          "index 푸터에 문의 메일 링크 mailto:contact@modudot.com")

    print("== 광고 슬롯 사전 예약 · 최종 검토일 · 문맥 상호 링크 ==")
    content_pages = ["index.html", "guide-exchange-rate.html"]
    policy_pages = ["about.html", "privacy.html", "terms.html"]
    for pname in content_pages:
        txt = (ROOT / pname).read_text(encoding="utf-8")
        slots = re.findall(r'<div class="ad-slot" data-ad-slot="([a-z0-9-]+)" aria-hidden="true"></div>', txt)
        prefix = "index" if pname == "index.html" else "guide-exchange-rate"
        expect = {f"{prefix}-top", f"{prefix}-after-result", f"{prefix}-bottom"} if pname == "index.html" else {f"{prefix}-top", f"{prefix}-bottom"}
        check(len(slots) == len(expect) and set(slots) == expect, f"{pname}: 표준 .ad-slot {len(expect)}개 {sorted(slots)}")
        check(txt.count('<div class="ad-slot"') == len(slots), f"{pname}: .ad-slot 이 모두 빈 사전 예약 컨테이너")
        if pname == "index.html":
            ar = txt.index('data-ad-slot="index-after-result"')
            check(txt.index('id="fees"') < ar < txt.index('id="chart"'), "index: after-result 슬롯이 계산 결과(#fees) 뒤·차트 앞")
        else:
            check(txt.index('id="main"') < txt.index('data-ad-slot="guide-exchange-rate-top"') < txt.index('<article class="prose">'), "guide: top 슬롯이 본문 앞")
            check(txt.index('</article>') < txt.index('data-ad-slot="guide-exchange-rate-bottom"') < txt.index('</main>'), "guide: bottom 슬롯이 본문 뒤")
        for href, label in CONTEXT_LINKS:
            check(f'href="{href}"' in txt and f'>{label}</a>' in txt, f"{pname}: 문맥 상호 링크 {label}")
        check(txt.count('class="context-links"') == 1 and 'class="context-links-title">함께 쓰면 좋은 도구<' in txt, f"{pname}: 문맥 상호 링크 1줄 카드 1개")
        check("최종 검토일 2027-01-02" in txt and "© 2027 모두닷." in txt and "© 2026" not in txt, f"{pname}: © 2027 · 최종 검토일 2027-01-02")
        check("?v=10" not in txt and "?v=12" in txt, f"{pname}: ?v=12 캐시 버스팅")
    for pname in policy_pages + ["404.html"]:
        txt = (ROOT / pname).read_text(encoding="utf-8")
        check('class="ad-slot"' not in txt, f"{pname}: 광고 슬롯 0개")
        check("최종 검토일 2027-01-02" in txt and "© 2027 모두닷." in txt and "© 2026" not in txt, f"{pname}: © 2027 · 최종 검토일 2027-01-02")
    check(all('class="ad-slot"' not in (ROOT / p).read_text(encoding="utf-8") for p in policy_pages), "정책 3종 광고 슬롯 0개")
    css_ad = (ROOT / "styles.css").read_text(encoding="utf-8")
    check(".ad-slot { margin: 26px 0; }" in css_ad and ".ad-slot:empty { display: none; }" in css_ad, "CSS: .ad-slot 여백 26px · 빈 슬롯 완전 숨김")
    ad_i = css_ad.find(".ad-slot:not(:empty) {")
    ad_block = css_ad[ad_i:ad_i + 700]
    check(ad_i != -1 and "min-height: 90px;" in ad_block and 'content: "광고";' in css_ad, "CSS: 승인 후 광고 삽입 시 min-height 90px · 상단 광고 라벨")
    check("@media print { .ad-slot { display: none !important; } }" in css_ad, "CSS: 인쇄 시 광고 슬롯 숨김")
    check(".context-links {" in css_ad and ".context-links a {" in css_ad, "CSS: 문맥 상호 링크 카드")

    print("== PWA (오프라인 캐시 · 개별 앱 설치 UI 없음) ==")
    check(not (ROOT / "manifest.json").exists(), "PWA: 개별 manifest.json 없음")
    sw_js = (ROOT / "sw.js").read_text(encoding="utf-8")
    check("const VERSION = 'v12';" in sw_js, "PWA sw.js: VERSION v12")
    check("const CACHE = 'modudot-exchange-' + VERSION;" in sw_js, "PWA sw.js: 캐시 이름 modudot-exchange-")
    pwa_core = re.findall(r"'\./[^']*'", sw_js.split("const CORE = [")[1].split("];")[0])
    check(len(pwa_core) >= 12 and all(c == "'./'" or (ROOT / c.strip("'").lstrip("./").split("?")[0]).exists() for c in pwa_core),
          f"PWA sw.js: 프리캐시 CORE {len(pwa_core)}개 모두 로컬 파일 존재")
    check("'./guide-exchange-rate.html'" in pwa_core and "'./core.js?v=12'" in pwa_core and "'./app.js?v=12'" in pwa_core and "'./styles.css?v=12'" in pwa_core and "'./pwa.js?v=12'" in pwa_core,
          "PWA sw.js: CORE에 가이드·core·app·styles·pwa (?v=12) 포함")
    check("const isCode = request.destination === 'style' || request.destination === 'script';" in sw_js and "if (isCode)" in sw_js,
          "PWA sw.js: CSS·JS network-first")
    check("manifest.json" not in sw_js, "PWA sw.js: manifest.json 없음")
    check("skipWaiting" in sw_js and "clients.claim" in sw_js and "caches.delete" in sw_js, "PWA sw.js: skipWaiting·clients.claim·옛 캐시 삭제")
    pwa_js = (ROOT / "pwa.js").read_text(encoding="utf-8")
    check("serviceWorker.register" in pwa_js and "sw.js" in pwa_js and "innerHTML" not in pwa_js, "PWA pwa.js: 서비스 워커 등록 (?v= 포함)")
    check(not any(t in pwa_js for t in ["beforeinstallprompt", "pwaInstallBtn", "pwaInstallTip", "appinstalled", "pwa-install-bar"]),
          "PWA pwa.js: 옛 헤더 설치 버튼 코드 없음 (설치 안내는 https://modudot.com/install 페이지 담당)")
    for pname in ["index.html", "guide-exchange-rate.html", "about.html", "privacy.html", "terms.html"]:
        body = (ROOT / pname).read_text(encoding="utf-8")
        check(not ('rel="manifest"' in body or 'apple-mobile-web-app' in body or 'pwa-install-bar' in body),
              f"PWA {pname}: 개별 manifest·설치 바 없음")
        check('<link rel="apple-touch-icon" href="./apple-touch-icon.png">' in body
              and '<script src="./pwa.js?v=12" defer></script>' in body,
              f"PWA {pname}: apple 아이콘·pwa.js?v=12 연결")
        check('class="pwa-install-btn" href="https://modudot.com/install"' in body and 'pwaInstallTip' not in body and 'pwaInstallBtn' not in body,
              f"PWA {pname}: 헤더 [↓ 설치] https://modudot.com/install 고정 링크")

    css = (ROOT / "styles.css").read_text(encoding="utf-8")
    hi = css.index(".site-header {")
    hj = css.index("/* ---------------- 히어로 ---------------- */", hi)
    header_css = css[hi:hj]
    for need in ["background: rgba(11, 37, 69, 0.92);", "backdrop-filter: saturate(140%) blur(14px);",
                 "border-bottom: 1px solid rgba(255, 255, 255, 0.10);", "min-height: 60px;", "min-height: 54px;",
                 "background: rgba(255, 255, 255, 0.10);", "border: 1px solid rgba(255, 255, 255, 0.22);",
                 "border-radius: 999px;", ".nav-tools > summary", ".nav-more-toggle", ".pwa-install-btn"]:
        check(need in header_css, "CSS 헤더: %s" % need)
    for gone in ["modudot-bar", "modudot-toggle", "modudot-brand", ".pwa-install-tip", ".pwa-install-btn[hidden]"]:
        check(gone not in css, "CSS: 옛 헤더 '%s' 잔존 없음" % gone)
    check("text-decoration: none;" in header_css and '.pwa-install-btn[aria-current="page"]' in header_css,
          "CSS: [↓ 설치] 고정 링크 스타일(hover·aria-current)")
    check(".hero {\n  background: #0b2545;" in css, "CSS: 히어로 단색 #0b2545")
    check(".modudot-menu-group" in css and ".modudot-menu-title" in css, "CSS: 3그룹 메뉴 스타일")
    check(".rate-cards" in css and ".convert-panel" in css and ".chart-panel" in css and ".target-panel" in css and ".tip-list" in css, "CSS: 오늘 환율 컴포넌트 스타일")
    check(".fee-panel" in css and ".fee-table" in css and ".cardfee-grid" in css and ".unit-input-suffix" in css, "CSS: 우대율·카드 수수료 컴포넌트 스타일")
    check("지금은 흐름 데이터를" not in index, "index에 숨은 런타임 문구 없음")

    print("== 격리 폴더 portable/duty-calc (규정·출처·계산 규칙·면책) ==")
    pc = ROOT / "portable" / "duty-calc"
    if not pc.is_dir():
        print("  (건너뜀) portable/duty-calc 가 저장소에 없음 — 작업 자료는 저장소 밖(modudot-portable/duty-calc)에 보관")
    else:
      pread = (pc / "README.md").read_text(encoding="utf-8")
      for kw in ["기준일 2026-12-28", "150달러", "200달러", "간이세율", "18%", "15%", "13%", "부가가치세", "1만원", "과세환율", "면책", "https://www.law.go.kr", "https://www.customs.go.kr", "https://unipass.customs.go.kr", "easylaw"]:
          check(kw in pread, f"portable README: '{kw}'")
      calc_js = (pc / "calc.js").read_text(encoding="utf-8")
      check(all(k in calc_js for k in ["freeLimitUsd: 150", "usExpressLimitUsd: 200", "vatRate: 0.10", "minCollectKrw: 10000", "calcDuty", "postalSimple", "basic"]), "calc.js: 규정 상수·함수")
      check("fetch(" not in calc_js and "innerHTML" not in calc_js and "eval(" not in calc_js, "calc.js: 네트워크·주입 API 없음")
      check(calc_js.count("postalSimple: 0.18") >= 1 and "postalSimple: 0.15" in calc_js and "postalSimple: 0.10" in calc_js, "calc.js: 간이세율 18%·15%·무세 10%")
      frag = (pc / "fragment.html").read_text(encoding="utf-8")
      check("duty-calc" in frag and "DutyCalc" in frag and "innerHTML" not in frag, "fragment.html: 폼 조각·DutyCalc 호출")
      for eid in ["dc-price", "dc-currency", "dc-shipping", "dc-insurance", "dc-method", "dc-origin", "dc-category", "dc-rate", "dc-result", "dc-basis", "dc-warnings"]:
          check(eid in frag, f"fragment.html: #{eid}")
      check("면책" in frag and "2026-12-28" in frag, "fragment.html: 면책·기준일")
      dguide = (pc / "guide-direct-buy-duty.html").read_text(encoding="utf-8")
      dga = re.search(r"<article>.*?</article>", dguide, re.S)
      dg_len = korean_len(norm(dga.group(0) if dga else ""))
      check(1800 <= dg_len <= 2500, f"guide-direct-buy-duty 본문 {dg_len}자 (1,800~2,500)")
      for kw in ["기준일 2026-12-28", "150달러", "200달러", "우편", "특송", "간이세율", "면책", "자주 묻는 것"]:
          check(kw in dguide, f"guide-direct-buy-duty: '{kw}'")
    site_texts = "\n".join((ROOT / f).read_text(encoding="utf-8") for f in SITE_HTML) + css + core_js + app_js

    print("== 금지어 0건 (미니게임 흔적 · 개인 이메일) ==")
    scan_files = [p for p in ROOT.rglob("*") if p.is_file() and ".git" not in p.parts and "tests" not in p.parts and p.suffix in
                  {".html", ".css", ".js", ".md", ".txt", ".xml", ".py", ".svg"}]
    for word in FORBIDDEN:
        hits = []
        for p in scan_files:
            try:
                txt = p.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            if word in txt:
                hits.append(str(p.relative_to(ROOT)))
        check(not hits, f"금지어 '{word}' 0건 ({hits[:3]})")
    email_hits = []
    for p in scan_files:
        try:
            txt = p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        if re.search(r"[A-Za-z0-9._%+-]+@naver\.com", txt):
            email_hits.append(str(p.relative_to(ROOT)))
    check(not email_hits, f"개인 이메일(@naver.com) 0건 ({email_hits[:3]})")

    print(f"\n결과: {checks - len(errors)}/{checks} 통과")
    if errors:
        for e in errors:
            print(" -", e)
        sys.exit(1)


if __name__ == "__main__":
    main()
