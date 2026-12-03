/* -*- JS -*-
 * static/js/job_add.js —— 添加岗位页交互（D-066）
 *
 * 【为什么把 build_txt 也在前端实现一份】
 * 右侧「将要入库的 JD 原文」要求随输入实时刷新（每次按键都打后端不现实）。
 * 前端拼一份用于**预览**，入库时服务端仍会用 core/jd_ocr.build_txt
 * 重新拼一遍作为真正落盘的内容 —— 两处格式必须一致，
 * 所以下面这段拼装顺序与 core/jd_ocr.py 的 build_txt 保持逐行对应。
 */
(function () {
    'use strict';

    var CFG = window.JD_ADD_CONFIG || {};

    // ---- 与 core/job_data.py 的学历档位保持一致 ----
    var EDU_VALUES = ['不限', '中专', '高中', '大专', '本科', '硕士', '博士'];
    // 经验档位：不限 / 应届 / N年以内 / N-M年 / N年以上
    var EXP_VALUES = (function () {
        var out = ['不限', '应届', '1年以内'];
        [1, 3, 5, 10].forEach(function (n) { out.push(n + '年以内'); });
        [1, 3, 5].forEach(function (a) {
            [3, 5, 10].forEach(function (b) {
                if (b > a) { out.push(a + '-' + b + '年'); }
            });
        });
        out.push('1年以上', '3年以上', '5年以上', '10年以上');
        return out;
    })();

    var $ = function (id) { return document.getElementById(id); };

    var els = {
        panelInput: $('panelInput'), panelBusy: $('panelBusy'),
        panelError: $('panelError'), panelResult: $('panelResult'),
        fileInput: $('fileInput'), pickBtn: $('pickBtn'), drop: $('drop'),
        fileInfo: $('fileInfo'), jdText: $('jdText'),
        recognizeBtn: $('recognizeBtn'), retryBtn: $('retryBtn'),
        toPasteBtn: $('toPasteBtn'),
        busyPct: $('busyPct'), busyText: $('busyText'),
        errBox: $('errBox'), errTitle: $('errTitle'),
        banner: $('banner'), preview: $('preview'),
        saveBtn: $('saveBtn'), saveNote: $('saveNote'),
        fPosition: $('fPosition'), fCity: $('fCity'), fSalary: $('fSalary'),
        fEducation: $('fEducation'), fExperience: $('fExperience'),
        fDuty: $('fDuty'), fReq: $('fReq'), fBonus: $('fBonus')
    };

    var lastMode = 'image';   // 'image' | 'text'，重试时沿用
    var lastFile = null;
    var hasResult = false;
    var resultDirty = false;

    // 校验节流：字段改动时不能每次按键都打后端，
    // 但也不能等到用户点按钮才发现改完了还有 error。
    var validateTimer = null;
    var validateSeq = 0;      // 请求序号，丢弃过期响应

    // ---------- 通用：面板切换 ----------
    function show(which) {
        ['panelInput', 'panelBusy', 'panelError', 'panelResult'].forEach(function (k) {
            els[k].hidden = (k !== which);
        });
        window.scrollTo({ top: 0, behavior: 'smooth' });
    }

    // ---------- 下拉框填充 ----------
    function fillSelect(sel, values, current) {
        sel.innerHTML = '';
        values.forEach(function (v) {
            var o = document.createElement('option');
            o.value = v; o.textContent = v;
            sel.appendChild(o);
        });
        // 识别结果里的值若不在枚举内（正是校验层要抓的非法值），
        // 补一个临时 option 保留它，让用户看到「模型读成了什么」，
        // 而不是被静默改写成「不限」—— 静默改写会掩盖识别错误。
        if (current && values.indexOf(current) === -1) {
            var o2 = document.createElement('option');
            o2.value = current; o2.textContent = current + '（识别结果，需确认）';
            sel.insertBefore(o2, sel.firstChild);
            sel.value = current;
        } else {
            sel.value = current || values[0];
        }
    }

    // ---------- 字段收集 / 填充 ----------
    function collectFields() {
        return {
            position: els.fPosition.value.trim(),
            salary: els.fSalary.value.trim(),
            city: els.fCity.value.trim(),
            experience: els.fExperience.value.trim(),
            education: els.fEducation.value.trim(),
            duty: els.fDuty.value,
            requirement: els.fReq.value,
            bonus: els.fBonus.value
        };
    }

    function fillFields(f) {
        f = f || {};
        els.fPosition.value = f.position || '';
        els.fCity.value = f.city || '';
        els.fSalary.value = f.salary || '';
        fillSelect(els.fEducation, EDU_VALUES, (f.education || '').trim());
        fillSelect(els.fExperience, EXP_VALUES, (f.experience || '').trim());
        els.fDuty.value = (f.duty || []).join('\n');
        els.fReq.value = (f.requirement || []).join('\n');
        els.fBonus.value = (f.bonus || []).join('\n');
    }

    // ---------- txt 预览（与服务端 build_txt 同格式） ----------
    function buildPreview() {
        var f = collectFields();
        var lines = [];
        if (f.position) { lines.push('岗位名称：' + f.position); }
        if (f.salary) { lines.push('薪资：' + f.salary); }
        if (f.city) { lines.push('城市：' + f.city); }
        if (f.experience) { lines.push('经验：' + f.experience); }
        if (f.education) { lines.push('学历：' + f.education); }
        [['岗位职责', f.duty], ['任职要求', f.requirement], ['加分项', f.bonus]]
            .forEach(function (pair) {
                var items = pair[1].split('\n').map(function (s) { return s.trim(); })
                    .filter(function (s) { return s && s !== '无'; });
                if (!items.length) { return; }
                lines.push('', pair[0] + '：');
                items.forEach(function (s, i) { lines.push((i + 1) + '. ' + s); });
            });
        return lines.join('\n');
    }

    function refreshPreview() {
        els.preview.textContent = buildPreview() || '（还没有内容）';
        if (hasResult && resultDirty) {
            els.saveNote.textContent = '字段已修改，正在重新校验…';
        }
    }

    // ---------- 实时重校验 ----------
    // 【为什么必须有这一步 —— 用户实测踩出来的 bug】
    // 原来「确认入库」的置灰状态是识别响应里带来的**快照**：
    // 用户把经验下拉框从「在校/应届」改成「应届」（完全合法），
    // 按钮却一直灰着、红字一直挂着 —— 用户改对了却不让提交。
    // 服务端 /jobs/save 本来会重新校验、能通过，是前端把入口堵死了。
    // 现在改成字段一变就问一次服务端，页面状态跟着字段走。
    function scheduleValidate() {
        if (!hasResult) { return; }
        clearTimeout(validateTimer);
        els.saveBtn.disabled = true;
        validateTimer = setTimeout(doValidate, 400);
    }

    function doValidate() {
        var seq = ++validateSeq;
        fetch(CFG.validateUrl, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ fields: collectFields() })
        })
            .then(function (r) { return r.json(); })
            .then(function (d) {
                // 过期响应直接丢弃：用户连续改动时后发先至会让按钮状态乱跳
                if (seq !== validateSeq) { return; }
                renderIssues(d.issues);
                renderBanner(d);
                resultDirty = false;
            })
            .catch(function () {
                // 校验接口失败**不阻断提交** ——
                // 入库时 /jobs/save 会再校验一次，服务端是最终裁判。
                // 这里失败就放开按钮，让用户去点提交，由服务端给结论。
                if (seq !== validateSeq) { return; }
                els.saveBtn.disabled = false;
                els.saveNote.textContent = '校验未完成，提交时将重新校验';
            });
    }

    // ---------- 校验提示渲染 ----------
    function renderIssues(issues) {
        var msgs = {};
        (issues || []).forEach(function (it) {
            var f = it.field || '';
            if (!msgs[f]) { msgs[f] = []; }
            msgs[f].push(it);
        });
        document.querySelectorAll('.f-msg').forEach(function (n) {
            var key = n.getAttribute('data-msg-for');
            var list = msgs[key] || [];
            n.className = 'f-msg';
            n.innerHTML = list.map(function (it) {
                var cls = it.level === 'error' ? 'f-msg-item err' : 'f-msg-item warn';
                var mark = it.level === 'error' ? '✕ ' : '! ';
                return '<div class="' + cls + '">' + mark + escapeHtml(it.message) +
                    (it.hint ? '<em>建议：' + escapeHtml(it.hint) + '</em>' : '') +
                    '</div>';
            }).join('');
            if (list.some(function (x) { return x.level === 'error'; })) {
                n.classList.add('f-msg-err');
            } else if (list.length) {
                n.classList.add('f-msg-warn');
            }
        });
    }

    function escapeHtml(s) {
        return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
        });
    }

    function renderBanner(data) {
        var issues = data.issues || [];
        var e = data.error_count || 0, w = data.warn_count || 0;
        var cls, head;
        if (e > 0) {
            cls = 'err';
            head = '<b>识别完成，但有 ' + e + ' 项存疑，无法入库。</b>' +
                '请修正下方标红的字段（原因写在字段下方）后再确认。';
        } else if (w > 0) {
            cls = 'warn';
            head = '<b>识别完成，有 ' + w + ' 项请重点核对（已用黄字标在字段下方）。</b>' +
                '确认无误后可直接入库。';
        } else {
            cls = 'ok';
            head = '<b>识别完成。</b>请通读一遍下方字段，确认后入库。';
        }

        // 【为什么要单独渲染「无字段归属」的问题】
        // 截断、内容过短、零技能命中这三条的 field 是空的，
        // 页面上没有对应的输入框锚点，若只写进字段下方就等于没显示 ——
        // 用户只看到横幅说「有问题」却不知道问题在哪。
        // 所以这里把它们列在横幅里。
        var orphan = issues.filter(function (it) { return !it.field; });
        var orphanHtml = orphan.length
            ? '<ul class="sd-banner-list">' + orphan.map(function (it) {
                return '<li>' + (it.level === 'error' ? '✕ ' : '! ') +
                    escapeHtml(it.message) +
                    (it.hint ? '<em>' + escapeHtml(it.hint) + '</em>' : '') + '</li>';
            }).join('') + '</ul>'
            : '';

        els.banner.className = 'info-box ' + cls;
        els.banner.innerHTML = head + orphanHtml;
        els.saveBtn.disabled = (e > 0);
        els.saveNote.textContent = (e > 0) ? '存在 ' + e + ' 项必须修正的问题'
            : (w > 0) ? '校验通过（有 ' + w + ' 项提示），可入库'
                : '全部校验通过，可入库';
    }

    // ---------- 进度动画（识别期间） ----------
    var busyTimer = null;
    function startBusy(label) {
        var pct = 0;
        els.busyText.textContent = label;
        els.busyPct.textContent = '0%';
        clearInterval(busyTimer);
        busyTimer = setInterval(function () {
            // 逼近 92% 停住：真实完成由服务端响应决定，
            // 若一路走到 100% 会让用户以为已经好了却在干等
            pct = pct + (92 - pct) * 0.12 + 0.6;
            if (pct > 92) { pct = 92; }
            els.busyPct.textContent = Math.floor(pct) + '%';
        }, 400);
    }
    function stopBusy() { clearInterval(busyTimer); busyTimer = null; }

    // ---------- 发起识别 ----------
    function doRecognize(mode) {
        var fd = new FormData();
        if (mode === 'text') {
            var t = els.jdText.value.trim();
            if (!t) { alert('请先粘贴 JD 文本'); return; }
            fd.append('jd_text', t);
            startBusy('正在解析文本…');
        } else {
            if (!lastFile) { alert('请先选择一张 JD 截图'); return; }
            fd.append('image', lastFile, lastFile.name);
            startBusy('正在识别截图…');
        }
        lastMode = mode;
        show('panelBusy');

        fetch(CFG.recognizeUrl, { method: 'POST', body: fd })
            .then(function (r) { return r.json(); })
            .then(function (data) { handleResult(data); })
            .catch(function (e) {
                stopBusy();
                show('panelError');
                els.errTitle.textContent = '请求失败：' + e.message;
                els.errBox.textContent = '网络异常，请检查服务是否仍在运行，或改用粘贴 JD 文本。';
            });
    }

    function handleResult(data) {
        stopBusy();
        if (!data.ok) {
            show('panelError');
            els.errTitle.textContent = data.error_msg || '识别失败';
            els.errBox.innerHTML = escapeHtml(data.error_msg || '') +
                (data.error_hint ? '<br>建议：' + escapeHtml(data.error_hint) : '');
            return;
        }
        hasResult = true;
        resultDirty = false;
        fillFields(data.fields);
        renderIssues(data.issues);
        renderBanner(data);
        refreshPreview();
        show('panelResult');
    }

    // ---------- 入库 ----------
    function doSave(overwrite) {
        var payload = { fields: collectFields() };
        if (overwrite) { payload.overwrite = true; }
        els.saveBtn.disabled = true;
        els.saveBtn.textContent = '入库中…';
        fetch(CFG.saveUrl, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        })
            .then(function (r) {
                return r.json().then(function (j) { return { status: r.status, body: j }; });
            })
            .then(function (res) {
                var b = res.body;
                if (res.status === 409 && b.needs_overwrite) {
                    if (window.confirm(b.error_msg + '。\n覆盖后原岗位的字段会被新内容替换，确定继续？')) {
                        doSave(true);
                    } else {
                        resetSaveBtn();
                    }
                    return;
                }
                if (!b.ok) {
                    if (b.issues) { renderIssues(b.issues); }
                    els.banner.className = 'info-box err';
                    els.banner.innerHTML = '<b>' + escapeHtml(b.error_msg || '入库失败') +
                        '</b>' + (b.issues || []).map(function (it) {
                            return '<div>· ' + escapeHtml(it.message) + '</div>';
                        }).join('');
                    resetSaveBtn();
                    window.scrollTo({ top: 0, behavior: 'smooth' });
                    return;
                }
                hasResult = false;
                // 【D-066】跳简历录入页，而不是回岗位库 ——
                // 岗位已经加好了，用户接下来要做的是上传简历。
                // 回到岗位库等于让用户在一个「已经完成了的步骤」上发呆。
                // 新岗位的 ID 已经写进 session，匹配页会自动勾选它。
                window.location.href = CFG.resumeUrl;
            })
            .catch(function (e) {
                els.banner.className = 'info-box err';
                els.banner.textContent = '入库请求失败：' + e.message;
                resetSaveBtn();
            });
    }

    function resetSaveBtn() {
        els.saveBtn.disabled = false;
        els.saveBtn.textContent = '确认入库';
    }

    // ---------- 事件绑定 ----------
    function init() {
        fillSelect(els.fEducation, EDU_VALUES, '不限');
        fillSelect(els.fExperience, EXP_VALUES, '不限');
        refreshPreview();

        // tab 切换
        document.querySelectorAll('.sd-tab').forEach(function (tab) {
            tab.addEventListener('click', function () {
                document.querySelectorAll('.sd-tab').forEach(function (x) {
                    x.classList.remove('active');
                });
                document.querySelectorAll('.sd-tabpane').forEach(function (x) {
                    x.classList.remove('active');
                });
                tab.classList.add('active');
                var pane = document.querySelector('.sd-tabpane[data-pane="' +
                    tab.getAttribute('data-tab') + '"]');
                if (pane) { pane.classList.add('active'); }
            });
        });

        els.pickBtn.addEventListener('click', function () { els.fileInput.click(); });
        els.drop.addEventListener('click', function (e) {
            if (e.target === els.pickBtn) { return; }
            els.fileInput.click();
        });
        els.fileInput.addEventListener('change', function () {
            if (this.files && this.files[0]) { setFile(this.files[0]); }
        });
        ['dragenter', 'dragover'].forEach(function (ev) {
            els.drop.addEventListener(ev, function (e) {
                e.preventDefault(); e.stopPropagation();
                els.drop.classList.add('over');
            });
        });
        ['dragleave', 'drop'].forEach(function (ev) {
            els.drop.addEventListener(ev, function (e) {
                e.preventDefault(); e.stopPropagation();
                els.drop.classList.remove('over');
            });
        });
        els.drop.addEventListener('drop', function (e) {
            var f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
            if (f) { setFile(f); }
        });

        els.recognizeBtn.addEventListener('click', function () {
            var active = document.querySelector('.sd-tab.active');
            var mode = active ? active.getAttribute('data-tab') : 'image';
            doRecognize(mode);
        });
        els.retryBtn.addEventListener('click', function () {
            doRecognize(lastMode);
        });
        els.toPasteBtn.addEventListener('click', function () {
            document.querySelector('.sd-tab[data-tab="text"]').click();
            show('panelInput');
        });

        // 字段任一改动 → 重算预览 + 触发重校验
        ['fPosition', 'fCity', 'fSalary', 'fEducation', 'fExperience',
            'fDuty', 'fReq', 'fBonus'].forEach(function (k) {
                els[k].addEventListener('input', function () {
                    resultDirty = true;
                    refreshPreview();
                    scheduleValidate();
                });
                els[k].addEventListener('change', function () {
                    resultDirty = true;
                    refreshPreview();
                    scheduleValidate();
                });
            });

        els.saveBtn.addEventListener('click', function () { doSave(false); });

        // 离开页面二次确认：识别结果没入库就走了等于白识别
        window.addEventListener('beforeunload', function (e) {
            if (hasResult && !resultDirty) { return; }
            if (hasResult) {
                e.preventDefault();
                e.returnValue = '';
            }
        });
    }

    function setFile(f) {
        if (f.size > 10 * 1024 * 1024) {
            alert('图片超过 10MB，请压缩后再上传');
            return;
        }
        lastFile = f;
        els.fileInfo.hidden = false;
        els.fileInfo.textContent = '已选择：' + f.name + '（' +
            (f.size / 1024).toFixed(0) + ' KB）';
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})();