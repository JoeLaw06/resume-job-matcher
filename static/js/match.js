/**
 * static/js/match.js —— 匹配页交互（岗位筛选与选择计数）
 *
 * 【为什么要从模板内联提取出来】
 * 1. 内联 JS 无法被浏览器缓存，每次打开页面都要重新解析；
 * 2. 内联脚本里无法写单元测试，出问题只能靠手点页面找；
 * 3. UI 设计阶段要动交互逻辑（多选/搜索/联动），拆成独立文件才好维护。
 *
 * 依赖：模板里必须先渲染出 .job-item / .filter-btn[data-cat] / #selCount
 *       / #selAll / #selNone 这些元素，本文件才接管。
 */
(function () {
    'use strict';

    var items = document.querySelectorAll('.job-item');
    var btns = document.querySelectorAll('.filter-btn[data-cat]');
    var countEl = document.getElementById('selCount');
    var selAll = document.getElementById('selAll');
    var selNone = document.getElementById('selNone');

    // 页面上没有这些元素时直接退出，避免抛错影响页面其余部分
    if (!items.length || !countEl) {
        return;
    }

    function updateCount() {
        var n = document.querySelectorAll('.job-item input:checked').length;
        countEl.textContent = n;
    }

    function activeCat() {
        var active = document.querySelector('.filter-btn.active');
        return active ? active.dataset.cat : '';
    }

    function isVisible(item) {
        var cat = activeCat();
        return !cat || item.dataset.cat === cat;
    }

    // ---------- 类别筛选 ----------
    btns.forEach(function (btn) {
        btn.addEventListener('click', function () {
            btns.forEach(function (b) { b.classList.remove('active'); });
            btn.classList.add('active');
            var cat = btn.dataset.cat;
            items.forEach(function (it) {
                var show = !cat || it.dataset.cat === cat;
                it.style.display = show ? '' : 'none';
            });
        });
    });

    // ---------- 勾选计数 ----------
    items.forEach(function (it) {
        var box = it.querySelector('input');
        if (box) {
            box.addEventListener('change', updateCount);
        }
    });

    // ---------- 全选 / 全不选 ----------
    if (selAll) {
        selAll.addEventListener('click', function () {
            items.forEach(function (it) {
                if (isVisible(it)) {
                    var box = it.querySelector('input');
                    if (box) { box.checked = true; }
                }
            });
            updateCount();
        });
    }

    if (selNone) {
        selNone.addEventListener('click', function () {
            items.forEach(function (it) {
                var box = it.querySelector('input');
                if (box) { box.checked = false; }
            });
            updateCount();
        });
    }

    updateCount();
})();
