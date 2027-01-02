/* 오늘 환율 — 화면 동작
 *
 *  - 환율 불러오기: open.er-api.com(1차) → api.frankfurter.dev(2차) → localStorage 마지막 성공 환율('실시간 아님' 표시)
 *  - 관심 통화 카드(고정/해제), 환율 계산(양방향), 3개월 차트(SVG 직접 그리기),
 *    평균 대비 인사이트, 목표 환율 저장·판정, 전체 통화 보드
 *  - DOM 은 createElement / createElementNS / textContent 로만 만들고 HTML 문자열 주입 API를 쓰지 않는다.
 */
(function () {
  'use strict';

  var C = window.ExchangeCore;
  var $ = function (id) { return document.getElementById(id); };
  var NS = 'http://www.w3.org/2000/svg';

  var APIS = {
    primary: 'https://open.er-api.com/v6/latest/KRW',
    secondary: 'https://api.frankfurter.dev/v1/latest?base=KRW',
    series: 'https://api.frankfurter.dev/v1/'
  };
  var KEY_CACHE = 'modudot-exchange-cache-v1';
  var KEY_INTERESTS = 'modudot-exchange-interests-v1';
  var KEY_TARGETS = 'modudot-exchange-targets-v1';

  var state = {
    source: 'loading',     /* live | cache | none | loading */
    sourceLabel: '',
    date: null,
    perUnit: {},
    prev: null,            /* { date, perUnit } */
    fetchedAt: null,
    chart: { code: 'USD', state: 'loading', points: null, stats: null, error: null },
    chartCache: {},
    convert: { direction: 'toKrw', code: 'USD', amount: '' },
    interests: [],
    pinned: [],
    targets: [],
    discount: { code: 'USD', amountMode: 'foreign', amount: '', baseRate: '', baseRateAuto: true, spread: '' },
    cardfee: { code: 'USD', amount: '', brand: '1.0', issuer: '0.25' }
  };

  /* ---------- 저장소 ---------- */
  function readJson(key, fallback) {
    try {
      var raw = localStorage.getItem(key);
      if (!raw) return fallback;
      return JSON.parse(raw);
    } catch (e) { return fallback; }
  }
  function writeJson(key, value) {
    try { localStorage.setItem(key, JSON.stringify(value)); return true; } catch (e) { return false; }
  }

  function loadInterests() {
    var saved = readJson(KEY_INTERESTS, null);
    var list = saved && Array.isArray(saved.interests) ? saved.interests.filter(function (c) { return !!C.currencyByCode(c); }) : [];
    var pins = saved && Array.isArray(saved.pinned) ? saved.pinned.filter(function (c) { return list.indexOf(c) !== -1; }) : [];
    if (list.length === 0) { list = C.DEFAULT_INTERESTS.slice(); pins = []; }
    state.interests = list;
    state.pinned = pins;
  }
  function saveInterests() {
    writeJson(KEY_INTERESTS, { interests: state.interests, pinned: state.pinned });
  }

  function loadTargets() {
    var saved = readJson(KEY_TARGETS, []);
    var out = [];
    if (Array.isArray(saved)) {
      saved.forEach(function (t) {
        var n = C.normalizeTarget(t);
        if (n && out.length < C.TARGET_MAX) out.push(n);
      });
    }
    state.targets = out;
  }
  function saveTargets() { writeJson(KEY_TARGETS, state.targets); }

  function loadCache() {
    var c = readJson(KEY_CACHE, null);
    if (!c || !c.perUnit || !c.date) return null;
    var perUnit = {};
    Object.keys(c.perUnit).forEach(function (k) {
      if (C.currencyByCode(k) && typeof c.perUnit[k] === 'number' && isFinite(c.perUnit[k]) && c.perUnit[k] > 0) perUnit[k] = c.perUnit[k];
    });
    if (!perUnit.USD) return null;
    return { date: c.date, perUnit: perUnit, prev: c.prev || null, sourceLabel: c.sourceLabel || '', fetchedAt: c.fetchedAt || null };
  }
  function saveCache() {
    writeJson(KEY_CACHE, {
      date: state.date, perUnit: state.perUnit, prev: state.prev,
      sourceLabel: state.sourceLabel, fetchedAt: state.fetchedAt
    });
  }

  /* ---------- 네트워크 ---------- */
  function fetchJson(url, timeoutMs) {
    return new Promise(function (resolve, reject) {
      var ctrl = typeof AbortController !== 'undefined' ? new AbortController() : null;
      var timer = setTimeout(function () { if (ctrl) ctrl.abort(); reject(new Error('timeout')); }, timeoutMs || 9000);
      fetch(url, { signal: ctrl ? ctrl.signal : undefined, cache: 'no-store' })
        .then(function (res) {
          if (!res.ok) throw new Error('http_' + res.status);
          return res.json();
        })
        .then(function (json) { clearTimeout(timer); resolve(json); })
        .catch(function (err) { clearTimeout(timer); reject(err); });
    });
  }

  function todayKst() {
    var now = new Date();
    var kst = new Date(now.getTime() + (9 * 60 - (-now.getTimezoneOffset())) * 60000);
    return kst.toISOString().slice(0, 10);
  }
  function addDays(dateStr, delta) {
    var d = new Date(dateStr + 'T00:00:00Z');
    d.setUTCDate(d.getUTCDate() + delta);
    return d.toISOString().slice(0, 10);
  }

  var ALL_CODES = C.codes().join(',');

  function fetchPrevSeries() {
    var end = todayKst();
    var start = addDays(end, -10);
    var url = APIS.series + start + '..' + end + '?base=KRW&symbols=' + ALL_CODES;
    return fetchJson(url, 9000).then(function (json) {
      return C.parseFrankfurterKrwSeries(json);
    }).catch(function () { return null; });
  }

  function loadRates() {
    setRatesState('loading');
    var prevPromise = fetchPrevSeries();
    var primaryPromise = fetchJson(APIS.primary, 9000).then(function (json) {
      var r = C.parseErApi(json);
      if (!r.ok) throw new Error(r.error || 'primary_failed');
      return r;
    }).catch(function () { return null; });

    return Promise.all([primaryPromise, prevPromise]).then(function (arr) {
      var primary = arr[0];
      var prevSeries = arr[1];
      if (primary) {
        applyLive(primary, prevSeries, 'open.er-api.com');
        return;
      }
      return fetchJson(APIS.secondary, 9000).then(function (json) {
        var sec = C.parseFrankfurterLatest(json);
        if (!sec.ok) throw new Error(sec.error || 'secondary_failed');
        applyLive(sec, prevSeries, 'ECB · frankfurter.dev');
      }).catch(function () {
        applyFallback();
      });
    });
  }

  function applyLive(parsed, prevSeries, label) {
    state.source = 'live';
    state.sourceLabel = label;
    state.date = parsed.date;
    state.perUnit = parsed.perUnit;
    state.fetchedAt = new Date().toISOString();
    var prev = prevSeries ? C.prevForDate(prevSeries, parsed.date) : null;
    if (!prev) {
      var cached = loadCache();
      if (cached && cached.date !== parsed.date) prev = { date: cached.date, perUnit: cached.perUnit };
    }
    state.prev = prev;
    saveCache();
    renderAll();
  }

  function applyFallback() {
    var cached = loadCache();
    if (cached) {
      state.source = 'cache';
      state.sourceLabel = cached.sourceLabel || '';
      state.date = cached.date;
      state.perUnit = cached.perUnit;
      state.prev = cached.prev || null;
      state.fetchedAt = cached.fetchedAt;
    } else {
      state.source = 'none';
      state.sourceLabel = '';
      state.date = null;
      state.perUnit = {};
      state.prev = null;
    }
    renderAll();
  }

  function setRatesState(s) {
    document.documentElement.dataset.ratesState = s;
  }

  /* ---------- 공통 렌더 ---------- */
  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }
  function clear(node) { while (node && node.firstChild) node.removeChild(node.firstChild); }

  function changeOf(code) {
    var cur = C.displayRate(state.perUnit, code);
    var prev = state.prev && state.prev.perUnit ? C.displayRate(state.prev.perUnit, code) : null;
    if (cur === null || prev === null) return null;
    return C.changePct(cur, prev);
  }

  function changeBadge(code) {
    var ch = changeOf(code);
    var span = el('span', 'rate-change');
    if (!ch) {
      span.classList.add('flat');
      span.textContent = '전일 대비 –';
      span.dataset.change = 'none';
      return span;
    }
    var arrow = ch.dir === 'up' ? '▲' : ch.dir === 'down' ? '↓' : '';
    span.classList.add(ch.dir);
    span.textContent = ch.dir === 'flat' ? '0.00%' : (arrow + ' ' + Math.abs(ch.pct).toFixed(2) + '%');
    span.dataset.change = ch.dir;
    span.title = state.prev && state.prev.date ? ('직전 영업일(' + C.formatDate(state.prev.date) + ') 대비') : '전일 대비';
    return span;
  }

  function renderStatus() {
    var status = $('rate-status');
    var badge = $('source-badge');
    var dateEl = $('rate-date');
    var banner = $('rate-banner');
    var dot = $('rate-dot');
    clear(banner);
    banner.className = 'rate-banner';
    if (dot) dot.className = 'rate-dot ' + state.source;

    if (state.source === 'live') {
      status.textContent = '실시간 환율 · ' + state.date + ' 기준 · 출처 ' + state.sourceLabel;
      badge.textContent = '실시간';
      badge.className = 'local-chip';
      dateEl.textContent = state.date + ' 기준';
      banner.hidden = true;
    } else if (state.source === 'cache') {
      status.textContent = '저장된 환율(실시간 아님) · ' + state.date + ' 기준';
      badge.textContent = '실시간 아님';
      badge.className = 'local-chip is-warn';
      dateEl.textContent = state.date + ' 기준(저장)';
      banner.hidden = false;
      banner.classList.add('is-warn');
      banner.appendChild(el('strong', null, '실시간 환율이 아니에요. '));
      banner.appendChild(el('span', null, '환율 서버에 연결하지 못해 이 기기에 저장해 둔 마지막 환율(' + state.date + ' 기준' + (state.sourceLabel ? ', ' + state.sourceLabel : '') + ')을 보여 드려요.'));
      renderRetryButton(banner);
    } else if (state.source === 'none') {
      status.textContent = '환율 데이터 없음';
      badge.textContent = '불러오기 실패';
      badge.className = 'local-chip is-danger';
      dateEl.textContent = '기준일 없음';
      banner.hidden = false;
      banner.classList.add('is-danger');
      banner.appendChild(el('strong', null, '환율을 불러오지 못했어요. '));
      banner.appendChild(el('span', null, '인터넷 연결을 확인한 뒤 다시 시도해 주세요. 저장된 환율도 없어서 숫자를 임의로 보여 드리지 않아요.'));
      renderRetryButton(banner);
    } else {
      status.textContent = '환율 불러오는 중…';
      badge.textContent = '불러오는 중';
      badge.className = 'local-chip is-muted';
      dateEl.textContent = '';
      banner.hidden = true;
    }
    var refresh = $('refresh-rates');
    if (refresh) refresh.disabled = state.source === 'loading';
  }

  function renderRetryButton(parent) {
    var btn = el('button', 'btn tiny', '↻ 다시 불러오기');
    btn.type = 'button';
    btn.addEventListener('click', function () { loadRates(); });
    parent.appendChild(btn);
  }

  /* ---------- 관심 통화 카드 ---------- */
  function renderInterestCards() {
    var wrap = $('rate-cards');
    clear(wrap);
    var ordered = C.orderInterests(state.interests, state.pinned);
    if (ordered.length === 0) {
      wrap.appendChild(el('p', 'empty-note', '관심 통화가 없어요. 아래 ‘통화 추가’에서 보고 싶은 통화를 골라 주세요.'));
      return;
    }
    ordered.forEach(function (code) {
      var c = C.currencyByCode(code);
      if (!c) return;
      var isPinned = state.pinned.indexOf(code) !== -1;
      var card = el('article', 'rate-card');
      card.id = 'card-' + code;
      card.dataset.code = code;
      if (isPinned) card.classList.add('is-pinned');

      var head = el('div', 'rate-card-head');
      var name = el('div', 'rate-name');
      name.appendChild(el('span', 'rate-code', c.code));
      name.appendChild(el('span', 'rate-ko', c.name));
      head.appendChild(name);
      var pinBtn = el('button', 'pin-btn' + (isPinned ? ' is-on' : ''), isPinned ? '고정됨' : '고정');
      pinBtn.type = 'button';
      pinBtn.dataset.pin = c.code;
      pinBtn.setAttribute('aria-pressed', isPinned ? 'true' : 'false');
      pinBtn.setAttribute('aria-label', c.name + (isPinned ? ' 고정 해제' : ' 맨 위에 고정'));
      head.appendChild(pinBtn);
      card.appendChild(head);

      var rate = C.displayRate(state.perUnit, c.code);
      var val = el('p', 'rate-value');
      var strong = el('strong', 'rate-num', rate === null ? '–' : C.formatNumber(rate, c.digits));
      val.appendChild(strong);
      if (rate !== null) val.appendChild(el('span', 'rate-unit', '원'));
      card.appendChild(val);

      var sub = el('p', 'rate-sub', rate === null ? '환율 데이터 없음' : (c.unit === 100 ? '100' + (c.code === 'JPY' ? '엔' : '동') + '당' : '1' + (c.code === 'USD' ? '달러' : c.code === 'EUR' ? '유로' : c.code === 'CNY' ? '위안' : c.code === 'GBP' ? '파운드' : ' ' + c.code)));
      card.appendChild(sub);

      var foot = el('div', 'rate-card-foot');
      foot.appendChild(el('span', 'rate-date', state.date ? C.formatDate(state.date) + ' 기준' + (state.source === 'cache' ? '(저장)' : '') : '기준일 없음'));
      foot.appendChild(changeBadge(c.code));
      card.appendChild(foot);

      wrap.appendChild(card);
    });
  }

  function renderPicker() {
    var wrap = $('picker-chips');
    clear(wrap);
    C.PICKER_ORDER.forEach(function (code) {
      var c = C.currencyByCode(code);
      var on = state.interests.indexOf(code) !== -1;
      var chip = el('button', 'chip pick-chip' + (on ? ' is-active' : ''), c.code + ' ' + c.name);
      chip.type = 'button';
      chip.dataset.pick = code;
      chip.setAttribute('aria-pressed', on ? 'true' : 'false');
      chip.title = on ? '관심 통화에서 빼기' : '관심 통화에 추가';
      wrap.appendChild(chip);
    });
    var count = $('interest-count');
    if (count) count.textContent = state.interests.length + '개';
  }

  /* ---------- 전체 통화 보드 ---------- */
  function boardRow(code) {
    var c = C.currencyByCode(code);
    var row = el('li', 'board-row');
    row.dataset.code = code;
    var left = el('span', 'board-name');
    left.appendChild(el('strong', null, c.code));
    left.appendChild(document.createTextNode(' ' + c.name));
    row.appendChild(left);
    var rate = C.displayRate(state.perUnit, c.code);
    var mid = el('span', 'board-rate');
    mid.appendChild(el('strong', null, rate === null ? '–' : C.formatNumber(rate, c.digits)));
    if (rate !== null) mid.appendChild(document.createTextNode('원'));
    mid.appendChild(el('small', 'board-unit', c.unit === 100 ? ' / 100단위' : ''));
    row.appendChild(mid);
    row.appendChild(changeBadge(c.code));
    return row;
  }

  function renderBoard() {
    var main = $('board-main');
    var more = $('board-more');
    clear(main);
    clear(more);
    C.PICKER_ORDER.forEach(function (code, i) {
      var row = boardRow(code);
      if (i < 8) main.appendChild(row); else more.appendChild(row);
    });
    var rest = C.PICKER_ORDER.length - 8;
    var note = $('more-rates-count');
    if (note) note.textContent = '나머지 ' + rest + '개 통화 보기';
  }

  /* ---------- 환율 계산 ---------- */
  function directionLabel() {
    return state.convert.direction === 'toKrw' ? '외화 → 원' : '원 → 외화';
  }

  function renderConvertControls() {
    var sel = $('convert-currency');
    if (sel.options.length !== C.PICKER_ORDER.length) {
      clear(sel);
      C.PICKER_ORDER.forEach(function (code) {
        var c = C.currencyByCode(code);
        var opt = el('option', null, c.code + ' · ' + c.name);
        opt.value = code;
        sel.appendChild(opt);
      });
    }
    sel.value = state.convert.code;
    $('convert-swap').textContent = '⇄ ' + directionLabel();
    $('convert-swap').setAttribute('aria-label', '환산 방향 바꾸기 (지금: ' + directionLabel() + ')');
    var c = C.currencyByCode(state.convert.code);
    var label = $('convert-amount-label');
    var unit = $('convert-amount-unit');
    if (state.convert.direction === 'toKrw') {
      label.textContent = '바꿀 금액 (' + c.name + ')';
      unit.textContent = c.code;
    } else {
      label.textContent = '바꿀 금액 (원)';
      unit.textContent = 'KRW';
    }
    var amount = $('convert-amount');
    if (amount.value !== state.convert.amount) amount.value = state.convert.amount;

    var presets = $('convert-presets');
    clear(presets);
    var values = state.convert.direction === 'toKrw' ? ['10', '100', '1000'] : ['10000', '100000', '500000', '1000000'];
    values.forEach(function (v) {
      var isActive = Number(v) === Number(state.convert.amount);
      var b = el('button', 'chip' + (isActive ? ' is-active' : ''), C.formatNumber(Number(v), 0));
      b.type = 'button';
      b.dataset.preset = v;
      presets.appendChild(b);
    });
  }

  function renderConvertResult() {
    var box = $('convert-result');
    var detail = $('convert-detail');
    var note = $('convert-jpy-note');
    clear(box);
    detail.textContent = '';
    note.hidden = true;
    var c = C.currencyByCode(state.convert.code);
    var amountRaw = state.convert.amount;
    var amountNum = amountRaw === '' ? NaN : Number(String(amountRaw).replace(/[,\s]/g, ''));

    if (String(amountRaw == null ? '' : amountRaw).trim() === '') {
      box.appendChild(el('span', 'convert-empty', '금액을 입력하면 자동 계산됩니다.'));
      document.documentElement.dataset.convertState = 'empty';
      return;
    }
    if (state.source === 'none' || !c) {
      box.appendChild(el('span', 'convert-empty', '환율 데이터가 없어 계산할 수 없어요.'));
      document.documentElement.dataset.convertState = 'nodata';
      return;
    }
    if (!isFinite(amountNum) || amountNum < 0) {
      box.appendChild(el('span', 'convert-empty', (isFinite(amountNum) && amountNum < 0) ? '0 이상 숫자를 입력해 주세요.' : '금액을 숫자로 입력해 주세요.'));
      document.documentElement.dataset.convertState = 'invalid';
      return;
    }
    var r = C.convert(state.perUnit, state.convert.code, state.convert.direction, amountNum);
    if (!r.ok) {
      box.appendChild(el('span', 'convert-empty', r.reason === 'no_rate' ? '이 통화의 환율이 없어 계산할 수 없어요.' : '금액을 숫자로 입력해 주세요.'));
      document.documentElement.dataset.convertState = 'nodata';
      return;
    }
    if (state.convert.direction === 'toKrw') {
      box.appendChild(el('span', 'convert-from', C.formatForeign(amountNum, c.code)));
      box.appendChild(el('span', 'convert-eq', '='));
      box.appendChild(el('strong', 'convert-to', C.formatKrw(r.krw)));
    } else {
      box.appendChild(el('span', 'convert-from', C.formatKrw(amountNum)));
      box.appendChild(el('span', 'convert-eq', '='));
      box.appendChild(el('strong', 'convert-to', C.formatForeign(r.foreign, c.code)));
    }
    var unitTxt = c.unit === 100 ? '100' + (c.code === 'JPY' ? '엔' : '동') + '당 ' : '1' + (c.code === 'JPY' ? '엔' : c.code === 'USD' ? '달러' : c.code === 'EUR' ? '유로' : c.code === 'CNY' ? '위안' : c.code === 'GBP' ? '파운드' : ' ' + c.code) + ' = ';
    detail.textContent = unitTxt + C.formatNumber(r.rate, c.digits) + '원 · ' + state.date + ' 기준' + (state.source === 'cache' ? ' (저장된 환율)' : '');
    if (c.code === 'JPY') {
      note.hidden = false;
      note.textContent = '일본 엔은 100엔당 ' + C.formatNumber(r.rate, 2) + '원 기준으로 계산했어요.';
    }
    document.documentElement.dataset.convertState = 'ok';
  }

  function renderConvert() {
    renderConvertControls();
    renderConvertResult();
  }

  /* 입력 정리: 숫자·소수점·맨 앞 음수 부호(-)만 남긴다.
     '-'를 조용히 지우면 -100 이 100 으로 바뀌어 계산되므로, 음수는 그대로 두고 검증에서 "0 이상 숫자를 입력해 주세요"로 안내합니다. */
  function numericText(v) {
    var raw = String(v == null ? '' : v).replace(/[^0-9.-]/g, '');
    var neg = raw.charAt(0) === '-';
    raw = raw.replace(/-/g, '');
    return (neg ? '-' : '') + raw;
  }

  function isNegativeText(v) {
    var n = Number(String(v == null ? '' : v).replace(/[,\s]/g, ''));
    return isFinite(n) && n < 0;
  }

  /* ---------- 환전 우대율 절약액 · 해외결제 카드 수수료 ---------- */
  function parseNumText(v) {
    var s = String(v === undefined || v === null ? '' : v).replace(/[,\s]/g, '');
    if (s === '') return NaN;
    return Number(s);
  }

  function unitPhrase(c) {
    if (c.unit === 100) return '100' + (c.code === 'JPY' ? '엔' : '동');
    return '1' + (c.code === 'USD' ? '달러' : c.code === 'EUR' ? '유로' : c.code === 'CNY' ? '위안' : c.code === 'GBP' ? '파운드' : ' ' + c.code);
  }

  function autoBaseRateValue() {
    if (state.source === 'none' || state.source === 'loading') return '';
    var c = C.currencyByCode(state.discount.code);
    var rate = C.displayRate(state.perUnit, state.discount.code);
    if (rate === null) return '';
    return C.formatNumber(rate, c.digits);
  }

  function syncDiscountAutoRate() {
    if (state.discount.baseRateAuto) state.discount.baseRate = autoBaseRateValue();
  }

  function fillFeeCurrencySelect(sel) {
    if (!sel || sel.options.length > 0) return;
    C.PICKER_ORDER.forEach(function (code) {
      var c = C.currencyByCode(code);
      var opt = el('option', null, code + ' · ' + c.name);
      opt.value = code;
      sel.appendChild(opt);
    });
  }

  function renderDiscountControls() {
    var sel = $('discount-currency');
    fillFeeCurrencySelect(sel);
    if (sel) sel.value = state.discount.code;
    var c = C.currencyByCode(state.discount.code);
    if (!c) return;
    var mode = state.discount.amountMode;
    $('discount-amount-label').textContent = mode === 'krw' ? '환전 금액 (원화)' : '환전 금액 (' + c.name + ')';
    $('discount-amount-unit').textContent = mode === 'krw' ? 'KRW' : c.code;
    var amt = $('discount-amount');
    if (amt.value !== state.discount.amount) amt.value = state.discount.amount;
    var chips = document.querySelectorAll('#discount-mode [data-mode]');
    for (var i = 0; i < chips.length; i++) {
      var on = chips[i].dataset.mode === mode;
      chips[i].classList.toggle('is-active', on);
      chips[i].setAttribute('aria-pressed', on ? 'true' : 'false');
    }
    $('discount-rate-unit').textContent = '원 / ' + unitPhrase(c);
    var rateInput = $('discount-rate');
    if (state.discount.baseRateAuto) {
      var autoVal = autoBaseRateValue();
      state.discount.baseRate = autoVal;
      rateInput.placeholder = autoVal ? '' : (state.source === 'loading' ? '환율 불러오는 중…' : '예: 1,333.33');
    } else {
      rateInput.placeholder = '예: 1,333.33';
    }
    if (rateInput.value !== state.discount.baseRate) rateInput.value = state.discount.baseRate;
    var spreadInput = $('discount-spread');
    if (spreadInput.value !== state.discount.spread) spreadInput.value = state.discount.spread;
  }

  function renderDiscountResult() {
    var out = $('discount-result');
    var detail = $('discount-detail');
    var wrap = $('discount-table-wrap');
    var tbody = $('discount-rows');
    clear(out);
    detail.textContent = '';
    clear(tbody);
    wrap.hidden = true;
    if (String(state.discount.amount == null ? '' : state.discount.amount).trim() === '') {
      out.appendChild(el('span', 'convert-empty', '환전 금액을 입력하면 우대율별 수수료와 절약액을 계산합니다.'));
      document.documentElement.dataset.discountState = 'empty';
      return;
    }
    var res = C.exchangeDiscount({
      code: state.discount.code,
      baseRate: state.discount.baseRate,
      spreadPct: state.discount.spread,
      amount: state.discount.amount,
      amountMode: state.discount.amountMode
    });
    if (!res.ok) {
      var negRate = isNegativeText(state.discount.baseRate);
      var negSpread = isNegativeText(state.discount.spread);
      var negAmt = isNegativeText(state.discount.amount);
      var msg = res.reason === 'invalid_rate' ? (negRate ? '0 이상 숫자를 입력해 주세요. 매매기준율은 0보다 큰 숫자여야 합니다.' : '매매기준율을 숫자로 입력해 주세요. 환율을 불러오면 자동으로 채워져요.')
        : res.reason === 'invalid_spread' ? (negSpread ? '0 이상 숫자를 입력해 주세요. 스프레드를 0~50 사이 숫자로 입력해 주세요.' : '스프레드를 0~50 사이 숫자로 입력해 주세요.')
        : res.reason === 'invalid_amount' ? (negAmt ? '0 이상 숫자를 입력해 주세요.' : '환전 금액을 숫자로 입력해 주세요.')
        : '통화와 금액을 확인해 주세요.';
      out.appendChild(el('span', 'convert-empty', msg));
      document.documentElement.dataset.discountState = (res.reason === 'unknown_currency' || res.reason === 'no_rates') ? 'nodata' : 'invalid';
      return;
    }
    var c = C.currencyByCode(res.code);
    var h = res.highlight;
    var fromTxt = res.amountMode === 'krw' ? C.formatKrw(res.amount) : C.formatForeign(res.amount, res.code);
    out.appendChild(el('span', 'convert-from', fromTxt));
    out.appendChild(el('span', 'convert-eq', '→'));
    out.appendChild(el('strong', 'convert-to', '우대율 ' + C.formatNumber(h.preferPct, 0) + '% · 수수료 ' + C.formatKrw(h.feeKrw)));
    var srcTxt = state.discount.baseRateAuto
      ? (state.source === 'cache' ? '저장 환율 ' + C.formatDate(state.date) + ' 기준' : '시장 환율 ' + C.formatDate(state.date) + ' 기준')
      : '직접 입력';
    var detailTxt = '0% 우대 수수료 ' + C.formatKrw(res.fee0) + ' 대비 ' + C.formatKrw(h.savingKrw) + ' 절약 · 적용 환율 ' + C.formatNumber(h.effectiveRate, c.digits) + '원';
    if (res.amountMode === 'krw') detailTxt += ' · 받는 금액 ' + C.formatForeign(h.foreign, c.code);
    detailTxt += ' · 매매기준율 ' + C.formatNumber(res.baseRate, c.digits) + '원 (' + srcTxt + ')';
    detail.textContent = detailTxt;
    res.rows.forEach(function (row) {
      var tr = el('tr');
      tr.dataset.prefer = String(row.preferPct);
      if (row.preferPct === 90) tr.className = 'is-primary';
      var th = el('th', 'fee-pct', C.formatNumber(row.preferPct, 0) + '%');
      th.setAttribute('scope', 'row');
      tr.appendChild(th);
      var feeTd = el('td');
      feeTd.appendChild(el('strong', null, C.formatKrw(row.feeKrw)));
      feeTd.appendChild(el('small', null, res.amountMode === 'krw'
        ? '받는 금액 ' + C.formatForeign(row.foreign, c.code)
        : '환율 ' + C.formatNumber(row.effectiveRate, c.digits) + '원'));
      tr.appendChild(feeTd);
      var saveTd = el('td', 'is-save');
      if (row.preferPct === 0) saveTd.textContent = '–';
      else saveTd.appendChild(el('strong', null, C.formatKrw(row.savingKrw)));
      tr.appendChild(saveTd);
      tbody.appendChild(tr);
    });
    wrap.hidden = false;
    document.documentElement.dataset.discountState = 'ok';
  }

  function renderDiscount() {
    renderDiscountControls();
    renderDiscountResult();
  }

  function renderCardFeeControls() {
    var sel = $('cardfee-currency');
    fillFeeCurrencySelect(sel);
    if (sel) sel.value = state.cardfee.code;
    var c = C.currencyByCode(state.cardfee.code);
    if (!c) return;
    $('cardfee-amount-unit').textContent = c.code;
    var amt = $('cardfee-amount');
    if (amt.value !== state.cardfee.amount) amt.value = state.cardfee.amount;
    var brand = $('cardfee-brand');
    if (brand.value !== state.cardfee.brand) brand.value = state.cardfee.brand;
    var issuer = $('cardfee-issuer');
    if (issuer.value !== state.cardfee.issuer) issuer.value = state.cardfee.issuer;
  }

  function renderCardFeeResult() {
    var out = $('cardfee-result');
    var grid = $('cardfee-grid');
    var diff = $('cardfee-diff');
    var detail = $('cardfee-detail');
    clear(out);
    if (String(state.cardfee.amount == null ? '' : state.cardfee.amount).trim() === '') {
      out.hidden = false;
      grid.hidden = true;
      diff.hidden = true;
      detail.textContent = '';
      out.appendChild(el('span', 'convert-empty', '결제 금액을 입력하면 카드별 수수료를 비교합니다.'));
      document.documentElement.dataset.cardfeeState = 'empty';
      return;
    }
    var res = C.cardFeeCompare({
      code: state.cardfee.code,
      perUnit: (state.source === 'live' || state.source === 'cache') ? state.perUnit : null,
      amount: state.cardfee.amount,
      brandPct: state.cardfee.brand,
      issuerPct: state.cardfee.issuer
    });
    if (!res.ok) {
      out.hidden = false;
      grid.hidden = true;
      diff.hidden = true;
      detail.textContent = '';
      var negBrand = isNegativeText(state.cardfee.brand);
      var negIssuer = isNegativeText(state.cardfee.issuer);
      var negCfAmt = isNegativeText(state.cardfee.amount);
      var msg = res.reason === 'no_rate' ? '환율 데이터가 없어 계산할 수 없어요.'
        : res.reason === 'invalid_brand' ? (negBrand ? '0 이상 숫자를 입력해 주세요. 국제브랜드 수수료는 0~20 사이로 입력합니다.' : '국제브랜드 수수료를 0~20 사이 숫자로 입력해 주세요.')
        : res.reason === 'invalid_issuer' ? (negIssuer ? '0 이상 숫자를 입력해 주세요. 카드사 해외서비스 수수료는 0~20 사이로 입력합니다.' : '카드사 해외서비스 수수료를 0~20 사이 숫자로 입력해 주세요.')
        : (negCfAmt ? '0 이상 숫자를 입력해 주세요.' : '결제 금액을 숫자로 입력해 주세요.');
      out.appendChild(el('span', 'convert-empty', msg));
      document.documentElement.dataset.cardfeeState = (res.reason === 'no_rate' || res.reason === 'unknown_currency') ? 'nodata' : 'invalid';
      return;
    }
    out.hidden = true;
    grid.hidden = false;
    diff.hidden = false;
    var c = C.currencyByCode(res.code);
    $('cardfee-general').textContent = C.formatKrw(res.generalKrw);
    $('cardfee-general-sub').textContent = '수수료 ' + C.formatKrw(res.generalKrw - res.baseKrw) + ' (' + C.formatNumber(res.totalPct, 2) + '%)';
    $('cardfee-travel').textContent = C.formatKrw(res.travelKrw);
    $('cardfee-travel-sub').textContent = '수수료 ' + C.formatKrw(res.travelKrw - res.baseKrw);
    var sameFee = Math.round(res.diffKrw) === 0;
    diff.textContent = sameFee ? '차이 0원 · 두 결제 방식의 수수료가 같습니다'
      : '차이 ' + C.formatKrw(res.diffKrw) + ' · 수수료 0% 트래블카드가 유리해요';
    detail.textContent = C.formatForeign(res.amount, res.code) + ' 기준 환산 ' + C.formatKrw(res.baseKrw) +
      ' (' + unitPhrase(c) + ' = ' + C.formatNumber(res.rate, c.digits) + '원' +
      (state.date ? ' · ' + C.formatDate(state.date) + ' 기준' + (state.source === 'cache' ? ' 저장 환율' : '') : '') + ')' +
      ' · 국제브랜드 ' + C.formatNumber(res.brandPct, 2) + '%(' + C.formatKrw(res.brandKrw) + ')' +
      ' + 카드사 ' + C.formatNumber(res.issuerPct, 2) + '%(' + C.formatKrw(res.issuerKrw) + ')';
    document.documentElement.dataset.cardfeeState = 'ok';
  }

  function renderCardFee() {
    renderCardFeeControls();
    renderCardFeeResult();
  }

  /* ---------- 차트 ---------- */
  function renderChartSelect() {
    var sel = $('chart-currency');
    if (sel.options.length === 0) {
      C.CURRENCIES.filter(function (c) { return c.chart; }).forEach(function (c) {
        var opt = el('option', null, c.code + ' · ' + c.name + (c.unit === 100 ? ' (100단위)' : ''));
        opt.value = c.code;
        sel.appendChild(opt);
      });
    }
    sel.value = state.chart.code;
  }

  function loadChart(code) {
    state.chart.code = code;
    state.chart.code = code;
    var cached = state.chartCache[code];
    if (cached) {
      state.chart.points = cached.points;
      state.chart.stats = cached.stats;
      state.chart.state = 'ok';
      renderChart();
      renderInsights();
      return;
    }
    state.chart.state = 'loading';
    state.chart.points = null;
    state.chart.stats = null;
    renderChart();
    renderInsights();

    var end = todayKst();
    var start = addDays(end, -92);
    var url = APIS.series + start + '..' + end + '?base=' + code + '&symbols=KRW';
    var seq = (state.chartSeq = (state.chartSeq || 0) + 1);
    fetchJson(url, 9000).then(function (json) {
      if (seq !== state.chartSeq) return;
      var parsed = C.parseFrankfurterChartSeries(json, code);
      if (!parsed.ok) throw new Error(parsed.error || 'chart_failed');
      state.chartCache[code] = { points: parsed.points, stats: C.computeSeriesStats(parsed.points) };
      state.chart.points = parsed.points;
      state.chart.stats = state.chartCache[code].stats;
      state.chart.state = 'ok';
      renderChart();
      renderInsights();
    }).catch(function () {
      if (seq !== state.chartSeq) return;
      state.chart.points = null;
      state.chart.stats = null;
      state.chart.state = 'error';
      renderChart();
      renderInsights();
    });
  }

  function svgEl(tag, attrs) {
    var n = document.createElementNS(NS, tag);
    if (attrs) Object.keys(attrs).forEach(function (k) { n.setAttribute(k, attrs[k]); });
    return n;
  }

  function renderChart() {
    var wrap = $('chart-svg-wrap');
    var svg = $('chart-svg');
    var statsBox = $('chart-stats');
    var errBox = $('chart-error');
    var loading = $('chart-loading');
    var note = $('chart-note');
    clear(statsBox);
    var ch = state.chart;
    document.documentElement.dataset.chartState = ch.state;

    if (ch.state === 'ok' && ch.stats) {
      wrap.hidden = false;
      errBox.hidden = true;
      loading.hidden = true;
      note.hidden = false;
      var c = C.currencyByCode(ch.code);
      var digits = c.digits;
      var W = Math.max(280, Math.round(wrap.clientWidth || 640));
      var H = 240;
      var pad = { top: 20, right: 18, bottom: 30, left: 66 };
      var geo = C.buildChartGeometry(ch.points, W, H, pad);
      clear(svg);
      svg.setAttribute('viewBox', '0 0 ' + W + ' ' + H);
      svg.setAttribute('role', 'img');
      svg.setAttribute('aria-label', c.name + ' 최근 3개월 환율 흐름. 최근값 ' + C.formatNumber(ch.stats.last, digits) + '원, 최고 ' + C.formatNumber(ch.stats.max, digits) + '원, 최저 ' + C.formatNumber(ch.stats.min, digits) + '원.');
      var i, y, val;

      /* 가로 그리드 4줄 + y 라벨 (viewBox가 실제 픽셀 폭과 같아 글씨가 13px 그대로 보임) */
      for (i = 0; i <= 3; i++) {
        y = pad.top + (i / 3) * (H - pad.top - pad.bottom);
        val = geo.max - (i / 3) * (geo.max - geo.min);
        svg.appendChild(svgEl('line', { x1: pad.left, y1: y.toFixed(1), x2: W - pad.right, y2: y.toFixed(1), stroke: '#e4e9f2', 'stroke-width': 1 }));
        var t = svgEl('text', { x: pad.left - 8, y: (y + 4.5).toFixed(1), 'text-anchor': 'end', 'font-size': 13, fill: '#667085' });
        t.textContent = C.formatNumber(val, digits);
        svg.appendChild(t);
      }
      /* x 라벨: 처음·가운데·끝 */
      var idxs = [0, Math.floor((geo.coords.length - 1) / 2), geo.coords.length - 1];
      idxs.forEach(function (ix, k) {
        var pt = geo.coords[ix];
        var tx = svgEl('text', { x: pt.x.toFixed(1), y: H - 8, 'text-anchor': k === 0 ? 'start' : k === 2 ? 'end' : 'middle', 'font-size': 13, fill: '#667085' });
        tx.textContent = pt.date.slice(5).replace('-', '.');
        svg.appendChild(tx);
      });
      /* 선 */
      svg.appendChild(svgEl('polyline', { points: geo.polyline, fill: 'none', stroke: '#0e9f6e', 'stroke-width': 2.5, 'stroke-linejoin': 'round', 'stroke-linecap': 'round' }));
      /* 최고·최저 점 */
      svg.appendChild(svgEl('circle', { cx: geo.maxPoint.x.toFixed(1), cy: geo.maxPoint.y.toFixed(1), r: 3, fill: '#b42318' }));
      svg.appendChild(svgEl('circle', { cx: geo.minPoint.x.toFixed(1), cy: geo.minPoint.y.toFixed(1), r: 3, fill: '#1c4d80' }));
      /* 마지막 점 */
      svg.appendChild(svgEl('circle', { cx: geo.last.x.toFixed(1), cy: geo.last.y.toFixed(1), r: 4.5, fill: '#0e9f6e', stroke: '#fff', 'stroke-width': 2 }));
      /* 최근값 라벨 */
      var lastLabel = svgEl('text', { x: (geo.last.x - 6).toFixed(1), y: Math.max(15, geo.last.y - 10).toFixed(1), 'text-anchor': 'end', 'font-size': 13, 'font-weight': 700, fill: '#0b2545' });
      lastLabel.textContent = C.formatNumber(geo.last.value, digits) + '원';
      svg.appendChild(lastLabel);

      /* 통계 4개 */
      var stats = ch.stats;
      [
        ['최근', C.formatNumber(stats.last, digits) + '원', C.formatDate(stats.lastDate)],
        ['최고', C.formatNumber(stats.max, digits) + '원', C.formatDate(stats.maxDate)],
        ['최저', C.formatNumber(stats.min, digits) + '원', C.formatDate(stats.minDate)],
        ['3개월 평균', C.formatNumber(stats.avg, digits) + '원', '영업일 ' + stats.count + '일']
      ].forEach(function (row) {
        var item = el('div', 'chart-stat');
        item.appendChild(el('span', 'chart-stat-label', row[0]));
        item.appendChild(el('strong', 'chart-stat-value', row[1]));
        item.appendChild(el('span', 'chart-stat-date', row[2]));
        statsBox.appendChild(item);
      });
      var range = $('chart-range');
      if (range) range.textContent = C.formatDate(stats.firstDate) + ' ~ ' + C.formatDate(stats.lastDate) + ' · ' + stats.count + '개 영업일';
      return;
    }
    if (ch.state === 'error') {
      wrap.hidden = true;
      note.hidden = true;
      loading.hidden = true;
      errBox.hidden = false;
      errBox.textContent = '지금은 흐름 데이터를 가져올 수 없어요. 잠시 후 통화를 다시 선택하거나 새로고침해 주세요.';
      return;
    }
    /* loading */
    wrap.hidden = true;
    errBox.hidden = true;
    note.hidden = true;
    loading.hidden = false;
    loading.textContent = '흐름 데이터를 불러오는 중…';
  }

  /* ---------- 함께 보면 좋은 정보 ---------- */
  function renderInsights() {
    var grid = $('insight-grid');
    clear(grid);
    var ch = state.chart;
    var c = C.currencyByCode(ch.code);
    var card = el('article', 'insight-card');
    var head = el('h3', 'insight-title', '3개월 평균 대비 · ' + c.name + ' (' + (c.unit === 100 ? '100' + (c.code === 'JPY' ? '엔' : '동') + '당' : c.code) + ')');
    card.appendChild(head);
    if (ch.state === 'ok' && ch.stats) {
      /* '현재 환율'은 화면에 표시 중인 환율(또는 저장 환율), 없으면 차트 마지막 값(ECB)을 쓴다 */
      var current = C.displayRate(state.perUnit, ch.code);
      var base = current === null ? ch.stats.last : current;
      var pct = ch.stats.avg > 0 ? ((base - ch.stats.avg) / ch.stats.avg) * 100 : null;
      var absPct = Math.abs(pct).toFixed(1);
      var verdict, cls;
      if (Math.abs(pct) < 0.05) { verdict = '지금은 3개월 평균과 거의 같아요.'; cls = 'flat'; }
      else if (pct > 0) { verdict = '지금은 3개월 평균보다 ' + absPct + '% 높아요.'; cls = 'up'; }
      else { verdict = '지금은 3개월 평균보다 ' + absPct + '% 낮아요.'; cls = 'down'; }
      var big = el('p', 'insight-verdict is-' + cls, verdict);
      big.dataset.direction = cls;
      big.dataset.vsAvg = pct.toFixed(2);
      card.appendChild(big);
      var subTxt = '3개월 평균 ' + C.formatNumber(ch.stats.avg, c.digits) + '원 · 현재 ' + C.formatNumber(base, c.digits) + '원 (' +
        (current === null ? C.formatDate(ch.stats.lastDate) : C.formatDate(state.date) + (state.source === 'cache' ? ' 저장 환율' : '')) +
        ' 기준 · 흐름 데이터 ' + ch.stats.count + '영업일, ECB ' + C.formatDate(ch.stats.lastDate) + '까지)';
      var sub = el('p', 'insight-sub', subTxt);
      card.appendChild(sub);
      grid.dataset.insightState = 'ok';
    } else {
      var none = el('p', 'insight-none', ch.state === 'loading' ? '흐름 데이터를 불러오는 중…' : '흐름 데이터 없음 — 지금은 평균과 비교할 수 없어요.');
      none.dataset.insightState = 'none';
      card.appendChild(none);
      grid.dataset.insightState = ch.state === 'loading' ? 'loading' : 'none';
    }
    grid.appendChild(card);
  }

  /* ---------- 목표 환율 ---------- */
  function renderTargetForm() {
    var sel = $('target-currency');
    if (sel.options.length === 0) {
      C.PICKER_ORDER.forEach(function (code) {
        var c = C.currencyByCode(code);
        var opt = el('option', null, c.code + ' · ' + c.name + (c.unit === 100 ? ' (100단위)' : ''));
        opt.value = code;
        sel.appendChild(opt);
      });
    }
  }

  function renderTargets() {
    renderTargetForm();
    var list = $('target-list');
    var empty = $('target-empty');
    var count = $('target-count');
    clear(list);
    count.textContent = state.targets.length + ' / ' + C.TARGET_MAX + '개';
    if (state.targets.length === 0) {
      empty.hidden = false;
      document.documentElement.dataset.targetsState = 'empty';
      return;
    }
    empty.hidden = true;
    var anyReached = false;
    state.targets.forEach(function (t) {
      var c = C.currencyByCode(t.code);
      var ev = C.evaluateTarget(t, state.source === 'none' ? null : state.perUnit);
      var item = el('li', 'target-item');
      item.dataset.status = ev.status;
      item.dataset.code = t.code;
      var info = el('div', 'target-info');
      var goal = el('p', 'target-goal', c.code + ' ' + (c.unit === 100 ? '100' + (c.code === 'JPY' ? '엔' : '동') + '당 ' : '') + C.formatNumber(t.value, c.digits) + '원 ' + (t.op === 'above' ? '이상' : '이하'));
      info.appendChild(goal);
      var curTxt = ev.current === null ? '기준일 데이터 없음' : ('현재 ' + C.formatNumber(ev.current, c.digits) + '원' + (state.date ? ' (' + C.formatDate(state.date) + ' 기준)' : ''));
      info.appendChild(el('p', 'target-current', curTxt));
      item.appendChild(info);

      var badge = el('span', 'target-badge ' + ev.status,
        ev.status === 'reached' ? '도달' : ev.status === 'not' ? '미도달' : '기준일 데이터 없음');
      item.appendChild(badge);
      if (ev.status === 'reached') anyReached = true;

      var del = el('button', 'target-del', '삭제');
      del.type = 'button';
      del.dataset.deleteTarget = t.id;
      del.setAttribute('aria-label', goal.textContent + ' 목표 삭제');
      item.appendChild(del);
      list.appendChild(item);
    });
    document.documentElement.dataset.targetsState = anyReached ? 'reached' : 'listed';
  }

  function onTargetAdd() {
    var msg = $('target-msg');
    msg.textContent = '';
    var code = $('target-currency').value;
    var op = $('target-op').value;
    var raw = $('target-value').value;
    var value = Number(String(raw).replace(/[,\s]/g, ''));
    if (!raw || !isFinite(value) || value <= 0) {
      msg.textContent = '목표 환율을 0보다 큰 숫자로 입력해 주세요.';
      msg.className = 'field-hint is-warn';
      return;
    }
    var res = C.addTarget(state.targets, { code: code, op: op, value: value });
    if (!res.ok) {
      msg.textContent = res.reason === 'limit' ? '목표 환율은 최대 10개까지 저장할 수 있어요.' : res.reason === 'duplicate' ? '이미 저장된 목표 환율이에요.' : '목표 환율을 저장하지 못했어요.';
      msg.className = 'field-hint is-warn';
      return;
    }
    state.targets = res.list;
    saveTargets();
    $('target-value').value = '';
    msg.textContent = '목표 환율을 저장했어요.';
    msg.className = 'field-hint is-ok';
    renderTargets();
  }

  /* ---------- 전체 렌더 ---------- */
  function renderAll() {
    setRatesState(state.source);
    renderStatus();
    renderInterestCards();
    renderPicker();
    renderBoard();
    renderConvert();
    syncDiscountAutoRate();
    renderDiscount();
    renderCardFee();
    renderTargets();
  }

  /* ---------- 이벤트 ---------- */
  function bindEvents() {
    var refresh = $('refresh-rates');
    if (refresh) refresh.addEventListener('click', function () { loadRates(); if (state.chart.state !== 'loading') loadChart(state.chart.code); });

    $('rate-cards').addEventListener('click', function (e) {
      var btn = e.target.closest ? e.target.closest('.pin-btn') : null;
      if (!btn) return;
      var code = btn.dataset.pin;
      var ix = state.pinned.indexOf(code);
      if (ix === -1) state.pinned.push(code); else state.pinned.splice(ix, 1);
      saveInterests();
      renderInterestCards();
    });

    $('picker-chips').addEventListener('click', function (e) {
      var btn = e.target.closest ? e.target.closest('.pick-chip') : null;
      if (!btn) return;
      var code = btn.dataset.pick;
      var ix = state.interests.indexOf(code);
      if (ix === -1) {
        state.interests.push(code);
      } else {
        if (state.interests.length <= 1) return;
        state.interests.splice(ix, 1);
        var p = state.pinned.indexOf(code);
        if (p !== -1) state.pinned.splice(p, 1);
      }
      saveInterests();
      renderInterestCards();
      renderPicker();
    });

    var csel = $('convert-currency');
    csel.addEventListener('change', function () {
      state.convert.code = csel.value;
      renderConvert();
    });
    $('convert-swap').addEventListener('click', function () {
      state.convert.direction = state.convert.direction === 'toKrw' ? 'toForeign' : 'toKrw';
      /* 방향을 바꾸면 입력 금액의 단위가 달라지므로 금액을 비워 새로 입력하게 한다 */
      state.convert.amount = '';
      renderConvert();
    });
    $('convert-amount').addEventListener('input', function (e) {
      var v = numericText(e.target.value);
      if (v !== e.target.value) e.target.value = v;
      state.convert.amount = v;
      renderConvertControls();
      renderConvertResult();
    });
    $('convert-presets').addEventListener('click', function (e) {
      var btn = e.target.closest ? e.target.closest('[data-preset]') : null;
      if (!btn) return;
      state.convert.amount = btn.dataset.preset;
      renderConvert();
    });

    var dsel = $('discount-currency');
    if (dsel) dsel.addEventListener('change', function () {
      state.discount.code = dsel.value;
      state.discount.baseRateAuto = true;
      state.discount.spread = String(C.defaultSpread(state.discount.code));
      state.discount.baseRate = autoBaseRateValue();
      renderDiscount();
    });
    var dmode = $('discount-mode');
    if (dmode) dmode.addEventListener('click', function (e) {
      var btn = e.target.closest ? e.target.closest('[data-mode]') : null;
      if (!btn || btn.dataset.mode === state.discount.amountMode) return;
      var next = btn.dataset.mode === 'krw' ? 'krw' : 'foreign';
      /* 입력 단위(외화 ↔ 원화)가 바뀌면 기존 금액은 의미가 달라지므로 비운다 */
      state.discount.amount = '';
      state.discount.amountMode = next;
      renderDiscount();
    });
    var damt = $('discount-amount');
    if (damt) damt.addEventListener('input', function (e) {
      var v = numericText(e.target.value);
      if (v !== e.target.value) e.target.value = v;
      state.discount.amount = v;
      renderDiscountResult();
    });
    var drate = $('discount-rate');
    if (drate) drate.addEventListener('input', function (e) {
      var v = numericText(e.target.value);
      if (v !== e.target.value) e.target.value = v;
      state.discount.baseRateAuto = false;
      state.discount.baseRate = v;
      renderDiscountResult();
    });
    var dreset = $('discount-rate-reset');
    if (dreset) dreset.addEventListener('click', function () {
      state.discount.baseRateAuto = true;
      state.discount.baseRate = autoBaseRateValue();
      renderDiscount();
    });
    var dspread = $('discount-spread');
    if (dspread) dspread.addEventListener('input', function (e) {
      var v = numericText(e.target.value);
      if (v !== e.target.value) e.target.value = v;
      state.discount.spread = v;
      renderDiscountResult();
    });
    var cfsel = $('cardfee-currency');
    if (cfsel) cfsel.addEventListener('change', function () {
      state.cardfee.code = cfsel.value;
      renderCardFee();
    });
    var cfamt = $('cardfee-amount');
    if (cfamt) cfamt.addEventListener('input', function (e) {
      var v = numericText(e.target.value);
      if (v !== e.target.value) e.target.value = v;
      state.cardfee.amount = v;
      renderCardFeeResult();
    });
    var cfbrand = $('cardfee-brand');
    if (cfbrand) cfbrand.addEventListener('input', function (e) {
      var v = numericText(e.target.value);
      if (v !== e.target.value) e.target.value = v;
      state.cardfee.brand = v;
      renderCardFeeResult();
    });
    var cfissuer = $('cardfee-issuer');
    if (cfissuer) cfissuer.addEventListener('input', function (e) {
      var v = numericText(e.target.value);
      if (v !== e.target.value) e.target.value = v;
      state.cardfee.issuer = v;
      renderCardFeeResult();
    });

    var chSel = $('chart-currency');
    chSel.addEventListener('change', function () { loadChart(chSel.value); });
    var resizeTimer = null;
    window.addEventListener('resize', function () {
      clearTimeout(resizeTimer);
      resizeTimer = setTimeout(function () { if (state.chart.state === 'ok') renderChart(); }, 150);
    });

    $('target-add').addEventListener('click', onTargetAdd);
    $('target-value').addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); onTargetAdd(); } });
    $('target-list').addEventListener('click', function (e) {
      var btn = e.target.closest ? e.target.closest('[data-delete-target]') : null;
      if (!btn) return;
      var id = btn.dataset.deleteTarget;
      state.targets = state.targets.filter(function (t) { return t.id !== id; });
      saveTargets();
      renderTargets();
      var msg = $('target-msg');
      msg.textContent = '목표 환율을 삭제했어요.';
      msg.className = 'field-hint';
    });
  }

  function init() {
    loadInterests();
    loadTargets();
    bindEvents();
    renderChartSelect();
    state.convert.code = state.interests[0] || 'USD';
    state.convert.direction = 'toKrw';
    state.convert.amount = '';
    state.discount.code = 'USD';
    state.discount.amountMode = 'foreign';
    state.discount.amount = '';
    state.discount.baseRateAuto = true;
    state.discount.spread = String(C.defaultSpread(state.discount.code));
    state.cardfee.code = 'USD';
    state.cardfee.amount = '';
    state.cardfee.brand = '1.0';
    state.cardfee.issuer = '0.25';
    renderConvert();
    syncDiscountAutoRate();
    renderDiscount();
    renderCardFee();
    renderTargets();
    renderChart();
    renderInsights();
    renderStatus();
    loadRates().then(function () {
      if (state.convert.code !== state.interests[0]) state.convert.code = state.convert.code || 'USD';
    });
    loadChart(state.chart.code);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
