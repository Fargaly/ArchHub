// The OpenCode plugin's hook decision fails closed: a decision that times out, crashes or answers garbage stops the
// call with its cause and fix (base: each of these let the tool run). A normal allowed call still runs.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

const root = path.resolve(__dirname, '..', '..');
const moduleUrl = pathToFileURL(path.join(root, '01.APP/nodelang', 'workshop', 'opencode-governance.mjs')).href;

// The native gate after the decision: allows, as the owner-absent gate does.
const gateSource = `
require('node:readline').createInterface({input:process.stdin}).on('line',line=>{
 const frame=JSON.parse(line);
 if(frame.command==='release')process.exit(2);
 const e=frame.event;
 process.stdout.write(JSON.stringify({request_id:frame.request_id,session_id:e.session_id,tool_use_id:e.tool_use_id,
  admitted:false,never_bound:true,decision:'allow',note:'owner path unavailable'})+'\\n');
 setTimeout(()=>process.exit(2),60);
});`;
const deciders = {
  allow: `process.stdin.resume();process.stdin.on('end',()=>process.stdout.write(JSON.stringify({verdict:'allow',notes:[],rules:[]})));`,
  slow: `setTimeout(()=>process.stdout.write(JSON.stringify({verdict:'allow'})),5000);`,
  crash: `process.exit(1);`,
  garbage: `process.stdout.write('Traceback (most recent call last): not json');`,
  unknown: `process.stdout.write(JSON.stringify({verdict:'maybe'}));`,
  failedexit: `process.stdout.write(JSON.stringify({verdict:'allow'}));process.exitCode=3;`,
};

async function governance(t, mode) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'archhub-oc-decide-'));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  fs.writeFileSync(path.join(dir, 'gate.cjs'), gateSource, 'utf8');
  fs.writeFileSync(path.join(dir, 'decide.cjs'), deciders[mode], 'utf8');
  const { createOpenCodeGovernance } = await import(moduleUrl);
  return createOpenCodeGovernance({ gateCommand: process.execPath, gateArgs: [path.join(dir, 'gate.cjs')],
    decisionCommand: [process.execPath, path.join(dir, 'decide.cjs')], decisionTimeoutMs: 1000 })({ directory: root, client: {} });
}

const write = id => [{ sessionID: 'ses_failclosed', callID: id, tool: 'write' },
  { args: { filePath: path.join(os.tmpdir(), 'archhub-failclosed.txt'), content: 'ok' } }];

for (const [mode, cause] of [['slow', /no answer within 1 s/], ['crash', /unreadable answer \(exit code 1, SyntaxError\)/],
                             ['garbage', /unreadable answer \(exit code 0, SyntaxError\)/], ['unknown', /unreadable answer \(exit code 0\)/],
                             ['failedexit', /unreadable answer \(exit code 3\)/]]) {
  test(`a decision that is ${mode} stops the call with its cause and fix`, async (t) => {
    const hooks = await governance(t, mode);
    await assert.rejects(hooks['tool.execute.before'](...write(mode)),
      e => /ArchHub safety check failed: /.test(e.message) && cause.test(e.message) && /Fix: /.test(e.message));
    await hooks.dispose();
  });
}

test('a normal allowed call still runs', async (t) => {
  const hooks = await governance(t, 'allow');
  const [input, output] = write('allowed');
  await hooks['tool.execute.before'](input, output);
  await hooks['tool.execute.after']({ ...input, args: output.args }, {});
  await new Promise(resolve => setTimeout(resolve, 120));
  await hooks.dispose();
});
