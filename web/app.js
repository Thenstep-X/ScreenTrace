'use strict';

/* =========================================================================
   时迹 ScreenTrace —— 前端（原生 JS / 手写 SVG，无外部依赖）
   ========================================================================= */

const S = {
  meta: null,
  status: null,
  live: null,
  date: '',
  tab: 'today',
  day: null,
  widgets: null,
  widgetsExpanded: false,
  heat: null,
  report: null,
  reportRange: 'week',
  audit: null,
  apps: null,
  appSearch: '',
  shots: null,
  shotsFilter: '',
  privacyBlur: true,
  digests: null,
  digestDay: null,
  digest: null,
  plugins: null,
  pluginCommands: [],
  settings: null,
  rules: null,
  budgets: null,
  loaded: {},
  liveBaseAt: 0,
  scrollY: 0,
};

const FALLBACK_COLORS = {
  '开发': '#6EA8FE', '阅读': '#5EE0C0', '办公': '#F5B45E', '沟通': '#B79CFF',
  '浏览': '#67C7F5', '娱乐': '#FF7FA3', '游戏': '#FF8A5C', '系统': '#8B96AD', '其他': '#64748B',
};

const TAB_ORDER = ['today', 'rhythm', 'apps', 'shots', 'digest', 'audit', 'plugins', 'settings'];
const TAB_META = {
  today: ['今日', '今天的时间是怎么流过的'],
  rhythm: ['节律', '一周与一月的节奏、热力与趋势'],
  apps: ['应用', '每个应用占用了多少注意力'],
  shots: ['截图', '本地 OCR 生成的屏幕上下文'],
  digest: ['思考', '每天 22:30 写下的一份复盘'],
  audit: ['审计', '数据在哪里、被谁读过'],
  plugins: ['插件', '热加载你自己的小功能'],
  settings: ['设置', '采集、隐私与外观'],
};

/* ---------------- utils ---------------- */
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
const pad = (n) => String(n).padStart(2, '0');
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const attr = (s) => String(s ?? '').replace(/&/g, '&amp;').replace(/"/g, '&quot;');
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));

