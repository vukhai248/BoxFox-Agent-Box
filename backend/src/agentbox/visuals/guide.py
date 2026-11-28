"""On-demand `visual_guide` authoring rules, BoxFox tokens, bf API, and lint-clean examples."""
from __future__ import annotations

from typing import Any

GUIDE_TOPICS = ("chart", "diagram", "interactive", "data", "math")

_CORE_RULES = (
    "BoxFox Interactive Visuals — Core Rules:\n"
    "- Pass an SVG or HTML fragment (no <html>/<head> needed) to `show_visual({title, code, id?})`. "
    "Pass `id` to update an existing visual as v2, v3...\n"
    "- Libraries (bundled offline — never load external URLs): declare only what you use via "
    "`<script src=\"bf-lib:chart\"></script>` (Chart.js 4), `<script src=\"bf-lib:d3\"></script>` (D3 7), "
    "`<script src=\"bf-lib:katex\"></script>` (KaTeX).\n"
    "- Sandbox & lint (blocking; max 2 retries if rejected): NO `http(s)://` or `//` URLs, NO `fetch`, "
    "`XMLHttpRequest`, `WebSocket`, `EventSource`, `navigator.sendBeacon`, `import(`, `eval`, `new Function`, "
    "`document.cookie`, `localStorage`, or `top.`/`parent.` access. Code <= 200 KB; total document with "
    "`<script type=\"application/json\" id=\"bf-data\">` <= 2 MB.\n"
    "- BoxFox CSS tokens (light & dark auto-switch): `var(--bf-bg)`, `var(--bf-surface)`, `var(--bf-surface-2)`, "
    "`var(--bf-border)`, `var(--bf-border-strong)`, `var(--bf-text)`, `var(--bf-text-2)`, `var(--bf-text-3)`, "
    "`var(--bf-accent)`, `var(--bf-on-accent)`, `var(--bf-chart-1)`..`var(--bf-chart-6)`, `var(--bf-grid)`, "
    "`var(--bf-axis)`, `var(--bf-font-sans)`, `var(--bf-font-mono)`. Avoid hard-coded colours and never put "
    "Georgia/Times first (breaks Vietnamese diacritics).\n"
    "- `window.bf` bridge: `bf.theme` ('light'|'dark'), `bf.onTheme(cb)` (re-render canvas/D3 colours), "
    "`bf.state.get()` / `bf.state.set(obj)` (<= 16 KB, persists sliders/tabs), `bf.resize(px)` (auto via "
    "ResizeObserver), `bf.ask(text)` (queues a follow-up question for the user; never auto-sends).\n"
    "- Quality: descriptive title, axis labels with units, visible `<label>` + `<output>` on every range slider, "
    "and always cite the data source under the chart (`<p class=\"bf-source\">Nguồn: ...</p>`)."
)

