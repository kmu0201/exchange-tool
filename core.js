/* 오늘 환율 — 순수 계산 코어 (DOM·네트워크·저장소 접근 없음)
 *
 *  - 통화 목록과 단위(JPY·VND는 100단위 표시)
 *  - 환율 API 응답 파싱 (open.er-api.com / frankfurter.dev)
 *  - 원↔외화 환산, 전일 대비 등락, 3개월 시계열 통계, 목표 환율 판정
 *  - 숫자 포맷 (ko-KR 천 단위 쉼표)
 */
(function (global) {
  'use strict';

  /* unit: 화면에 보여 주는 기준 단위 (JPY·VND는 100단위) */
  var CURRENCIES = [
    { code: 'USD', name: '미국 달러', symbol: '$', unit: 1, digits: 2, amountDigits: 2, chart: true, step: 10 },
    { code: 'JPY', name: '일본 엔', symbol: '¥', unit: 100, digits: 2, amountDigits: 0, chart: true, step: 1 },
    { code: 'CNY', name: '중국 위안', symbol: '¥', unit: 1, digits: 2, amountDigits: 2, chart: true, step: 10 },
    { code: 'EUR', name: '유로', symbol: '€', unit: 1, digits: 2, amountDigits: 2, chart: true, step: 10 },
    { code: 'GBP', name: '영국 파운드', symbol: '£', unit: 1, digits: 2, amountDigits: 2, chart: true, step: 10 },
    { code: 'AUD', name: '호주 달러', symbol: 'A$', unit: 1, digits: 2, amountDigits: 2, chart: true, step: 10 },
    { code: 'CAD', name: '캐나다 달러', symbol: 'C$', unit: 1, digits: 2, amountDigits: 2, chart: true, step: 10 },
    { code: 'CHF', name: '스위스 프랑', symbol: 'CHF ', unit: 1, digits: 2, amountDigits: 2, chart: true, step: 10 },
    { code: 'HKD', name: '홍콩 달러', symbol: 'HK$', unit: 1, digits: 2, amountDigits: 2, chart: true, step: 1 },
    { code: 'SGD', name: '싱가포르 달러', symbol: 'S$', unit: 1, digits: 2, amountDigits: 2, chart: true, step: 10 },
    { code: 'TWD', name: '대만 달러', symbol: 'NT$', unit: 1, digits: 2, amountDigits: 2, chart: false, step: 1 },
    { code: 'THB', name: '태국 바트', symbol: '฿', unit: 1, digits: 2, amountDigits: 2, chart: true, step: 1 },
    { code: 'VND', name: '베트남 동', symbol: '₫', unit: 100, digits: 2, amountDigits: 0, chart: false, step: 10 },
    { code: 'NZD', name: '뉴질랜드 달러', symbol: 'NZ$', unit: 1, digits: 2, amountDigits: 2, chart: true, step: 10 }
  ];

  var DEFAULT_INTERESTS = ['USD', 'JPY', 'CNY', 'EUR'];
  var PICKER_ORDER = ['USD', 'JPY', 'CNY', 'EUR', 'GBP', 'AUD', 'CAD', 'CHF', 'HKD', 'SGD', 'TWD', 'THB', 'VND', 'NZD'];

  var TARGET_MAX = 10;

  function currencyByCode(code) {
    for (var i = 0; i < CURRENCIES.length; i++) {
      if (CURRENCIES[i].code === code) return CURRENCIES[i];
    }
    return null;
  }

  function codes() {
    return CURRENCIES.map(function (c) { return c.code; });
  }

  /* ---------- 숫자 포맷 ---------- */
  function groupInt(intStr) {
    return intStr.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  }

  function formatNumber(value, digits) {
    if (value === null || value === undefined || !isFinite(value)) return '–';
    var d = digits === undefined ? 0 : digits;
    var neg = value < 0;
    var fixed = Math.abs(value).toFixed(d);
    var parts = fixed.split('.');
    var out = groupInt(parts[0]) + (parts[1] ? '.' + parts[1] : '');
    return (neg ? '-' : '') + out;
  }

  /* 화면 표시 단위(100엔당 등) 기준 환율: KRW per 1 unit of `unit` */
  function displayRate(perUnit, code) {
    var c = currencyByCode(code);
    if (!c || !perUnit) return null;
    var v = perUnit[code];
    if (typeof v !== 'number' || !isFinite(v) || v <= 0) return null;
    return v * c.unit;
  }

  function unitLabel(c) {
    if (c.unit === 100) return '100' + (c.code === 'JPY' ? '엔' : c.code === 'VND' ? '동' : '') + '당';
    return '1' + (c.code === 'USD' ? '달러' : c.code === 'EUR' ? '유로' : c.code === 'CNY' ? '위안' : c.code === 'GBP' ? '파운드' : c.code === 'JPY' ? '엔' : ' ' + c.code + '당');
  }

  /* ---------- API 응답 파싱 ---------- */
  /* open.er-api.com/v6/latest/KRW: 1 KRW = rates[CODE] → KRW/단위 = 1 / rates[CODE] */
  function parseErApi(json) {
    var res = { ok: false, source: 'open.er-api.com', date: null, perUnit: {}, missing: [], error: null };
    if (!json || json.result !== 'success' || !json.rates || typeof json.rates !== 'object') {
      res.error = 'invalid_response';
      return res;
    }
    var date = null;
    if (typeof json.time_last_update_unix === 'number' && json.time_last_update_unix > 0) {
      date = new Date(json.time_last_update_unix * 1000).toISOString().slice(0, 10);
    } else if (typeof json.time_last_update_utc === 'string') {
      var t = Date.parse(json.time_last_update_utc);
      if (!isNaN(t)) date = new Date(t).toISOString().slice(0, 10);
    }
    if (!date) { res.error = 'no_date'; return res; }
    CURRENCIES.forEach(function (c) {
      var r = json.rates[c.code];
      if (typeof r === 'number' && isFinite(r) && r > 0) {
        res.perUnit[c.code] = 1 / r;
      } else {
        res.missing.push(c.code);
      }
    });
    if (!res.perUnit.USD) { res.error = 'no_usd'; return res; }
    res.ok = true;
    res.date = date;
    return res;
  }

  /* api.frankfurter.dev/v1/latest?base=KRW (ECB 기준): 1 KRW = rates[CODE] */
  function parseFrankfurterLatest(json) {
    var res = { ok: false, source: 'ECB (frankfurter)', date: null, perUnit: {}, missing: [], error: null };
    if (!json || !json.rates || typeof json.rates !== 'object' || !json.date) {
      res.error = 'invalid_response';
      return res;
    }
    CURRENCIES.forEach(function (c) {
      var r = json.rates[c.code];
      if (typeof r === 'number' && isFinite(r) && r > 0) {
        res.perUnit[c.code] = 1 / r;
      } else {
        res.missing.push(c.code);
      }
    });
    if (!res.perUnit.USD) { res.error = 'no_usd'; return res; }
    res.ok = true;
    res.date = json.date;
    return res;
  }

  /* api.frankfurter.dev/v1/{start}..{end}?base=KRW&symbols=USD,JPY,... → 날짜별 perUnit 맵 */
  function parseFrankfurterKrwSeries(json) {
    var res = { ok: false, dates: [], perUnitByDate: {}, error: null };
    if (!json || !json.rates || typeof json.rates !== 'object') { res.error = 'invalid_response'; return res; }
    var dates = Object.keys(json.rates).sort();
    dates.forEach(function (d) {
      var row = json.rates[d];
      var map = {};
      CURRENCIES.forEach(function (c) {
        var r = row && row[c.code];
        if (typeof r === 'number' && isFinite(r) && r > 0) map[c.code] = 1 / r;
      });
      if (Object.keys(map).length > 0) {
        res.dates.push(d);
        res.perUnitByDate[d] = map;
      }
    });
    res.ok = res.dates.length > 0;
    if (!res.ok) res.error = 'empty_series';
    return res;
  }

  /* api.frankfurter.dev/v1/{start}..{end}?base={CODE}&symbols=KRW → 화면 표시 단위 기준 [{date, value}] */
  function parseFrankfurterChartSeries(json, code) {
    var res = { ok: false, points: [], error: null };
    var c = currencyByCode(code);
    if (!c || !json || !json.rates || typeof json.rates !== 'object') { res.error = 'invalid_response'; return res; }
    var dates = Object.keys(json.rates).sort();
    var points = [];
    dates.forEach(function (d) {
      var row = json.rates[d];
      var v = row && row.KRW;
      if (typeof v === 'number' && isFinite(v) && v > 0) {
        points.push({ date: d, value: v * c.unit });
      }
    });
    if (points.length === 0) { res.error = 'empty_series'; return res; }
    res.ok = true;
    res.points = points;
    return res;
  }

  /* ---------- 전일 대비 ---------- */
  function prevMapFromSeries(seriesRes) {
    if (!seriesRes || !seriesRes.ok || seriesRes.dates.length < 2) return null;
    var prevDate = seriesRes.dates[seriesRes.dates.length - 2];
    return { date: prevDate, perUnit: seriesRes.perUnitByDate[prevDate] };
  }

  /* 현재 값의 기준일(currentDate)보다 앞선 가장 최근 시계열 날짜를 '직전 기준일'로 고른다.
   *  - frankfurter(ECB)가 1차일 때: currentDate == 시계열 마지막 날짜 → 그 직전 영업일
   *  - open.er-api가 1차일 때(예: 월요일 12-28, ECB 마지막 12-24): ECB의 마지막 고시일(12-24)과 비교 */
  function prevForDate(seriesRes, currentDate) {
    if (!seriesRes || !seriesRes.ok || !seriesRes.dates || seriesRes.dates.length === 0) return null;
    var dates = seriesRes.dates.slice();
    if (currentDate && dates[dates.length - 1] === currentDate) dates.pop();
    if (dates.length === 0) return null;
    var prevDate = dates[dates.length - 1];
    return { date: prevDate, perUnit: seriesRes.perUnitByDate[prevDate] };
  }

  function changePct(current, prev) {
    if (typeof current !== 'number' || !isFinite(current) || typeof prev !== 'number' || !isFinite(prev) || prev <= 0) return null;
    var diff = current - prev;
    var pct = (diff / prev) * 100;
    return { diff: diff, pct: pct, dir: diff > 0 ? 'up' : diff < 0 ? 'down' : 'flat' };
  }

  /* ---------- 환율 계산 (수동 환산) ---------- */
  /* direction: 'toKrw' (외화 → 원) | 'toForeign' (원 → 외화) */
  function convert(perUnit, code, direction, amount) {
    var c = currencyByCode(code);
    var res = { ok: false, code: code, direction: direction, amount: amount, krw: null, foreign: null, rate: null, reason: null };
    if (!c) { res.reason = 'unknown_currency'; return res; }
    var rate1 = perUnit ? perUnit[code] : null;
    if (typeof rate1 !== 'number' || !isFinite(rate1) || rate1 <= 0) { res.reason = 'no_rate'; return res; }
    var a = typeof amount === 'string' ? Number(amount.replace(/[,\s]/g, '')) : amount;
    if (typeof a !== 'number' || !isFinite(a) || a < 0) { res.reason = 'invalid_amount'; return res; }
    res.rate = displayRate(perUnit, code);
    if (direction === 'toForeign') {
      res.krw = a;
      res.foreign = a / rate1;
    } else {
      res.foreign = a;
      res.krw = a * rate1;
    }
    res.ok = true;
    return res;
  }

  function formatKrw(amount) {
    if (typeof amount !== 'number' || !isFinite(amount)) return '–';
    var abs = Math.abs(amount);
    var digits = abs > 0 && abs < 100 ? 2 : 0;
    return formatNumber(amount, digits) + '원';
  }

  function formatForeign(amount, code) {
    var c = currencyByCode(code);
    if (!c || typeof amount !== 'number' || !isFinite(amount)) return '–';
    return c.symbol + formatNumber(amount, c.amountDigits);
  }

  /* ---------- 3개월 시계열 통계 ---------- */
  function computeSeriesStats(points) {
    if (!points || points.length === 0) return null;
    var sum = 0, min = null, max = null, minDate = null, maxDate = null;
    for (var i = 0; i < points.length; i++) {
      var p = points[i];
      sum += p.value;
      if (min === null || p.value < min) { min = p.value; minDate = p.date; }
      if (max === null || p.value > max) { max = p.value; maxDate = p.date; }
    }
    var last = points[points.length - 1];
    var avg = sum / points.length;
    var vsAvgPct = avg > 0 ? ((last.value - avg) / avg) * 100 : null;
    var position = max > min ? (last.value - min) / (max - min) : 0.5;
    return {
      count: points.length,
      firstDate: points[0].date,
      lastDate: last.date,
      last: last.value,
      avg: avg,
      min: min, minDate: minDate,
      max: max, maxDate: maxDate,
      vsAvgPct: vsAvgPct,
      position: position
    };
  }

  /* 차트 좌표 계산: points [{date, value}] → viewBox 안의 x, y */
  function buildChartGeometry(points, width, height, pad) {
    if (!points || points.length === 0) return null;
    var p = pad || { top: 16, right: 14, bottom: 26, left: 54 };
    var values = points.map(function (x) { return x.value; });
    var min = Math.min.apply(null, values);
    var max = Math.max.apply(null, values);
    if (min === max) { min = min * 0.995; max = max * 1.005; }
    var span = max - min;
    var innerW = width - p.left - p.right;
    var innerH = height - p.top - p.bottom;
    var n = points.length;
    var coords = points.map(function (pt, i) {
      var x = p.left + (n === 1 ? innerW / 2 : (i / (n - 1)) * innerW);
      var y = p.top + (1 - (pt.value - min) / span) * innerH;
      return { date: pt.date, value: pt.value, x: x, y: y };
    });
    var polyline = coords.map(function (c) { return c.x.toFixed(1) + ',' + c.y.toFixed(1); }).join(' ');
    return {
      width: width, height: height, pad: p,
      min: min, max: max,
      coords: coords, polyline: polyline,
      last: coords[coords.length - 1],
      maxPoint: coords.reduce(function (a, b) { return b.value > a.value ? b : a; }),
      minPoint: coords.reduce(function (a, b) { return b.value < a.value ? b : a; })
    };
  }

  /* ---------- 목표 환율 ---------- */
  function normalizeTarget(t) {
    if (!t || typeof t !== 'object') return null;
    var c = currencyByCode(t.code);
    if (!c) return null;
    var op = t.op === 'below' ? 'below' : 'above';
    var value = Number(t.value);
    if (!isFinite(value) || value <= 0) return null;
    return { id: String(t.id || ''), code: c.code, op: op, value: value };
  }

  /* target.value 는 화면 표시 단위(예: USD 1,300원, JPY 100엔당 900원) 기준 */
  function evaluateTarget(target, perUnit) {
    var cur = displayRate(perUnit, target.code);
    if (cur === null) return { status: 'nodata', current: null };
    if (target.op === 'above') return { status: cur >= target.value ? 'reached' : 'not', current: cur };
    return { status: cur <= target.value ? 'reached' : 'not', current: cur };
  }

  function addTarget(list, target) {
    var t = normalizeTarget(target);
    if (!t) return { ok: false, list: list, reason: 'invalid' };
    var dup = list.some(function (x) { return x.code === t.code && x.op === t.op && Number(x.value) === t.value; });
    if (dup) return { ok: false, list: list, reason: 'duplicate' };
    if (list.length >= TARGET_MAX) return { ok: false, list: list, reason: 'limit' };
    if (!t.id) t.id = 'tg-' + Date.now().toString(36) + '-' + Math.floor(Math.random() * 1e6).toString(36);
    var next = list.concat([t]);
    return { ok: true, list: next };
  }

  /* ---------- 관심 통화 정렬 ---------- */
  /* interests: 관심 통화 코드 배열(추가 순) / pinned: 고정된 코드 배열(고정 순) → 고정한 통화가 맨 위 */
  function orderInterests(interests, pinned) {
    var pin = Array.isArray(pinned) ? pinned : [];
    var top = [];
    pin.forEach(function (code) { if (interests.indexOf(code) !== -1 && top.indexOf(code) === -1) top.push(code); });
    var rest = interests.filter(function (code) { return top.indexOf(code) === -1; });
    return top.concat(rest);
  }

  /* ---------- 환전 우대율 · 해외결제 카드 수수료 ---------- */
  /* 시중은행 현찰 살 때 스프레드 대표 참고치(%). 은행·지점·통화마다 실제 값이 다르다. */
  var DEFAULT_SPREADS = {
    USD: 1.75, JPY: 1.75, EUR: 1.99, CNY: 5.00, GBP: 1.99, AUD: 1.99, CAD: 1.99, CHF: 1.99,
    HKD: 1.99, SGD: 1.99, TWD: 1.99, THB: 1.99, VND: 1.99, NZD: 1.99
  };
  /* 우대율 비교 기본값(%) — 0%부터 100%까지 */
  var PREFER_RATES = [0, 50, 80, 90, 100];
  /* 해외결제 카드 수수료 기본 참고치(%) — 국제브랜드 1.0%, 카드사 해외서비스 0.25%, 트래블카드 0% */
  var CARD_FEE_DEFAULTS = { brandPct: 1.0, issuerPct: 0.25, travelPct: 0 };

  function defaultSpread(code) {
    return typeof DEFAULT_SPREADS[code] === 'number' ? DEFAULT_SPREADS[code] : 1.99;
  }

  function parseAmountInput(v) {
    if (typeof v === 'number') return v;
    if (v === null || v === undefined) return NaN;
    var s = String(v).replace(/[,\s]/g, '');
    if (s === '') return NaN;
    return Number(s);
  }

  /* 환전 우대율별 실제 수수료·절약액 (현찰 살 때: 원화 → 외화)
   *  opts = { code, baseRate(원/표시단위), spreadPct, amount, amountMode: 'foreign'|'krw', preferRates? }
   *  적용 환율 = 매매기준율 × (1 + 스프레드 × (1 − 우대율))
   *  수수료 = 매매기준율로 환산한 원화와 실제로 내는 원화의 차이
   */
  function exchangeDiscount(opts) {
    var res = {
      ok: false, reason: null, code: null, unit: 1, baseRate: null, spreadPct: null,
      amountMode: 'foreign', amount: null, fee0: null, highlight: null, rows: []
    };
    var o = opts || {};
    var c = currencyByCode(o.code);
    if (!c) { res.reason = 'unknown_currency'; return res; }
    res.code = c.code; res.unit = c.unit;
    var baseRate = parseAmountInput(o.baseRate);
    if (!isFinite(baseRate) || baseRate <= 0) { res.reason = 'invalid_rate'; return res; }
    var spread = parseAmountInput(o.spreadPct);
    if (!isFinite(spread) || spread < 0 || spread > 50) { res.reason = 'invalid_spread'; return res; }
    var amount = parseAmountInput(o.amount);
    if (!isFinite(amount) || amount < 0) { res.reason = 'invalid_amount'; return res; }
    var mode = o.amountMode === 'krw' ? 'krw' : 'foreign';
    var rates = Array.isArray(o.preferRates) && o.preferRates.length ? o.preferRates : PREFER_RATES;
    var mid = baseRate / c.unit;   /* 원 / 1 외화단위 */
    var s = spread / 100;
    var fee0 = mode === 'foreign' ? amount * mid * s : amount * s / (1 + s);
    var rows = [];
    for (var i = 0; i < rates.length; i++) {
      var p = parseAmountInput(rates[i]);
      if (!isFinite(p) || p < 0 || p > 100) continue;
      var remain = 1 - p / 100;
      var effMid = mid * (1 + s * remain);
      var row = { preferPct: p, effectiveRate: effMid * c.unit, feeKrw: 0, savingKrw: 0, costKrw: 0, foreign: 0, baseKrw: 0 };
      if (mode === 'foreign') {
        row.foreign = amount;
        row.costKrw = amount * effMid;
        row.baseKrw = amount * mid;
        row.feeKrw = amount * mid * s * remain;
      } else {
        row.costKrw = amount;
        row.foreign = amount / effMid;
        row.baseKrw = row.foreign * mid;
        row.feeKrw = amount - row.baseKrw;
      }
      row.savingKrw = fee0 - row.feeKrw;
      if (Math.abs(row.savingKrw) < 1e-4) row.savingKrw = 0;
      rows.push(row);
    }
    if (rows.length === 0) { res.reason = 'no_rates'; return res; }
    res.ok = true;
    res.baseRate = baseRate;
    res.spreadPct = spread;
    res.amountMode = mode;
    res.amount = amount;
    res.fee0 = fee0;
    res.rows = rows;
    res.highlight = rows.filter(function (r) { return r.preferPct === 90; })[0] || rows[rows.length - 1];
    return res;
  }

  /* 해외결제 카드 수수료 비교 (일반 카드 vs 수수료 0% 트래블카드)
   *  opts = { code, perUnit, amount(외화), brandPct, issuerPct, travelPct? }
   *  일반 카드 청구액 = 기준 환산 원화 × (1 + (국제브랜드 + 카드사 해외서비스) / 100)
   */
  function cardFeeCompare(opts) {
    var res = {
      ok: false, reason: null, code: null, unit: 1, rate: null, amount: null, baseKrw: null,
      brandPct: null, issuerPct: null, travelPct: null, totalPct: null,
      brandKrw: null, issuerKrw: null, generalKrw: null, travelKrw: null, diffKrw: null
    };
    var o = opts || {};
    var c = currencyByCode(o.code);
    if (!c) { res.reason = 'unknown_currency'; return res; }
    res.code = c.code; res.unit = c.unit;
    var rate1 = o.perUnit ? o.perUnit[c.code] : null;
    if (typeof rate1 !== 'number' || !isFinite(rate1) || rate1 <= 0) { res.reason = 'no_rate'; return res; }
    var amount = parseAmountInput(o.amount);
    if (!isFinite(amount) || amount < 0) { res.reason = 'invalid_amount'; return res; }
    var brand = parseAmountInput(o.brandPct);
    var issuer = parseAmountInput(o.issuerPct);
    var travel = (o.travelPct === undefined || o.travelPct === null || o.travelPct === '') ? CARD_FEE_DEFAULTS.travelPct : parseAmountInput(o.travelPct);
    if (!isFinite(brand) || brand < 0 || brand > 20) { res.reason = 'invalid_brand'; return res; }
    if (!isFinite(issuer) || issuer < 0 || issuer > 20) { res.reason = 'invalid_issuer'; return res; }
    if (!isFinite(travel) || travel < 0 || travel > 20) { res.reason = 'invalid_travel'; return res; }
    var baseKrw = amount * rate1;
    var brandKrw = baseKrw * brand / 100;
    var issuerKrw = baseKrw * issuer / 100;
    res.ok = true;
    res.rate = rate1 * c.unit;
    res.amount = amount;
    res.baseKrw = baseKrw;
    res.brandPct = brand;
    res.issuerPct = issuer;
    res.travelPct = travel;
    res.totalPct = brand + issuer;
    res.brandKrw = brandKrw;
    res.issuerKrw = issuerKrw;
    res.generalKrw = baseKrw * (1 + (brand + issuer) / 100);
    res.travelKrw = baseKrw * (1 + travel / 100);
    res.diffKrw = res.generalKrw - res.travelKrw;
    return res;
  }

  /* ---------- 기준일 표시 ---------- */
  function formatDate(dateStr) {
    if (!dateStr || !/^\d{4}-\d{2}-\d{2}$/.test(dateStr)) return dateStr || '';
    var p = dateStr.split('-');
    return p[0] + '.' + p[1] + '.' + p[2];
  }

  var api = {
    CURRENCIES: CURRENCIES,
    DEFAULT_INTERESTS: DEFAULT_INTERESTS,
    PICKER_ORDER: PICKER_ORDER,
    TARGET_MAX: TARGET_MAX,
    currencyByCode: currencyByCode,
    codes: codes,
    formatNumber: formatNumber,
    displayRate: displayRate,
    unitLabel: unitLabel,
    parseErApi: parseErApi,
    parseFrankfurterLatest: parseFrankfurterLatest,
    parseFrankfurterKrwSeries: parseFrankfurterKrwSeries,
    parseFrankfurterChartSeries: parseFrankfurterChartSeries,
    prevMapFromSeries: prevMapFromSeries,
    prevForDate: prevForDate,
    changePct: changePct,
    convert: convert,
    formatKrw: formatKrw,
    formatForeign: formatForeign,
    computeSeriesStats: computeSeriesStats,
    buildChartGeometry: buildChartGeometry,
    normalizeTarget: normalizeTarget,
    evaluateTarget: evaluateTarget,
    addTarget: addTarget,
    orderInterests: orderInterests,
    DEFAULT_SPREADS: DEFAULT_SPREADS,
    PREFER_RATES: PREFER_RATES,
    CARD_FEE_DEFAULTS: CARD_FEE_DEFAULTS,
    defaultSpread: defaultSpread,
    exchangeDiscount: exchangeDiscount,
    cardFeeCompare: cardFeeCompare,
    formatDate: formatDate
  };

  global.ExchangeCore = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