function fmtDur(sec) {
  sec = Math.max(0, Math.round(Number(sec) || 0));
  const h = Math.floor(sec / 3600), m = Math.round((sec % 3600) / 60);
  if (h && m) return `${h} 小时 ${m} 分`;
  if (h) return `${h} 小时`;
  if (m) return `${m} 分钟`;
  return `${sec} 秒`;
}
function fmtShort(sec) {
  sec = Math.max(0, Math.round(Number(sec) || 0));
  const totalMin = Math.round(sec / 60);
  const h = Math.floor(totalMin / 60), m = totalMin % 60;
  if (h) return m ? `${h}h${pad(m)}m` : `${h}h`;
  if (m || sec >= 60) return `${m}m`;
  return `${sec}s`;
}
function fmtBytes(n) {
  n = Math.max(0, Number(n) || 0);
  if (n < 1024) return `${Math.round(n)} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / 1024 / 1024).toFixed(1)} MB`;
  return `${(n / 1024 / 1024 / 1024).toFixed(1)} GB`;
}
function fmtClock(ts) {
  if (!ts) return '--:--';
  const d = new Date(ts * 1000);
  return `${pad(d.getHours())}:${pad(d.getMinutes())}`;
}
function dateStr(d) { return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`; }
function todayStr() { return dateStr(new Date()); }
function parseDate(s) { const [y, m, d] = s.split('-').map(Number); return new Date(y, m - 1, d); }
function shiftDay(s, n) { const d = parseDate(s); d.setDate(d.getDate() + n); return dateStr(d); }
const WEEK = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'];
function weekdayCn(s) { return WEEK[parseDate(s).getDay()]; }
function fmtDateCn(s) { const d = parseDate(s); return `${d.getMonth() + 1} 月 ${d.getDate()} 日 · ${weekdayCn(s)}`; }
function fmtDayShort(s) { const d = parseDate(s); return `${pad(d.getMonth() + 1)}/${pad(d.getDate())}`; }
function catColor(name) {
  const found = (S.meta && S.meta.categories || []).find((c) => c.name === name);
  return found ? found.color : (FALLBACK_COLORS[name] || '#64748B');
}
function catChip(cat) {
  return `<span class="chip"><span class="dot" style="background:${catColor(cat)}"></span>${esc(cat)}</span>`;
}
function deltaText(cur, prev, unit = '', label = '昨日') {
  if (prev == null || !isFinite(prev)) return '';
  const diff = cur - prev;
  if (Math.abs(diff) < 0.5) return `与${label}持平`;
  return `较${label} ${diff > 0 ? '+' : ''}${Math.round(diff)}${unit}`;
}

/* ---------------- api ---------------- */
async function api(path, opts = {}) {
  const init = { method: opts.method || 'GET', headers: {} };
  if (opts.body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(opts.body);
  }
  const res = await fetch(path, init);
  const text = await res.text();
  let data = {};
  if (text) {
    try { data = JSON.parse(text); } catch (e) { throw new Error(text.slice(0, 200) || '响应格式错误'); }
  }
  if (!res.ok) throw new Error(data.error || `请求失败（${res.status}）`);
  return data;
}

/* ---------------- toast / modal / tip ---------------- */
function toast(message, type = 'info', ms = 3400) {
  const box = $('#toasts');
  if (!box) return;
  const el = document.createElement('div');
  el.className = `toast ${type}`;
  el.innerHTML = esc(message).replace(/\n/g, '<br>');
  box.appendChild(el);
  setTimeout(() => {
    el.style.transition = 'opacity .3s, transform .3s';
    el.style.opacity = '0';
    el.style.transform = 'translateY(8px)';
    setTimeout(() => el.remove(), 320);
  }, ms);
}

let lastModalFocus = null;
function openModal({ title = '', sub = '', body = '', foot = '', wide = false, narrow = false }) {
  lastModalFocus = document.activeElement;
  const root = $('#modalRoot');
  root.innerHTML = `
    <div class="modal-backdrop">
      <div class="modal ${wide ? 'wide' : ''} ${narrow ? 'narrow' : ''}" role="dialog" aria-modal="true" tabindex="-1">
        <div class="modal-head">
          <div>
            <div class="modal-title">${title}</div>
            ${sub ? `<div class="modal-sub">${sub}</div>` : ''}
          </div>
          <button class="modal-close" data-close aria-label="关闭">×</button>
        </div>
        <div class="modal-body">${body}</div>
        ${foot ? `<div class="modal-foot">${foot}</div>` : ''}
      </div>
    </div>`;
  const backdrop = root.firstElementChild;
  backdrop.addEventListener('click', (e) => { if (e.target === backdrop) closeModal(); });
  $$('[data-close]', root).forEach((b) => (b.onclick = closeModal));
  const modal = $('.modal', root);
  requestAnimationFrame(() => {
    const first = modal.querySelector('input:not([type=hidden]), textarea, select, button:not(.modal-close)');
    try { (first || modal).focus({ preventScroll: true }); } catch (e) { /* 忽略 */ }
  });
  return modal;
}
function closeModal() {
  $('#modalRoot').innerHTML = '';
  if (lastModalFocus && lastModalFocus.focus) {
    try { lastModalFocus.focus({ preventScroll: true }); } catch (e) { /* 忽略 */ }
  }
  lastModalFocus = null;
}
document.addEventListener('keydown', (e) => {
  const modal = $('#modalRoot .modal');
  if (!modal) return;
  if (e.key === 'Escape') { e.preventDefault(); closeModal(); return; }
  if (e.key !== 'Tab') return;
  const items = $$('button:not([disabled]), [href], input:not([disabled]):not([type=hidden]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])', modal)
    .filter((el) => el.offsetParent !== null);
  if (!items.length) { e.preventDefault(); modal.focus(); return; }
  const first = items[0], last = items[items.length - 1];
  if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
  else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
});

const tipEl = () => $('#tip');
function showTip(html, x, y) {
  const el = tipEl();
  el.innerHTML = html;
  el.hidden = false;
  moveTip(x, y);
}
function moveTip(x, y) {
  const el = tipEl();
  const rect = el.getBoundingClientRect();
  let left = x + 14, top = y + 14;
  if (left + rect.width > window.innerWidth - 10) left = x - rect.width - 14;
  if (top + rect.height > window.innerHeight - 10) top = y - rect.height - 14;
  el.style.left = `${Math.max(8, left)}px`;
  el.style.top = `${Math.max(8, top)}px`;
}
function hideTip() { tipEl().hidden = true; }
document.addEventListener('mouseover', (e) => {
  const t = e.target.closest && e.target.closest('[data-tip]');
  if (t) showTip(t.getAttribute('data-tip'), e.clientX, e.clientY);
});
document.addEventListener('mousemove', (e) => {
  if (!tipEl().hidden) moveTip(e.clientX, e.clientY);
});
document.addEventListener('mouseout', (e) => {
  const t = e.target.closest && e.target.closest('[data-tip]');
  if (t) hideTip();
});

/* ---------------- icons ---------------- */
const I = {
  clock: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"><circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/></svg>',
  flame: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"><path d="M12 3c1 3.4 4.8 4.6 4.8 8.6A4.8 4.8 0 0 1 12 16.4a4.8 4.8 0 0 1-4.8-4.8C7.2 7.6 11 6.4 12 3Z"/><path d="M12 21c-2 0-3.4-1.2-3.4-2.8 0-1.5 1.3-2.4 3.4-4.4 2.1 2 3.4 2.9 3.4 4.4C15.4 19.8 14 21 12 21Z"/></svg>',
  switch: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"><path d="M4 8h13l-3-3M20 16H7l3 3"/></svg>',
  moon: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"><path d="M20 14.5A8.5 8.5 0 1 1 9.5 4 7 7 0 0 0 20 14.5Z"/></svg>',
  spark: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"><path d="M12 3v4M12 17v4M3 12h4M17 12h4M5.6 5.6l2.8 2.8M15.6 15.6l2.8 2.8M18.4 5.6l-2.8 2.8M8.4 15.6l-2.8 2.8"/></svg>',
};

/* ---------------- charts ---------------- */
function scoreCard(day) {
  const lowSample = (Number(day.active_sec) || 0) < 3600;
  const score = lowSample ? 0 : Math.round((day.score && day.score.total) || 0);
  const r = 86, C = 2 * Math.PI * r;
  const off = C * (1 - clamp(score, 0, 100) / 100);
  const prev = day.prev || {};
  const inProgress = day.date === todayStr() && !(day.digest && day.digest.exists);
  let compare = '<span class="dot" style="background:var(--dim)"></span>还没有昨日数据';
  if (lowSample) {
    compare = '<span class="dot" style="background:var(--dim)"></span>活跃满 1 小时后给健康分';
  } else if (inProgress) {
    compare = '<span class="dot" style="background:var(--dim)"></span>今天还在进行，分数仍会变化';
  } else if (prev.has_data) {
    const diff = score - (prev.score || 0);
    const word = diff > 0 ? `较昨日全天 +${diff} 分` : diff < 0 ? `较昨日全天 ${diff} 分` : '与昨日全天持平';
    compare = `<span class="dot" style="background:${diff >= 0 ? 'var(--mint)' : 'var(--pink)'}"></span>${word}`;
  }
  return `
  <div class="card score-card">
    <div class="card-head" style="width:100%">
      <div>
        <div class="card-title">今日健康分</div>
        <div class="card-sub">专注 · 连续 · 节律 · 平衡 · 沉浸</div>
      </div>
    </div>
    <div class="score-wrap">
      <svg viewBox="0 0 220 220">
        <defs>
          <linearGradient id="ringGrad" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0" stop-color="#6EA8FE"/>
            <stop offset=".55" stop-color="#5EE0C0"/>
            <stop offset="1" stop-color="#B79CFF"/>
          </linearGradient>
        </defs>
        <circle class="ring-track" cx="110" cy="110" r="${r}"/>
        <circle class="ring-fill" cx="110" cy="110" r="${r}" stroke="url(#ringGrad)"
                stroke-dasharray="${C.toFixed(1)}" stroke-dashoffset="${C.toFixed(1)}"
                data-offset="${off.toFixed(1)}" transform="rotate(-90 110 110)"/>
      </svg>
      <div class="score-center">
        <div class="score-value">${lowSample ? '—' : score}</div>
        <div class="score-unit">HEALTH</div>
        <div class="score-grade">${lowSample ? '样本不足' : esc(day.grade || '暂无')}</div>
      </div>
    </div>
    <div class="score-compare">${compare}</div>
    <div class="score-foot">
      <div><b>${Math.round(day.deep_minutes || 0)} 分</b><span>深度工作</span></div>
      <div><b>${Math.round(day.longest_block_min || 0)} 分</b><span>最长专注</span></div>
      <div><b>${day.switches || 0}</b><span>切换次数</span></div>
    </div>
  </div>`;
}

function kpi(icon, label, value, sub) {
  return `<div class="kpi"><div class="kpi-head">${icon}<span>${label}</span></div>
    <div class="kpi-value">${value}</div><div class="kpi-sub">${sub}</div></div>`;
}

function donutHTML(cats, totalSec) {
  const R = 68, C = 2 * Math.PI * R;
  let acc = 0;
  const segs = (cats || []).map((c) => {
    const len = Math.max(0.4, (c.share || 0) * C);
    const seg = `<circle cx="90" cy="90" r="${R}" fill="none" stroke="${c.color || catColor(c.category)}"
      stroke-width="17" stroke-dasharray="${Math.max(0.2, len - 2).toFixed(1)} ${(C - Math.max(0.2, len - 2)).toFixed(1)}"
      stroke-dashoffset="${(-acc).toFixed(1)}" transform="rotate(-90 90 90)"/>`;
    acc += len;
    return seg;
  }).join('');
  const center = `
    <div style="position:absolute;inset:0;display:grid;place-items:center;text-align:center">
      <div>
        <div style="font-size:18px;font-weight:650;font-variant-numeric:tabular-nums">${fmtShort(totalSec)}</div>
        <div style="font-size:10px;color:var(--dim);letter-spacing:2px;margin-top:3px">活跃</div>
      </div>
    </div>`;
  return `<div class="donut-wrap">
    <div style="position:relative;width:180px;height:180px;flex:none">
      <svg viewBox="0 0 180 180" style="width:180px;height:180px" role="img" aria-label="分类构成">${segs}</svg>${center}
    </div>
    <div class="cat-list">
      ${(cats || []).slice(0, 7).map((c) => `
        <div class="cat-row">
          <span class="dot" style="background:${c.color || catColor(c.category)}"></span>
          <span class="name">${esc(c.category)}</span>
          <span class="val">${fmtShort(c.secs)}</span>
          <span class="pct">${Math.round((c.share || 0) * 100)}%</span>
        </div>`).join('') || '<div class="hint">暂无分类数据</div>'}
    </div>
  </div>`;
}

function ribbonSVG(day) {
  const W = 1000, H = 150, L = 40, R = 12, T = 46, B = 54;
  const x = (min) => L + (clamp(min, 0, 1440) / 1440) * (W - L - R);
  let ticks = '';
  for (let h = 0; h <= 24; h += 3) {
    const xx = x(h * 60);
    ticks += `<line class="ribbon-grid" x1="${xx.toFixed(1)}" y1="${T - 10}" x2="${xx.toFixed(1)}" y2="${T + B + 6}"/>
      <text class="ribbon-axis" x="${xx.toFixed(1)}" y="${H - 12}" text-anchor="${h === 0 ? 'start' : h === 24 ? 'end' : 'middle'}">${h === 24 ? '24:00' : pad(h) + ':00'}</text>`;
  }
  const segs = (day.timeline || []).map((s) => {
    const x1 = x(s.start);
    const x2 = Math.max(x1 + 0.9, x(s.end));
    const tip = `${fmtClock(s.start_ts)} – ${fmtClock(s.end_ts)}　${esc(s.category)}<br><b>${esc(s.label || s.app)}</b><br><span style="color:#8e9ab1">${esc((s.title || '').slice(0, 90))}</span>`;
    return `<rect class="ribbon-seg" x="${x1.toFixed(1)}" y="${T}" width="${(x2 - x1).toFixed(1)}"
      height="${B}" rx="2" fill="${catColor(s.category)}" opacity="${s.category === '系统' ? 0.38 : 0.88}"
      data-tip="${attr(tip)}"></rect>`;
  }).join('');
  let now = '';
  if (day.now_ts) {
    const d = new Date(day.now_ts * 1000);
    const mins = d.getHours() * 60 + d.getMinutes();
    const xx = x(mins);
    now = `<line class="ribbon-now" x1="${xx.toFixed(1)}" y1="${T - 16}" x2="${xx.toFixed(1)}" y2="${T + B}"/>
      <circle class="ribbon-now-dot" cx="${xx.toFixed(1)}" cy="${T - 18}" r="3.5"/>`;
  }
  return `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="时间河流">
    <rect class="ribbon-night" x="${x(0)}" y="${T}" width="${(x(360) - x(0)).toFixed(1)}" height="${B}"/>
    <rect class="ribbon-night" x="${x(1380)}" y="${T}" width="${(x(1440) - x(1380)).toFixed(1)}" height="${B}"/>
    <rect x="${L}" y="${T}" width="${W - L - R}" height="${B}" fill="rgba(255,255,255,.02)" rx="4"/>
    ${ticks}${segs}${now}
  </svg>`;
}

function radarSVG(parts) {
  const defs = [['专注', 'focus'], ['连续', 'fragment'], ['节律', 'rhythm'], ['平衡', 'balance'], ['沉浸', 'immersion']];
  const cx = 150, cy = 124, R = 86;
  const angle = (i) => (-90 + i * 72) * Math.PI / 180;
  const pt = (i, v) => [cx + Math.cos(angle(i)) * R * (v / 100), cy + Math.sin(angle(i)) * R * (v / 100)];
  let grid = '';
  [0.25, 0.5, 0.75, 1].forEach((k) => {
    const pts = defs.map((_, i) => pt(i, 100 * k).map((n) => n.toFixed(1)).join(',')).join(' ');
    grid += `<polygon points="${pts}" fill="none" stroke="rgba(255,255,255,.07)"/>`;
  });
  const axes = defs.map((_, i) => {
    const [x, y] = pt(i, 100);
    return `<line x1="${cx}" y1="${cy}" x2="${x.toFixed(1)}" y2="${y.toFixed(1)}" stroke="rgba(255,255,255,.06)"/>`;
  }).join('');
  const poly = defs.map(([, k], i) => pt(i, parts[k] || 0).map((n) => n.toFixed(1)).join(',')).join(' ');
  const dots = defs.map(([, k], i) => {
    const [x, y] = pt(i, parts[k] || 0);
    return `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="2.6" fill="#8fb4ff"/>`;
  }).join('');
  const labels = defs.map(([label], i) => {
    const [x, y] = pt(i, 100);
    const lx = x + (x - cx) * 0.18, ly = y + (y - cy) * 0.18 + 3;
    return `<text x="${lx.toFixed(1)}" y="${ly.toFixed(1)}" fill="#8e9ab1" font-size="10" text-anchor="middle">${label}</text>`;
  }).join('');
  return `<svg viewBox="0 0 300 250" style="width:100%;max-width:380px;display:block;margin:0 auto" role="img" aria-label="五维健康雷达图">
    <defs><radialGradient id="radarFill"><stop offset="0" stop-color="rgba(122,162,255,.4)"/><stop offset="1" stop-color="rgba(94,224,192,.1)"/></radialGradient></defs>
    ${grid}${axes}<polygon points="${poly}" fill="url(#radarFill)" stroke="#7aa2ff" stroke-width="1.6"/>${dots}${labels}
  </svg>`;
}

function sparkline(values, w = 120, h = 30, color = '#6EA8FE') {
  if (!values || !values.length) return '';
  const max = Math.max(1, ...values);
  const step = w / Math.max(1, values.length - 1);
  const pts = values.map((v, i) => `${(i * step).toFixed(1)},${(h - 3 - (v / max) * (h - 8)).toFixed(1)}`).join(' ');
  return `<svg viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" style="width:100%;height:${h}px;display:block">
    <polyline points="${pts}" fill="none" stroke="${color}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" opacity=".85"/></svg>`;
}

function trendSVG(trend) {
  if (!trend || !trend.length) return '<div class="empty">暂无趋势</div>';
  const W = 1000, H = 220, L = 34, R = 16, T = 16, B = 28;
  const n = trend.length;
  const x = (i) => L + (i / Math.max(1, n - 1)) * (W - L - R);
  const y = (v) => T + (1 - v / 100) * (H - T - B);
  let guides = '';
  [25, 50, 75].forEach((v) => {
    guides += `<line x1="${L}" y1="${y(v).toFixed(1)}" x2="${W - R}" y2="${y(v).toFixed(1)}" stroke="rgba(255,255,255,.05)"/>
      <text x="${L - 8}" y="${y(v).toFixed(1)}" fill="#5e6a80" font-size="9" text-anchor="end" dominant-baseline="middle">${v}</text>`;
  });
  const pts = [];
  let dots = '';
  trend.forEach((d, i) => {
    if (d.score == null) return;
    const px = x(i), py = y(d.score);
    pts.push([px, py]);
    dots += `<circle class="trend-dot" cx="${px.toFixed(1)}" cy="${py.toFixed(1)}" r="3"
      data-tip="${d.day} · ${d.score} 分 · 活跃 ${fmtShort(d.active_sec || 0)}"/>`;
  });
  if (pts.length < 2) {
    return `<div class="empty">最近 14 天还不足两天有记录</div>`;
  }
  const line = pts.map((p, i) => `${i ? 'L' : 'M'}${p[0].toFixed(1)} ${p[1].toFixed(1)}`).join(' ');
  const area = `M${pts[0][0].toFixed(1)} ${H - B} ` + pts.map((p) => `L${p[0].toFixed(1)} ${p[1].toFixed(1)}`).join(' ')
    + ` L${pts[pts.length - 1][0].toFixed(1)} ${H - B} Z`;
  const labels = [0, Math.floor((n - 1) / 2), n - 1].map((i) =>
    `<text x="${x(i).toFixed(1)}" y="${H - 8}" fill="#5e6a80" font-size="9" text-anchor="middle">${fmtDayShort(trend[i].day)}</text>`).join('');
  return `<svg viewBox="0 0 ${W} ${H}">
    <defs>
      <linearGradient id="trendLine" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#5EE0C0"/><stop offset="1" stop-color="#7aa2ff"/></linearGradient>
      <linearGradient id="trendFill" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="rgba(122,162,255,.22)"/><stop offset="1" stop-color="rgba(122,162,255,0)"/></linearGradient>
    </defs>
    ${guides}
    <path d="${area}" fill="url(#trendFill)"/>
    <path d="${line}" fill="none" stroke="url(#trendLine)" stroke-width="2.4" stroke-linejoin="round" stroke-linecap="round"/>
    ${dots}${labels}
  </svg>`;
}

function heatLevel(sec, max) {
  if (sec <= 60) return 0;
  const r = sec / max;
  return r < 0.18 ? 1 : r < 0.38 ? 2 : r < 0.62 ? 3 : r < 0.85 ? 4 : 5;
}
function heatColor(l) {
  return ['rgba(255,255,255,.035)', 'rgba(94,224,192,.16)', 'rgba(94,224,192,.3)', 'rgba(94,224,192,.46)', 'rgba(110,168,254,.6)', 'rgba(110,168,254,.88)'][l];
}
function calendarHTML(series) {
  const max = Math.max(1, ...series.map((s) => s.secs));
  const offset = (parseDate(series[0].day).getDay() + 6) % 7;
  const head = ['一', '二', '三', '四', '五', '六', '日'].map((d) => `<span>${d}</span>`).join('');
  let cells = '';
  for (let i = 0; i < offset; i++) cells += '<div></div>';
  series.forEach((s) => {
    const lvl = heatLevel(s.secs, max);
    const d = parseDate(s.day);
    cells += `<div class="cal-cell ${s.day === todayStr() ? 'today' : ''}" style="background:${heatColor(lvl)}"
      data-tip="${s.day} · ${s.secs ? fmtDur(s.secs) : '没有记录'}"><span>${d.getDate()}</span></div>`;
  });
  return `<div class="cal-head">${head}</div><div class="cal-grid">${cells}</div>`;
}
function grid724HTML(grid, weekdays) {
  const max = Math.max(1, ...grid.flat());
  let hours = '';
  for (let h = 0; h < 24; h++) hours += `<div class="hh">${h % 3 === 0 ? h : ''}</div>`;
  const rows = grid.map((row, wd) => {
    const cells = row.map((v, h) => `<div class="h7" style="background:${heatColor(heatLevel(v * 60, max * 60))}"
      data-tip="${weekdays[wd]} ${pad(h)}:00 · 平均 ${Math.round(v)} 分钟"></div>`).join('');
    return `<div class="wd">${weekdays[wd]}</div>${cells}`;
  }).join('');
  return `<div class="grid724"><div class="wd"></div>${hours}${rows}</div>`;
}

function animateCharts(root) {
  requestAnimationFrame(() => {
    root.querySelectorAll('.ring-fill[data-offset]').forEach((c) => {
      c.style.strokeDashoffset = c.getAttribute('data-offset');
    });
    root.querySelectorAll('.bar-fill[data-w], .budget-fill[data-w]').forEach((b) => {
      b.style.width = b.getAttribute('data-w');
    });
  });
  setTimeout(() => {
    root.querySelectorAll('.bar-fill[data-w], .budget-fill[data-w]').forEach((b) => {
      if (!b.style.width || b.style.width === '0px') b.style.width = b.getAttribute('data-w');
    });
  }, 120);
}

/* ---------------- shell ---------------- */
function fillShell() {
  const meta = S.meta || {};
  $('#verText').textContent = 'v' + (meta.version || '1.4.0');
  const dataDir = $('#dataDir');
  if (dataDir) dataDir.textContent = meta.data_dir || 'data/';
  document.title = '时迹 · ScreenTrace';
  updateHeader();
  updateSubbar();
}

function updateHeader() {
  const st = S.status || {};
  const paused = !!(S.live ? S.live.paused : st.paused);
  $('#pauseBtn').textContent = paused ? '恢复记录' : '暂停记录';
  $('#pauseBtn').classList.toggle('primary', paused);
  $('#pauseBtn').classList.toggle('ghost', !paused);
  updateLiveChip();
  updateDemoBanner();
}

function updateLiveChip() {
  const chip = $('#liveChip');
  const text = $('#liveText');
  const live = S.live;
  if (!live) return;
  chip.classList.toggle('paused', !!live.paused);
  chip.classList.toggle('idle', !!live.idle && !live.paused);
  const t = live.today || {};
  let label = `记录中 · 今日 ${fmtShort(t.active_sec || 0)}`;
  if (live.paused) label = '已暂停记录';
  else if (live.demo) label = `演示模式 · 今日 ${fmtShort(t.active_sec || 0)}`;
  else if (live.idle) label = `空闲中 · 今日 ${fmtShort(t.active_sec || 0)}`;
  else if (!live.collection_ok) label = '采集未响应';
  text.textContent = label;
  const cur = live.current;
  chip.title = (cur ? `当前：${cur.label} — ${cur.title}\n` : '') +
    `健康分 ${Math.round(t.score || 0)} · 深度 ${Math.round(t.deep_minutes || 0)} 分 · 切换 ${t.switches || 0} 次`;
}

function updateDemoBanner() {
  const banner = $('#demoBanner');
  if (!banner) return;
  const demo = (S.status && S.status.demo) || (S.live && S.live.demo);
  banner.hidden = !demo;
}

function updateSubbar() {
  const bar = $('#subbar');
  const show = ['today', 'shots'].includes(S.tab);
  bar.style.display = show ? 'flex' : 'none';
  if (!show) return;
  $('#dateInput').value = S.date;
  $('#dateInput').max = todayStr();
  $('#nextDay').disabled = S.date >= todayStr();
  $('#dateLabel').textContent = S.date === todayStr() ? ''
    : S.date === shiftDay(todayStr(), -1) ? '昨天' : weekdayCn(S.date);
}

async function refreshStatus() {
  try {
    S.status = await api('/api/status');
    updateHeader();
  } catch (e) { /* keep last */ }
}

async function pollLive() {
  try {
    const prevPaused = S.live ? S.live.paused : null;
    S.live = await api('/api/live');
    S.liveBaseAt = Date.now();
    updateLiveChip();
    if (prevPaused !== null && prevPaused !== S.live.paused) await refreshStatus();
    if (S.live.demo !== (S.status && S.status.demo)) await refreshStatus();
    updateDemoBanner();
    if (S.tab === 'today' && S.date === todayStr() && Date.now() - (S.lastDayRefresh || 0) > 16000) {
      S.lastDayRefresh = Date.now();
      if (!$('#modalRoot').children.length) {
        const y = window.scrollY;
        await loadTab('today', true);
        window.scrollTo(0, y);
      }
    }
  } catch (e) {
    $('#liveChip').classList.add('idle');
    $('#liveText').textContent = '未连接';
  }
}

/* ---------------- 桌面外壳 ---------------- */
function isDesktop() { return !!window.__ST_APP__; }

function nativeCall(name, ...args) {
  return new Promise((resolve) => {
    let done = false;
    const finish = (v) => { if (!done) { done = true; resolve(v); } };
    const run = () => {
      try {
        const api = window.pywebview && window.pywebview.api;
        if (!api || typeof api[name] !== 'function') return finish(null);
        Promise.resolve(api[name](...args)).then(finish).catch(() => finish(null));
      } catch (e) { finish(null); }
    };
    if (window.pywebview && window.pywebview.api) run();
    else window.addEventListener('pywebviewready', run, { once: true });
    setTimeout(() => finish(null), 4000);
  });
}

function syncMaxState(max) { document.body.classList.toggle('maximized', !!max); }
function toggleMaximize() { nativeCall('toggle_max').then((v) => { if (v !== null) syncMaxState(v); }); }
function syncMaxFromNative() { nativeCall('is_max').then((v) => { if (v !== null) syncMaxState(v); }); }

function setRail(on) {
  document.body.classList.toggle('rail', !!on);
  try { localStorage.setItem('st.rail', on ? '1' : '0'); } catch (e) { /* 忽略 */ }
}

async function panicMode() {
  try {
    await api('/api/pause', { method: 'POST', body: { paused: true } });
    toast('记录已暂停，窗口即将收起', 'ok', 1600);
    await refreshStatus();
    setTimeout(() => nativeCall('hide_window'), 260);
  } catch (e) { toast(e.message, 'err'); }
}

function onShortcut(e) {
  if (e.defaultPrevented || e.altKey || e.metaKey) return;
  const el = e.target;
  const tag = (el && el.tagName || '').toLowerCase();
  const typing = tag === 'input' || tag === 'textarea' || tag === 'select' || (el && el.isContentEditable);
  if (e.ctrlKey && e.shiftKey && e.key.toLowerCase() === 'p') {
    e.preventDefault();
    panicMode();
    return;
  }
  if (e.ctrlKey && !e.shiftKey && /^[1-8]$/.test(e.key)) {
    e.preventDefault();
    if (!$('#modalRoot').children.length) go(TAB_ORDER[Number(e.key) - 1]);
    return;
  }
  if (e.ctrlKey && !typing) {
    const key = e.key.toLowerCase();
    if (key === 'b') {
      e.preventDefault();
      setRail(!document.body.classList.contains('rail'));
    } else if (key === 'd') {
      e.preventDefault();
      if (!$('#modalRoot').children.length) $('#digestBtn').click();
    } else if (key === 'p') {
      e.preventDefault();
      $('#pauseBtn').click();
    }
  }
}

function initShell() {
  try { if (localStorage.getItem('st.rail') === '1') document.body.classList.add('rail'); } catch (e) { /* 忽略 */ }
  const railBtn = $('#railToggle');
  if (railBtn) railBtn.onclick = () => setRail(!document.body.classList.contains('rail'));
  $$('#nav a').forEach((a) => {
    a.tabIndex = 0;
    a.setAttribute('role', 'link');
    a.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); go(a.dataset.tab); }
    });
  });
  document.addEventListener('keydown', onShortcut);
  ['dragover', 'drop'].forEach((type) => window.addEventListener(type, (e) => e.preventDefault()));
  window.__stShown = async () => {
    try {
      await pollLive();
      if (S.loaded[S.tab]) await loadTab(S.tab, true);
    } catch (e) { /* 窗口刚恢复时忽略 */ }
  };
  window.__stRefresh = window.__stShown;
  window.__stMax = syncMaxState;
}

function initDesktop() {
  if (!isDesktop()) return;
  const winMin = $('#winMin');
  const winMax = $('#winMax');
  const winClose = $('#winClose');
  const quitBtn = $('#quitBtn');
  if (winMin) winMin.onclick = () => nativeCall('minimize');
  if (winMax) winMax.onclick = toggleMaximize;
  if (winClose) winClose.onclick = () => nativeCall('close_window');
  if (quitBtn) quitBtn.onclick = () => {
    if (confirm('退出时迹？后台记录也会一起停止。')) nativeCall('quit_app');
  };

  const bar = $('#titlebar');
  if (bar) {
    bar.addEventListener('dblclick', (e) => {
      if (e.target.closest('button, a, input, select, textarea')) return;
      toggleMaximize();
    });
  }
  $$('.resize-grips [data-resize]').forEach((grip) => {
    grip.addEventListener('mousedown', (e) => {
      if (e.button !== 0) return;
      e.preventDefault();
      nativeCall('start_resize', grip.dataset.resize);
    });
  });
  if (window.pywebview && window.pywebview.api) syncMaxFromNative();
  else window.addEventListener('pywebviewready', syncMaxFromNative, { once: true });
  setTimeout(syncMaxFromNative, 1500);
}

/* ---------------- routing ---------------- */
async function go(tab, force = false) {
  if (!TAB_ORDER.includes(tab)) tab = 'today';
  const changed = S.tab !== tab;
  S.tab = tab;
  history.replaceState(null, '', '#' + tab);
  $$('#nav a').forEach((a) => a.classList.toggle('active', a.dataset.tab === tab));
  const meta = TAB_META[tab] || TAB_META.today;
  const titleEl = $('#pageTitle');
  if (titleEl) titleEl.textContent = meta[0];
  const subEl = $('#pageSub');
  if (subEl) subEl.textContent = meta[1];
  const tbPage = $('#tbPage');
  if (tbPage) tbPage.textContent = meta[0];
  document.title = '时迹 · ' + meta[0];
  updateSubbar();
  if (!force && !changed && S.loaded[tab]) return;
  await loadTab(tab, false);
}

async function loadTab(tab, silent = false) {
  if (!silent) $('#view').innerHTML = '<div class="loading">正在读取记录…</div>';
  try {
    if (tab === 'today') {
      S.day = await api(`/api/day?date=${S.date}`);
      S.widgets = await api('/api/widgets');
      renderToday();
    } else if (tab === 'rhythm') {
      const [heat, report] = await Promise.all([
        api('/api/heatmap?days=35'),
        api(`/api/report?range=${S.reportRange}`),
      ]);
      S.heat = heat;
      S.report = report;
      renderRhythm();
    } else if (tab === 'audit') {
      S.audit = await api('/api/audit');
      renderAudit();
    } else if (tab === 'apps') {
      S.apps = await api('/api/apps?days=14');
      renderApps();
    } else if (tab === 'shots') {
      await loadShots();
      renderShots();
    } else if (tab === 'digest') {
      await loadDigests();
    } else if (tab === 'plugins') {
      await loadPlugins();
    } else if (tab === 'settings') {
      await loadSettings();
    }
    S.loaded[tab] = true;
  } catch (e) {
    $('#view').innerHTML = `<div class="card"><div class="empty"><b>加载失败</b>${esc(e.message)}
      <br><button class="btn" data-retry>重试</button></div></div>`;
    const btn = $('#view [data-retry]');
    if (btn) btn.onclick = () => go(tab, true);
  }
}

function emptyState(title, sub, buttons = '') {
  return `<div class="card"><div class="empty"><b>${esc(title)}</b>${sub || ''}${buttons}</div></div>`;
}

/* ---------------- events ---------------- */
function bindEvents() {
  $('#nav').addEventListener('click', (e) => {
    const a = e.target.closest('a[data-tab]');
    if (a) go(a.dataset.tab);
  });
  window.addEventListener('hashchange', () => {
    const tab = (location.hash || '#today').slice(1);
    if (tab !== S.tab) go(tab, true);
  });
  $('#liveChip').onclick = () => go('today');
  $('#pauseBtn').onclick = async () => {
    const paused = !(S.live ? S.live.paused : S.status && S.status.paused);
    try {
      await api('/api/pause', { method: 'POST', body: { paused } });
      toast(paused ? '已暂停记录' : '已恢复记录', 'ok');
      await refreshStatus();
      await pollLive();
      if (S.tab === 'today') await loadTab('today', true);
    } catch (e) { toast(e.message, 'err'); }
  };
  $('#digestBtn').onclick = async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    btn.classList.add('loading');
    try {
      const r = await api('/api/digest/generate', {
        method: 'POST', body: { date: todayStr(), trigger: 'manual', notify: true },
      });
      if (r.ok) {
        toast('今日思考已生成', 'ok');
        S.loaded.digest = false;
        S.digestDay = todayStr();
        await go('digest', true);
      } else {
        toast(r.reason || r.error || '数据还太少', 'err');
      }
    } catch (err) { toast(err.message, 'err'); }
    finally { btn.disabled = false; btn.classList.remove('loading'); }
  };
  $('#prevDay').onclick = () => {
    S.date = shiftDay(S.date, -1);
    S.loaded.today = S.loaded.apps = S.loaded.shots = false;
    updateSubbar();
    loadTab(S.tab, false);
  };
  $('#nextDay').onclick = () => {
    if (S.date >= todayStr()) return;
    S.date = shiftDay(S.date, 1);
    S.loaded.today = S.loaded.apps = S.loaded.shots = false;
    updateSubbar();
    loadTab(S.tab, false);
  };
  $('#todayBtn').onclick = () => {
    S.date = todayStr();
    S.loaded.today = S.loaded.apps = S.loaded.shots = false;
    updateSubbar();
    loadTab(S.tab, false);
  };
  $('#dateInput').onchange = (e) => {
    let v = e.target.value;
    if (!v) return;
    if (v > todayStr()) v = todayStr();
    S.date = v;
    S.loaded.today = S.loaded.apps = S.loaded.shots = false;
    updateSubbar();
    loadTab(S.tab, false);
  };
  $('#clearDemoBtn').onclick = async () => {
    if (!confirm('清除演示数据？真实记录不会被删除。')) return;
    try {
      const r = await api('/api/demo/clear', { method: 'POST' });
      toast(`已清除演示数据（${r.sessions || 0} 段记录）`, 'ok');
      await refreshStatus();
      Object.keys(S.loaded).forEach((k) => (S.loaded[k] = false));
      await go(S.tab, true);
    } catch (e) { toast(e.message, 'err'); }
  };
  $('#view').addEventListener('click', (e) => {
    const goEl = e.target.closest('[data-go]');
    if (goEl) { go(goEl.dataset.go); return; }
    const appEl = e.target.closest('[data-app]');
    if (appEl) { openApp(appEl.dataset.app); return; }
    const shotEl = e.target.closest('[data-shot-id]');
    if (shotEl) { openShot(Number(shotEl.dataset.shotId)); return; }
    const genEl = e.target.closest('[data-generate]');
    if (genEl) { generateFor(genEl.dataset.generate, true, genEl); }
  });
}

async function generateFor(day, notify, btn) {
  if (btn) { btn.disabled = true; btn.classList.add('loading'); }
  try {
    const r = await api('/api/digest/generate', { method: 'POST', body: { date: day, trigger: 'manual', notify } });
    if (r.ok) {
      toast('复盘已生成', 'ok');
      S.loaded.digest = false;
      if (S.tab === 'digest') await loadDigests(day);
      else S.digests = null;
    } else {
      toast(r.reason || r.error || '生成失败', 'err');
    }
  } catch (e) { toast(e.message, 'err'); }
  finally { if (btn) { btn.disabled = false; btn.classList.remove('loading'); } }
}

/* ---------------- view: today ---------------- */
function renderToday() {
  const day = S.day;
  const view = $('#view');
  if (!day) return;
  updateSubbar();

  if (!day.has_data) {
    view.innerHTML = `<div class="view">
      <div class="grid grid-2">
        ${emptyState('这一天还没有留下痕迹',
          '时迹每秒钟读取一次前台窗口与空闲状态，只在后台静静记录。<br>你现在可以检查采集是否开启，或者去看看插件能力。',
          `<div style="margin-top:16px;display:flex;gap:8px;justify-content:center;flex-wrap:wrap">
             <button class="btn primary" data-go="settings">检查采集设置</button>
             <button class="btn" data-go="plugins">看看插件</button>
           </div>`)}
        <div class="quote-card">
          <div class="quote-text">屏幕之外的时间，也属于你。<br>等下一次亮起，我会替你记住。</div>
          <div class="quote-meta">时迹 · ${esc(day.date)}</div>
        </div>
      </div>
      ${renderWidgetsSection()}
    </div>`;
    animateCharts(view);
    mountWidgets();
    return;
  }

  const d = day;
  const prev = d.prev || {};
  const kpis = `
    <div class="kpis">
      ${kpi(I.clock, '活跃时长', fmtDur(d.active_sec),
        prev.has_data_same_time
          ? deltaText(d.active_sec / 60, prev.active_sec_same_time / 60, ' 分钟', '昨日同时段')
          : `共 ${d.session_count} 段记录`)}
      ${kpi(I.flame, '深度工作', `${Math.round(d.deep_minutes)} 分`,
        `${d.deep_blocks.length} 个深度块 · 最长 ${Math.round(d.longest_block_min)} 分`)}
      ${kpi(I.switch, '上下文切换', `${d.switches} 次`,
        `每小时 ${d.switches_per_hour} 次 · 切换税约 ${Math.round(d.switch_tax_min)} 分`)}
      ${kpi(I.moon, '深夜使用', `${Math.round(d.late_minutes)} 分`,
        d.late_minutes >= 10 ? '23:00 后仍在屏幕前' : '收尾分寸不错')}
    </div>`;

  const quote = `
    <div class="quote-card">
      <div class="quote-label">今日一句话</div>
      <div class="quote-text">${esc(d.one_liner || '今天还没有留下痕迹。')}</div>
      <div class="quote-meta">${esc(fmtDateCn(d.date))}${d.demo ? ' · 演示数据' : ''}</div>
    </div>`;

  const legend = (d.cats || []).map((c) => `
    <div class="item"><span class="dot" style="background:${c.color || catColor(c.category)}"></span>
      ${esc(c.category)}<b>${fmtShort(c.secs)}</b></div>`).join('');

  const appRows = (d.apps || []).slice(0, 8).map((a, i) => {
    const maxSecs = Math.max(1, (d.apps[0] || {}).secs || 1);
    const color = catColor(a.category);
    return `<div class="app-row" data-app="${attr(a.app)}" style="cursor:pointer">
      <span class="app-rank">${pad(i + 1)}</span>
      <span class="app-name"><span class="dot" style="background:${color}"></span><b title="${attr(a.label)}">${esc(a.label)}</b></span>
      <span class="bar-track"><span class="bar-fill" data-w="${Math.max(2, (a.secs / maxSecs) * 100).toFixed(1)}%"
        style="width:0;background:linear-gradient(90deg,${color},${color}66)"></span></span>
      <span class="app-time">${fmtShort(a.secs)}</span>
    </div>`;
  }).join('');

  const blocks = [...(d.focus_blocks || [])].sort((a, b) => b.minutes - a.minutes).slice(0, 4);
  const blockRows = blocks.map((b) => `
    <div class="block-item ${b.deep ? 'deep' : ''}">
      <span class="time">${fmtClock(b.start_ts)}–${fmtClock(b.end_ts)}</span>
      <span class="apps">${esc((b.apps || []).slice(0, 2).join(' / '))}</span>
      ${b.deep ? '<span class="badge good">深度</span>' : ''}
      <b>${Math.round(b.minutes)} 分</b>
    </div>`).join('') || '<div class="hint">没有检测到 ≥3 分钟的连续专注块。</div>';

  const budgetRows = (d.budgets || []).map((b) => {
    const over = b.over;
    return `<div class="budget-row ${over ? 'over' : ''}">
      <div class="head"><b>${esc(b.category)}</b>
        <span>${Math.round(b.used_min)} / ${Math.round(b.budget_min)} 分${over ? ` · 超出 ${Math.round(b.used_min - b.budget_min)}` : ''}</span></div>
      <div class="budget-track"><div class="budget-fill" data-w="${Math.min(100, Math.round(b.ratio * 100))}%"
        style="width:0;background:${over ? 'linear-gradient(90deg,#ff6b7d,#ff9d6b)' : b.color}"></div></div>
    </div>`;
  }).join('') || '<div class="hint">还没有设置分类预算。<br>给「娱乐」或「游戏」设一个上限，我会在你接近它时轻声提醒。</div>';

  const shotStrip = (d.shots && d.shots.recent || []).slice(0, 5).map((s) => `
    <div class="shot-card" data-shot-id="${s.id}" title="${attr(s.title || '')}">
      <img src="/api/shot/image?id=${s.id}&thumb=1" alt="" loading="lazy">
      ${s.demo ? '<span class="demo-tag">演示</span>' : ''}
      <span class="cat-tag" style="color:${catColor(s.category)}">${esc(s.category)}</span>
      <div class="meta"><span class="name">${esc(s.label)}</span><span>${fmtClock(s.ts)}</span></div>
    </div>`).join('');

  view.innerHTML = `<div class="view">
    <div class="hero">
      ${scoreCard(d)}
      <div class="hero-right">
        ${kpis}
        ${quote}
      </div>
    </div>

    <div class="card ribbon-card">
      <div class="card-head">
        <div>
          <div class="card-title">时间河流</div>
          <div class="card-sub">${esc(fmtDateCn(d.date))}${d.first_ts ? ` · ${fmtClock(d.first_ts)} – ${fmtClock(d.last_ts)}` : ''}</div>
        </div>
        <div class="spacer"></div>
        <span class="badge">${d.timeline.length} 段上下文</span>
      </div>
      <div class="ribbon-wrap">${ribbonSVG(d)}</div>
      <div class="legend">${legend}</div>
    </div>

    <div class="grid grid-2">
      <div class="card">
        <div class="card-head"><div><div class="card-title">分类构成</div><div class="card-sub">每一分钟都去了它该去的地方</div></div></div>
        ${donutHTML(d.cats, d.active_sec)}
      </div>
      <div class="card">
        <div class="card-head">
          <div><div class="card-title">应用排行</div><div class="card-sub">点击任意应用查看它的节律与截图</div></div>
          <div class="spacer"></div>
          <button class="btn tiny ghost" data-go="apps">全部应用</button>
        </div>
        <div class="app-rows">${appRows || '<div class="hint">暂无应用记录</div>'}</div>
      </div>
    </div>

    <div class="grid grid-2">
      <div class="card">
        <div class="card-head"><div><div class="card-title">专注块与切换税</div><div class="card-sub">系统自动识别连续专注块，并把切换折算成注意力成本</div></div></div>
        <div class="focus-stats">
          <div class="focus-stat"><b>${Math.round(d.deep_minutes)} 分</b><span>深度工作合计</span></div>
          <div class="focus-stat"><b>${Math.round(d.longest_block_min)} 分</b><span>最长一次专注</span></div>
          <div class="focus-stat"><b>${d.switches} 次</b><span>应用切换</span></div>
          <div class="focus-stat"><b>${Math.round(d.switch_tax_min)} 分</b><span>估算切换税</span></div>
        </div>
        <div class="block-list">${blockRows}</div>
      </div>
      <div class="card">
        <div class="card-head">
          <div><div class="card-title">屏幕预算</div><div class="card-sub">不是禁令，是提前说好的边界</div></div>
          <div class="spacer"></div>
          <button class="btn tiny ghost" data-go="settings">设置预算</button>
        </div>
        <div class="budget-rows">${budgetRows}</div>
      </div>
    </div>

    <details class="more-block">
      <summary><span>更多洞察</span><span class="hint">五维健康 · 屏幕上下文</span></summary>
      <div class="grid grid-2" style="margin-top:12px">
        <div class="card">
          <div class="card-head"><div><div class="card-title">五维健康</div><div class="card-sub">专注 / 连续 / 节律 / 平衡 / 沉浸</div></div></div>
          ${radarSVG(d.score.parts || {})}
        </div>
        <div class="card">
          <div class="card-head">
            <div><div class="card-title">屏幕里的上下文</div><div class="card-sub">本地截图 + OCR 提炼出的今天</div></div>
            <div class="spacer"></div>
            <button class="btn tiny ghost" data-go="shots">查看全部</button>
          </div>
          ${shotStrip ? `<div class="shots-strip ${S.privacyBlur ? 'blurred' : ''}">${shotStrip}</div>
            <div class="hint" style="margin-top:12px">今日 ${d.shots.count} 张截图${d.shots.keywords.length ? ` · 高频词：${esc(d.shots.keywords.slice(0, 6).join('、'))}` : ''}</div>`
          : `<div class="empty" style="padding:26px 10px">还没有截图。<br>截图只在本地分析，7 天自动清理，可随时暂停。</div>`}
        </div>
      </div>
    </details>

    ${renderWidgetsSection()}
  </div>`;

  animateCharts(view);
  mountWidgets();
}

const WIDGET_PREFS_KEY = 'st.widgetPrefs.v1';

function widgetPrefs() {
  let raw = {};
  try { raw = JSON.parse(localStorage.getItem(WIDGET_PREFS_KEY) || '{}') || {}; } catch (e) { raw = {}; }
  return {
    order: Array.isArray(raw.order) ? raw.order : [],
    hidden: Array.isArray(raw.hidden) ? raw.hidden : [],
    span: raw.span && typeof raw.span === 'object' ? raw.span : {},
  };
}
function saveWidgetPrefs(p) {
  try { localStorage.setItem(WIDGET_PREFS_KEY, JSON.stringify(p)); } catch (e) { /* 忽略 */ }
}
function orderedWidgets() {
  const list = (S.widgets && S.widgets.widgets) || [];
  const p = widgetPrefs();
  const rank = (id) => { const i = p.order.indexOf(id); return i < 0 ? 999 : i; };
  return list.map((w, i) => ({ w, i }))
    .sort((a, b) => rank(a.w.plugin) - rank(b.w.plugin) || a.i - b.i)
    .map((x) => x.w);
}
function widgetSpan(id) { return widgetPrefs().span[id] === 2 ? 2 : 1; }
function moveWidget(id, delta) {
  const p = widgetPrefs();
  const ids = orderedWidgets().filter((w) => !p.hidden.includes(w.plugin)).map((w) => w.plugin);
  const i = ids.indexOf(id), j = i + delta;
  if (i < 0 || j < 0 || j >= ids.length) return;
  [ids[i], ids[j]] = [ids[j], ids[i]];
  p.order = ids.concat(p.order.filter((x) => !ids.includes(x)));
  saveWidgetPrefs(p);
}
function hideWidget(id) {
  const p = widgetPrefs();
  if (!p.hidden.includes(id)) p.hidden.push(id);
  saveWidgetPrefs(p);
}
function showAllWidgets() {
  const p = widgetPrefs();
  p.hidden = [];
  saveWidgetPrefs(p);
}
function toggleWidgetSpan(id) {
  const p = widgetPrefs();
  p.span[id] = widgetSpan(id) === 2 ? 1 : 2;
  saveWidgetPrefs(p);
}

function renderWidgetsSection() {
  const all = orderedWidgets();
  if (!all.length) return '';
  const p = widgetPrefs();
  const visible = all.filter((w) => !p.hidden.includes(w.plugin));
  const hiddenCount = all.length - visible.length;
  const shown = S.widgetsExpanded ? visible : visible.slice(0, 6);
  const folded = visible.length - shown.length;
  return `<div class="section-title">插件组件 · 由你定义</div>
    ${shown.length ? `<div class="grid grid-2">
      ${shown.map((x, i) => `<div class="card widget-card ${widgetSpan(x.plugin) === 2 ? 'span-2' : ''}" data-widget-card="${attr(x.plugin)}">
        <div class="card-head">
          <div><div class="card-title">${esc(x.title)}</div><div class="card-sub">插件 · ${esc(x.plugin)}</div></div>
          <div class="spacer"></div>
          <div class="widget-tools">
            <button class="btn tiny ghost" data-widget-up="${attr(x.plugin)}" title="上移" aria-label="上移" ${i === 0 ? 'disabled' : ''}>↑</button>
            <button class="btn tiny ghost" data-widget-down="${attr(x.plugin)}" title="下移" aria-label="下移" ${i === shown.length - 1 ? 'disabled' : ''}>↓</button>
            <button class="btn tiny ghost" data-widget-span="${attr(x.plugin)}" title="切换宽窄" aria-label="切换宽窄">${widgetSpan(x.plugin) === 2 ? '窄' : '宽'}</button>
            <button class="btn tiny ghost" data-widget-hide="${attr(x.plugin)}" title="隐藏这个组件" aria-label="隐藏">隐藏</button>
          </div>
        </div>
        <div class="widget-body" data-widget-body="${attr(x.plugin)}">${x.html || ''}</div>
      </div>`).join('')}
    </div>` : ''}
    ${folded ? `<div class="widget-restore">还有 ${folded} 个组件
      <button class="btn tiny ghost" data-widget-expand>展开全部</button></div>` : ''}
    ${S.widgetsExpanded && visible.length > 6 ? `<div class="widget-restore">
      <button class="btn tiny ghost" data-widget-collapse>收起</button></div>` : ''}
    ${hiddenCount ? `<div class="widget-restore">已隐藏 ${hiddenCount} 个组件
      <button class="btn tiny ghost" data-widget-restore>全部恢复</button></div>` : ''}`;
}

function bindWidgetTools() {
  $$('[data-widget-up]').forEach((el) => { el.onclick = () => { moveWidget(el.dataset.widgetUp, -1); renderToday(); }; });
  $$('[data-widget-down]').forEach((el) => { el.onclick = () => { moveWidget(el.dataset.widgetDown, 1); renderToday(); }; });
  $$('[data-widget-hide]').forEach((el) => { el.onclick = () => { hideWidget(el.dataset.widgetHide); renderToday(); }; });
  $$('[data-widget-span]').forEach((el) => { el.onclick = () => { toggleWidgetSpan(el.dataset.widgetSpan); renderToday(); }; });
  const restore = $('[data-widget-restore]');
  if (restore) restore.onclick = () => { showAllWidgets(); renderToday(); };
  const expand = $('[data-widget-expand]');
  if (expand) expand.onclick = () => { S.widgetsExpanded = true; renderToday(); };
  const collapse = $('[data-widget-collapse]');
  if (collapse) collapse.onclick = () => { S.widgetsExpanded = false; renderToday(); };
}

function mountWidgets() {
  bindWidgetTools();
  const widgets = (S.widgets && S.widgets.widgets) || [];
  widgets.forEach((w) => {
    if (!w.js) return;
    const body = $(`[data-widget-body="${w.plugin}"]`);
    if (!body) return;
    try {
      new Function('container', 'api', w.js)(body, api);
    } catch (e) {
      body.insertAdjacentHTML('beforeend', `<div class="hint" style="color:#ff9aa6">脚本错误：${esc(e.message)}</div>`);
    }
  });
}

/* ---------------- view: rhythm / report ---------------- */
function reportDelta(value, unit, good) {
  const diff = Number(value) || 0;
  if (Math.abs(diff) < 0.05) return '<span style="color:#8b96ad">持平</span>';
  const up = diff > 0;
  const color = good === 'neutral' ? '#8b96ad' : (up === (good === 'up') ? '#5EE0C0' : '#FF7FA3');
  const abs = Math.abs(diff);
  let amount;
  if (unit === ' 分') amount = `${abs.toFixed(1).replace(/\.0$/, '')} 分`;
  else if (unit === 'pp') amount = `${abs.toFixed(1)}pp`;
  else amount = fmtShort(abs);
  return `<span style="color:${color}">${up ? '↑' : '↓'} ${amount}</span>`;
}

function reportCardHTML() {
  const r = S.report;
  if (!r) return '';
  const cur = r.current || {}, prev = r.previous || {}, d = r.delta || {};
  const hasPrev = !!r.has_previous;
  const drivers = r.drivers || [];
  const suggestions = r.suggestions || [];
  if (!r.has_data) {
    return `<div class="card" style="margin-bottom:16px">
      <div class="card-head"><div><div class="card-title">周 / 月归因</div>
        <div class="card-sub">最近 ${r.days} 天 · ${r.start} 至 ${r.end}</div></div>
        <div class="spacer"></div>${reportRangeButtons()}</div>
      <div class="empty" style="padding:18px 0">${esc(r.headline)}</div>
    </div>`;
  }
  const deltaCell = (label, value, unit, delta, good) => `
    <div class="insight-tile" style="min-width:0">
      <span>${label}</span>
      <b style="font-size:18px">${value}</b>
      <div style="font-size:11px;margin-top:3px">${hasPrev ? reportDelta(delta, unit, good) : '<span style="color:#8b96ad">暂无上期</span>'}</div>
    </div>`;
  const driverRows = drivers.slice(0, 3).map((x) => {
    const diff = Number(x.delta) || 0;
    const color = x.good === 'neutral' ? '#8b96ad' : ((diff >= 0) === (x.good === 'up') ? '#5EE0C0' : '#FF7FA3');
    return `<div style="display:flex;gap:9px;align-items:flex-start;padding:7px 0;border-top:1px solid rgba(255,255,255,.06)">
      <span style="color:${color};font-size:13px;line-height:1.4">${diff >= 0 ? '↑' : '↓'}</span>
      <div style="font-size:12px;line-height:1.65"><b>${esc(x.label)}</b>
        <span style="color:#8b96ad">${esc(x.text)}</span></div>
    </div>`;
  }).join('');
  const daily = (cur.daily || []).map((x) => x.active_sec);
  const suggestHTML = suggestions.map((s) => `<div style="font-size:12px;line-height:1.7;color:#aeb9cc">· ${esc(s)}</div>`).join('');
  return `<div class="card" style="margin-bottom:16px">
    <div class="card-head">
      <div><div class="card-title">周 / 月归因</div>
        <div class="card-sub">${r.start} 至 ${r.end}${hasPrev ? ` · 对比 ${r.previous_start} 至 ${r.previous_end}` : ' · 首个周期，暂无对比'}</div></div>
      <div class="spacer"></div>${reportRangeButtons()}
    </div>
    <div class="grid grid-4" style="gap:10px">
      ${deltaCell('活跃', fmtDur(cur.active_sec), '', d.active_sec, 'neutral')}
      ${deltaCell('深度工作', `${Math.round(cur.deep_minutes)} 分`, ' 分', d.deep_minutes, 'up')}
      ${deltaCell('切换税', `${Math.round(cur.switch_tax_min)} 分`, ' 分', d.switch_tax_min, 'down')}
      ${deltaCell('健康分', Number(cur.score || 0).toFixed(1), ' 分', d.score, 'up')}
    </div>
    <div style="display:grid;grid-template-columns:1.35fr .9fr;gap:18px;margin-top:14px">
      <div>
        <div style="font-size:12px;line-height:1.7;color:#c6cede">${esc(r.headline)}</div>
        ${driverRows}
      </div>
      <div>
        ${daily.length ? `<div style="font-size:10px;color:#8b96ad;margin-bottom:4px">每日活跃</div>${sparkline(daily, 360, 46, '#6EA8FE')}` : ''}
        <div class="hint" style="margin-top:10px">${suggestHTML}</div>
      </div>
    </div>
  </div>`;
}

function reportRangeButtons() {
  return `<div style="display:flex;gap:5px">
    <button class="btn tiny ${S.reportRange === 'week' ? 'primary' : ''}" data-report-range="week">近 7 天</button>
    <button class="btn tiny ${S.reportRange === 'month' ? 'primary' : ''}" data-report-range="month">近 30 天</button>
  </div>`;
}

async function setReportRange(range) {
  if (S.reportRange === range) return;
  S.reportRange = range;
  try {
    S.report = await api(`/api/report?range=${range}`);
    renderRhythm();
  } catch (e) { toast(e.message, 'err'); }
}

function renderRhythm() {
  const h = S.heat;
  if (!h) return;
  const ins = h.insights || {};
  const best = ins.best_day || { day: todayStr(), secs: 0 };
  const hourEnd = ins.best_hour === 23 ? 24 : (ins.best_hour || 0) + 1;
  const scale = [0, 1, 2, 3, 4, 5].map((l) => `<span class="sq" style="background:${heatColor(l)}"></span>`).join('');
  const hourly = h.hourly || [];
  const hmax = Math.max(1, ...hourly);
  const hourBars = hourly.map((v, hh) => `
    <div class="hour-col" title="${pad(hh)}:00 · 平均 ${Math.round(v)} 分">
      <div class="hour-slot"><div class="hour-bar" style="height:${Math.max(2, (v / hmax) * 100)}%"></div></div>
      <span class="hour-label">${hh % 3 === 0 ? pad(hh) : ''}</span>
    </div>`).join('');
  const view = $('#view');
  view.innerHTML = `<div class="view">
    ${reportCardHTML()}
    <div class="grid grid-2">
      <div class="card">
        <div class="card-head">
          <div><div class="card-title">35 天热力</div>
            <div class="card-sub">每日活跃时长 · 近 35 天累计 ${fmtDur(ins.total_secs || 0)}</div></div>
        </div>
        ${calendarHTML(h.series || [])}
        <div class="cal-scale"><span>少</span>${scale}<span>多</span><span style="margin-left:auto">周一开头 · 每列一周</span></div>
      </div>
      <div class="card">
        <div class="card-head">
          <div><div class="card-title">节律罗盘</div>
            <div class="card-sub">近 28 天 · 星期 × 小时的平均活跃分钟</div></div>
        </div>
        <div style="overflow-x:auto">${grid724HTML(h.grid || [], h.weekdays || [])}</div>
        <div class="hint" style="margin-top:12px">一行是一周中的一天，一列是一个小时。颜色越亮，说明那个时段你越常在线。</div>
      </div>
    </div>

    <div class="grid grid-2">
      <div class="card">
        <div class="card-head"><div><div class="card-title">健康分趋势</div><div class="card-sub">近 14 天 · 悬停查看数值</div></div></div>
        <div class="trend-wrap">${trendSVG(h.trend || [])}</div>
      </div>
      <div class="card">
        <div class="card-head"><div><div class="card-title">这一段的节律</div><div class="card-sub">从记录里自动挑出来的事实</div></div></div>
        <div class="insight-tiles">
          <div class="insight-tile"><span>最佳的一天</span><b>${fmtDayShort(best.day)} · ${fmtShort(best.secs)}</b></div>
          <div class="insight-tile"><span>最活跃时段</span><b>${pad(ins.best_hour || 0)}:00 – ${pad(hourEnd)}:00</b></div>
          <div class="insight-tile"><span>活跃日均</span><b>${fmtShort(ins.avg_secs || 0)}</b></div>
          <div class="insight-tile"><span>深夜日数</span><b>${ins.late_days || 0} 天</b></div>
        </div>
        <div class="hint" style="margin-top:14px">深夜日数按 23 点后累计超过 20 分钟统计。白天的节律，比夜里的补救更值得守住。</div>
      </div>
    </div>

    <div class="card">
      <div class="card-head"><div><div class="card-title">24 小时分布</div><div class="card-sub">近 28 天 · 每个时段平均在线分钟</div></div></div>
      <div class="hour-chart">${hourBars}</div>
    </div>
  </div>`;
  animateCharts(view);
  view.querySelectorAll('[data-report-range]').forEach((btn) => {
    btn.onclick = () => setReportRange(btn.dataset.reportRange);
  });
}

/* ---------------- view: apps ---------------- */
function renderApps() {
  const data = S.apps;
  if (!data) return;
  const q = (S.appSearch || '').trim().toLowerCase();
  const list = (data.app_list || []).filter((a) =>
    !q || a.label.toLowerCase().includes(q) || a.app.toLowerCase().includes(q));
  const view = $('#view');
  if (!(data.app_list || []).length) {
    view.innerHTML = emptyState('还没有应用记录', '让时迹在身边待一会儿，这里会长出你的应用地图。');
    return;
  }
  view.innerHTML = `<div class="view">
    <div class="card" style="display:flex;align-items:center;gap:14px;flex-wrap:wrap">
      <div><div class="card-title">应用节律</div>
        <div class="card-sub">近 ${data.days} 天累计 ${fmtDur(data.total_secs)} · 点击任意应用查看详情</div></div>
      <div style="flex:1"></div>
      <input class="search" id="appSearch" placeholder="搜索应用…" value="${attr(S.appSearch)}">
    </div>
    <div class="apps-grid">
      ${list.map((a) => `<div class="app-card" data-app="${attr(a.app)}">
        <div class="app-card-head"><span class="dot" style="background:${catColor(a.category)}"></span>
          <b>${esc(a.label)}</b>${catChip(a.category)}</div>
        <div class="total">${fmtShort(a.secs)}</div>
        <div class="sub">近 ${data.days} 天 · ${a.sessions} 段 · 日均 ${fmtShort(a.secs / data.days)}</div>
        ${sparkline(a.spark, 180, 36, catColor(a.category))}
      </div>`).join('') || '<div class="hint">没有匹配的应用</div>'}
    </div>
  </div>`;
  const input = $('#appSearch');
  if (input) {
    input.addEventListener('input', (e) => {
      S.appSearch = e.target.value;
      renderApps();
    });
    input.focus();
    input.setSelectionRange(input.value.length, input.value.length);
  }
}

async function openApp(name) {
  const modal = openModal({
    title: esc(name), sub: '应用详情 · 近 30 天',
    body: '<div class="loading">正在整理这个应用的记录…</div>', wide: true,
  });
  const body = modal.querySelector('.modal-body');
  try {
    const d = await api(`/api/app?name=${encodeURIComponent(name)}&days=30`);
    if (!d.has_data) { body.innerHTML = '<div class="empty">这个应用没有更多记录。</div>'; return; }
    const maxHour = Math.max(1, ...d.hourly);
    const hours = d.hourly.map((v, h) => `
      <div title="${pad(h)}:00 · ${Math.round(v / 60)} 分" style="flex:1;height:60px;display:flex;flex-direction:column;justify-content:flex-end">
        <div style="height:${Math.max(2, (v / maxHour) * 100)}%;background:linear-gradient(180deg,${catColor(d.category)},${catColor(d.category)}44);border-radius:3px 3px 0 0"></div>
      </div>`).join('');
    const titles = (d.top_titles || []).map((t) => `
      <div class="block-item" style="justify-content:space-between">
        <span style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(t.title)}</span>
        <b>${fmtShort(t.secs)}</b>
      </div>`).join('') || '<div class="hint">没有可用的窗口标题。</div>';
    const shots = (d.shots || []).slice(0, 6).map((s) => `
      <div class="shot-card" data-shot-id="${s.id}"><img src="/api/shot/image?id=${s.id}&thumb=1" loading="lazy" alt=""></div>`).join('');
    body.innerHTML = `
      <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:16px">
        ${catChip(d.category)}
        <span class="chip">近 ${d.days} 天 · ${fmtDur(d.total_secs)}</span>
        <span class="chip">首次 ${fmtClock(d.first_ts)} · 最近 ${fmtClock(d.last_ts)}</span>
      </div>
      <div class="grid grid-2" style="gap:14px">
        <div class="card flat"><div class="card-title" style="margin-bottom:10px">30 天每日时长</div>
          ${sparkline(d.per_day, 320, 54, catColor(d.category))}
          <div class="hint" style="margin-top:6px">${d.day_list[0]} – ${d.day_list[d.day_list.length - 1]}</div></div>
        <div class="card flat"><div class="card-title" style="margin-bottom:10px">时段偏好</div>
          <div style="display:flex;gap:2px;align-items:flex-end;height:60px">${hours}</div>
          <div class="hint" style="margin-top:6px">00:00 – 23:00</div></div>
      </div>
      <div class="section-title">最常出现的窗口</div>
      <div class="block-list">${titles}</div>
      ${shots ? `<div class="section-title">这个应用的截图</div>
        <div class="shots-grid" style="grid-template-columns:repeat(3,1fr)">${shots}</div>` : ''}`;
    body.addEventListener('click', (e) => {
      const s = e.target.closest('[data-shot-id]');
      if (s) { closeModal(); openShot(Number(s.dataset.shotId)); }
    });
  } catch (e) {
    body.innerHTML = `<div class="empty">${esc(e.message)}</div>`;
  }
}

/* ---------------- view: shots ---------------- */
async function loadShots() {
  const qs = S.shotsFilter ? `&category=${encodeURIComponent(S.shotsFilter)}` : '';
  S.shots = await api(`/api/shots?date=${S.date}${qs}`);
}

function renderShots() {
  const data = S.shots;
  if (!data) return;
  const counts = {};
  (data.items || []).forEach((s) => (counts[s.category] = (counts[s.category] || 0) + 1));
  const filters = `<div style="display:flex;gap:6px;flex-wrap:wrap">
    <span class="chip clickable ${S.shotsFilter ? '' : 'active'}" data-filter="">全部 ${data.count}</span>
    ${Object.entries(counts).map(([cat, n]) => `
      <span class="chip clickable ${S.shotsFilter === cat ? 'active' : ''}" data-filter="${attr(cat)}">
        <span class="dot" style="background:${catColor(cat)}"></span>${esc(cat)} ${n}</span>`).join('')}
  </div>`;
  const interval = Math.round(((S.status && S.status.screenshots && S.status.screenshots.interval) || 300) / 60);
  const view = $('#view');
  view.innerHTML = `<div class="view">
    <div class="card" style="display:flex;align-items:center;gap:12px;flex-wrap:wrap">
      <div><div class="card-title">屏幕上下文</div>
        <div class="card-sub">${esc(fmtDateCn(S.date))} · 共 ${data.count} 张 · 本地 OCR 分析 · ${S.status?.screenshots?.retention_days || 7} 天自动清理</div></div>
      <div style="flex:1"></div>
      <div class="chip clickable ${S.privacyBlur ? 'active' : ''}" id="blurToggle">${S.privacyBlur ? '已遮蔽（悬停显示）' : '隐私遮蔽'}</div>
      <button class="btn tiny ghost" id="captureNow">立即截一张</button>
      <button class="btn tiny danger" id="clearShots">清空当天</button>
    </div>
    <div class="card" style="padding:14px 18px">${filters}</div>
    ${data.items.length ? `<div class="shots-grid ${S.privacyBlur ? 'blurred' : ''}">
      ${data.items.map((s) => `<div class="shot-card" data-shot-id="${s.id}">
        <img src="${s.thumb}" loading="lazy" alt="">
        ${s.demo ? '<span class="demo-tag">演示</span>' : ''}
        <span class="cat-tag" style="color:${catColor(s.category)}">${esc(s.category)}</span>
        <div class="meta"><span class="name">${esc(s.label)}</span><span>${fmtClock(s.ts)}</span></div>
      </div>`).join('')}
    </div>` : `<div class="card"><div class="empty"><b>这一天还没有截图</b>
      默认每 ${interval} 分钟一张，只在你不空闲、且窗口不在排除名单时进行。<br>
      截图只保存在本机，可随时在设置里暂停或清理。</div></div>`}
  </div>`;

  $$('#view [data-filter]').forEach((el) => {
    el.onclick = () => { S.shotsFilter = el.dataset.filter; loadTab('shots', false); };
  });
  const blur = $('#blurToggle');
  if (blur) blur.onclick = () => { S.privacyBlur = !S.privacyBlur; renderShots(); };
  const cap = $('#captureNow');
  if (cap) cap.onclick = async () => {
    cap.disabled = true;
    try {
      const r = await api('/api/shots/capture', { method: 'POST' });
      if (r.ok) { toast('已截取一张并完成本地分析', 'ok'); await loadTab('shots', true); }
      else toast(r.error || '截图失败', 'err');
    } catch (e) { toast(e.message, 'err'); }
    finally { cap.disabled = false; }
  };
  const clr = $('#clearShots');
  if (clr) clr.onclick = async () => {
    if (!confirm(`删除 ${S.date} 的全部截图？此操作不可恢复。`)) return;
    try {
      const r = await api('/api/shots/clear', { method: 'POST', body: { date: S.date } });
      toast(`已删除 ${r.removed || 0} 张截图`, 'ok');
      await loadTab('shots', true);
    } catch (e) { toast(e.message, 'err'); }
  };
}

async function openShot(id) {
  const modal = openModal({
    title: '屏幕上下文', sub: '正在读取…',
    body: '<div class="loading">读取中…</div>', wide: true,
  });
  try {
    const d = await api(`/api/shot?id=${id}`);
    $('.modal-title', modal).textContent = `${fmtClock(d.ts)} · ${d.label}`;
    $('.modal-sub', modal).textContent = d.title || '';
    $('.modal-body', modal).innerHTML = `
      <img class="lightbox-img" src="${d.image}" alt="">
      <div class="lightbox-meta">
        ${catChip(d.category)}
        <span class="chip">${d.day} ${fmtClock(d.ts)}</span>
        ${d.demo ? '<span class="badge warn">演示截图</span>' : ''}
        ${(d.keywords || []).map((k) => `<span class="chip">${esc(k)}</span>`).join('')}
      </div>
      <div class="section-title" style="margin-top:4px">OCR 识别到的文字</div>
      <div class="ocr-text">${esc(d.ocr_text || '（这张截图里没有识别到文字）')}</div>`;
    const foot = document.createElement('div');
    foot.className = 'modal-foot';
    foot.innerHTML = `<button class="btn danger" id="delShot">删除这张</button>
      <button class="btn" data-close>关闭</button>`;
    modal.appendChild(foot);
    $('#delShot').onclick = async () => {
      if (!confirm('删除这张截图？')) return;
      try {
        await api('/api/shot/delete', { method: 'POST', body: { id } });
        toast('已删除', 'ok');
        closeModal();
        await loadTab('shots', true);
      } catch (e) { toast(e.message, 'err'); }
    };
    $('[data-close]', foot).onclick = closeModal;
  } catch (e) {
    $('.modal-body', modal).innerHTML = `<div class="empty">${esc(e.message)}</div>`;
  }
}

/* ---------------- view: digest ---------------- */
const TRIGGER_LABELS = {
  manual: '手动生成', clock: '每日定时', idle: '长空闲', shutdown: '关机前',
  suspend: '睡眠前', catchup: '清晨补推', demo: '演示数据',
};

async function loadDigests(preferDay) {
  const data = await api('/api/digests');
  S.digests = data.items || [];
  let target = preferDay || S.digestDay;
  if (!target || !S.digests.some((d) => d.day === target)) {
    target = (S.digests.find((d) => d.day === S.date) || S.digests[0] || {}).day || S.date;
  }
  S.digestDay = target;
  S.digest = null;
  if (S.digests.some((d) => d.day === target)) {
    try { S.digest = await api('/api/digest?date=' + target); } catch (e) { S.digest = null; }
  }
  renderDigest();
}

function renderDigest() {
  const list = S.digests || [];
  const sidebar = `<div class="card" style="padding:16px">
    <div class="card-head" style="margin-bottom:10px">
      <div><div class="card-title">复盘存档</div><div class="card-sub">共 ${list.length} 篇 · 一天一篇</div></div>
    </div>
    ${list.length ? `<div class="digest-list">
      ${list.map((d) => `<div class="digest-item ${d.day === S.digestDay ? 'active' : ''}" data-digest="${d.day}">
        <div class="d">${esc(fmtDateCn(d.day))}
          <span class="badge ${d.score >= 80 ? 'good' : ''}" style="margin-left:auto">${d.score != null ? d.score : '–'}</span>
        </div>
        <div class="snippet">${esc(d.one_liner || '')}</div>
      </div>`).join('')}
    </div>` : '<div class="hint">还没有任何复盘。生成第一篇吧。</div>'}
    <button class="btn primary" id="genNew" style="width:100%;margin-top:14px">为 ${esc(fmtDateCn(todayStr()))} 生成复盘</button>
  </div>`;

  let doc = '';
  if (S.digest) {
    const d = S.digest;
    const stats = d.stats || {};
    const paras = String(d.summary || '').split(/\n{2,}/).map((p) => `<p>${esc(p)}</p>`).join('');
    const sugg = (d.suggestions || []).map((s, i) => `
      <div class="sugg"><div class="idx">${i + 1}</div>
        <div><div class="tag">${esc(s.tag || '建议')}</div><div class="text">${esc(s.text || '')}</div></div>
      </div>`).join('');
    doc = `<div class="card digest-doc">
      <div class="digest-hero">
        <div class="digest-date">
          <span>${esc(fmtDateCn(d.day))}</span>
          <span class="dot" style="background:var(--dim)"></span>
          <span>${esc(TRIGGER_LABELS[d.trigger] || d.trigger || '')}</span>
          ${d.demo && d.trigger !== 'demo' ? '<span class="badge warn">演示数据</span>' : ''}
          <span class="badge" style="margin-left:auto">健康分 ${(stats.score && stats.score.total) != null ? stats.score.total : '–'}</span>
        </div>
        <div class="digest-quote">${esc(d.one_liner || '')}</div>
        <div class="digest-stats">
          <span class="chip">活跃 ${fmtShort(stats.active_sec || 0)}</span>
          <span class="chip">深度 ${Math.round(stats.deep_minutes || 0)} 分</span>
          <span class="chip">切换 ${stats.switches || 0} 次</span>
          <span class="chip">深夜 ${Math.round(stats.late_minutes || 0)} 分</span>
        </div>
      </div>
      <div class="digest-summary">${paras}</div>
      <div class="section-title">明天的三件事</div>
      <div class="sugg-list">${sugg || '<div class="hint">暂无建议</div>'}</div>
      <div class="digest-actions">
        <button class="btn primary" id="regenDigest">重新生成</button>
        <button class="btn" id="exportDigest">导出 Markdown</button>
        <div style="flex:1"></div>
        <span class="hint">生成于 ${new Date(d.ts * 1000).toLocaleString('zh-CN')}</span>
      </div>
    </div>`;
  } else {
    doc = `<div class="card digest-doc"><div class="empty">
      <b>${esc(fmtDateCn(S.digestDay || S.date))} 还没有复盘</b>
      它会在每天 ${esc((S.status && S.status.digest_time) || '22:30')}、长空闲之后、以及电脑关机前自动生成。<br>
      你也可以现在让它写一篇。
      <br><button class="btn primary" data-generate="${attr(S.digestDay || S.date)}" style="margin-top:14px">生成这天的复盘</button>
    </div></div>`;
  }

  const view = $('#view');
  view.innerHTML = `<div class="view"><div class="digest-layout">${sidebar}${doc}</div></div>`;
  $$('#view [data-digest]').forEach((el) => {
    el.onclick = async () => {
      S.digestDay = el.dataset.digest;
      S.digest = await api('/api/digest?date=' + S.digestDay).catch(() => null);
      renderDigest();
    };
  });
  const genNew = $('#genNew');
  if (genNew) genNew.onclick = (e) => generateFor(todayStr(), true, e.currentTarget);
  const regen = $('#regenDigest');
  if (regen) regen.onclick = (e) => generateFor(S.digestDay, true, e.currentTarget);
  const exp = $('#exportDigest');
  if (exp) exp.onclick = () => {
    const d = S.digest;
    if (!d) return;
    const lines = [`# 时迹复盘 · ${d.day}`, '', `> ${d.one_liner}`, '', d.summary, '', '## 明天的三件事', ''];
    (d.suggestions || []).forEach((s, i) => lines.push(`${i + 1}. **${s.tag}**：${s.text}`));
    lines.push('', '---', `生成于 ${new Date(d.ts * 1000).toLocaleString('zh-CN')} · 时迹 ScreenTrace`);
    const blob = new Blob([lines.join('\n')], { type: 'text/markdown;charset=utf-8' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = `时迹复盘-${d.day}.md`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1500);
  };
}