EXAMPLE_GAUSSIAN = """<script src="bf-lib:d3"></script>
<div class="bf-card">
  <div class="bf-controls">
    <label class="bf-control" for="mu">μ <input id="mu" type="range" min="-3" max="3" step="0.1" value="0"><output id="mu-val">0.0</output></label>
    <label class="bf-control" for="sigma">σ <input id="sigma" type="range" min="0.4" max="2.5" step="0.1" value="1"><output id="sigma-val">1.0</output></label>
    <label class="bf-control" for="k">Vùng ±kσ <select id="k"><option value="1">±1σ (68,3%)</option><option value="2">±2σ (95,4%)</option><option value="3">±3σ (99,7%)</option></select></label>
  </div>
  <svg id="plot" viewBox="0 0 640 280" role="img" aria-label="Phân phối chuẩn Gaussian"></svg>
  <p class="bf-source">Công thức: f(x) = (1 / (σ√2π)) · exp(-(x-μ)² / (2σ²)). Nguồn: Mô hình lý thuyết.</p>
</div>
<script>
const saved = bf.state.get();
const muEl = document.getElementById('mu'), sigEl = document.getElementById('sigma'), kEl = document.getElementById('k');
if (saved.mu != null) muEl.value = saved.mu;
if (saved.sigma != null) sigEl.value = saved.sigma;
if (saved.k != null) kEl.value = saved.k;
const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
const pdf = (x, m, s) => Math.exp(-0.5 * ((x - m) / s) ** 2) / (s * Math.sqrt(2 * Math.PI));
function draw() {
  const m = +muEl.value, s = +sigEl.value, k = +kEl.value;
  document.getElementById('mu-val').textContent = m.toFixed(1);
  document.getElementById('sigma-val').textContent = s.toFixed(1);
  bf.state.set({ mu: m, sigma: s, k });
  const svg = d3.select('#plot'); svg.selectAll('*').remove();
  const x = d3.scaleLinear().domain([-6, 6]).range([48, 616]);
  const y = d3.scaleLinear().domain([0, 1.05]).range([238, 18]);
  const xs = d3.range(-6, 6.05, 0.08);
  const band = xs.filter((v) => v >= m - k * s && v <= m + k * s);
  const area = d3.area().x((d) => x(d)).y0(y(0)).y1((d) => y(pdf(d, m, s)));
  const line = d3.line().x((d) => x(d)).y((d) => y(pdf(d, m, s)));
  svg.append('path').datum(band).attr('d', area).attr('fill', css('--bf-chart-1')).attr('fill-opacity', 0.22);
  svg.append('path').datum(xs).attr('d', line).attr('fill', 'none').attr('stroke', css('--bf-chart-1')).attr('stroke-width', 2.4);
  svg.append('g').attr('transform', 'translate(0,238)').call(d3.axisBottom(x)).attr('color', css('--bf-axis'));
  svg.append('g').attr('transform', 'translate(48,0)').call(d3.axisLeft(y).ticks(5)).attr('color', css('--bf-axis'));
  svg.append('text').attr('x', 332).attr('y', 272).attr('text-anchor', 'middle').attr('fill', css('--bf-text-2')).attr('font-size', 12).text('Giá trị x');
}
[muEl, sigEl, kEl].forEach((el) => el.addEventListener('input', draw));
bf.onTheme(draw); draw();
</script>"""

EXAMPLE_BAR_DATA = """<script src="bf-lib:chart"></script>
<script type="application/json" id="bf-data">
[
  {"khoa": "Nội tổng hợp", "so_don": 142, "sot_don": 6},
  {"khoa": "Tim mạch", "so_don": 118, "sot_don": 3},
  {"khoa": "Nhi", "so_don": 96, "sot_don": 4},
  {"khoa": "Ngoại", "so_don": 84, "sot_don": 2}
]
</script>
<div class="bf-card">
  <div style="position:relative;height:300px"><canvas id="bar"></canvas></div>
  <p class="bf-source">Nguồn: Báo cáo nội bộ tháng 11/2026 (nhúng trong #bf-data).</p>
</div>
<script>
const rows = JSON.parse(document.getElementById('bf-data').textContent);
const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
let chart;
function render() {
  if (chart) chart.destroy();
  chart = new Chart(document.getElementById('bar'), {
    type: 'bar',
    data: {
      labels: rows.map((r) => r.khoa),
      datasets: [{ label: 'Số đơn bị sót', data: rows.map((r) => r.sot_don), backgroundColor: css('--bf-chart-1'), borderRadius: 6 }]
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: { legend: { labels: { color: css('--bf-text') } } },
      scales: {
        x: { ticks: { color: css('--bf-text-2') }, grid: { color: css('--bf-grid') }, title: { display: true, text: 'Khoa lâm sàng', color: css('--bf-text-2') } },
        y: { beginAtZero: true, ticks: { color: css('--bf-text-2') }, grid: { color: css('--bf-grid') }, title: { display: true, text: 'Số đơn (đơn)', color: css('--bf-text-2') } }
      }
    }
  });
}
bf.onTheme(render); render();
</script>"""

