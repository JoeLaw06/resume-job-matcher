/**
 * static/js/charts.js —— 数据可视化模块（基于离线 ECharts 5.5.1）
 *
 * 【为什么必须有这个文件】
 * 答辩要展示「双通道融合」的核心机制，光有表格不够直观。
 * 雷达图能一眼看出：规则通道在哪些维度弱、AI 通道补上了什么、
 * 融合结果落在哪里 —— 这是整个系统的技术亮点，必须可视化呈现。
 *
 * 【离线约束 —— 答辩现场不能依赖 CDN】
 * ECharts 随包携带在 static/vendor/echarts.min.js（见 build.spec 的 static 目录），
 * 页面用 <script src="{{ url_for('static', filename='vendor/echarts.min.js') }}"></script>
 * 引入。**绝不能写 CDN 地址** —— 答辩现场断网就白板，
 * 这与 D-001「断网必须降级」的底线一致。
 *
 * 【数据来源】
 * 模板把维度数据以 JSON 注入到 <script type="application/json" id="..."> 里，
 * 本模块读 JSON 渲染。这样避免在 JS 里拼接模板字符串导致的转义问题，
 * 也避免用 Jinja 渲染 JS 字面量导致的 XSS 风险。
 *
 * 【降级策略】
 * 若 ECharts 未能加载（文件缺失等），本模块静默退出，
 * 页面的表格与文字说明仍完整可读 —— 可视化是增强，不是唯一信息源。
 */