/* ---------------- view: audit ---------------- */
const AUDIT_LABELS = {
  sessions: '窗口会话', shots: '屏幕截图', ocr: 'OCR 文本', digests: '每日复盘',
  camera: '摄像头聚合', voice: '声场聚合', voice_commands: '语音指令记录',
  plugin_kv: '全部插件数据', logs: '运行日志',
};
const TABLE_LABELS = {
  sessions: '会话', shots: '截图', digests: '复盘', plugin_kv: '插件KV',
  meta: '元数据', events: '事件', rules: '规则', budgets: '预算',
};

function accessSummary(access) {
  if (!access || !(access.tables || []).length) return '本次运行还没有通过 ctx.db 访问';
  const read = access.tables.filter((t) => t.read).map((t) => `${TABLE_LABELS[t.table] || t.table}×${t.read}`);
  const write = access.tables.filter((t) => t.write).map((t) => `${TABLE_LABELS[t.table] || t.table}×${t.write}`);
  return `${read.length ? `读 ${read.join('、')}` : ''}${read.length && write.length ? ' · ' : ''}${write.length ? `写 ${write.join('、')}` : ''}`;
}

async function reloadAudit() {
  try {
    S.audit = await api('/api/audit');
    renderAudit();
  } catch (e) { toast(e.message, 'err'); }
}

