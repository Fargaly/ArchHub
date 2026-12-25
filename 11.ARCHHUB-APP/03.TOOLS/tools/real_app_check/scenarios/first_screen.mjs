// The first screen of a fresh profile is there and usable: the sign-in card. Used by packaging/check_body.py.
export const steps = Object.freeze(['the window shows the sign-in screen']);
// settle_ms: memory is read once the start has settled
const FIRST_SCREEN_NODE = { id: 'check.first_screen', params: { looks: 120, look_ms: 100, settle_ms: 60000 } };

export default async function (ctx) {
  const { step, js, sleep, until } = ctx;
  await step('the window shows the sign-in screen', async () => {
    const shown = await until(() => js(`[...document.querySelectorAll('button')].some(b => b.textContent.trim() === 'Sign in with your browser')`),
      Boolean, FIRST_SCREEN_NODE.params.looks, FIRST_SCREEN_NODE.params.look_ms);
    const at = Date.now();
    await sleep(FIRST_SCREEN_NODE.params.settle_ms);
    return { pass: Boolean(shown), why: shown ? '' : 'no sign-in button', got: { shown_at_ms: shown ? at : null } };
  });
}