(function () {
    'use strict';

    // ============ 通用工具 ============

    /** 读取模板注入的 JSON 数据块 */
    function readJson(id) {
        var el = document.getElementById(id);
        if (!el) { return null; }
        try {
            return JSON.parse(el.textContent || el.innerText || 'null');
        } catch (e) {
            console.warn('[charts] 解析 ' + id + ' 失败：', e);
            return null;
        }
    }

    /** ECharts 是否可用（未加载时静默降级） */
    function echartsReady() {
        return typeof window.echarts !== 'undefined';
    }

    /**
     * 统一的图表主题配置
     *
     * 【配色出处】照抄原始效果图 a-report.html 的图表配色：
     *   规则算法 #2b7fff（电光蓝）、AI 语义 #7c5cf0（紫）、融合 #12a150（绿）
     * 这三个值与 sd/tokens.css 的 --sd-chan-* 一致，也与报告页
     * 四维明细表里的条形图颜色一致 —— 全站同一套通道色。
     */
    var PALETTE = {
        rule: '#2b7fff',        // 规则算法通道
        llm: '#7c5cf0',         // AI 语义通道
        fused: '#12a150',       // 融合结果
        axis: '#eceef2',
        label: '#6b6b78',
        label2: '#9a9aa6',
        split: '#f0f0f3',
        areaA: '#fff',
        areaB: '#fafbfc'
    };

    var DIM_MAX = {
        skill_score: 40,
        experience_score: 25,
        education_score: 15,
        understanding_score: 20
    };

    var DIM_NAMES = {
        skill_score: '技能匹配度',
        experience_score: '经历相关度',
        education_score: '学历门槛',
        understanding_score: '岗位理解'
    };

    /** 容器不存在时安全退出 */
    function ensureContainer(elId) {
        var el = document.getElementById(elId);
        if (!el) {
            console.warn('[charts] 容器 #' + elId + ' 不存在，跳过渲染');
            return null;
        }
        if (!el.clientWidth && !el.clientHeight) {
            console.warn('[charts] 容器 #' + elId + ' 尺寸为 0（可能未显示），跳过渲染');
            return null;
        }
        return el;
    }

    /**
     * 记录「已注册的图表」以便在容器从隐藏变为显示时重绘。
     *
     * 【为什么需要这个机制】
     * 报告页有多岗位结果，用 tab 切换。默认只有第一个 panel 是 active，
     * 其余 panel 的 CSS 是 display:none。**ECharts 在 display:none 的容器上
     * 初始化会拿到 0 宽高，画出来是空白** —— 这是 ECharts 最常见的坑。
     * 解决办法：切换 tab 后调用 ChartKit.refreshVisible() 重绘当前可见的图。
     */
    var registry = [];

    function register(node, type, data) {
        registry.push({ node: node, type: type, data: data });
    }

    /** 重绘当前可见容器里的所有图表（切换 tab 后调用） */
    function refreshVisible() {
        if (!echartsReady()) { return; }
        registry.forEach(function (item) {
            if (!item.node.clientWidth) { return; }  // 仍隐藏，跳过
            var inst = window.echarts.getInstanceByDom(item.node);
            if (inst) {
                inst.resize();
            } else {
                renderByType(item.node, item.type, item.data);
            }
        });
    }

    function renderByType(node, type, data) {
        if (type === 'radar') { return renderRadar(node.id, data); }
        if (type === 'bar') { return renderBar(node.id, data); }
        if (type === 'skills') { return renderSkills(node.id, data); }
        return null;
    }

    /**
     * 初始化（并复用）一个 ECharts 实例。
     * 同一容器重复调用不会重复创建，避免内存泄漏与事件重复绑定。
     */
    function getInstance(dom, option) {
        var inst = window.echarts.getInstanceByDom(dom);
        if (!inst) {
            inst = window.echarts.init(dom);
        }
        inst.setOption(option, true);
        return inst;
    }

    // ============ 雷达图：双通道四维对比 ============

    /**
     * 渲染双通道雷达图。
     * @param {string} elId      容器元素 id
     * @param {object} data      { rule:{}, llm:{}, fused:{}, job:'', score:{} }
     */
    function renderRadar(elId, data) {
        if (!echartsReady() || !data) { return null; }
        var dom = ensureContainer(elId);
        if (!dom) { return null; }

        var dims = Object.keys(DIM_NAMES);

        // 各通道按「占该维度满分的百分比」归一化到 0~100，
        // 否则不同满分的维度（40/25/15/20）画在同一个雷达图上会失真。
        function toPercent(src) {
            return dims.map(function (d) {
                var v = (src && src[d]) || 0;
                return Math.round((v / DIM_MAX[d]) * 1000) / 10;
            });
        }

        var option = {
            tooltip: {
                trigger: 'item',
                formatter: function (p) {
                    return p.name + '：' + p.value + '%<br/>（占该维度满分的比例）';
                }
            },
            legend: {
                data: ['规则算法', 'AI 语义评估', '融合结果'],
                bottom: 0,
                itemWidth: 14,
                itemHeight: 10,
                textStyle: { color: PALETTE.label, fontSize: 12 }
            },
            radar: {
                indicator: dims.map(function (d) {
                    return { name: DIM_NAMES[d], max: 100 };
                }),
                radius: '62%',
                center: ['50%', '46%'],
                splitNumber: 4,
                axisName: { color: PALETTE.label, fontSize: 12 },
                splitArea: { areaStyle: { color: [PALETTE.areaA, PALETTE.areaB] } },
                axisLine: { lineStyle: { color: PALETTE.axis } },
                splitLine: { lineStyle: { color: PALETTE.axis } }
            },
            series: [{
                type: 'radar',
                symbolSize: 4,
                data: [
                    {
                        name: '规则算法',
                        value: toPercent(data.rule),
                        lineStyle: { color: PALETTE.rule, width: 2 },
                        itemStyle: { color: PALETTE.rule },
                        areaStyle: { color: PALETTE.rule, opacity: 0.12 }
                    },
                    {
                        name: 'AI 语义评估',
                        value: toPercent(data.llm),
                        lineStyle: { color: PALETTE.llm, width: 2 },
                        itemStyle: { color: PALETTE.llm },
                        areaStyle: { color: PALETTE.llm, opacity: 0.10 }
                    },
                    {
                        name: '融合结果',
                        value: toPercent(data.fused),
                        lineStyle: { color: PALETTE.fused, width: 2.5 },
                        itemStyle: { color: PALETTE.fused },
                        areaStyle: { color: PALETTE.fused, opacity: 0.14 }
                    }
                ]
            }]
        };

        var inst = getInstance(dom, option);

        // 窗口尺寸变化时重绘（否则雷达图会变形）
        window.addEventListener('resize', function () {
            inst.resize();
        });

        return inst;
    }

    // ============ 柱状图：各维度得分对比 ============

    /**
     * 渲染维度得分柱状图（三通道并排）。
     * @param {string} elId 容器 id
     * @param {object} data 同 radar
     */
    function renderBar(elId, data) {
        if (!echartsReady() || !data) { return null; }
        var dom = ensureContainer(elId);
        if (!dom) { return null; }

        var dims = Object.keys(DIM_NAMES);

        function series(name, color, src) {
            return {
                name: name,
                type: 'bar',
                barMaxWidth: 26,
                itemStyle: { color: color },
                data: dims.map(function (d) {
                    return (src && src[d]) || 0;
                })
            };
        }

        var option = {
            tooltip: {
                trigger: 'axis',
                axisPointer: { type: 'shadow' }
            },
            legend: {
                data: ['规则算法', 'AI 语义评估', '融合结果'],
                bottom: 0,
                itemWidth: 14,
                itemHeight: 10,
                textStyle: { color: PALETTE.label, fontSize: 12 }
            },
            grid: { left: 8, right: 12, top: 16, bottom: 46, containLabel: true },
            xAxis: {
                type: 'category',
                data: dims.map(function (d) { return DIM_NAMES[d]; }),
                axisLabel: { color: PALETTE.label, fontSize: 12 }
            },
            yAxis: {
                type: 'value',
                name: '得分',
                nameTextStyle: { color: PALETTE.label, fontSize: 11 },
                axisLabel: { color: PALETTE.label, fontSize: 11 },
                splitLine: { lineStyle: { color: PALETTE.split } }
            },
            series: [
                series('规则算法', PALETTE.rule, data.rule),
                series('AI 语义评估', PALETTE.llm, data.llm),
                series('融合结果', PALETTE.fused, data.fused)
            ]
        };

        var inst = getInstance(dom, option);
        window.addEventListener('resize', function () { inst.resize(); });
        return inst;
    }

    // ============ 技能覆盖图 ============

    /**
     * 渲染技能命中/缺失对比（横向条形）。
     * @param {string} elId 容器 id
     * @param {object} data { matched:[], missing:[] }
     */
    function renderSkills(elId, data) {
        if (!echartsReady() || !data) { return null; }
        var dom = ensureContainer(elId);
        if (!dom) { return null; }

        var matched = data.matched || [];
        var missing = data.missing || [];
        var names = matched.concat(missing);
        if (!names.length) { return null; }

        var option = {
            tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
            grid: { left: 8, right: 24, top: 12, bottom: 12, containLabel: true },
            xAxis: { type: 'value', max: 1, show: false },
            yAxis: {
                type: 'category',
                data: names,
                axisLabel: { color: PALETTE.label, fontSize: 12 }
            },
            series: [
                {
                    name: '已命中',
                    type: 'bar',
                    stack: 'total',
                    itemStyle: { color: PALETTE.fused },
                    data: matched.map(function () { return 1; })
                        .concat(missing.map(function () { return 0; }))
                },
                {
                    name: '未命中',
                    type: 'bar',
                    stack: 'total',
                    itemStyle: { color: '#f1f2f5' },
                    data: matched.map(function () { return 0; })
                        .concat(missing.map(function () { return 1; }))
                }
            ]
        };

        var inst = getInstance(dom, option);
        window.addEventListener('resize', function () { inst.resize(); });
        return inst;
    }

    // ============ 对外接口 ============

    window.ChartKit = {
        renderRadar: renderRadar,
        renderBar: renderBar,
        renderSkills: renderSkills,
        refreshVisible: refreshVisible,
        readJson: readJson,
        echartsReady: echartsReady,
        DIM_NAMES: DIM_NAMES,
        DIM_MAX: DIM_MAX
    };

    // ============ 自动初始化 ============
    // 报告页在 DOMContentLoaded 后自动渲染所有声明了 data-chart 的容器，
    // 模板只需准备好数据块与容器，不用在模板里写调用代码。
    document.addEventListener('DOMContentLoaded', function () {
        if (!echartsReady()) {
            console.warn('[charts] ECharts 未加载，可视化已跳过（页面表格仍可读）');
            return;
        }
        document.querySelectorAll('[data-chart]').forEach(function (node) {
            var type = node.getAttribute('data-chart');
            var dataId = node.getAttribute('data-source');
            var data = readJson(dataId);
            if (!data) { return; }
            register(node, type, data);
            renderByType(node, type, data);
        });
    });
})();