function auditDelete(source) {
  const label = AUDIT_LABELS[source] || source;
  const modal = openModal({
    title: `删除${label}？`,
    sub: '此操作不可撤销；不会删除程序本身。',
    narrow: true,
    body: `<div class="hint">将只清理「${esc(label)}」对应的数据。若对应的摄像头/麦克风插件正在运行，会先停止并释放硬件。</div>`,
    foot: `<button class="btn" data-close>取消</button>
      <button class="btn danger" id="auditDoDelete">确认删除</button>`,
  });
  const btn = modal.querySelector('#auditDoDelete');
  btn.onclick = async () => {
    btn.disabled = true;
    btn.textContent = '删除中…';
    try {
      const r = await api('/api/audit/delete', { method: 'POST', body: { source } });
      closeModal();
      toast(`已清理 ${r.removed || 0} 条${r.freed_bytes ? ` · 释放 ${fmtBytes(r.freed_bytes)}` : ''}`, 'ok');
      await reloadAudit();
    } catch (e) {
      toast(e.message, 'err');
      btn.disabled = false;
      btn.textContent = '确认删除';
    }
  };
}

function mediaCard(id, title, item, extra) {
  const enabled = !!(item && item.enabled);
  const color = enabled ? '#5EE0C0' : '#8b96ad';
  return `<div class="card flat">
    <div style="display:flex;align-items:center;justify-content:space-between;gap:8px">
      <b style="font-size:13px">${esc(title)}</b>
      <span style="font-size:11px;color:${color}">${enabled ? '运行中' : '未开启'}</span>
    </div>
    <div class="hint" style="margin-top:8px">${esc((item && item.detail) || '')}</div>
    <div style="font-size:11px;color:#8b96ad;margin-top:7px">${esc(extra || '')}</div>
    <button class="btn tiny danger" style="margin-top:10px" data-audit-delete="${id}">停止并清空</button>
  </div>`;
}

