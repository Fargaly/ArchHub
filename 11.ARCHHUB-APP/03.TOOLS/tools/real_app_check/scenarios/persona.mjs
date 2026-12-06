// USERSIM (D-012): one persona works through its jobs on the real app, isolated (real_app_check's
// hidden desktop and run profile). The persona is data: personas/*.json, named by USERSIM_PERSONA
// (usersim.py sets it) because the harness needs the step names before the run starts.
// Each job is one step: the persona's actions with the real mouse, then a check of what a user would
// see. Before each job the page must answer within freezeMs, or the run is a FREEZE and the rest is
// UNREACHED. usersim.json carries the outcome per job; usersim.py turns runs into the gate verdict.
import fs from 'node:fs';
import path from 'node:path';

const persona = JSON.parse(fs.readFileSync(process.env.USERSIM_PERSONA || '', 'utf8'));
if (!persona?.name || !Array.isArray(persona.jobs) || !persona.jobs.length || !(persona.freezeMs > 0) || !(persona.waitFor > 0))
  throw new Error('usersim: the persona file needs a name, jobs, freezeMs and waitFor');
export const steps = persona.jobs.map(job => persona.name + ': ' + job.job);

export default async function run(ctx) {
  const {step, js, sleep, until, clickText, rectOf, mouse} = ctx;
  const outcome = {persona: persona.name, role: persona.role || '', froze: false, jobs: []};
  const write = () => fs.writeFileSync(path.join(ctx.out, 'usersim.json'), JSON.stringify(outcome, null, 1));
  const answers = async () => {
    const answer = js('1').then(() => true, () => false);
    return Promise.race([answer, sleep(persona.freezeMs).then(() => false)]);
  };
  const act = async action => {
    if (action.click) {
      if (!await clickText(action.click, action.within || undefined)) throw new Error('could not find "' + action.click + '"');
    } else if (action.doubleClickText) {
      const point = await rectOf(`[...document.querySelectorAll('*')].find(x => x.children.length === 0 && x.getClientRects().length && x.textContent.trim() === ${JSON.stringify(action.doubleClickText)})`);
      if (!point) throw new Error('could not find "' + action.doubleClickText + '"');
      await mouse(point, 'left', 2);
    } else if (action.waitFor) {
      if (!await until(() => js(action.waitFor), Boolean, Math.ceil((action.wait || persona.waitFor) * 2), 500)) throw new Error('waited for: ' + (action.why || action.waitFor));
    } else if (action.pause) await sleep(action.pause);
    else throw new Error('unknown persona action ' + JSON.stringify(action));
  };
  const done = new Map();
  for (const job of persona.jobs) {
    const row = {id: job.id, job: job.job, why: job.why || '', outcome: 'UNREACHED', detail: ''};
    outcome.jobs.push(row);
    if (outcome.froze) { row.detail = 'the app froze before this job'; write(); continue; }
    const missing = (job.needs || []).filter(id => done.get(id) !== 'DONE');
    if (missing.length) { row.detail = 'needs ' + missing.join(', '); write(); continue; }
    await step(persona.name + ': ' + job.job, async () => {
      if (!await answers()) {
        outcome.froze = true;
        row.outcome = 'FREEZE'; row.detail = 'the page did not answer within ' + (persona.freezeMs) + ' ms';
        return {pass: false, why: row.detail};
      }
      const before = job.before ? await js(job.before) : null;
      try { for (const action of job.do || []) await act(action); }
      catch (error) { row.outcome = 'BROKEN'; row.detail = String(error.message || error).slice(0, 200); return {pass: false, why: row.detail}; }
      const seen = await until(() => js('(' + job.done + ')(' + JSON.stringify(before) + ')'), Boolean, Math.ceil((job.wait || persona.waitFor) * 2), 500);
      if (!await answers()) { outcome.froze = true; row.outcome = 'FREEZE'; row.detail = 'the page stopped answering after the job'; return {pass: false, why: row.detail}; }
      row.outcome = seen ? 'DONE' : 'BROKEN';
      row.detail = seen ? '' : 'not seen: ' + (job.expect || job.done);
      return {pass: Boolean(seen), why: row.detail, got: {before, seen: Boolean(seen)}};
    });
    done.set(job.id, row.outcome);
    write();
  }
  write();
}
