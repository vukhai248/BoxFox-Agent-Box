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
    "- A visual holds the picture; tables, pros/cons and lists go in markdown in your reply (it renders cleaner "
    "there).\n"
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
      layout: { padding: { top: 8, right: 16 } },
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

EXAMPLE_STACK = """<style>
.sk,.sd,.sc{display:flex}
.sk{gap:12px;font-family:var(--bf-font-sans)}
.sd{flex-direction:column;align-items:center;gap:4px;font-size:11px;color:var(--bf-text-3)}
.sc{flex-direction:column-reverse;gap:8px;flex:1}
.sc div{padding:8px 12px;border-radius:6px;background:var(--bf-surface-2);border:1px solid var(--bf-border);border-left:4px solid var(--k)}
.sc b{display:block;font-size:13px;font-weight:600;color:var(--bf-text)}
.sc p{margin:2px 0 0;font-size:12px;color:var(--bf-text-2)}
</style>
<div class="bf-card">
<div class="sk">
<div class="sd" aria-label="Chiều dữ liệu từ dưới lên">
  <svg width="16" height="190" viewBox="0 0 16 190" aria-hidden="true"><path d="M8 182V10M3 17l5-9 5 9" fill="none" stroke="var(--bf-accent)" stroke-width="1.6"/></svg>
  <span>Lên</span>
</div>
<div class="sc">
  <div style="--k:var(--bf-k-io)"><b>1. Liên kết</b><p>Ethernet, Wi-Fi, địa chỉ MAC</p></div>
  <div style="--k:var(--bf-k-transform)"><b>2. Mạng</b><p>Gói tin IP, định tuyến giữa các mạng</p></div>
  <div style="--k:var(--bf-k-compute)"><b>3. Giao vận</b><p>TCP/UDP, cổng dịch vụ, độ tin cậy</p></div>
  <div style="--k:var(--bf-k-service)"><b>4. Ứng dụng</b><p>HTTP, DNS, TLS — dữ liệu người dùng</p></div>
</div>
</div>
</div>"""

EXAMPLE_SEQUENCE = """<style>
.q{width:100%;display:block}
.q rect,.q .v{stroke:var(--bf-border-strong);stroke-width:1.2}
.q rect{fill:var(--bf-surface-2)}
.q>path{fill:none;stroke:var(--bf-text-2);stroke-width:1.4;marker-end:url(#m)}
.q .v{stroke-dasharray:4;marker-end:none}
.q .r{stroke-dasharray:5 3;stroke:var(--bf-text-3)}
.q text{font:11.5px var(--bf-font-mono);fill:var(--bf-text-2);text-anchor:middle}
.q .h text{font:600 13px var(--bf-font-sans);fill:var(--bf-text)}
</style>
<div class="bf-card">
<svg class="q" viewBox="0 0 560 250" role="img" aria-label="Trình tự phân giải DNS và tải trang">
<marker id="m" markerWidth="6" markerHeight="6" refX="5" refY="3" orient="auto"><path d="M1 1L6 3 1 5Z" fill="var(--bf-text-2)"/></marker>
<path class="v" d="M90 46V230M280 46V230M470 46V230"/>
<path d="M90 86H274"/><path class="r" d="M280 128H96"/>
<path d="M90 172H464"/><path class="r" d="M470 214H96"/>
<text x="185" y="79">1. Truy vấn DNS</text><text x="185" y="121">2. Địa chỉ IP</text>
<text x="375" y="165">3. GET / (HTTPS)</text><text x="375" y="207">4. 200 OK (HTML)</text>
<rect x="28" y="12" width="124" height="34" rx="6"/><rect x="218" y="12" width="124" height="34" rx="6"/><rect x="408" y="12" width="124" height="34" rx="6"/>
<g class="h"><text x="90" y="34">Trình duyệt</text><text x="280" y="34">DNS resolver</text><text x="470" y="34">Máy chủ</text></g>
</svg>
</div>"""

EXAMPLE_MATRIX = """<style>
.m{font:12px var(--bf-font-sans)}
.m i,.m em{font-style:normal;background:var(--bf-surface-2);border:1px solid var(--bf-border)}
.mx{display:grid;grid-template-columns:48px repeat(5,1fr);gap:4px;text-align:center}
.mx b{color:var(--bf-text-2);font-weight:600;padding:5px 2px}
.mx i,.mx em{font-family:var(--bf-font-mono);padding:6px 2px;border-radius:4px;color:var(--bf-text-3)}
.m em{background:color-mix(in srgb,var(--bf-accent) 24%,var(--bf-surface));color:var(--bf-text);border-color:var(--bf-accent)}
.ml{display:flex;gap:14px;margin-top:8px;font-size:11.5px;color:var(--bf-text-2)}
.ml i,.ml em{display:inline-block;width:10px;height:10px;border-radius:2px;vertical-align:middle;margin-right:4px}
</style>
<div class="bf-card m">
<div class="mx" role="grid" aria-label="Mặt nạ chú ý nhân quả 5×5">
  <b>Q / K</b><b>Tôi</b><b>đọc</b><b>sách</b><b>mỗi</b><b>ngày</b>
  <b>Tôi</b><em>1</em><i>−∞</i><i>−∞</i><i>−∞</i><i>−∞</i>
  <b>đọc</b><em>1</em><em>1</em><i>−∞</i><i>−∞</i><i>−∞</i>
  <b>sách</b><em>1</em><em>1</em><em>1</em><i>−∞</i><i>−∞</i>
  <b>mỗi</b><em>1</em><em>1</em><em>1</em><em>1</em><i>−∞</i>
  <b>ngày</b><em>1</em><em>1</em><em>1</em><em>1</em><em>1</em>
</div>
<div class="ml"><span><em></em>Được phép (j ≤ i)</span><span><i></i>Bị che (−∞)</span></div>
</div>"""