function renderAudit() {
  const a = S.audit;
  if (!a) return;
  const t = a.totals || {};
  const m = a.media || {};
  const sources = a.sources || [];
  const view = $('#view');
  const warnings = (a.warnings || []).map((w) => `<div style="font-size:11.5px;line-height:1.7;color:#c6cede;padding:4px 0">· ${esc(w)}</div>`).join('');
  const sourceCards = sources.map((s) => {
    const size = s.id === 'ocr' ? `${s.bytes || 0} 字符` : (s.bytes != null ? fmtBytes(s.bytes) : '—');
    const count = s.id === 'logs' ? `${s.count} 个文件` : `${s.count} 条`;
    const action = s.detail && s.detail.includes('不保存') ? '' : `<button class="btn tiny danger" data-audit-delete="${s.id}">清理</button>`;
    return `<div class="card flat">
      <div style="display:flex;align-items:flex-start;justify-content:space-between;gap:8px">
        <div><b style="font-size:12.5px">${esc(s.name)}</b>
          <div class="hint" style="margin-top:5px">${esc(s.detail || '')}</div></div>
        ${action}
      </div>
      <div style="display:flex;gap:12px;flex-wrap:wrap;font-size:11px;color:#8b96ad;margin-top:8px">
        <span>${count}</span>${size !== '—' ? `<span>${size}</span>` : ''}
        ${s.demo ? `<span>演示 ${s.demo}</span>` : ''}
      </div>
    </div>`;
  }).join('');
  const pluginRows = (a.plugins || []).map((p) => `
    <div style="display:grid;grid-template-columns:1.05fr .55fr 1.9fr auto;gap:10px;align-items:center;padding:10px 0;border-top:1px solid rgba(255,255,255,.06);font-size:11.5px">
      <div><b>${esc(p.name || p.id)}</b>
        <div class="hint" style="margin-top:2px">${esc(p.id)}${p.media ? ' · 媒体' : ''}</div></div>
      <span style="color:${p.status === 'running' ? '#5EE0C0' : '#8b96ad'}">${p.status === 'running' ? '运行中' : p.status === 'error' ? '出错' : '停用'}</span>
      <div style="color:#8b96ad;line-height:1.6">${esc(accessSummary(p.access))}
        <div style="font-size:10px;color:#5e6a80;margin-top:2px">${esc((p.hooks || []).join(' · '))}</div></div>
      ${p.error ? `<span class="chip" title="${attr(p.error)}" style="max-width:110px;overflow:hidden;text-overflow:ellipsis">错误</span>` : ''}
    </div>`).join('');
  view.innerHTML = `<div class="view">
    <div class="card">
      <div class="card-head">
        <div><div class="card-title">数据与权限审计</div>
          <div class="card-sub">${esc(a.data_dir)} · 本机数据地图 · 默认不联网</div></div>
        <div class="spacer"></div>
        <button class="btn tiny" data-audit-open>打开数据目录</button>
        <a class="btn tiny" href="/api/export">导出 JSON</a>
        <button class="btn tiny primary" data-audit-refresh>刷新</button>
      </div>
      <div class="grid grid-4" style="gap:10px">
        <div class="insight-tile"><span>总占用</span><b>${fmtBytes(a.total_bytes)}</b></div>
        <div class="insight-tile"><span>会话</span><b>${t.sessions || 0}</b><small style="color:#8b96ad">${t.sessions_demo ? `演示 ${t.sessions_demo}` : '真实记录'}</small></div>
        <div class="insight-tile"><span>截图</span><b>${t.shots || 0}</b><small style="color:#8b96ad">${t.shots_demo ? `演示 ${t.shots_demo}` : fmtBytes(a.shots_bytes)}</small></div>
        <div class="insight-tile"><span>OCR</span><b>${t.ocr_rows || 0}</b><small style="color:#8b96ad">${t.ocr_chars || 0} 字符</small></div>
      </div>
    </div>

    <div class="card">
      <div class="card-head"><div><div class="card-title">权限与边界</div>
        <div class="card-sub">这是审计，不是沙箱；读取记录只覆盖本次运行通过 ctx.db 的访问</div></div></div>
      ${warnings || '<div class="hint">没有额外警告。</div>'}
    </div>

    <div class="card">
      <div class="card-head"><div><div class="card-title">媒体与语音</div>
        <div class="card-sub">默认关闭；只留聚合值，不保存原始画面/音频</div></div></div>
      <div class="grid grid-3" style="gap:10px">
        ${mediaCard('camera', '在场镜头', m.camera, `${m.camera && m.camera.samples ? `${m.camera.samples} 个样本` : '还没有样本'}`)}
        ${mediaCard('voice', '声场', m.voice, `${m.voice && m.voice.samples ? `${m.voice.samples} 个样本` : '还没有样本'}`)}
        ${mediaCard('voice_commands', '语音指令', m.voice_commands, `${m.voice_commands && m.voice_commands.count ? `今天 ${m.voice_commands.count} 条` : '今天还没有命令'}`)}
      </div>
    </div>

    <div class="card">
      <div class="card-head"><div><div class="card-title">数据来源</div>
        <div class="card-sub">可以逐个清理；截图和 OCR 分开处理，便于保留统计而删掉内容</div></div></div>
      <div class="grid grid-2" style="gap:10px">${sourceCards}</div>
    </div>

    <div class="card">
      <div class="card-head"><div><div class="card-title">插件读取审计</div>
        <div class="card-sub">仅记录本次运行中插件通过 ctx.db 访问过的表；不记录具体行与内容</div></div></div>
      ${pluginRows || '<div class="hint">还没有插件访问记录。</div>'}
      <div class="hint" style="margin-top:10px">插件与主程序同进程，技术上可以绕过 ctx.db 直接访问 ctx.app.db、文件或网络；本页不声称能阻止这种行为，只把可见的访问与持久化数据摊开。</div>
    </div>
  </div>`;
  view.querySelectorAll('[data-audit-delete]').forEach((btn) => {
    btn.onclick = () => auditDelete(btn.dataset.auditDelete);
  });
  const refresh = view.querySelector('[data-audit-refresh]');
  if (refresh) refresh.onclick = reloadAudit;
  const open = view.querySelector('[data-audit-open]');
  if (open) open.onclick = async () => {
    try { await api('/api/open-data', { method: 'POST' }); }
    catch (e) { toast(e.message, 'err'); }
  };
}