EXAMPLE_CRCL_LADDER = """<div class="bf-card">
  <div class="bf-controls">
    <label class="bf-control" for="wt">Cân nặng (kg) <input id="wt" type="range" min="35" max="120" step="1" value="60"><output id="wt-val">60 kg</output></label>
    <label class="bf-control" for="age">Tuổi <input id="age" type="range" min="18" max="90" step="1" value="58"><output id="age-val">58</output></label>
    <label class="bf-control" for="scr">SCr (mg/dL) <input id="scr" type="range" min="0.5" max="4.0" step="0.1" value="1.2"><output id="scr-val">1.2</output></label>
  </div>
  <div id="kpi" class="bf-kpi"></div>
  <table id="ladder"><thead><tr><th>Mức CrCl (mL/phút)</th><th>Gợi ý khoảng liều</th></tr></thead><tbody></tbody></table>
  <button id="ask-btn" type="button">Hỏi tiếp về mức CrCl này</button>
  <p class="bf-source">Công thức Cockcroft-Gault (nam; nữ ×0,85). Chỉ minh họa tham khảo, cần đối chiếu tờ hướng dẫn thuốc.</p>
</div>
<script>
const tiers = [
  { min: 60, label: '≥ 60', dose: 'Liều chuẩn (100%)' },
  { min: 30, label: '30 – 59', dose: 'Giảm 25–50% hoặc kéo giãn khoảng cách' },
  { min: 15, label: '15 – 29', dose: 'Giảm 50–75%, theo dõi sát nồng độ' },
  { min: 0, label: '< 15', dose: 'Tránh dùng hoặc hiệu chỉnh theo lọc máu' }
];
const wt = document.getElementById('wt'), age = document.getElementById('age'), scr = document.getElementById('scr');
const saved = bf.state.get();
if (saved.wt) wt.value = saved.wt; if (saved.age) age.value = saved.age; if (saved.scr) scr.value = saved.scr;
let lastCrcl = 0;
function update() {
  const w = +wt.value, a = +age.value, c = +scr.value;
  document.getElementById('wt-val').textContent = w + ' kg';
  document.getElementById('age-val').textContent = String(a);
  document.getElementById('scr-val').textContent = c.toFixed(1);
  bf.state.set({ wt: w, age: a, scr: c });
  lastCrcl = ((140 - a) * w) / (72 * c);
  const activeIdx = tiers.findIndex((t) => lastCrcl >= t.min);
  document.getElementById('kpi').textContent = 'CrCl ước tính: ' + lastCrcl.toFixed(1) + ' mL/phút';
  const tb = document.querySelector('#ladder tbody');
  tb.innerHTML = tiers.map((t, i) => '<tr' + (i === activeIdx ? ' class="bf-active-row"' : '') + '><td>' + t.label + '</td><td>' + t.dose + '</td></tr>').join('');
}
[wt, age, scr].forEach((el) => el.addEventListener('input', update));
document.getElementById('ask-btn').addEventListener('click', () => bf.ask('Với CrCl ≈ ' + lastCrcl.toFixed(1) + ' mL/phút (cân nặng ' + wt.value + ' kg), hãy kiểm tra liều cụ thể cho bệnh nhân này.'));
update();
</script>"""

