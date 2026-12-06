'use strict';
// D-017 building block: ONE design source (D-021). design-tokens.json carries the archhub-directions design
// folder's :root tokens (W3C DTCG); compile_studio.cjs generates the studio CSS variables and window.AH from it.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const root = path.resolve(__dirname, '..', '..');
const studio = path.join(root, '01.APP/nodelang/studio');
const read = name => fs.readFileSync(path.join(studio, name), 'utf8');
const {designTokens, tokenCss, withTokenCss, cssName, CSS_BEGIN, CSS_END} = require(path.join(root, '03.TOOLS/packaging/compile_studio.cjs'));
const designSource = require(path.join(root, '03.TOOLS/packaging/design_source.cjs'));

const css = read('style.css');
const block = css.slice(0, css.indexOf(CSS_END) + CSS_END.length);
const rest = css.slice(block.length);

test('every design token is generated into the studio CSS, unchanged', () => {
  const tokens = designTokens();
  assert.ok(css.startsWith(CSS_BEGIN), 'style.css starts with the generated token block');
  assert.equal(block, tokenCss(tokens), 'the block is exactly what design-tokens.json generates');
  const declared = new Set([...block.matchAll(/(--[\w-]+):/g)].map(m => m[1]));
  for (const name of tokens.keys()) assert.ok(declared.has(cssName(name)), name + ' is declared');
  assert.equal(declared.size, tokens.size);
});

test('no studio CSS rule carries a colour of its own', () => {
  const named = /(?<![-\w])(white|black|red|green|blue|gray|grey|silver|orange|yellow|purple|pink|brown|navy|teal)(?![-\w])/i;
  const offenders = [];
  for (const [body] of rest.matchAll(/\{[^{}]*\}/g)) {
    for (const decl of body.slice(1, -1).split(';')) {
      const value = decl.slice(decl.indexOf(':') + 1);
      if (/#[0-9a-f]{3,8}\b/i.test(value) || /\b(rgba?|hsla?|hwb|lab|lch|oklab|oklch)\(/i.test(value) || named.test(value)) offenders.push(decl);
    }
  }
  assert.deepEqual(offenders, []);
  const defined = new Set([...block.matchAll(/(--[\w-]+):/g)].map(m => m[1]));
  const tokenRefs = [...rest.matchAll(/var\((--(?:color|current|radius|space|layout|wire|control|node)-[\w-]+)/g)].map(m => m[1]);
  assert.ok(tokenRefs.length > 400);
  assert.deepEqual(tokenRefs.filter(name => !defined.has(name)), []);
});

test('the rendered studio paints with the token values', async () => {
  const {chromium} = require('playwright');
  const browser = await chromium.launch({headless:true, channel:'chrome'});
  try {
    const page = await browser.newPage();
    await page.setContent('<style>' + css + '</style><button>Run</button>');
    const name = /\}body\{background:var\((--[\w-]+)\)/.exec(rest)[1];
    const token = [...designTokens()].find(([n]) => cssName(n) === name)[1].value;
    const hex = token.match(/[0-9a-f]{2}/g).map(x => parseInt(x, 16));
    const actual = await page.locator('body').evaluate(el => el.ownerDocument.defaultView.getComputedStyle(el).backgroundColor);
    assert.equal(actual, 'rgb(' + hex.join(', ') + ')');
  } finally { await browser.close(); }
});

test('each DESIGNSYS-050 4.9 building block exists once in code', () => {
  const blocks = JSON.parse(read('design-tokens.json')).$extensions['archhub.blocks'];
  assert.deepEqual(Object.keys(blocks), ['AppHeader', 'WorkshopShell', 'AgentPicker', 'DeliveryReceipt', 'PeoplePanel',
    'NodeCard', 'Wire', 'Inspector', 'CanvasComposer', 'RunModeChip', 'HostExecNode', 'ConnectorActionNode']);
  const files = fs.readdirSync(studio).filter(f => f.endsWith('.jsx')).concat(fs.readdirSync(path.join(studio, 'ds')).map(f => 'ds/' + f));
  const sources = files.map(f => [f, read(f)]);
  for (const [name, {code}] of Object.entries(blocks)) {
    if (!code) continue;
    const where = sources.filter(([, text]) => text.includes(code.symbol)).map(([f]) => f);
    assert.deepEqual(where, [code.file], name + ' is defined once, in ' + code.file);
  }
});


test('generated token prefix replaces CRLF or LF once and stays byte-identical', () => {
  const tokens = designTokens();
  for (const newline of ['\n','\r\n']) {
    const body = 'body { color: var(--color-ink); }' + newline;
    const before = tokenCss(tokens).replaceAll('\n', newline) + body;
    const first = withTokenCss(before, tokens), second = withTokenCss(first, tokens);
    assert.equal(first, tokenCss(tokens) + body);
    assert.equal(first, second);
    assert.equal(first.split(CSS_BEGIN.trimEnd()).length - 1, 1);
    assert.throws(() => withTokenCss(CSS_BEGIN.trimEnd() + newline + ':root{}', tokens), /unterminated/);
  }
});

// D-021: the token file follows the archhub-directions design source, never a Penpot copy.
test('the design source :root names every design token the studio paints with', () => {
  const lib = JSON.parse(read('design-tokens.json'));
  assert.deepEqual(lib.$metadata.tokenSetOrder, ['studio-scales', 'archhub-directions'], 'the design set wins over the studio scales');
  assert.ok(!/penpot/i.test(read('design-tokens.json')), 'no Penpot set, id or file remains');
  const sizes = {'f-ui':'"Inter",system-ui', 'f-mono':'"JetBrains Mono",monospace', 'node-r':'6px', 'wire-w':'2', 'row-h':'22px'};
  const html = ':root{color-scheme:light}x{}:root{color-scheme:dark;\n --bg:#0e0e11; /* c */ --ink2:#9B938A; ' +
    Object.keys(designSource.MAP).filter(n => !['bg', 'ink2'].includes(n)).map(n => '--' + n + ':' + (sizes[n] || '#123456')).join(';') + ';--t-fast:120ms}';
  const {set, source} = designSource.designSet(html);
  assert.equal(set.color.bg.$value, '#0E0E11');
  assert.equal(set.color.inkSoft.$value, '#9B938A', '--ink2 is the studio inkSoft');
  assert.equal(set.type.family.ui.$value, 'Inter');
  assert.equal(set.wire.strokeWidth.$value, '2px');
  assert.deepEqual(source.notConsumed, ['t-fast']);
  assert.throws(() => designSource.designSet(html.replace('--ink2:#9B938A;', '')), /no longer names --ink2/);
  const design = designSource.findDesign(root);
  if (!design) return; // CI has no design folder; the committed set is then the last refresh
  const live = designSource.designSet(fs.readFileSync(design, 'utf8'));
  assert.deepEqual(lib['archhub-directions'], live.set, 'design-tokens.json is current with the design source');
  assert.equal(lib.$extensions['archhub.design'].rootSha256, live.source.rootSha256);
});
