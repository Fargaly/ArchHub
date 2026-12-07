// Every shell control goes where the design says: compiled Studio on a seeded isolated Workshop, real clicks.
// The table below is taken from the binding design (archhub-directions index.html + app.js):
//   rail (renderRail / data-go), crumb() and the crumbup button, header (#wsbtn, #tray, #bell, .header-mark,
//   #avatar), status links (data-sl), #receipts, and Esc back to Home.
// Driven by 02.TESTS/tests/test_nav_destinations_live.py.
const fs = require('node:fs');
const path = require('node:path');
const {chromium} = require('playwright');

(async () => {
  const input = JSON.parse(fs.readFileSync(0, 'utf8'));
  const newest = pattern => fs.readdirSync(input.browserCache).filter(name => pattern.test(name)).sort((a, b) => Number(b.split('-').at(-1)) - Number(a.split('-').at(-1)))[0];
  const full = newest(/^chromium-\d+$/), shell = newest(/^chromium_headless_shell-\d+$/);
  const executablePath = full ? path.join(input.browserCache, full, 'chrome-win64/chrome.exe') : path.join(input.browserCache, shell, 'chrome-headless-shell-win64/chrome-headless-shell.exe');
  // No GPU disk cache: under a deep test folder its paths pass MAX_PATH and Chrome exits at launch.
  const browser = await chromium.launch({headless: true, executablePath, args: ['--disable-gpu', '--disable-gpu-shader-disk-cache']});
  const rows = [];
  try {
    // Above 1450 px the header shows "On this PC" (style.css hides it below).
    const context = await browser.newContext({viewport: {width: 1600, height: 900}});
    await context.addCookies([{name: 'archhub_studio', value: input.cookie, url: input.url}]);
    const page = await context.newPage();
    page.on('pageerror', error => console.error('PAGEERROR ' + error.message));
    await page.route('**/api/universal/desktop-access', route => route.fulfill({
      json: {ok: true, admitted: true, state: 'admitted', subject: 'nav-test', email: 'nav@example.test'}
    }));
    await page.goto(input.url);
    await page.locator('[data-screen="home"]').first().waitFor();

    const rail = page.getByRole('navigation', {name: 'Main navigation'});
    const header = page.locator('header.app-header');
    // Where he is: the screen on show, the crumb text, and whether the crumb offers a way up.
    const where = () => page.evaluate(() => {
      const shown = [...document.querySelectorAll('[data-screen]')].filter(e => e.getClientRects().length && !e.closest('[hidden]'));
      const head = document.querySelector('header.app-header');
      const up = head.querySelector('[data-design="header.crumb-up"]') || [...head.querySelectorAll('button.header-page')].find(b => b.getClientRects().length);
      const crumb = [...head.querySelectorAll('.header-page')].map(e => e.textContent.trim()).join(' › ');
      const pop = [...document.querySelectorAll('[role="dialog"],[role="menu"]')].filter(e => e.getClientRects().length).map(e => e.getAttribute('aria-label') || '').filter(Boolean);
      return {screen: shown.map(e => e.dataset.screen).filter(s => s !== 'desktop')[0] || '', crumb, up: up ? up.textContent.trim() : '', pop};
    });
    const settle = () => page.waitForTimeout(350);
    // CDP input is confined to this headless page; it never touches the desktop keyboard.
    const cdp = await context.newCDPSession(page);
    const esc = async () => { for (const type of ['keyDown', 'keyUp']) await cdp.send('Input.dispatchKeyEvent', {type, key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27}); };
    const closePop = async () => { for (let i = 0; i < 3 && (await where()).pop.length; i++) { await esc(); await settle(); } };
    const home = async () => { await closePop(); await rail.getByRole('button', {name: 'Home', exact: true}).first().click(); await settle(); };
    // One row per control: the design's destination, what the click actually did, PASS or FAIL.
    const row = async (control, designed, click, ok) => {
      let seen, pass = false, error = '';
      try { await click(); await settle(); seen = await where(); pass = ok(seen); } catch (failure) { error = failure.message.split('\n')[0]; }
      rows.push({control, designed, actual: seen ? (seen.pop.length ? 'opens ' + seen.pop.join(', ') + ' over ' : '') + (seen.screen || '?') + ' · crumb "' + seen.crumb + '"' + (seen.up ? ' · up: ' + seen.up : '') : error, pass});
      console.log(JSON.stringify(rows.at(-1)));
    };

    await row('Rail Home', 'Home; crumb "Home" as plain text', async () => { await home(); },
      s => s.screen === 'home' && s.crumb === 'Home' && !s.up);
    await row('Rail Settings', 'Settings; crumb "Settings" as plain text (it is where you are, not a link Home)', () => rail.getByRole('button', {name: 'Settings', exact: true}).click(),
      s => s.screen.startsWith('settings/') && s.crumb === 'Settings' && !s.up);
    await row('Esc on Settings', 'back to Home', () => esc(), s => s.screen === 'home');
    await row('Rail Docs', 'Docs; crumb "Docs" as plain text', () => rail.getByRole('button', {name: 'Docs', exact: true}).click(),
      s => s.screen === 'docs' && s.crumb === 'Docs' && !s.up);
    await row('Esc on Docs', 'back to Home', () => esc(), s => s.screen === 'home');
    await row('Rail Canvas', 'the Canvas; crumb "Home › <name>" with Home as the way up', () => rail.getByRole('button', {name: 'Canvas', exact: true}).click(),
      s => ['canvas', 'task-file'].includes(s.screen) && s.crumb.startsWith('Home › ') && s.crumb.length > 'Home › '.length && s.up === 'Home');
    await row('Crumb "Home" on the Canvas', 'up to Home', () => header.locator('button.header-page', {hasText: 'Home'}).click(), s => s.screen === 'home');
    await row('Esc on the Canvas', 'up to Home', async () => {
      await rail.getByRole('button', {name: 'Canvas', exact: true}).click(); await settle();
      await page.evaluate(() => document.activeElement?.blur());
      await esc();
    }, s => s.screen === 'home');
    await home();
    await row('"On this PC"', 'Settings › Connections', () => header.locator('[data-design="header.pc"]').click(),
      s => s.screen === 'settings/Connections');
    await home();
    await row('Header "Needs you"', 'Home', async () => { await rail.getByRole('button', {name: 'Docs', exact: true}).click(); await settle(); await header.locator('[data-design="header.need-you"]').click(); },
      s => s.screen === 'home');
    await row('Receipts', 'the Receipts dialog (design: status Receipts)', () => header.locator('[data-design="header.receipts"]').click(),
      s => s.pop.includes('Receipts'));
    await home();
    await row('Receipts on the Canvas', 'the Receipts dialog (the design shows it on every screen)', async () => {
      await rail.getByRole('button', {name: 'Canvas', exact: true}).click(); await settle();
      await header.locator('[data-design="header.receipts"]').click();
    }, s => s.pop.includes('Receipts'));
    await home();
    await row('Tray › Receipts', 'the Receipts dialog (design: Tray › Receipts)', async () => {
      await header.getByRole('button', {name: 'Tray menu', exact: true}).click(); await settle();
      await page.locator('[role="menu"][aria-label="Tray"]').getByText('Receipts', {exact: true}).first().click();
    }, s => s.pop.includes('Receipts'));
    await home();
    await row('ArchHub mark', 'the ArchHub menu', () => header.getByRole('button', {name: 'ArchHub menu', exact: true}).click(), s => s.pop.includes('ArchHub menu'));
    await home();
    await row('Workspace', 'the workspace menu', () => header.locator('[data-design="header.workspace"]').click(), s => s.pop.includes('Workspaces'));
    await home();
    await row('Bell', 'Notifications', () => header.getByRole('button', {name: 'Notifications', exact: true}).click(), s => s.pop.includes('Notifications'));
    await home();
    await row('Tray', 'the tray menu', () => header.getByRole('button', {name: 'Tray menu', exact: true}).click(), s => s.pop.length > 0);
    await home();
    await row('Avatar', 'your profile card', () => rail.getByRole('button', {name: 'Your profile and photo', exact: true}).click(), s => s.pop.includes('Your profile'));
    await home();

    // Home block menus: "<block> options" opens the block's menu; Esc closes it so Home is reachable again.
    await row('Home › Sessions options', 'the block menu', () => page.getByRole('button', {name: 'Sessions options', exact: true}).click(),
      s => s.pop.includes('Block options'));
    await row('Esc on a block menu', 'closes it, Home stays', () => esc(), s => s.screen === 'home' && !s.pop.length);
  } finally {
    await browser.close();
  }
  const failed = rows.filter(r => !r.pass);
  console.log('SUMMARY ' + (rows.length - failed.length) + '/' + rows.length + ' controls go where the design says');
  process.exit(failed.length ? 1 : 0);
})().catch(error => { console.error(error); process.exit(2); });