/* ---------------- view: plugins ---------------- */
async function loadPlugins() {
  const [p, w] = await Promise.all([api('/api/plugins'), api('/api/widgets')]);
  S.plugins = p;
  S.widgets = w;
  S.pluginCommands = w.commands || [];
  renderPlugins();
}

function renderPlugins() {
  const data = S.plugins || {};
  const plugins = data.plugins || [];
  const commands = S.pluginCommands || [];
  const trusted = !!data.trusted;
  const statusInfo = {
    running: ['运行中', 'good', 'var(--mint)'],
    disabled: ['已停用', '', 'var(--dim)'],
    error: ['出错', 'bad', 'var(--red)'],
  };
  const view = $('#view');
  view.innerHTML = `<div class="view">
    <div class="trust-banner">
      <span class="dot" style="background:var(--mint)"></span>
      <div><b>${trusted ? '本地可信插件模式' : '插件模式'}</b>：新插件放入目录即生效，不做权限拦截。
        代码在本机进程内运行——请只安装、编辑你自己信任的插件。</div>
    </div>
    <div class="card" style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">
      <div><div class="card-title">插件工坊</div>
        <div class="card-sub">${plugins.length} 个插件 · 目录 ${esc(data.dir || '')}</div></div>
      <div style="flex:1"></div>
      <input class="input sm" id="pluginSearch" placeholder="搜索插件 / 能力" aria-label="搜索插件" style="width:180px">
      <button class="btn tiny ghost" id="viewTemplate">接口模板</button>
      <button class="btn tiny ghost" id="viewLogs">运行日志</button>
      <button class="btn tiny" id="reloadAll">全部热重载</button>
      <button class="btn primary" id="createPlugin">新建插件</button>
    </div>
    ${commands.length ? `<details class="more-block" style="margin-bottom:14px">
      <summary><span>插件命令</span><span class="hint">${commands.length} 个</span></summary>
      <div class="card" style="padding:14px 18px;margin-top:10px">
        <div class="cmd-row">
          ${commands.map((c) => `<button class="btn tiny" data-cmd="${attr(c.plugin)}::${attr(c.id)}">
            ${esc(c.label)} <span class="dim" style="margin-left:4px">${esc(c.plugin_name)}</span></button>`).join('')}
        </div>
      </div>
    </details>` : ''}
    <div class="plugins-grid">
      ${plugins.map((p) => {
        const info = statusInfo[p.status] || statusInfo.disabled;
        return `<div class="card plugin-card" data-plugin-card data-search="${attr((p.name + ' ' + p.id + ' ' + (p.description || '') + ' ' + (p.capabilities || []).join(' ')).toLowerCase())}">
          <div class="plugin-head">
            <div style="flex:1;min-width:0">
              <div class="name">${esc(p.name)}<span class="ver">v${esc(p.version)}</span></div>
              <div class="plugin-desc">${esc(p.description || '没有描述')}</div>
            </div>
            <span class="badge ${info[1]}"><span class="dot" style="background:${info[2]}"></span>${info[0]}</span>
          </div>
          <div class="hooks">${(p.hooks || []).map((h) => `<span class="chip">${esc(h)}()</span>`).join('') || '<span class="chip">无钩子</span>'}
            ${(p.capabilities || []).map((c) => `<span class="chip cap">能力 · ${esc(c)}</span>`).join('')}</div>
          <div class="plugin-meta">${esc(p.path || '')}</div>
          ${p.error ? `<div class="plugin-error">${esc(p.error)}</div>` : ''}
          <div class="plugin-actions">
            <label class="switch" title="启用 / 停用">
              <input type="checkbox" data-toggle="${attr(p.id)}" ${p.enabled ? 'checked' : ''}>
              <span class="track"></span>
            </label>
            <span class="hint">${p.enabled ? '已启用' : '已停用'}</span>
            <div class="spacer"></div>
            <button class="btn tiny" data-reload="${attr(p.id)}">重载</button>
            <button class="btn tiny ghost" data-edit="${attr(p.id)}">编辑代码</button>
          </div>
        </div>`;
      }).join('') || '<div class="card"><div class="empty">插件目录还是空的。新建一个试试？</div></div>'}
    </div>
  </div>`;

  $('#createPlugin').onclick = openCreatePlugin;
  $('#reloadAll').onclick = async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    try {
      await api('/api/plugins/reload', { method: 'POST', body: {} });
      toast('全部插件已热重载', 'ok');
      await loadPlugins();
    } catch (err) { toast(err.message, 'err'); }
    finally { btn.disabled = false; }
  };
  $('#viewLogs').onclick = openPluginLogs;
  $('#viewTemplate').onclick = openPluginTemplate;
  const search = $('#pluginSearch');
  if (search) search.oninput = () => {
    const q = search.value.trim().toLowerCase();
    $$('#view [data-plugin-card]').forEach((card) => {
      card.hidden = !!q && !(card.dataset.search || '').includes(q);
    });
  };
  $$('#view [data-toggle]').forEach((el) => {
    el.onchange = async () => {
      try {
        await api('/api/plugins/toggle', { method: 'POST', body: { id: el.dataset.toggle, enabled: el.checked } });
        toast(el.checked ? '插件已启用' : '插件已停用', 'ok');
        await loadPlugins();
      } catch (e) { toast(e.message, 'err'); }
    };
  });
  $$('#view [data-reload]').forEach((el) => {
    el.onclick = async () => {
      el.disabled = true;
      try {
        await api('/api/plugins/reload', { method: 'POST', body: { id: el.dataset.reload } });
        toast('已重载', 'ok');
        await loadPlugins();
      } catch (e) { toast(e.message, 'err'); }
      finally { el.disabled = false; }
    };
  });
  $$('#view [data-edit]').forEach((el) => {
    el.onclick = () => openPluginEditor(el.dataset.edit);
  });
  $$('#view [data-cmd]').forEach((el) => {
    el.onclick = async () => {
      const [plugin, command] = el.dataset.cmd.split('::');
      el.disabled = true;
      try {
        const r = await api('/api/plugins/command', { method: 'POST', body: { plugin, command } });
        if (r.ok) {
          toast('已执行', 'ok');
          if (r.message && r.message.length > 90) {
            openModal({ title: '执行结果', sub: plugin, narrow: true, body: `<div class="code-box">${esc(r.message)}</div>` });
          }
        } else {
          toast(r.message || '执行失败', 'err');
        }
      } catch (e) { toast(e.message, 'err'); }
      finally { el.disabled = false; }
    };
  });
}

