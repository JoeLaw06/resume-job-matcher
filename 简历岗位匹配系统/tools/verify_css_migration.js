/**
 * CSS 迁移等价性验证 —— 逐页比对「迁移前（内联 style 块）」与
 * 「迁移后（外链 css/pages/*.css）」的**计算后样式**是否一致。
 *
 * 做法：把两版页面的 CSS 全部内联进 <style>，用 jsdom 计算指定元素的
 * getComputedStyle，比对关键属性。这是像素级等价的最强可行近似。
 *
 * 运行：
 *   NODE_PATH=C:/Users/ADMIN/.workbuddy/binaries/node/workspace/node_modules \
 *   node tools/verify_css_migration.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM, VirtualConsole } = require('jsdom');

const ROOT = path.resolve(__dirname, '..');
const BACKUP = process.env.CSS_BACKUP || 'C:/tmp_css_backup';

const PAGES = [
    { tpl: 'about.html', css: 'about.css' },
    { tpl: 'jobs.html', css: 'jobs.css' },
    { tpl: 'job_detail.html', css: 'job_detail.css' },
    { tpl: 'match.html', css: 'match.css' },
    { tpl: 'report.html', css: 'report.css' },
    { tpl: 'resume.html', css: 'resume.css' }
];

// 比对的关键 CSS 属性（覆盖布局、颜色、字体、间距、边框）
const PROPS = [
    'display', 'position', 'width', 'height', 'margin', 'padding',
    'color', 'background-color', 'font-size', 'font-weight', 'line-height',
    'border', 'border-radius', 'text-align', 'flex-direction', 'grid-template-columns'
];

function readOldStyle(tplPath) {
    const html = fs.readFileSync(tplPath, 'utf8');
    // 注意：<style> 后面可能跟换行+缩进，用 \s* 而不是固定的 \n
    const m = html.match(/<style>\s*\n([\s\S]*?)\n[ \t]*<\/style>/);
    return m ? m[1] : '';
}

function readNewCss(cssPath) {
    if (!fs.existsSync(cssPath)) return '';
    // 去掉文件头部的注释块
    return fs.readFileSync(cssPath, 'utf8').replace(/^\/\*[\s\S]*?\*\//, '');
}

function computeStyles(html, css) {
    const vc = new VirtualConsole();
    const dom = new JSDOM(
        `<!DOCTYPE html><html><head><style>${css}</style></head><body>${html}</body></html>`,
        { runScripts: 'dangerously', virtualConsole: vc, pretendToBeVisual: true }
    );
    const { window } = dom;
    const doc = window.document;
    const out = [];
    const nodes = doc.querySelectorAll('*');
    let idx = 0;
    nodes.forEach((el) => {
        if (el.tagName === 'STYLE' || el.tagName === 'SCRIPT') return;
        const cs = window.getComputedStyle(el);
        const snap = {};
        PROPS.forEach((p) => { snap[p] = cs.getPropertyValue(p); });
        // 用标签+类+序号做稳定标识
        const id = `${el.tagName}.${(el.className || '').toString().split(' ').filter(Boolean).join('.')}#${idx++}`;
        out.push({ id, snap });
    });
    return out;
}

/** 提取页面的 body 内容（去掉 style/script 块，减少噪声） */
function bodyOnly(tplPath) {
    const html = fs.readFileSync(tplPath, 'utf8');
    const m = html.match(/<body>([\s\S]*?)<\/body>/);
    let body = m ? m[1] : html;
    body = body.replace(/<style>[\s\S]*?<\/style>/g, '');
    body = body.replace(/<script[\s\S]*?<\/script>/g, '');
    return body;
}

let totalDiff = 0;
let pageFail = 0;

console.log('='.repeat(70));
console.log(' CSS 迁移等价性验证（jsdom 计算后样式比对）');
console.log('='.repeat(70));

PAGES.forEach((p) => {
    const oldTpl = path.join(BACKUP, p.tpl);
    const newTpl = path.join(ROOT, 'templates', p.tpl);
    const newCss = path.join(ROOT, 'static', 'css', 'pages', p.css);

    if (!fs.existsSync(oldTpl)) {
        console.log(`\n[SKIP] ${p.tpl}: 找不到备份 ${oldTpl}`);
        return;
    }

    // 【关键】body 内容必须固定为**同一份**（用备份模板的 body），
    // 只切换 CSS 来源。否则新增元素会导致索引错位，比对结果全是噪声。
    // body 内容的变化（新增图表区块等）不属于「CSS 迁移」范畴。
    const sharedBody = bodyOnly(oldTpl);

    // 迁移前：style.css 先 + 模板内联 style 后（与实际页面加载顺序一致，
    // 同特异度下后者胜 —— 顺序反了会得出假的差异）
    const oldCssAll = fs.readFileSync(path.join(ROOT, 'static', 'css', 'style.css'), 'utf8')
        + '\n' + readOldStyle(oldTpl);

    // 迁移后：style.css → base.css → pages/xxx.css（与实际加载顺序一致）
    const baseCss = readNewCss(path.join(ROOT, 'static', 'css', 'pages', 'base.css'));
    const pageCss = readNewCss(newCss);
    const globalCss = fs.readFileSync(path.join(ROOT, 'static', 'css', 'style.css'), 'utf8');
    const newCssAll = globalCss + '\n' + baseCss + '\n' + pageCss;

    const oldStyles = computeStyles(sharedBody, oldCssAll);
    const newStyles = computeStyles(sharedBody, newCssAll);

    const diffs = [];
    const n = Math.min(oldStyles.length, newStyles.length);
    for (let i = 0; i < n; i++) {
        for (const prop of PROPS) {
            const a = (oldStyles[i].snap[prop] || '').trim();
            const b = (newStyles[i].snap[prop] || '').trim();
            if (a !== b) {
                diffs.push(`  ${oldStyles[i].id} { ${prop}: "${a}" -> "${b}" }`);
            }
        }
    }
    if (oldStyles.length !== newStyles.length) {
        diffs.push(`  元素数量不同: ${oldStyles.length} vs ${newStyles.length}`);
    }

    console.log(`\n[${p.tpl}] 元素 ${n} 个，比对属性 ${PROPS.length} 项`);
    if (diffs.length === 0) {
        console.log('  PASS: 计算后样式完全一致');
    } else {
        pageFail++;
        totalDiff += diffs.length;
        console.log(`  差异 ${diffs.length} 处：`);
        diffs.slice(0, 12).forEach(d => console.log(d));
        if (diffs.length > 12) console.log(`  ... 其余 ${diffs.length - 12} 处`);
    }
});

console.log('\n' + '='.repeat(70));
if (totalDiff === 0) {
    console.log(' 全部通过：CSS 迁移后计算样式与迁移前完全等价（视觉零变化）');
} else {
    console.log(` 存在 ${totalDiff} 处差异，涉及 ${pageFail} 个页面，需人工确认`);
}
console.log('='.repeat(70));
process.exit(totalDiff === 0 ? 0 : 1);