_DIAGRAM_RECIPE = (
    "Topic `diagram`:\n"
    "- No house style: You choose shapes, layout, direction, sizes and colours; there is no BoxFox house shape. "
    "Do not default to rounded capsules in a row.\n"
    "- Pick the layout from the content (mixing is fine):\n"
    "  * Stacked layers (bottom/top): neural blocks (Transformer, CNN), network/OSI or tech stacks.\n"
    "  * Sequence (lifelines + horizontal messages): protocols, auth, handshakes, request/response.\n"
    "  * Grid/matrix: attention weights, causal masks, KV cache growth, state tables.\n"
    "  * Flow (L→R or T→B, branches/loops): pipelines, algorithms, agent loops.\n"
    "  * Topology (nested groups): deployments, networks, reachability.\n"
    "  * Side-by-side columns: 2–4 options that differ in structure (text-only pros/cons go in a markdown table "
    "in chat).\n"
    "  * Timeline: events over time.\n"
    "- Detail follows the question: general questions get key blocks; detailed requests "
    "(\"chi tiết\", \"từng layer\", \"đầy đủ\", shapes) show every real component "
    "(Add & Norm, softmax, residual paths, tensor shapes). No block cap; if crowded, split into tabs, "
    "zoom-in, or visuals per paragraph.\n"
    "- Build it the easy way: HTML (flex/grid) for boxes/text; SVG for connectors, curves, arcs, plots; "
    "or one SVG when geometry matters. Size boxes from content; never clip text.\n"
    "- Legibility: text ≥ 11 px; `var(--bf-font-sans)`/`--bf-font-mono` (Vietnamese-safe); only `var(--bf-*)` "
    "colours; no dead space (SVG viewBox height = content bottom + 20); edges never cross text; edge labels mask "
    "their line. Paint order: groups → edges → labels → nodes. Wrap SVGs > ~640 units in `overflow-x:auto`.\n"
    "- Colour by meaning, with a legend when it carries meaning. Kinds: `--bf-k-io`, `--bf-k-compute`, "
    "`--bf-k-transform`, `--bf-k-service`, `--bf-k-store`, `--bf-k-security`; `--bf-accent` for focus.\n"
    "- Motion only when it explains (direction, order, growth); never every edge. "
    "Respect `prefers-reduced-motion`; `<animateMotion>` is allowed for a flow dot when direction matters.\n"
    "- Optional frame helpers: `data-bf-tabs`/`data-bf-views`/`data-bf-view`, `.bf-tile`, `.bf-kpis`, "
    "`.bf-badge`, `data-status=\"ok|warn|down|off\"`, `data-bf-count`. Steps: click highlights edges, "
    "shows ≤ 3-line detail + `bf.ask(\"Giải thích sâu hơn: …\")`."
)

GUIDE_EXAMPLES: dict[str, str] = {
    "gaussian": EXAMPLE_GAUSSIAN,
    "bar_data": EXAMPLE_BAR_DATA,
    "crcl_ladder": EXAMPLE_CRCL_LADDER,
    "stack": EXAMPLE_STACK,
    "sequence": EXAMPLE_SEQUENCE,
    "matrix": EXAMPLE_MATRIX,
}

TOPICS: dict[str, str] = {
    "chart": (
        "Topic `chart` (Chart.js 4):\n"
        "- Declare `<script src=\"bf-lib:chart\"></script>` for bar, line, scatter, area, pie/doughnut charts.\n"
        "- Always wrap `<canvas>` in `<div style=\"position:relative;height:300px\">` (height 240–380 px) and set "
        "`maintainAspectRatio: false` in `options` so charts never render square.\n"
        "- Set `layout: { padding: { top: 8, right: 16 } }` so end points and the last tick label are not cut, "
        "and for line charts `clip: false` on the dataset.\n"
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
        + "\n\nExamples show three different layouts. Do not copy their look; pick what fits your content.\n\n"
        + "Example 1 (HTML vertical stack, bottom to top — TCP/IP):\n```html\n"
        + EXAMPLE_STACK
        + "\n```\n\nExample 2 (SVG sequence with lifelines — DNS + HTTPS):\n```html\n"
        + EXAMPLE_SEQUENCE
        + "\n```\n\nExample 3 (HTML CSS-grid 5×5 matrix — causal attention mask):\n```html\n"
        + EXAMPLE_MATRIX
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