EXAMPLE_ARCH_TABS = """<style>
.bt-bar{display:grid;grid-template-columns:repeat(3,1fr);gap:6px;padding:4px;border-radius:999px;background:var(--bf-surface-2);border:1px solid var(--bf-border);margin-bottom:12px}
.bt{border:1px solid transparent;border-radius:999px;background:transparent;color:var(--bf-text-2);font-family:var(--bf-font-sans);font-size:13px;font-weight:500;padding:8px 10px;cursor:pointer}
.bt[aria-selected="true"]{border-color:var(--bf-accent);background:var(--bf-surface);color:var(--bf-text)}
.bw svg{min-width:640px;width:100%;height:auto;display:block}
.bv{display:none}
.bv.on{display:inline}
.bg{fill:none;stroke:var(--bf-border);stroke-width:1.25;stroke-dasharray:5 4}
.bgl{font-family:var(--bf-font-mono);font-size:11px;font-style:italic;fill:var(--bf-text-3)}
.bn{fill:var(--bf-surface-2);stroke:var(--bf-border-strong);stroke-width:1.25}
.bnf{fill:color-mix(in srgb,var(--bf-accent) 28%,var(--bf-surface));stroke:var(--bf-accent);stroke-width:1.25}
.bnt{font-family:var(--bf-font-sans);font-size:15px;font-weight:600;fill:var(--bf-text);text-anchor:middle}
.bns{font-family:var(--bf-font-mono);font-size:12px;fill:var(--bf-text-2);text-anchor:middle}
.be{fill:none;stroke:var(--bf-text-3);stroke-width:1.4;stroke-dasharray:2 4;marker-end:url(#arr)}
.bp{fill:var(--bf-surface);stroke:var(--bf-border);stroke-width:1}
.bel{font-family:var(--bf-font-mono);font-size:11.5px;fill:var(--bf-text-2);text-anchor:middle;dominant-baseline:central}
.bf-flow-dot{fill:var(--bf-accent)}
@media (prefers-reduced-motion:reduce){.bf-flow-dot{display:none}}
</style>
<div class="bf-card">
  <div class="bt-bar" role="tablist" aria-label="Mô hình triển khai MCP server">
    <button class="bt" type="button" role="tab" aria-selected="true">Local (stdio)</button>
    <button class="bt" type="button" role="tab" aria-selected="false">1 máy chủ (Docker)</button>
    <button class="bt" type="button" role="tab" aria-selected="false">2 máy chủ (VPC)</button>
  </div>
  <div class="bw" style="overflow-x:auto">
    <svg viewBox="0 0 720 440" role="img" aria-label="So sánh 3 mô hình triển khai MCP server">
      <defs>
        <marker id="arr" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
          <path d="M1,1.5 L9,5 L1,8.5 Z" fill="var(--bf-text-3)"/>
        </marker>
      </defs>
      <g class="bv on">
        <rect class="bg" x="24" y="36" width="672" height="368" rx="14"/>
        <text class="bgl" x="40" y="56">Local Machine · 127.0.0.1</text>
        <path id="e0-1" class="be" d="M260 140 L452 140"/>
        <path id="e0-2" class="be" d="M554 176 L554 288"/>
        <circle class="bf-flow-dot" r="3.2"><animateMotion dur="1.8s" repeatCount="indefinite" begin="0s"><mpath href="#e0-1"/></animateMotion></circle>
        <circle class="bf-flow-dot" r="3.2"><animateMotion dur="1.8s" repeatCount="indefinite" begin="0.45s"><mpath href="#e0-2"/></animateMotion></circle>
        <rect class="bp" x="304" y="130" width="104" height="20" rx="10"/><text class="bel" x="356" y="140">stdio · pipe</text>
        <rect class="bp" x="506" y="222" width="96" height="20" rx="10"/><text class="bel" x="554" y="232">TCP :5432</text>
        <rect class="bn" x="64" y="104" width="196" height="72" rx="36"/><text class="bnt" x="162" y="134">Agent</text><text class="bns" x="162" y="154">CLI / Host process</text>
        <rect class="bnf" x="456" y="104" width="196" height="72" rx="36"/><text class="bnt" x="554" y="134">MCP server</text><text class="bns" x="554" y="154">Local subprocess</text>
        <rect class="bn" x="456" y="292" width="196" height="72" rx="36"/><text class="bnt" x="554" y="322">Database</text><text class="bns" x="554" y="342">Local :5432</text>
      </g>
      <g class="bv">
        <rect class="bg" x="24" y="148" width="672" height="278" rx="14"/>
        <text class="bgl" x="40" y="168">1 Server · Docker Host</text>
        <rect class="bg" x="372" y="170" width="304" height="238" rx="14"/>
        <text class="bgl" x="388" y="190">Docker Internal Network</text>
        <path id="e1-1" class="be" d="M138 84 L138 206"/>
        <path id="e1-2" class="be" d="M232 244 L422 244"/>
        <path id="e1-3" class="be" d="M524 278 L524 320"/>
        <circle class="bf-flow-dot" r="3.2"><animateMotion dur="1.8s" repeatCount="indefinite" begin="0s"><mpath href="#e1-1"/></animateMotion></circle>
        <circle class="bf-flow-dot" r="3.2"><animateMotion dur="1.8s" repeatCount="indefinite" begin="0.45s"><mpath href="#e1-2"/></animateMotion></circle>
        <circle class="bf-flow-dot" r="3.2"><animateMotion dur="1.8s" repeatCount="indefinite" begin="0.9s"><mpath href="#e1-3"/></animateMotion></circle>
        <rect class="bp" x="88" y="106" width="100" height="20" rx="10"/><text class="bel" x="138" y="116">HTTPS :443</text>
        <rect class="bp" x="252" y="234" width="100" height="20" rx="10"/><text class="bel" x="302" y="244">HTTP :8000</text>
        <rect class="bp" x="476" y="290" width="96" height="20" rx="10"/><text class="bel" x="524" y="300">TCP :5432</text>
        <rect class="bn" x="44" y="16" width="188" height="68" rx="34"/><text class="bnt" x="138" y="44">Agent</text><text class="bns" x="138" y="64">Client · Internet</text>
        <rect class="bn" x="44" y="210" width="188" height="68" rx="34"/><text class="bnt" x="138" y="238">Reverse proxy</text><text class="bns" x="138" y="258">TLS :443</text>
        <rect class="bnf" x="426" y="210" width="196" height="68" rx="34"/><text class="bnt" x="524" y="238">MCP server</text><text class="bns" x="524" y="258">Container :8000</text>
        <rect class="bn" x="426" y="324" width="196" height="68" rx="34"/><text class="bnt" x="524" y="352">Database</text><text class="bns" x="524" y="372">Container :5432</text>
      </g>
      <g class="bv">
        <rect class="bg" x="20" y="144" width="680" height="284" rx="14"/>
        <text class="bgl" x="36" y="164">VPC · Isolated Network</text>
        <rect class="bg" x="36" y="176" width="220" height="122" rx="14"/>
        <text class="bgl" x="52" y="196">Public Subnet · Host 1</text>
        <rect class="bg" x="408" y="176" width="276" height="236" rx="14"/>
        <text class="bgl" x="424" y="196">Private Subnet · SG-MCP</text>
        <path id="e2-1" class="be" d="M146 84 L146 208"/>
        <path id="e2-2" class="be" d="M240 246 L444 246"/>
        <path id="e2-3" class="be" d="M546 280 L546 324"/>
        <circle class="bf-flow-dot" r="3.2"><animateMotion dur="1.8s" repeatCount="indefinite" begin="0s"><mpath href="#e2-1"/></animateMotion></circle>
        <circle class="bf-flow-dot" r="3.2"><animateMotion dur="1.8s" repeatCount="indefinite" begin="0.45s"><mpath href="#e2-2"/></animateMotion></circle>
        <circle class="bf-flow-dot" r="3.2"><animateMotion dur="1.8s" repeatCount="indefinite" begin="0.9s"><mpath href="#e2-3"/></animateMotion></circle>
        <rect class="bp" x="96" y="104" width="100" height="20" rx="10"/><text class="bel" x="146" y="114">HTTPS :443</text>
        <rect class="bp" x="262" y="236" width="140" height="20" rx="10"/><text class="bel" x="332" y="246">HTTP :8000 + Token</text>
        <rect class="bp" x="498" y="294" width="96" height="20" rx="10"/><text class="bel" x="546" y="304">TCP :5432</text>
        <rect class="bn" x="52" y="16" width="188" height="68" rx="34"/><text class="bnt" x="146" y="44">Agent</text><text class="bns" x="146" y="64">Client · Internet</text>
        <rect class="bn" x="52" y="212" width="188" height="68" rx="34"/><text class="bnt" x="146" y="240">Reverse proxy</text><text class="bns" x="146" y="260">DMZ · TLS :443</text>
        <rect class="bnf" x="448" y="212" width="196" height="68" rx="34"/><text class="bnt" x="546" y="240">MCP server</text><text class="bns" x="546" y="260">Host 2 · :8000</text>
        <rect class="bn" x="448" y="328" width="196" height="68" rx="34"/><text class="bnt" x="546" y="356">Database</text><text class="bns" x="546" y="376">Private :5432</text>
      </g>
    </svg>
  </div>
</div>
<script>
const tabs = [...document.querySelectorAll('.bt')];
const views = [...document.querySelectorAll('.bv')];
function show(idx, save) {
  const n = Math.max(0, Math.min(views.length - 1, Number(idx) || 0));
  tabs.forEach((b, i) => b.setAttribute('aria-selected', String(i === n)));
  views.forEach((g, i) => g.classList.toggle('on', i === n));
  if (save) bf.state.set({ tab: n });
}
tabs.forEach((b, i) => b.addEventListener('click', () => show(i, true)));
show((bf.state.get() || {}).tab, false);
</script>"""