function openCreatePlugin() {
  const modal = openModal({
    title: '新建插件', sub: '写一个小工具，让时迹更像你。', narrow: true,
    body: `<div class="field"><label>插件 id（小写字母 / 数字 / 下划线，字母开头）</label>
        <input class="input mono" id="npId" placeholder="my_focus_tip"></div>
      <div class="field"><label>名称</label><input class="input" id="npName" placeholder="我的专注提示"></div>
      <div class="field"><label>一句话描述</label><input class="input" id="npDesc" placeholder="它是做什么的？"></div>
      <div class="hint">创建后会立即加载并打开编辑器；保存代码前会再次确认。插件在本机进程内运行，请只写自己信任的代码。</div>`,
    foot: `<button class="btn" data-close>取消</button><button class="btn primary" id="npCreate">创建并编辑</button>`,
  });
  $('#npCreate').onclick = async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    try {
      const r = await api('/api/plugins/create', {
        method: 'POST',
        body: { id: $('#npId').value.trim(), name: $('#npName').value.trim() || $('#npId').value.trim(), description: $('#npDesc').value.trim() },
      });
      if (!r.ok) { toast(r.message || r.error || '创建失败', 'err'); return; }
      toast('插件已创建', 'ok');
      closeModal();
      await loadPlugins();
      openPluginEditor(r.id);
    } catch (err) { toast(err.message, 'err'); }
    finally { btn.disabled = false; }
  };
}

async function openPluginEditor(id) {
  let code = '';
  try {
    const data = await api('/api/plugins/code?id=' + encodeURIComponent(id));
    code = data.code;
  } catch (e) { toast(e.message, 'err'); return; }
  const modal = openModal({
    title: '编辑插件', sub: `${id} · 保存后自动热重载`, wide: true,
    body: `<textarea class="editor" id="pluginCode" spellcheck="false"></textarea>
      <div id="editorMsg" class="hint" style="margin-top:8px;white-space:pre-wrap"></div>`,
    foot: `<button class="btn ghost" id="editorLogs">运行日志</button>
      <button class="btn" data-close>关闭</button>
      <button class="btn primary" id="savePlugin">保存并热重载</button>`,
  });
  const area = $('#pluginCode');
  area.value = code;
  area.addEventListener('keydown', (e) => {
    if (e.key === 'Tab') {
      e.preventDefault();
      const start = area.selectionStart, end = area.selectionEnd;
      area.value = area.value.slice(0, start) + '    ' + area.value.slice(end);
      area.selectionStart = area.selectionEnd = start + 4;
    }
  });
  $('#savePlugin').onclick = async (e) => {
    if (!confirm('保存后会立即在本机执行这段代码。确定保存并热重载？')) return;
    const btn = e.currentTarget;
    btn.disabled = true;
    try {
      const r = await api('/api/plugins/code', { method: 'POST', body: { id, code: area.value } });
      if (r.ok) {
        toast('已保存并热重载', 'ok');
        closeModal();
        await loadPlugins();
      } else {
        $('#editorMsg').innerHTML = `<span style="color:#ff9aa6">${esc(r.message || '加载失败')}</span>
          <pre class="plugin-error" style="margin-top:8px;max-height:160px">${esc(r.error || '')}</pre>`;
      }
    } catch (err) { toast(err.message, 'err'); }
    finally { btn.disabled = false; }
  };
  $('#editorLogs').onclick = openPluginLogs;
}

async function openPluginLogs() {
  const modal = openModal({
    title: '插件运行日志', sub: '只显示最近 300 行', wide: true,
    body: '<div class="loading">读取中…</div>',
  });
  try {
    const res = await fetch('/api/plugins/logs?lines=300');
    const text = await res.text();
    $('.modal-body', modal).innerHTML = `<div class="code-box" style="max-height:60vh">${esc(text || '暂无日志')}</div>`;
  } catch (e) {
    $('.modal-body', modal).innerHTML = `<div class="empty">${esc(e.message)}</div>`;
  }
}

async function openPluginTemplate() {
  const modal = openModal({ title: '插件接口模板', sub: '复制这段代码就能开始', wide: true, body: '<div class="loading">读取中…</div>' });
  try {
    const res = await fetch('/api/plugins/template');
    const text = await res.text();
    $('.modal-body', modal).innerHTML = `<div class="code-box" style="max-height:60vh">${esc(text)}</div>`;
  } catch (e) {
    $('.modal-body', modal).innerHTML = `<div class="empty">${esc(e.message)}</div>`;
  }
}

/* ---------------- view: settings ---------------- */
async function loadSettings() {
  const [st, rules, budgets] = await Promise.all([
    api('/api/settings'), api('/api/rules'), api('/api/budgets'),
  ]);
  S.settings = st;
  S.rules = rules.items || [];
  S.budgets = budgets.items || [];
  renderSettings();
}

function collectSettings() {
  const out = {};
  $$('#view [data-key]').forEach((el) => {
    const key = el.dataset.key;
    if (el.type === 'checkbox') out[key] = el.checked;
    else if (el.dataset.type === 'int') out[key] = parseInt(el.value || '0', 10);
    else if (el.dataset.type === 'float') out[key] = parseFloat(el.value || '0');
    else if (el.dataset.type === 'list') out[key] = el.value.split('\n').map((s) => s.trim()).filter(Boolean);
    else out[key] = el.value;
  });
  return out;
}

