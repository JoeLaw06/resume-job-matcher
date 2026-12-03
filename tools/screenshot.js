/**
 * 等待页与报告页真实截图（用系统 Edge，不下载 Chromium）。
 *
 * 用途：等待页是 v2.0 新增的关键页面，光看 HTML 无法确认视觉效果，
 * 这里用真实浏览器渲染并截图，肉眼可验。
 *
 * 运行：
 *   NODE_PATH=C:/Users/ADMIN/.workbuddy/binaries/node/workspace/node_modules \
 *   node tools/screenshot.js <输出目录>
 */
const fs = require('fs');
const path = require('path');
const puppeteer = require('puppeteer-core');

const EDGE = 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe';
const BASE = 'http://127.0.0.1:5000';
const OUT = process.argv[2] || 'C:/tmp_shots';
const RESUMES = path.resolve(__dirname, '..', 'resumes');

(async () => {
    fs.mkdirSync(OUT, { recursive: true });

    const browser = await puppeteer.launch({
        executablePath: EDGE,
        headless: 'new',
        args: ['--no-sandbox', '--disable-dev-shm-usage']
    });
    const page = await browser.newPage();
    await page.setViewport({ width: 1280, height: 900 });
    // 禁用缓存：否则会截到旧页面（本次踩到过 —— about 页显示了旧阈值）
    await page.setCacheEnabled(false);

    const shot = async (name, full = true) => {
        const p = path.join(OUT, name + '.png');
        await page.screenshot({ path: p, fullPage: full });
        console.log('  saved:', p);
        return p;
    };

    console.log('=== 截图 ===');

    // 1. 首页
    await page.goto(BASE + '/', { waitUntil: 'networkidle2' });
    await shot('01-home');

    // 2. 关于页
    await page.goto(BASE + '/about', { waitUntil: 'networkidle2' });
    await shot('02-about');

    // 3. 简历录入页
    await page.goto(BASE + '/resume/', { waitUntil: 'networkidle2' });
    await shot('03-resume');

    // 4. 岗位库
    await page.goto(BASE + '/jobs/', { waitUntil: 'networkidle2' });
    await shot('04-jobs');

    // 5. 匹配页
    await page.goto(BASE + '/match/', { waitUntil: 'networkidle2' });
    await shot('05-match');

    // 6. 上传简历 → 走完整流程 → 等待页
    console.log('  上传简历并启动匹配…');
    const input = await page.$('input[name="resume_file"]');
    if (input) {
        await input.uploadFile(path.join(RESUMES, '高-周世杰-RPA电商目标岗位匹配.pdf'));
        // 勾两个岗位
        await page.evaluate(() => {
            const boxes = document.querySelectorAll('.job-item input[type=checkbox]');
            if (boxes[2]) boxes[2].click();
            if (boxes[7]) boxes[7].click();
        });
        await Promise.all([
            page.waitForNavigation({ waitUntil: 'networkidle2', timeout: 30000 }),
            page.click('button[type=submit], input[type=submit]')
        ]);
        console.log('  当前 URL:', page.url());
        // 等 2 秒让进度条动起来
        await new Promise(r => setTimeout(r, 2500));
        await shot('06-waiting');

        // 7. 等报告页出来
        console.log('  等待报告页…');
        await page.waitForFunction(
            () => location.pathname === '/report',
            { timeout: 180000 }
        );
        await new Promise(r => setTimeout(r, 2500));
        await shot('07-report');

        // 8. 展开「详细分析」折叠区
        const opened = await page.evaluate(() => {
            const d = document.querySelector('details.detail-fold');
            if (d) { d.open = true; return true; }
            return false;
        });
        console.log('  展开详细分析:', opened);
        await new Promise(r => setTimeout(r, 600));
        await shot('08-report-detail');
    } else {
        console.log('  未找到上传输入框，跳过匹配流程');
    }

    await browser.close();
    console.log('完成，输出目录:', OUT);
})().catch(e => {
    console.error('ERR:', e.message);
    process.exit(1);
});
