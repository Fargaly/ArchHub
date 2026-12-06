/* Explicit Studio precompile. No watcher, network, application, or provider. */
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const {createHash, randomUUID} = require('node:crypto');
const designSource = require('./design_source.cjs');

const owner = path.resolve(__dirname, '..');
const numbered = path.basename(owner) === '03.TOOLS';
const root = numbered ? path.dirname(owner) : owner;
const studio = path.join(root, numbered ? '01.APP/nodelang' : 'nodelang', 'studio');
const output = path.join(studio, 'compiled');
const names = ["tokens.jsx", "ds/index.jsx", "api.js", "icons.jsx", "ui.jsx", "answer-widgets.jsx", "dock.jsx", "ds_home2.jsx", "ds_workshop3.jsx", "ds_screens.jsx", "ds_library.jsx", "ds_settings3.jsx", "watcher-controls.jsx", "ds_firstrun.jsx", "surfaces.jsx", "integration-states.jsx", "project-tools.jsx", "community-tools.jsx", "agent-states.jsx", "research-surfaces.jsx", "dependencies.jsx", "workflow-states.jsx", "decision-results.jsx", "review-states.jsx", "canvas-states.jsx", "desktop.jsx", "research.jsx", "access.jsx", "account-tools.jsx", "docs.jsx", "context-menus.jsx", "app.jsx"];
const version = '7.29.0';
// These are the actual classic-script defaults in this vendored version's
// transformScriptTags/SEe function. Only its inline source maps are omitted.
const options = {presets:['react', 'env'], plugins:['transform-class-properties',
  'transform-object-rest-spread', 'transform-flow-strip-types'], targets:{}, sourceMaps:false};
// The canvas engine is bundled here from the pinned npm package (package.json/lock: exactly 12.11.2),
// never committed as a minified copy. The upstream bytes are pinned by sha256 below.
const XYFLOW = {package:'@xyflow/react', version:'12.11.2', license:'MIT', upstream:'https://github.com/xyflow/xyflow',
  umd_sha256:'6709e2e548e4d7b87bdc651653f3c2af5bfaaf1360241ef59ab918c5dbcea7c8',
  css_sha256:'4171d20d683eae89681eb1fe7c3bf52d8d326103b28078484d26e2f370d81778'};
// The UMD imports react/jsx-runtime; the Studio's React is the classic UMD, so jsx/jsxs map onto createElement.
const XYFLOW_SHIM = 'window.jsxRuntime=window.jsxRuntime||{Fragment:React.Fragment,jsx:function(t,p,k){return React.createElement(t,'
  + 'k===undefined?p:Object.assign({},p,{key:k}));}};window.jsxRuntime.jsxs=window.jsxRuntime.jsx;\n';
// Workshop panes: resizable and collapsible panels from the pinned npm package (exactly 4.14.5). Its CJS build is wrapped
// as a classic script exposing window.ReactResizablePanels; react/jsx-runtime map onto the Studio React (XYFLOW_SHIM).
const PANELS = {package:'react-resizable-panels', version:'4.14.5', license:'MIT', upstream:'https://github.com/bvaughn/react-resizable-panels',
  cjs_sha256:'2b2109483dbaa8f7e63afbfaf943a1019c98acaccdc6c2089d9206b5e0ff3fde'};
const PANELS_HEAD = '(function(){var module={exports:{}},exports=module.exports,require=function(n){if(n===\'react\')return React;'
  + 'if(n===\'react/jsx-runtime\')return window.jsxRuntime;throw new Error(\'Unbundled module: \'+n);};\n';
const PANELS_TAIL = '\n;window.ReactResizablePanels=module.exports;})();\n';
const VENDOR_OUTPUTS = ['xyflow.js', 'xyflow.css', 'react-resizable-panels.js'];
const digest = bytes => createHash('sha256').update(bytes).digest('hex');
const requireThat = (condition, message) => { if (!condition) throw new Error(message); };

