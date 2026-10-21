/**
 * 图表渲染验证 —— 用 jsdom 真实加载报告页 HTML + ECharts + charts.js，
 * 确认雷达图/柱状图能真正初始化（而不是只做静态字符串检查）。
 *
 * 运行：
 *   NODE_PATH=C:/Users/ADMIN/.workbuddy/binaries/node/workspace/node_modules \
 *   node tools/verify_charts.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM, VirtualConsole } = require('jsdom');

const ROOT = path.resolve(__dirname, '..');
const STATIC = path.join(ROOT, 'static');

// ---------- 1. 构造一个含报告页关键结构的 DOM ----------
const DATA = {
    rule: { skill_score: 2.7, experience_score: 0, education_score: 15, understanding_score: 0 },
    llm: { skill_score: 30, experience_score: 18, education_score: 15, understanding_score: 17 },
    fused: { skill_score: 28.1, experience_score: 16.9, education_score: 4.1, understanding_score: 17 }
};

const html = `<!DOCTYPE html><html><head></head><body>
  <div id="radar-0" data-chart="radar" data-source="radar-data-0" style="width:600px;height:300px;"></div>
  <div id="bar-0" data-chart="bar" data-source="bar-data-0" style="width:600px;height:300px;"></div>
  <script type="application/json" id="radar-data-0">${JSON.stringify(DATA)}</script>
  <script type="application/json" id="bar-data-0">${JSON.stringify(DATA)}</script>
</body></html>`;

const errors = [];
const vc = new VirtualConsole();
vc.on('jsdomError', e => errors.push('jsdomError: ' + e.message));
vc.on('error', (...a) => errors.push('console.error: ' + a.join(' ')));

const dom = new JSDOM(html, {
    runScripts: 'dangerously',
    pretendToBeVisual: true,
    virtualConsole: vc,
    url: 'http://127.0.0.1:5000/report'
});
const { window } = dom;

// jsdom 没有 canvas 实现，ECharts 绘图会失败 —— 用桩替代，
// 这样能验证「ECharts 加载 → option 构建 → setOption 调用」整条链路。
const calls = [];
function makeCanvasStub() {
    return {
        width: 600, height: 300,
        getContext: () => ({
            measureText: () => ({ width: 10 }),
            fillText() {}, strokeText() {},
            save() {}, restore() {}, scale() {}, translate() {}, rotate() {},
            clearRect() {}, fillRect() {}, strokeRect() {}, beginPath() {},
            closePath() {}, moveTo() {}, lineTo() {}, bezierCurveTo() {},
            quadraticCurveTo() {}, arc() {}, rect() {}, fill() {}, stroke() {},
            clip() {}, isPointInPath: () => false, drawImage() {},
            setTransform() {}, transform() {}, createLinearGradient: () => ({ addColorStop() {} }),
            createRadialGradient: () => ({ addColorStop() {} }),
            putImageData() {}, getImageData: () => ({ data: [] }),
            createPattern: () => ({}), setLineDash() {}, getLineDash: () => []
        }),
        style: {},
        addEventListener() {}, removeEventListener() {},
        setAttribute() {}, getAttribute: () => null,
        getBoundingClientRect: () => ({ width: 600, height: 300, top: 0, left: 0, right: 600, bottom: 300 })
    };
}

window.HTMLCanvasElement.prototype.getContext = function () {
    return makeCanvasStub().getContext();
};
window.HTMLCanvasElement.prototype.toDataURL = () => 'data:image/png;base64,';
// 强制容器有尺寸（jsdom 默认全 0）
Object.defineProperties(window.HTMLElement.prototype, {
    clientWidth: { get() { return 600; } },
    clientHeight: { get() { return 300; } },
    offsetWidth: { get() { return 600; } },
    offsetHeight: { get() { return 300; } }
});
window.requestAnimationFrame = cb => setTimeout(() => cb(Date.now()), 16);
window.cancelAnimationFrame = id => clearTimeout(id);

// ---------- 2. 注入 ECharts ----------
const echartsCode = fs.readFileSync(path.join(STATIC, 'vendor', 'echarts.min.js'), 'utf8');
const echartsScript = window.document.createElement('script');
echartsScript.textContent = echartsCode;
window.document.head.appendChild(echartsScript);

console.log('ECharts 加载后 window.echarts:', typeof window.echarts);
if (!window.echarts) {
    console.error('FAIL: ECharts 未挂载到 window');
    process.exit(1);
}
console.log('ECharts version:', window.echarts.version);

// 记录 setOption 调用
const origSetOption = window.echarts.init.bind(window.echarts);
window.echarts.init = function (dom, ...rest) {
    const inst = origSetOption(dom, ...rest);
    const so = inst.setOption.bind(inst);
    inst.setOption = function (option, notMerge) {
        calls.push({ domId: dom.id, option });
        return so(option, notMerge);
    };
    return inst;
};

// ---------- 3. 注入 charts.js 并触发 DOMContentLoaded ----------
const chartsCode = fs.readFileSync(path.join(STATIC, 'js', 'charts.js'), 'utf8');
const chartsScript = window.document.createElement('script');
chartsScript.textContent = chartsCode;
window.document.body.appendChild(chartsScript);

window.document.dispatchEvent(new window.Event('DOMContentLoaded', { bubbles: true }));

// ---------- 4. 校验结果 ----------
console.log('\n--- setOption 调用记录 ---');
calls.forEach(c => {
    const s = c.option.series && c.option.series[0];
    const isRadar = s && s.type === 'radar';
    const indicators = c.option.radar && c.option.radar.indicator;
    const dataVals = isRadar && s.data
        ? s.data.map(d => ({ name: d.name, value: d.value })) : null;
    console.log(`容器 #${c.domId}: type=${s && s.type}` +
        (isRadar ? ` 维度数=${indicators.length} ${indicators.map(i => i.name).join('/')}` : '') +
        (dataVals ? `\n   数据: ${JSON.stringify(dataVals)}` : ''));
});

const radarCall = calls.find(c => c.option.series[0].type === 'radar');
const barCall = calls.find(c => c.option.series[0].type === 'bar');

let ok = true;
console.log('\n--- 校验 ---');

if (!radarCall) { console.error('FAIL: 雷达图未渲染'); ok = false; }
else {
    const s = radarCall.option.series[0];
    const ind = radarCall.option.radar.indicator;
    console.log(`PASS: 雷达图已渲染，${ind.length} 个维度`);
    console.log(`  维度: ${ind.map(i => i.name + '(max ' + i.max + ')').join(', ')}`);
    console.log(`  通道数: ${s.data.length} (${s.data.map(d => d.name).join(', ')})`);
    if (s.data.length !== 3) { console.error('FAIL: 应有 3 条通道曲线'); ok = false; }
    // 归一化校验：规则通道 skill 2.7/40 = 6.75%
    const ruleSkill = s.data[0].value[0];
    const expect = Math.round((2.7 / 40) * 1000) / 10;
    console.log(`  归一化校验: 规则/技能 = ${ruleSkill}（期望 ${expect}）`);
    if (Math.abs(ruleSkill - expect) > 0.05) {
        console.error('FAIL: 归一化数值不符'); ok = false;
    } else { console.log('  PASS: 归一化正确'); }
}

if (!barCall) { console.error('FAIL: 柱状图未渲染'); ok = false; }
else {
    const series = barCall.option.series;   // bar 的 series 是数组
    console.log(`PASS: 柱状图已渲染，${series.length} 个系列 (${series.map(x => x.name).join(', ')})`);
    if (series.length !== 3) { console.error('FAIL: 应有 3 个系列'); ok = false; }
    const first = series[0];
    console.log(`  X 轴类目: ${(barCall.option.xAxis.data || []).join(', ')}`);
    console.log(`  规则通道数据: ${JSON.stringify(first.data)}`);
    if (!Array.isArray(first.data) || first.data.length !== 4) {
        console.error('FAIL: 柱状图数据维度数不符'); ok = false;
    }
}

if (errors.length) {
    console.log('\n控制台错误:');
    errors.forEach(e => console.log('  ' + e));
    ok = false;
}

console.log(ok ? '\n全部通过：ECharts 离线加载 + 雷达图/柱状图渲染正常。'
               : '\n存在失败项，见上。');
process.exit(ok ? 0 : 1);
