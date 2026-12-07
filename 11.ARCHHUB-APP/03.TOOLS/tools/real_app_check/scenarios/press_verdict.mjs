// What one press did, from the page observed before and after it (OBSERVE in everything.mjs).
// `state` folds in what the text hash cannot see: a select's value, aria-current/selected/pressed/expanded/checked,
// and scroll positions (never focus: every press moves it). A press that changes none of it is DEAD, unless the control already
// showed itself as the current place or choice (aria-current, a selected tab, a pressed one-of-many chip):
// pressing "Home" on Home or the open tab again is "already-here", as in every desktop app.
export function pressVerdict(before, after, {wasCurrent = false, forbidden = () => false} = {}) {
  const newPages = after.pages.filter(x => !before.pages.includes(x));
  if (after.errs > before.errs) return 'error';
  if (newPages.length || forbidden(after, before)) return 'opened-a-standalone-page';
  if (after.title !== before.title || after.screens.join() !== before.screens.join()) return 'opened-a-design-place';
  if (after.dialogs.length > before.dialogs.length || after.menus > before.menus) return 'opened-dialog-or-menu';
  if (after.log > before.log || after.blk > before.blk) return 'did-its-action(stubbed-effect)';
  const same = after.hash === before.hash && after.fetches === before.fetches && after.status === before.status && (after.state ?? '') === (before.state ?? '');
  if (same) return wasCurrent ? 'already-here' : 'DEAD';
  return 'did-its-action';
}

// Page-side, given the gate log array: a file input's click opens the OS file chooser, which the page never sees
// (Settings > Account > Photo > Change read as DEAD). The chooser is an outside effect, so it is recorded and not opened.
export const FILE_CHOOSER_STUB = `log=>{const P=HTMLInputElement.prototype;for(const m of ['click','showPicker']){const own=P[m];if(typeof own!=='function')continue;
 P[m]=function(...a){if(String(this.type).toLowerCase()==='file'){log.push('file-chooser:'+(this.getAttribute('accept')||'*'));return;}return own.apply(this,a);};}}`;

// Page-side: true when the element shows it is the current place or the chosen option.
export const IS_CURRENT = `e=>{const c=e.getAttribute('aria-current');return (c&&c!=='false')||e.getAttribute('aria-selected')==='true'||e.getAttribute('aria-pressed')==='true'||e.getAttribute('aria-checked')==='true';}`;