function readFile(filename, limit) {
  const info = fs.lstatSync(filename);
  requireThat(info.isFile() && !info.isSymbolicLink() && info.size <= limit,
    'Studio input/output is not a bounded regular file: ' + path.relative(root, filename));
  const bytes = fs.readFileSync(filename);
  requireThat(bytes.length === info.size, 'Studio file changed during its read.');
  return bytes;
}
function input(relative, limit) {
  const physical = numbered && relative.startsWith('nodelang/') ? '01.APP/' + relative
    : numbered && relative.startsWith('packaging/') ? '03.TOOLS/' + relative : relative;
  const bytes = readFile(path.join(root, physical), limit);
  return {path:relative, bytes:bytes.length, sha256:digest(bytes)};
}
function inputs() {
  return {
    compiler:input('packaging/compile_studio.cjs', 128 * 1024),
    babel:input('nodelang/studio/vendor/babel.js', 4 * 1024 * 1024),
    loader:input('nodelang/studio/studio.html', 256 * 1024),
    stylesheet:input('nodelang/studio/style.css', 1024 * 1024),
    inter:input('nodelang/studio/fonts/inter-variable.woff2', 128 * 1024),
    design_tokens:input('nodelang/studio/design-tokens.json', 256 * 1024),
    package:input('package.json', 128 * 1024),
  };
}

// ONE design source (D-021): the archhub-directions design folder. design-tokens.json (W3C DTCG) holds its
// :root tokens as the "archhub-directions" set, refreshed by design_source.cjs whenever the folder is on this
// machine; the studio's CSS custom properties and the window.AH palette are generated from that file here.
const TOKENS = path.join(studio, 'design-tokens.json');
const CSS_BEGIN = '/* design-tokens: generated by compile_studio.cjs from design-tokens.json; edit the design source, never here */\n';
const CSS_END = '/* design-tokens:end */\n';
const JS_BEGIN = '// design-tokens:begin', JS_END = '// design-tokens:end';
const cssName = name => '--' + name.split('.').map(part =>
  part.replace(/([a-z0-9])([A-Z])/g, '$1-$2').replace(/_/g, '-').toLowerCase()).join('-');
