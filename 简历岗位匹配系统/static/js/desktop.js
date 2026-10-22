/* ===============================================
   desktop.js —— 桌面窗口桥接（路线 B / P2 窗口层）
   ===============================================
   【这个文件解决什么】
   pywebview 的无边框窗口（frameless=True）把 Windows 原生标题栏去掉了，
   窗口顶部那一条是我们自己画的。于是有两件事必须在 JS 侧解决：

     1. 交通灯是真按钮
        画出来的红黄绿如果不接功能，点一下没反应比没有更糟。
        通过 pywebview 的 js_api 桥接到真正的窗口操作。

     2. 告诉 CSS 现在跑在桌面窗口里
        body 上加 .desktop-mode，CSS 据此决定
        "铺满四条边" 还是 "留边距模拟窗口套窗口"。

   【关键实现细节 —— 轮询，不是等事件】
   官方文档建议等 window.pywebviewready 事件再绑定。但**实测收不到**：
   该事件在 HTML 解析阶段就已派发，模板里的 <script> 执行时事件早已错过
   （实测 readyFired = False，而 window.pywebview.api 本身是存在的）。
   所以这里用轮询探测 api 是否就绪。

   【降级】
   在普通浏览器里打开时 window.pywebview 不存在 —— 此时
   · 不加 .desktop-mode（CSS 走"窗口套窗口"的浏览器模式）
   · 交通灯自动隐藏（浏览器有自己的标题栏）
   · 一切功能照常，不报错。

   【铁律】
   只做窗口交互，不碰任何业务逻辑。
   =============================================== */

(function () {
    'use strict';

    /* ---------- 探测 pywebview api 是否就绪 ---------- */
    function findApi(maxTries) {
        return new Promise(function (resolve) {
            var tries = 0;
            function probe() {
                var api = (window.pywebview && window.pywebview.api) || null;
                if (api) {
                    resolve(api);
                    return;
                }
                tries += 1;
                if (tries >= maxTries) {
                    resolve(null);
                    return;
                }
                setTimeout(probe, 60);
            }
            probe();
        });
    }

    /* ---------- 绑定交通灯 ---------- */
    function bindTrafficLights(api) {
        var map = [
            ['[data-win="close"]', 'close'],
            ['[data-win="min"]', 'minimize'],
            ['[data-win="zoom"]', 'maximize']
        ];

        map.forEach(function (pair) {
            var el = document.querySelector(pair[0]);
            if (!el) {
                return;
            }
            el.addEventListener('click', function (event) {
                // 阻止冒泡到标题栏的拖动区，避免点按钮变成拖窗口
                event.stopPropagation();
                event.preventDefault();
                try {
                    var result = api[pair[1]]();
                    // js_api 返回 Promise，失败时静默处理即可
                    if (result && typeof result.catch === 'function') {
                        result.catch(function () { /* 忽略 */ });
                    }
                } catch (e) {
                    /* 窗口操作失败不应影响页面其余部分 */
                }
            });
        });
    }

    /* ---------- 双击标题栏：最大化 / 还原 ---------- */
    function bindTitlebarDoubleClick(api) {
        var bar = document.querySelector('.mac-titlebar');
        if (!bar) {
            return;
        }
        bar.addEventListener('dblclick', function (event) {
            // 点在交通灯上不触发
            if (event.target.closest && event.target.closest('.traffic-lights')) {
                return;
            }
            try {
                var result = api.maximize();
                if (result && typeof result.catch === 'function') {
                    result.catch(function () { /* 忽略 */ });
                }
            } catch (e) { /* 忽略 */ }
        });
    }

    /* ---------- 键盘快捷键：Ctrl+W 关闭 ---------- */
    function bindKeyboard(api) {
        document.addEventListener('keydown', function (event) {
            if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'w') {
                event.preventDefault();
                try {
                    var result = api.close();
                    if (result && typeof result.catch === 'function') {
                        result.catch(function () { /* 忽略 */ });
                    }
                } catch (e) { /* 忽略 */ }
            }
        });
    }

    /* ---------- 启动 ---------- */
    function init() {
        findApi(100).then(function (api) {
            if (!api) {
                // 浏览器模式：什么都不做，CSS 会走降级样式
                document.body.classList.add('browser-mode');
                return;
            }
            // 桌面模式：告诉 CSS 铺满四条边
            document.body.classList.add('desktop-mode');
            bindTrafficLights(api);
            bindTitlebarDoubleClick(api);
            bindKeyboard(api);
        });
    }

    // DOM 就绪后再跑（脚本放在 body 末尾时可直接执行）
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})();
