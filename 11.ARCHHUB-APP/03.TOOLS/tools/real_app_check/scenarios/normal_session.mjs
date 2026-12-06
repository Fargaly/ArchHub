// Normal session for the release window scan (founder rule 33: no unrequested window).
// The installed app opens to the Studio and is used the ordinary way, tab to tab, for the whole
// window (ctx.input.seconds, else the node's scan_seconds), while `nodelang.window_watch gate` watches this rig desktop.
const NORMAL_SESSION_NODE = {id: 'gate.normal_session', params: {
  scan_seconds: 300, studio_tries: 60, studio_try_ms: 1000, settle_ms: 3000, studio_open_ms: 4000, tab_every_ms: 15000}};
const P = NORMAL_SESSION_NODE.params;

export const steps = Object.freeze([
  'the real app opens to the Studio',
  'the app is used tab to tab for the whole scan window',
]);

export default async function (ctx) {
  const { step, js, sleep, until, clickText } = ctx;
  const seconds = Number((ctx.input || {}).seconds || P.scan_seconds);
  await step('the real app opens to the Studio', async () => {
    await until(() => js(`[...document.querySelectorAll('button')].some(b => ['Canvas', 'Open Studio'].includes(b.textContent.trim()))`), Boolean, P.studio_tries, P.studio_try_ms);
    await sleep(P.settle_ms);
    if (await clickText('Open Studio')) await sleep(P.studio_open_ms);
    const ok = await js(`[...document.querySelectorAll('button')].some(b => b.textContent.trim() === 'Canvas')`);
    return { pass: ok, why: ok ? '' : 'Studio not reachable' };
  });
  await step('the app is used tab to tab for the whole scan window', async () => {
    const tabs = ['Chat', 'Workshop', 'System', 'Canvas', 'Home'];
    const end = Date.now() + seconds * 1000;
    let visits = 0;
    for (let i = 0; Date.now() < end; i += 1) {
      if (await clickText(tabs[i % tabs.length])) visits += 1;
      await sleep(P.tab_every_ms);
    }
    return { pass: visits > 0, why: visits ? '' : 'no tab answered', got: { visits, seconds } };
  });
}