function designTokens() {
  const lib = JSON.parse(readFile(TOKENS, 256 * 1024).toString('utf8'));
  const order = lib.$metadata && lib.$metadata.tokenSetOrder;
  requireThat(Array.isArray(order) && order.length && order.every(set => lib[set] && typeof lib[set] === 'object'),
    'design-tokens.json has no token set order.');
  const tokens = new Map(); // DTCG set order: a later set overrides an earlier one.
  const walk = (group, prefix) => {
    for (const [key, value] of Object.entries(group)) {
      if (key.startsWith('$')) continue;
      const name = prefix + key;
      if (value && Object.prototype.hasOwnProperty.call(value, '$value')) {
        const font = value.$type === 'fontFamily' || value.$type === 'fontFamilies';
        const raw = font
          ? (Array.isArray(value.$value) ? value.$value.join(' ') : String(value.$value))
          : String(value.$value);
        const color = value.$type === 'color';
        const alias = /^\{([\w.]+)\}$/.exec(raw);
        requireThat(alias || (color ? /^#[0-9a-fA-F]{6}$/.test(raw) : font ? /^[A-Za-z0-9 ]+$/.test(raw) : /^\d+(\.\d+)?(px)?$/.test(raw)),
          'Design token ' + name + ' has an unsupported value: ' + raw);
        const css = font && raw.includes(' ') ? '"' + raw + '"' : raw;
        tokens.set(name, {type:value.$type, value:color ? raw.toLowerCase() : css, alias:alias && alias[1]});
      } else if (value && typeof value === 'object') walk(value, name + '.');
    }
  };
  for (const set of order) walk(lib[set], '');
  for (const [name, token] of tokens) if (token.alias) {
    const target = tokens.get(token.alias); // DTCG alias: emitted as var() so the link stays live in CSS
    requireThat(target && !target.alias, 'Design token ' + name + ' refers to a missing token ' + token.alias + '.');
    token.value = 'var(' + cssName(token.alias) + ')';
  }
  const css = new Map();
  for (const name of tokens.keys()) {
    requireThat(!css.has(cssName(name)), 'Design tokens ' + css.get(cssName(name)) + ' and ' + name + ' share one CSS name.');
    css.set(cssName(name), name);
  }
  return tokens;
}
function tokenCss(tokens) {
  return CSS_BEGIN + ':root{' + [...tokens].map(([name, token]) => cssName(name) + ':' + token.value).join(';') + '}\n' + CSS_END;
}
function withTokenCss(css, tokens) {
  const begin = CSS_BEGIN.trimEnd(), end = CSS_END.trimEnd();
  let body = css;
  if (css.startsWith(begin)) {
    const offset = css.indexOf(end, begin.length);
    requireThat(offset >= 0, 'style.css has an unterminated design-token block.');
    body = css.slice(offset + end.length).replace(/^\r?\n/, '');
  }
  return tokenCss(tokens) + body;
}
function withTokenPalette(js, tokens) {
  const start = js.indexOf(JS_BEGIN), end = js.indexOf(JS_END);
  requireThat(start > 0 && end > start, 'tokens.jsx has no design-token region.');
  const used = new Set();
  let region = js.slice(start, end).replace(/(\b(\w+)\s*:\s*)'#[0-9a-fA-F]{6}'/g, (match, before, key) => {
    const token = tokens.get('color.' + key);
    requireThat(token, 'tokens.jsx colour ' + key + ' is not a design token.');
    used.add(key);
    return before + "'" + token.value + "'";
  });
  const scale = (key, group) => {
    const entries = [...tokens].filter(([name]) => name.startsWith(group + '.'))
      .map(([name, token]) => [name.slice(group.length + 1), parseFloat(token.value)]).sort((a, b) => a[1] - b[1]);
    requireThat(entries.length, 'Design token group ' + group + ' is empty.');
    const text = key + ': {' + entries.map(([k, v]) => (/^\w+$/.test(k) && !/^\d/.test(k) ? k : "'" + k + "'") + ':' + v).join(', ') + '}';
    const before = region;
    region = region.replace(new RegExp('\\b' + key + ':\\s*\\{[^}]*\\}'), text);
    requireThat(region !== before || before.includes(text), 'tokens.jsx has no ' + key + ' scale.');
  };
  scale('sp', 'space');
  scale('rad', 'radius');
  const palette = [...tokens.keys()].filter(name => /^color\.\w+$/.test(name));
  requireThat(used.size === palette.length, 'tokens.jsx must carry every color.* design token exactly once.');
  return js.slice(0, start) + region + js.slice(end);
}
function writeSource(filename, text) {
  const temporary = filename + '.' + randomUUID() + '.tmp';
  try {
    const handle = fs.openSync(temporary, 'wx');
    try { fs.writeSync(handle, text); } finally { fs.closeSync(handle); }
    fs.renameSync(temporary, filename);
  }
  finally { if (fs.existsSync(temporary)) fs.unlinkSync(temporary); }
}
// Compile writes the generated parts; --check refuses when either differs from design-tokens.json.
function syncDesignTokens(write) {
  const design = designSource.findDesign(root);
  if (design) { // the design folder is here: its :root is the source, the token file follows it
    const held = readFile(TOKENS, 256 * 1024).toString('utf8');
    const next = JSON.stringify(designSource.refreshed(JSON.parse(held), readFile(design, 4 * 1024 * 1024).toString('utf8')), null, 1) + '\n';
    if (next !== held) {
      requireThat(write, 'design-tokens.json is stale against the design source ' + design + '. Run npm run build:studio.');
      writeSource(TOKENS, next);
    }
  }
  const tokens = designTokens();
  for (const [file, apply] of [['style.css', withTokenCss], ['tokens.jsx', withTokenPalette]]) {
    const filename = path.join(studio, file), held = readFile(filename, 1024 * 1024).toString('utf8');
    const next = apply(held, tokens);
    if (next === held) continue;
    requireThat(write, file + ' is not generated from design-tokens.json. Run npm run build:studio.');
    writeSource(filename, next);
  }
  return tokens;
}
function sourceFiles() {
  const files = names.map(source => {
    const bytes = readFile(path.join(studio, source), 1024 * 1024);
    return {source, output:source.replace(/\//g, '-').replace(/\.jsx$/, '.js'), source_bytes:bytes.length,
      source_sha256:digest(bytes), text:new TextDecoder('utf-8', {fatal:true}).decode(bytes)};
  });
  requireThat(files.reduce((sum, file) => sum + file.source_bytes, 0) <= 2 * 1024 * 1024,
    'Studio sources exceed the reviewed 2 MiB aggregate bound.');
  return files;
}
function packageHome(spec) {
  // node_modules of this checkout, or the selected checkout a release snapshot was taken from.
  const roots = [process.env.ARCHHUB_NODE_MODULES, path.join(root, 'node_modules')].filter(Boolean);
  const home = roots.map(dir => path.join(dir, ...spec.package.split('/'))).find(dir => fs.existsSync(path.join(dir, 'package.json')));
  requireThat(home, spec.package + ' is not installed; run npm ci (package-lock pins ' + spec.version + ').');
  const pkg = JSON.parse(readFile(path.join(home, 'package.json'), 64 * 1024).toString('utf8'));
  requireThat(pkg.name === spec.package && pkg.version === spec.version && pkg.license === spec.license,
    spec.package + ' must be exactly ' + spec.version + ' (' + spec.license + ').');
  return home;
}
function vendorOutputs() {
  const home = packageHome(XYFLOW);
  const umd = readFile(path.join(home, 'dist', 'umd', 'index.js'), 1024 * 1024), css = readFile(path.join(home, 'dist', 'base.css'), 256 * 1024);
  requireThat(digest(umd) === XYFLOW.umd_sha256 && digest(css) === XYFLOW.css_sha256, XYFLOW.package + ' bytes differ from the pinned release.');
  const header = '/*! ' + XYFLOW.package + ' ' + XYFLOW.version + ' | ' + XYFLOW.license + ' | ' + XYFLOW.upstream + ' */\n';
  const panels = readFile(path.join(packageHome(PANELS), 'dist', 'react-resizable-panels.cjs'), 256 * 1024);
  requireThat(digest(panels) === PANELS.cjs_sha256, PANELS.package + ' bytes differ from the pinned release.');
  const panelsHeader = '/*! ' + PANELS.package + ' ' + PANELS.version + ' | ' + PANELS.license + ' | ' + PANELS.upstream + ' */\n';
  const record = (bytes, output, spec, upstream) => ({bytes, record:{output, package:spec.package, version:spec.version,
    license:spec.license, upstream:spec.upstream, upstream_sha256:upstream, bytes:bytes.length, sha256:digest(bytes),
    integrity:'sha256-' + createHash('sha256').update(bytes).digest('base64')}});
  return [record(Buffer.concat([Buffer.from(header + XYFLOW_SHIM), umd]), VENDOR_OUTPUTS[0], XYFLOW, XYFLOW.umd_sha256),
    record(Buffer.concat([Buffer.from(header), css]), VENDOR_OUTPUTS[1], XYFLOW, XYFLOW.css_sha256),
    record(Buffer.concat([Buffer.from(panelsHeader + PANELS_HEAD), panels, Buffer.from(PANELS_TAIL)]), VENDOR_OUTPUTS[2], PANELS, PANELS.cjs_sha256)];
}
function generatedDirectory(create) {
  if (create) fs.mkdirSync(output, {recursive:true});
  const info = fs.lstatSync(output);
  requireThat(info.isDirectory() && !info.isSymbolicLink(), 'Studio compiled output must be a real directory.');
}
function writeAtomic(name, bytes) {
  requireThat(name === 'manifest.json' || VENDOR_OUTPUTS.includes(name) || names.some(source => source.replace(/\//g, '-').replace(/\.jsx$/, '.js') === name),
    'Unexpected generated Studio filename.');
  const filename = path.join(output, name);
  const temporary = path.join(output, '.' + name + '.' + randomUUID() + '.tmp');
  try {
    fs.writeFileSync(temporary, bytes, {flag:'wx'});
    fs.renameSync(temporary, filename);
  } finally {
    // One exact owned temporary; never enumerate or recursively remove files.
    if (fs.existsSync(temporary)) fs.unlinkSync(temporary);
  }
}
function same(left, right) { return JSON.stringify(left) === JSON.stringify(right); }

function main() {
  const args = process.argv.slice(2);
  requireThat(args.length === 0 || (args.length === 1 && args[0] === '--check'),
    'Usage: node packaging/compile_studio.cjs [--check]');
  const checking = args[0] === '--check';
  syncDesignTokens(!checking);
  const heldInputs = inputs(), sources = sourceFiles();
  const manifestPath = path.join(output, 'manifest.json');
  if (checking) {
    generatedDirectory(false);
    const manifest = JSON.parse(readFile(manifestPath, 32 * 1024).toString('utf8'));
    requireThat(manifest.format === 1 && manifest.babel_version === version && same(manifest.options, options)
      && same(manifest.inputs, heldInputs) && Array.isArray(manifest.files) && manifest.files.length === names.length,
      'Studio build is missing or stale. Run npm run build:studio.');
    let outputBytes = 0;
    for (let index = 0; index < sources.length; index += 1) {
      const source = sources[index], file = manifest.files[index];
      requireThat(file && file.source === source.source && file.output === source.output
        && file.source_bytes === source.source_bytes && file.source_sha256 === source.source_sha256,
        'Studio compiled source is stale: ' + source.source);
      const bytes = readFile(path.join(output, source.output), 2 * 1024 * 1024);
      requireThat(file.bytes === bytes.length && file.sha256 === digest(bytes)
        && file.integrity === 'sha256-' + createHash('sha256').update(bytes).digest('base64'),
        'Studio compiled output is stale or corrupt: ' + source.output);
      outputBytes += bytes.length;
    }
    requireThat(outputBytes <= 4 * 1024 * 1024, 'Studio output exceeds its aggregate bound.');
    const vendor = vendorOutputs();
    requireThat(same(manifest.vendor, vendor.map(item => item.record)), 'Studio vendor bundle is stale. Run npm run build:studio.');
    for (const item of vendor) requireThat(digest(readFile(path.join(output, item.record.output), 1024 * 1024)) === item.record.sha256,
      'Studio vendor output is stale or corrupt: ' + item.record.output);
    console.log(JSON.stringify({ok:true, action:'check', files:names.length, output_bytes:outputBytes}));
    return;
  }

  // The package is type:module. Load the reviewed standalone UMD bytes into an
  // isolated build context, never require it as an ESM application dependency.
  const Babel = {};
  const vendor = readFile(path.join(studio, 'vendor', 'babel.js'), 4 * 1024 * 1024);
  vm.runInNewContext(vendor.toString('utf8'), {exports:Babel, module:{exports:Babel}},
    {filename:'studio/vendor/babel.js', timeout:10000});
  requireThat(Babel.version === version && typeof Babel.transform === 'function',
    'Vendored Babel changed; review transformScriptTags defaults before building.');
  const outputs = sources.map(source => {
    const filename = '/studio/' + source.source;
    const result = Babel.transform(source.text, {...options, filename, sourceFileName:filename});
    requireThat(result && typeof result.code === 'string', 'Studio transform produced no classic script.');
    // Separate outputs preserve script-level declaration/redefinition timing.
    // Never wrap them in an IIFE/module or concatenate their global scopes.
    const bytes = Buffer.from(result.code + '\n', 'utf8');
    requireThat(bytes.length <= 2 * 1024 * 1024, 'Compiled Studio script exceeds its bound.');
    new vm.Script(result.code, {filename:source.output}); // Parse only; no app code executes here.
    return {bytes, record:{source:source.source, output:source.output,
      source_bytes:source.source_bytes, source_sha256:source.source_sha256,
      bytes:bytes.length, sha256:digest(bytes),
      integrity:'sha256-' + createHash('sha256').update(bytes).digest('base64')}};
  });
  const outputBytes = outputs.reduce((sum, item) => sum + item.bytes.length, 0);
  requireThat(outputBytes <= 4 * 1024 * 1024, 'Studio output exceeds its reviewed 4 MiB aggregate bound.');
  requireThat(same(heldInputs, inputs()) && same(sources.map(({text, ...file}) => file),
    sourceFiles().map(({text, ...file}) => file)), 'Studio inputs changed during compilation; no output published.');
  const bundle = vendorOutputs();
  const manifest = {format:1, babel_version:version, options, inputs:heldInputs,
    files:outputs.map(item => item.record), vendor:bundle.map(item => item.record)};
  const manifestBytes = Buffer.from(JSON.stringify(manifest, null, 2) + '\n');
  requireThat(manifestBytes.length <= 32 * 1024, 'Studio build manifest exceeds its bound.');
  generatedDirectory(true);
  for (const item of [...bundle, ...outputs]) writeAtomic(item.record.output, item.bytes);
  // Publish the admission record last. Partial/interrupted output fails SRI/check.
  writeAtomic('manifest.json', manifestBytes);
  console.log(JSON.stringify({ok:true, action:'compile', files:names.length, output_bytes:outputBytes,
    manifest_sha256:digest(manifestBytes), babel_version:version}));
}
module.exports = {designTokens, tokenCss, withTokenCss, cssName, CSS_BEGIN, CSS_END};
if (require.main === module) {
  try { main(); } catch (error) {
    console.error('Studio precompile refused: ' + error.message);
    process.exitCode = 1;
  }
}
