'use strict';
// D-021 ONE design source: the archhub-directions design folder (binding 2026-11-27). Its index.html
// :root block names the colours, type, node radius, wire width and row height. compile_studio.cjs
// refreshes the "archhub-directions" set of design-tokens.json from it whenever the folder is on
// this machine, and --check refuses a stale set. Values the design has no name for live in the
// "studio-scales" set, each stamped with how often the design's own CSS uses that value.
const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');

const DESIGN_FILE = '30.KNOWLEDGE/35.DESIGN-SYSTEM/35.02-APP-DESIGN/01.WIP/archhub-directions/index.html';
const SAME = ['bg', 'bgDeep', 'bgCanvas', 'bgPanel', 'bgSoft', 'bgRaised', 'bgHover', 'line', 'lineSoft', 'lineHair',
  'ink', 'onFill', 'userAv', 'onUserAv', 'accent', 'accentHi', 'accentSoft', 'ok', 'warn', 'err', 'cyan', 'blue', 'purple'];
// design custom property -> [token name, DTCG type]
const MAP = Object.fromEntries([
  ...SAME.map(name => [name, ['color.' + name, 'color']]),
  ['ink2', ['color.inkSoft', 'color']], ['ink3', ['color.inkMuted', 'color']],
  ['f-ui', ['type.family.ui', 'fontFamily']], ['f-mono', ['type.family.code', 'fontFamily']],
  ['node-r', ['node.radius', 'borderRadius']], ['wire-w', ['wire.strokeWidth', 'borderWidth']],
  ['row-h', ['layout.rowHeight', 'dimension']],
]);

// The design folder: ARCHHUB_DESIGN_SOURCE (the index.html), else the workspace above this checkout.
function findDesign(start = __dirname) {
  if (process.env.ARCHHUB_DESIGN_SOURCE) return fs.existsSync(process.env.ARCHHUB_DESIGN_SOURCE) ? process.env.ARCHHUB_DESIGN_SOURCE : null;
  let dir = path.resolve(start);
  while (!fs.existsSync(path.join(dir, DESIGN_FILE)) && path.dirname(dir) !== dir) dir = path.dirname(dir);
  return fs.existsSync(path.join(dir, DESIGN_FILE)) ? path.join(dir, DESIGN_FILE) : null;
}

function rootBlock(html) {
  const blocks = [...html.matchAll(/:root\{([^{}]*)\}/g)].map(m => m[1]).filter(body => /--bg:/.test(body));
  if (blocks.length !== 1) throw new Error('The design source must hold exactly one :root token block, found ' + blocks.length + '.');
  return blocks[0];
}

function declarations(block) {
  const vars = new Map();
  for (const decl of block.replace(/\/\*[\s\S]*?\*\//g, '').split(';')) {
    const m = /^\s*--([\w-]+)\s*:\s*([\s\S]+?)\s*$/.exec(decl);
    if (m) vars.set(m[1], m[2]);
  }
  return vars;
}

function tokenValue(type, raw) {
  if (type === 'color') {
    if (!/^#[0-9a-f]{6}$/i.test(raw)) throw new Error('Design colour is not #rrggbb: ' + raw);
    return raw.toUpperCase();
  }
  if (type === 'fontFamily') return raw.split(',')[0].trim().replace(/^["']|["']$/g, ''); // the family; CSS keeps its own fallbacks
  if (!/^\d+(\.\d+)?(px)?$/.test(raw)) throw new Error('Design size is not a number: ' + raw);
  return raw.endsWith('px') ? raw : raw + 'px';
}

function place(tree, name, token) {
  const parts = name.split('.');
  let at = tree;
  for (const part of parts.slice(0, -1)) at = at[part] || (at[part] = {});
  at[parts.at(-1)] = token;
}

// The "archhub-directions" set and its provenance, read from the design's index.html text.
function designSet(html) {
  const block = rootBlock(html), vars = declarations(block), set = {};
  for (const [name, [token, type]] of Object.entries(MAP)) {
    if (!vars.has(name)) throw new Error('The design source no longer names --' + name + '.');
    place(set, token, {$value: tokenValue(type, vars.get(name)), $type: type, $description: 'design --' + name});
  }
  return {set, source: {file: DESIGN_FILE, rootSha256: crypto.createHash('sha256').update(block).digest('hex'),
    notConsumed: [...vars.keys()].filter(name => !MAP[name])}};
}

// How many times the design's CSS uses a value the design does not name.
function usesInDesign(html, value) {
  const css = [...html.matchAll(/<style>([\s\S]*?)<\/style>/g)].map(m => m[1]).join('\n').toLowerCase();
  const v = String(value).toLowerCase().replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  return (css.match(new RegExp('(?<![\\w.#-])' + v + '(?![\\w.])', 'g')) || []).length;
}

function stampScales(scales, html) {
  const walk = group => {
    for (const [key, value] of Object.entries(group)) {
      if (key.startsWith('$') || !value || typeof value !== 'object') continue;
      if ('$value' in value) {
        const raw = String(value.$value);
        value.$description = /^\{/.test(raw) ? 'alias' : 'not named in the design source; its CSS uses this value ' + usesInDesign(html, raw) + ' times';
      } else walk(value);
    }
  };
  walk(scales);
  return scales;
}

// Refresh the token library from the design text; returns the new library (unchanged object shape).
function refreshed(lib, html) {
  const {set, source} = designSet(html);
  return {'studio-scales': stampScales(lib['studio-scales'], html), 'archhub-directions': set,
    $metadata: {tokenSetOrder: ['studio-scales', 'archhub-directions']},
    $extensions: {...lib.$extensions, 'archhub.design': source}};
}

module.exports = {DESIGN_FILE, MAP, findDesign, rootBlock, declarations, designSet, usesInDesign, refreshed};