_DIAGRAM_RECIPE = (
    "Topic `diagram` (Architecture, flows, pipelines, comparisons):\n"
    "- Canvas: inline SVG with `viewBox=\"0 0 720 H\"` (1 unit ≈ 1 px in chat; height 300–460 per view). "
    "Wrap in `<div style=\"overflow-x:auto\">` with `svg{min-width:640px;width:100%;height:auto}` so text stays ≥ 11 px on narrow chat.\n"
    "- Text sizes (viewBox units, nothing below 11): node title 15 / weight 600 / `var(--bf-text)`; "
    "node subtitle 12 / `var(--bf-font-mono)` / `var(--bf-text-2)`; edge label 11.5 mono; "
    "group label 11 mono italic `var(--bf-text-3)`. Vietnamese-safe (`var(--bf-font-sans)` / `var(--bf-font-mono)`).\n"
    "- Nodes: pill `rx = height/2`, size 170–210 × 64–84, fill `var(--bf-surface-2)`, stroke `var(--bf-border-strong)` 1.25. "
    "One focus node: fill `color-mix(in srgb, var(--bf-accent) 28%, var(--bf-surface))`, stroke `var(--bf-accent)`. Max 7 nodes/view.\n"
    "- Groups: `<rect rx=\"14\" fill=\"none\" stroke=\"var(--bf-border)\" stroke-dasharray=\"5 4\">`, padding ≥ 16, label inside top-left.\n"
    "- Edges: orthogonal or straight paths with ≥ 20 px clearance from nodes; stroke `var(--bf-text-3)` width 1.4, "
    "`stroke-dasharray=\"2 4\"`; arrowhead `<marker>` filled `var(--bf-text-3)`.\n"
    "- Edge labels: pill `<rect height=\"20\" rx=\"10\" fill=\"var(--bf-surface)\" stroke=\"var(--bf-border)\">` centred on the "
    "path midpoint to mask the line. Short text: `HTTPS :443`, `TCP :5432`.\n"
    "- Flow motion: one `<circle class=\"bf-flow-dot\" r=\"3.2\" fill=\"var(--bf-accent)\">` per edge with "
    "`<animateMotion dur=\"1.8s\" repeatCount=\"indefinite\" begin=\"{i*0.45}s\"><mpath href=\"#edge-i\"/></animateMotion>` "
    "in data-flow order. Add `@media (prefers-reduced-motion: reduce){ .bf-flow-dot{display:none} }`.\n"
    "- Options/modes: segmented control above the SVG (`role=\"tablist\"`, equal-width buttons, `border-radius:999px`, "
    "active = 1px `var(--bf-accent)` outline + `var(--bf-text)`, inactive `var(--bf-text-2)`). "
    "Each mode is a `<g>` shown or hidden; save active tab with `bf.state.set({tab})` and restore on load.\n"
    "- Steps: when nodes are steps, clicking one highlights its incoming/outgoing edges (solid, `var(--bf-accent)`) and dims "
    "the rest to 0.35. Show ≤ 3 lines in a detail panel with one `bf.ask(\"Giải thích sâu hơn: …\")` button.\n"
    "- Dark & light: only `var(--bf-*)` colours; call `bf.onTheme` only when colours are computed in JS."
)