function renderSettings() {
  const st = S.settings || {};
  const cfg = st.settings || {};
  const ocr = st.ocr || {};
  const ocrLabel = ocr.checked === false || ocr.available === null ? '未检测（首张截图时自动检测）'
    : ocr.available ? 'Windows OCR 可用' : `不可用：${ocr.error || '未知原因'}`;
  const demo = !!(S.status && S.status.demo);
  const shotCount = (S.status && S.status.counts && S.status.counts.shots) || 0;
  const current = S.live && S.live.current;
  const liveDemo = !!(S.live && S.live.demo);
  const budgetMap = {};
  (S.budgets || []).forEach((b) => (budgetMap[b.category] = b.minutes));
  const cats = (S.meta && S.meta.categories || []).map((c) => c.name);

  const ruleRows = (S.rules || []).map((r) => `<tr>
      <td class="mono" title="${attr(r.pattern)}">${esc(r.pattern)}</td>
      <td>${catChip(r.category)}</td>
      <td>${r.priority}</td>
      <td>${r.enabled ? '<span class="badge good">启用</span>' : '<span class="badge">停用</span>'}</td>
      <td style="text-align:right"><button class="btn tiny danger" data-rule-del="${r.id}">删除</button></td>
    </tr>`).join('') || '<tr><td colspan="5" class="hint">还没有规则</td></tr>';

  const view = $('#view');
  view.innerHTML = `<div class="view">
    <div class="card" style="display:flex;gap:16px;align-items:center;flex-wrap:wrap">
      <div>
        <div class="card-title">本机概览</div>
        <div class="card-sub">所有数据都保存在本机 · ${esc(st.data_dir || '')}</div>
      </div>
      <div style="flex:1"></div>
      <div class="status-line">
        <span class="dot" style="background:${S.live && S.live.paused ? 'var(--amber)' : liveDemo ? 'var(--amber)' : 'var(--mint)'}"></span>
        ${S.live && S.live.paused ? '记录已暂停' : liveDemo ? '演示模式（暂不记录真实窗口）' : (current ? '正在记录 ' + esc(current.label) : '等待活动')}
        <span class="sep" style="width:1px;height:10px;background:var(--line)"></span>
        ${esc(ocrLabel)}
        <span class="sep" style="width:1px;height:10px;background:var(--line)"></span>
        采样 ${cfg.sample_interval ?? 1}s · 截图${cfg.screenshots_enabled === false ? '关' : '开'}
      </div>
      <button class="btn primary" data-save-settings>保存设置</button>
    </div>

    <div class="settings-grid">
      <div class="card">
        <div class="card-head"><div><div class="card-title">采集与记录</div><div class="card-sub">决定时迹看得多细</div></div></div>
        <div class="two-col">
          <div class="field"><label>采样间隔（秒）</label>
            <input class="input" type="number" step="0.5" min="0.5" max="10" data-key="sample_interval" data-type="float" value="${cfg.sample_interval ?? 1}">
          </div>
          <div class="field"><label>空闲判定（秒，超过则暂停计时）</label>
            <input class="input" type="number" min="30" max="3600" data-key="idle_seconds" data-type="int" value="${cfg.idle_seconds ?? 120}">
          </div>
        </div>
        <div class="hint">每秒读取一次前台窗口；空闲后暂停计时；全屏视频会被视作持续活跃。
          分类规则命中第一个匹配项后即停止。</div>
      </div>

      <div class="card">
        <div class="card-head"><div><div class="card-title">截图与隐私</div><div class="card-sub">只在本机分析，不上传</div></div></div>
        ${settingSwitch('启用定时截图', '关闭后不再截图，已有截图保留到期自动清理。', 'screenshots_enabled', !!cfg.screenshots_enabled)}
        <div class="two-col" style="margin-top:12px">
          <div class="field"><label>截图范围</label>
            <select class="input" data-key="shot_scope">
              <option value="active_screen" ${(cfg.shot_scope || 'active_screen') === 'active_screen' ? 'selected' : ''}>当前屏幕（推荐）</option>
              <option value="active_window" ${cfg.shot_scope === 'active_window' ? 'selected' : ''}>当前窗口</option>
              <option value="all_screens" ${cfg.shot_scope === 'all_screens' ? 'selected' : ''}>全部显示器</option>
            </select></div>
          <div class="field"><label>截图间隔（秒）</label>
            <input class="input" type="number" min="30" max="7200" step="30" data-key="screenshot_interval" data-type="int" value="${cfg.screenshot_interval ?? 300}"></div>
          <div class="field"><label>截图保留（天）</label>
            <input class="input" type="number" min="1" max="90" data-key="screenshot_retention_days" data-type="int" value="${cfg.screenshot_retention_days ?? 7}"></div>
          <div class="field"><label>OCR 全文保留（天）</label>
            <input class="input" type="number" min="1" max="90" data-key="ocr_retention_days" data-type="int" value="${cfg.ocr_retention_days ?? 7}"></div>
          <div class="field"><label>窗口标题保留（天）</label>
            <input class="input" type="number" min="1" max="365" data-key="title_retention_days" data-type="int" value="${cfg.title_retention_days ?? 30}"></div>
          <div class="field"><label>最大宽度（像素）</label>
            <input class="input" type="number" min="640" max="3840" step="64" data-key="screenshot_max_width" data-type="int" value="${cfg.screenshot_max_width ?? 1280}"></div>
          <div class="field"><label>JPEG 质量</label>
            <input class="input" type="number" min="40" max="92" data-key="screenshot_jpeg_quality" data-type="int" value="${cfg.screenshot_jpeg_quality ?? 72}"></div>
        </div>
        <div class="field"><label>排除关键词（每行一个，命中窗口标题或应用名就跳过）</label>
          <textarea class="input mono" data-key="exclude_keywords" data-type="list" rows="4">${esc((cfg.exclude_keywords || []).join('\n'))}</textarea></div>
        <div class="status-line" style="margin:8px 0 10px">OCR：${esc(ocrLabel)}<span class="sep" style="width:1px;height:10px;background:var(--line)"></span>今日 ${shotCount} 张</div>
        <div style="display:flex;gap:8px;flex-wrap:wrap">
          <button class="btn tiny" id="settingsCapture">立即截一张</button>
          <button class="btn tiny danger" id="clearShotsAll">删除全部截图</button>
        </div>
        <div class="hint" style="margin-top:10px">当前屏幕只截前台窗口所在显示器；时迹自身与密码类窗口默认跳过。OCR 全文和窗口标题会按上面的天数自动收缩。</div>
      </div>

      <div class="card">
        <div class="card-head"><div><div class="card-title">每日思考</div><div class="card-sub">在关电脑前，把今天讲给你听</div></div></div>
        <div class="two-col">
          <div class="field"><label>每日定时（本地时间）</label>
            <input class="input" type="time" data-key="digest_time" value="${esc(cfg.digest_time || '22:30')}"></div>
          <div class="field"><label>长空闲阈值（分钟）</label>
            <input class="input" type="number" min="5" max="180" data-key="long_idle_minutes" data-type="int" value="${cfg.long_idle_minutes ?? 20}"></div>
        </div>
        ${settingSwitch('关机前推送', '监听系统关机消息，在关机瞬间生成并推送今日复盘。', 'digest_on_shutdown', !!cfg.digest_on_shutdown)}
        ${settingSwitch('长空闲后推送', '20 点之后长时间离开电脑，也视为当天收尾。', 'digest_on_long_idle', !!cfg.digest_on_long_idle)}
        <div style="margin-top:14px"><button class="btn" data-generate="${todayStr()}">立即生成今天的复盘</button></div>
      </div>

      <div class="card">
        <div class="card-head"><div><div class="card-title">屏幕预算</div><div class="card-sub">单位：分钟。填 0 表示不设预算</div></div></div>
        <div class="budget-inputs">
          ${cats.map((c) => `<div>
            <div class="mini-label"><span class="dot" style="background:${catColor(c)}"></span> ${esc(c)}</div>
            <input class="input sm" type="number" min="0" max="1440" data-budget-cat="${esc(c)}" value="${budgetMap[c] || 0}">
          </div>`).join('')}
        </div>
        <div style="margin-top:14px"><button class="btn" id="saveBudgets">保存预算</button></div>
        <div class="hint" style="margin-top:10px">超支时今日页会标红，内置「预算警报」插件也会推送一次提醒。</div>
      </div>

      <div class="card" style="grid-column:1/-1">
        <div class="card-head"><div><div class="card-title">分类规则</div>
          <div class="card-sub">规则同时匹配「应用名 + 窗口标题」，优先级越大越先匹配；支持正则</div></div></div>
        <div style="overflow-x:auto">
          <table class="table rules-table">
            <colgroup><col style="width:46%"><col style="width:19%"><col style="width:10%"><col style="width:12%"><col></colgroup>
            <thead><tr><th>规则内容</th><th>分类</th><th>优先级</th><th>状态</th><th></th></tr></thead>
            <tbody>${ruleRows}</tbody>
          </table>
        </div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:14px;align-items:flex-end">
          <div class="field" style="flex:2;margin:0"><label>新规则（正则或关键词）</label>
            <input class="input mono" id="rulePattern" placeholder="例如 notion|obsidian"></div>
          <div class="field" style="margin:0"><label>分类</label>
            <select class="input" id="ruleCategory">${cats.map((c) => `<option>${esc(c)}</option>`).join('')}</select></div>
          <div class="field" style="margin:0;width:100px"><label>优先级</label>
            <input class="input" id="rulePriority" type="number" value="100" min="0" max="999"></div>
          <button class="btn" id="addRule">添加规则</button>
        </div>
      </div>

      <div class="card">
        <div class="card-head"><div><div class="card-title">插件信任</div><div class="card-sub">个性化优先，不做权限拦截</div></div></div>
        ${settingSwitch('信任本地插件', '插件在本机进程内直接运行，可以读写数据、发通知、修改面板。', 'plugins_trusted', cfg.plugins_trusted !== false)}
        <div style="margin-top:12px"><button class="btn tiny" data-go="plugins">打开插件工坊</button></div>
        <div class="hint" style="margin-top:10px">这个开关只用于提醒你当前的信任状态；插件系统本身不会弹权限确认。</div>
      </div>

      <div class="card">
        <div class="card-head"><div><div class="card-title">开机自启</div><div class="card-sub">写入当前用户注册表，无需管理员</div></div></div>
        <div class="status-line" style="margin-bottom:12px">
          <span class="dot" style="background:${st.autostart ? 'var(--mint)' : 'var(--dim)'}"></span>
          当前：${st.autostart ? '已加入开机自启' : '未加入开机自启'}
        </div>
        <button class="btn" id="autostartBtn">${st.autostart ? '退出开机自启' : '开启开机自启'}</button>
        <div class="hint" style="margin-top:10px">腾讯电脑管家等安全软件可能弹一次确认，放行即可。开机后时迹在系统托盘静默运行。</div>
      </div>

      <div class="card">
        <div class="card-head"><div><div class="card-title">桌面快捷方式</div><div class="card-sub">从桌面直接打开时迹</div></div></div>
        <div class="status-line" id="shortcutStatus" style="margin-bottom:12px">
          <span class="dot" style="background:${st.shortcut ? 'var(--mint)' : 'var(--dim)'}"></span>
          当前：${st.shortcut ? '已创建' : '未创建'}
        </div>
        ${settingSwitch('在桌面创建快捷方式', '开启并保存后，会在当前用户桌面创建「时迹 ScreenTrace.lnk」，使用应用图标；关闭会删除它。', 'desktop_shortcut', !!cfg.desktop_shortcut)}
        <div class="hint" style="margin-top:10px">路径：${esc(st.shortcut_path || '')} · 修改后点顶部「保存设置」生效。</div>
      </div>

      <div class="card">
        <div class="card-head"><div><div class="card-title">文笔增强（可选）</div><div class="card-sub">接入任意 OpenAI 兼容接口</div></div></div>
        ${settingSwitch('启用 LLM 改写复盘', '开启后生成复盘时会把统计摘要发给你配置的接口，不包含截图与 OCR 原文。', 'llm_enabled', !!cfg.llm_enabled)}
        ${settingSwitch('随摘要发送截图关键词', '默认关闭。开启后会把 8 个高频截图关键词一起发送，方便改写更贴切。', 'llm_share_keywords', !!cfg.llm_share_keywords)}
        <div class="field" style="margin-top:12px"><label>接口地址（仅 https；本机地址可用 http）</label>
          <input class="input mono" data-key="llm_base_url" placeholder="https://api.example.com/v1" value="${attr(cfg.llm_base_url || '')}"></div>
        <div class="two-col">
          <div class="field"><label>模型</label>
            <input class="input mono" data-key="llm_model" placeholder="gpt-4o-mini" value="${attr(cfg.llm_model || '')}"></div>
          <div class="field"><label>API Key（DPAPI 加密保存，留空不修改）</label>
            <input class="input mono" type="password" data-key="llm_api_key" value=""
                   placeholder="${st.llm_api_key_set ? '已保存，留空则不修改' : '未设置'}"></div>
        </div>
        <div style="display:flex;gap:8px;align-items:center;margin-top:10px">
          ${st.llm_api_key_set ? '<button class="btn tiny danger" id="clearLlmKey">清除已保存的密钥</button>' : ''}
          <span class="hint">不填也能完整使用——本地规则引擎会写出具体、诚实的复盘。</span>
        </div>
      </div>

      <div class="card" style="grid-column:1/-1">
        <div class="card-head"><div><div class="card-title">数据管理</div><div class="card-sub">你的数据，你说了算</div></div></div>
        <div style="display:flex;gap:8px;flex-wrap:wrap">
          <a class="btn" id="exportData" href="/api/export" download>导出全部数据（JSON）</a>
          <button class="btn" id="openDataDir">打开数据目录</button>
          ${demo ? '<button class="btn" id="clearDemo2">清除演示数据</button>' : ''}
          <button class="btn danger" id="clearAllShots">删除全部截图</button>
          <button class="btn danger" id="clearAllData">重置所有记录</button>
        </div>
        <div class="hint" style="margin-top:12px">数据目录：${esc(st.data_dir || '')} · 导出的 JSON 含窗口标题与关键词，请妥善保管；重置后网页存储与日志会在下次启动时一并清理，不可恢复。</div>
      </div>

      <div class="card" style="grid-column:1/-1">
        <div class="card-head"><div><div class="card-title">关于时迹</div>
          <div class="card-sub">v${esc(st.version || '1.4.0')} · 本地优先 · 无云同步</div></div></div>
        <div class="hint" style="line-height:2">
          时迹每秒采样前台窗口，把碎片拼成会话与专注块；截图在本地用 Windows OCR 提炼文字；<br>
          每日 22:30、长空闲之后、关机与睡眠之前，它会用真实数据写一份复盘，并给出明天可以执行的三件事。<br>
          插件系统不做权限拦截：新增的插件文件会在数秒内热加载，出错只影响它自己。
        </div>
      </div>
    </div>
  </div>`;

  // binds
  $$('#view [data-save-settings]').forEach((btn) => {
    btn.onclick = async () => {
      btn.disabled = true;
      try {
        const r = await api('/api/settings', { method: 'POST', body: { settings: collectSettings() } });
        S.settings.settings = r.settings;
        S.settings.llm_api_key_set = r.llm_api_key_set;
        if (r.shortcut !== undefined) {
          S.settings.shortcut = r.shortcut;
          const line = $('#shortcutStatus');
          if (line) line.innerHTML = `<span class="dot" style="background:${r.shortcut ? 'var(--mint)' : 'var(--dim)'}"></span>当前：${r.shortcut ? '已创建' : '未创建'}`;
        }
        toast('设置已保存', 'ok');
        await refreshStatus();
      } catch (e) { toast(e.message, 'err'); }
      finally { btn.disabled = false; }
    };
  });
  const clearLlmKey = $('#clearLlmKey');
  if (clearLlmKey) clearLlmKey.onclick = async () => {
    if (!confirm('清除已保存的 LLM API Key？')) return;
    try {
      await api('/api/settings', { method: 'POST', body: { clear_llm_key: true } });
      toast('密钥已清除', 'ok');
      await loadSettings();
    } catch (e) { toast(e.message, 'err'); }
  };
  const exportData = $('#exportData');
  if (exportData) exportData.onclick = (e) => {
    if (!confirm('导出的 JSON 含窗口标题、分类与截图关键词，请妥善保管。继续导出？')) e.preventDefault();
  };
  const autostartBtn = $('#autostartBtn');
  if (autostartBtn) autostartBtn.onclick = async () => {
    const enabled = !st.autostart;
    autostartBtn.disabled = true;
    try {
      const r = await api('/api/autostart', { method: 'POST', body: { enabled } });
      st.autostart = r.enabled;
      autostartBtn.textContent = r.enabled ? '退出开机自启' : '开启开机自启';
      toast(r.enabled ? '已加入开机自启' : '已退出开机自启', 'ok');
    } catch (e) { toast(e.message, 'err'); }
    finally { autostartBtn.disabled = false; }
  };
  const saveBudgets = $('#saveBudgets');
  if (saveBudgets) saveBudgets.onclick = async () => {
    const items = $$('#view [data-budget-cat]').map((el) => ({ category: el.dataset.budgetCat, minutes: Number(el.value || 0) }));
    try {
      await api('/api/budgets', { method: 'POST', body: { items } });
      toast('预算已保存', 'ok');
      S.loaded.today = false;
      await loadSettings();
    } catch (e) { toast(e.message, 'err'); }
  };
  const addRule = $('#addRule');
  if (addRule) addRule.onclick = async () => {
    const pattern = $('#rulePattern').value.trim();
    if (!pattern) { toast('请输入规则内容', 'err'); return; }
    try {
      await api('/api/rules', {
        method: 'POST',
        body: { pattern, category: $('#ruleCategory').value, priority: Number($('#rulePriority').value || 100), enabled: true },
      });
      toast('规则已添加', 'ok');
      await loadSettings();
    } catch (e) { toast(e.message, 'err'); }
  };
  $$('#view [data-rule-del]').forEach((btn) => {
    btn.onclick = async () => {
      if (!confirm('删除这条分类规则？')) return;
      try {
        await api('/api/rules/delete', { method: 'POST', body: { id: Number(btn.dataset.ruleDel) } });
        toast('已删除', 'ok');
        await loadSettings();
      } catch (e) { toast(e.message, 'err'); }
    };
  });
  const cap = $('#settingsCapture');
  if (cap) cap.onclick = async () => {
    cap.disabled = true;
    try {
      const r = await api('/api/shots/capture', { method: 'POST' });
      if (r.ok) toast('已截取并完成本地分析', 'ok');
      else toast(r.error || '暂时无法截图', 'err');
      await refreshStatus();
    } catch (e) { toast(e.message, 'err'); }
    finally { cap.disabled = false; }
  };
  const clearShotsAll = $('#clearShotsAll');
  if (clearShotsAll) clearShotsAll.onclick = async () => {
    if (!confirm('删除全部截图（图片与记录）？')) return;
    try {
      const r = await api('/api/shots/clear', { method: 'POST', body: {} });
      toast(`已删除 ${r.removed || 0} 张`, 'ok');
      await refreshStatus();
    } catch (e) { toast(e.message, 'err'); }
  };
  const openDataDir = $('#openDataDir');
  if (openDataDir) openDataDir.onclick = async () => {
    try { await api('/api/open-data', { method: 'POST' }); } catch (e) { toast(e.message, 'err'); }
  };
  const clearDemo2 = $('#clearDemo2');
  if (clearDemo2) clearDemo2.onclick = async () => {
    if (!confirm('清除演示数据？真实记录不会受影响。')) return;
    try {
      await api('/api/demo/clear', { method: 'POST' });
      toast('演示数据已清除', 'ok');
      await refreshStatus();
      await loadSettings();
    } catch (e) { toast(e.message, 'err'); }
  };
  const clearAllData = $('#clearAllData');
  if (clearAllData) clearAllData.onclick = async () => {
    if (!confirm('这会删除所有会话、截图和复盘，且无法恢复。确定继续？')) return;
    if (!confirm('再确认一次：重置所有记录？')) return;
    try {
      await api('/api/data/clear', { method: 'POST' });
      toast('已重置所有记录', 'ok');
      await refreshStatus();
      Object.keys(S.loaded).forEach((k) => (S.loaded[k] = false));
      await loadSettings();
    } catch (e) { toast(e.message, 'err'); }
  };
}

function settingSwitch(label, desc, key, checked) {
  return `<div class="setting-row">
    <div class="label"><b>${label}</b><span>${desc}</span></div>
    <label class="switch"><input type="checkbox" data-key="${key}" ${checked ? 'checked' : ''}><span class="track"></span></label>
  </div>`;
}

/* ---------------- boot ---------------- */
(async function boot() {
  try {
    if (location.search.includes('static=1')) document.body.classList.add('no-anim');
    S.date = todayStr();
    S.meta = await api('/api/meta');
    S.status = await api('/api/status');
    const hash = (location.hash || '').slice(1);
    if (TAB_ORDER.includes(hash)) S.tab = hash;
    fillShell();
    initShell();
    bindEvents();
    initDesktop();
    await pollLive();
    await go(S.tab, true);
    setInterval(pollLive, 4000);
  } catch (e) {
    $('#view').innerHTML = `<div class="card" style="margin-top:40px"><div class="empty">
      <b>无法连接到时迹服务</b>${esc(e.message)}<br><br>
      请确认后台正在运行：双击项目里的「启动面板.bat」。
    </div></div>`;
  }
})();