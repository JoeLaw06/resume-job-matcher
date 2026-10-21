/**
 * static/js/report.js —— 报告页交互（多岗位结果切换）
 *
 * 【为什么要从模板内联提取出来】
 * 同 static/js/match.js 的理由：可缓存、可测试、便于 UI 阶段维护。
 */
(function () {
    'use strict';

    /**
     * 切换到第 idx 个岗位的结果面板。
     * @param {number} idx 岗位序号（与模板里的 data-idx 对应）
     */
    window.switchJob = function (idx) {
        var panels = document.querySelectorAll('.job-panel');
        var tabs = document.querySelectorAll('.job-tab');

        panels.forEach(function (p) {
            p.classList.remove('active');
        });
        tabs.forEach(function (t) {
            t.classList.remove('active');
        });

        var panel = document.getElementById('job-' + idx);
        if (panel) {
            panel.classList.add('active');
        }
        var tab = document.querySelector('.job-tab[data-idx="' + idx + '"]');
        if (tab) {
            tab.classList.add('active');
        }

        // 【关键】切换后必须重绘图表。
        // 非首个 panel 初始是 display:none，ECharts 在隐藏容器上初始化会拿到
        // 0 宽高画成空白。切到可见后调 refreshVisible() 让它 resize/重建。
        if (window.ChartKit && window.ChartKit.refreshVisible) {
            window.ChartKit.refreshVisible();
        }
    };
})();