GUIDE_EXAMPLES: dict[str, str] = {
    "gaussian": EXAMPLE_GAUSSIAN,
    "bar_data": EXAMPLE_BAR_DATA,
    "crcl_ladder": EXAMPLE_CRCL_LADDER,
    "arch_tabs": EXAMPLE_ARCH_TABS,
}

TOPICS: dict[str, str] = {
    "chart": (
        "Topic `chart` (Chart.js 4):\n"
        "- Declare `<script src=\"bf-lib:chart\"></script>` for bar, line, scatter, area, pie/doughnut charts.\n"
        "- Always wrap `<canvas>` in `<div style=\"position:relative;height:300px\">` (height 240–380 px) and set "
        "`maintainAspectRatio: false` in `options` so charts never render square.\n"
        "- Start the y axis at 0 (`scales.y.beginAtZero: true`) for bar charts. Show at most 12 categories before grouping the rest.\n"
        "- Always set explicit axis titles with units (`scales.x.title`, `scales.y.title`) and read colours from "
        "`getComputedStyle(document.documentElement)` (`--bf-chart-1..6`, `--bf-text`, `--bf-text-2`, `--bf-grid`).\n"
        "- Re-render on `bf.onTheme(...)` so light/dark switches update ticks and grid lines cleanly.\n"
        "- Cite the data source under the chart (`<p class=\"bf-source\">...`).\n\n"
        "Example (bar chart from embedded JSON):\n```html\n" + EXAMPLE_BAR_DATA + "\n```"
    ),
    "data": (
        "Topic `data` (Embedded structured data & View Data table):\n"
        "- Whenever a visual plots real numbers from files/queries, embed the dataset in "
        "`<script type=\"application/json\" id=\"bf-data\">[...]</script>` (array of row objects or "
        "`{\"columns\": [...], \"rows\": [...]}`). BoxFox automatically adds a 'View data' table button.\n"
        "- Total document including `#bf-data` must stay <= 2 MB (summarize/aggregate larger tables first); "
        "non-data HTML/CSS/JS code must stay <= 200 KB.\n"
        "- Always cite the source and date/filter of the data under the chart (`<p class=\"bf-source\">`).\n"
        "- Never fetch live URLs inside the visual — query with agent tools first, then embed."
    ),
    "interactive": (
        "Topic `interactive` (Sliders, state persistence, bf.ask):\n"
        "- Give every `<input type=\"range\">` a visible `<label>` and live `<output>` showing units.\n"
        "- Persist control values with `bf.state.set({...})` and restore on load with `bf.state.get()` (<= 16 KB JSON).\n"
        "- Use `bf.ask(text)` on action buttons to queue a follow-up question into the owner's notes queue (it never auto-sends).\n"
        "- Layout auto-resizes via ResizeObserver, or call `bf.resize(px)` after dynamic transitions.\n\n"
        "Example (CrCl dose ladder with weight slider):\n```html\n" + EXAMPLE_CRCL_LADDER + "\n```"
    ),
    "math": (
        "Topic `math` (Distributions, curves, KaTeX formulas):\n"
        "- Use `<script src=\"bf-lib:d3\"></script>` for custom mathematical plots (Gaussian, binomial, ROC, shading) "
        "and `<script src=\"bf-lib:katex\"></script>` for rendered LaTeX (`katex.render(tex, el, {throwOnError:false})`).\n"
        "- Keep SVG `viewBox` responsive (e.g. `viewBox=\"0 0 640 280\"`), label axes clearly, and re-tint on `bf.onTheme`.\n\n"
        "Example (Gaussian with μ/σ sliders and μ±kσ shading):\n```html\n" + EXAMPLE_GAUSSIAN + "\n```"
    ),
    "diagram": (
        _DIAGRAM_RECIPE
        + "\n\nExample (3-mode architecture comparison):\n```html\n"
        + EXAMPLE_ARCH_TABS
        + "\n```"
    ),
}


def get_guide(topics: list[str] | str | None = None) -> dict[str, Any]:
    """Return the core authoring rules plus the requested topic guides."""
    if topics is None:
        selected: list[str] = []
    elif isinstance(topics, str):
        selected = [topics]
    else:
        selected = list(topics)
    sections = [_CORE_RULES]
    chosen: list[str] = []
    for topic in selected:
        if topic in TOPICS and topic not in chosen:
            chosen.append(topic)
            sections.append(TOPICS[topic])
    return {
        "topics": chosen or ["core"],
        "availableTopics": list(GUIDE_TOPICS),
        "guide": "\n\n".join(sections),
    }
