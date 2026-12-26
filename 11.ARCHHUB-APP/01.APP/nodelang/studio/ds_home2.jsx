// Home: Penpot ef7b4b6f; task files and Workshop owners fill the saved design's slots.
(() => {
  const {executeAction} = window.ArchHubAPI;
  const api = window.ArchHubAPI;
  const {useData, useApp, Btn} = window.UI;
  const Icon = window.AHIcon;
  function Sheet({mark = false, large = false}) {
    const s = useData(), w = s.watcher;
    const points = w.geometry.walls.flatMap(line => [[line[0], line[1]], [line[2], line[3]]]);
    const xs = points.map(p => p[0]), ys = points.map(p => p[1]);
    const bounds = points.length ? [Math.min(...xs), Math.min(...ys), Math.max(1, Math.max(...xs) - Math.min(...xs)), Math.max(1, Math.max(...ys) - Math.min(...ys))] : [0, 0, 1, 1];
    return <svg width={large ? '100%' : 86} height={large ? 112 : 60} viewBox={bounds.join(' ')} aria-label={w.host || 'Source preview'} style={{borderRadius: 6, background: 'var(--current-color-ce7e3db)', display: 'block'}}><g fill="none" stroke={mark ? 'var(--color-accent)' : 'var(--current-color-c6b675f)'} strokeWidth="1" vectorEffect="non-scaling-stroke">{w.geometry.walls.map(([x1, y1, x2, y2], i) => <path key={i} d={`M${x1} ${y1}L${x2} ${y2}`} />)}</g></svg>;
  }
  const statusText = st => ({'IN REVIEW': 'Needs you', WIP: 'In progress', PLANNED: 'Planned', DONE: 'Done', ARCHIVED: 'Archived', STOPPED: 'Blocked'})[st] || st || '';
  const KEY = 'archhub.home.layout.v1';
  const writeInspectorWidth = value => api.setInspectorWidth(value);
  const describe = value => {
    if (value == null || value === '') return '';
    if (Array.isArray(value)) return value.map(describe).filter(Boolean).join(' · ');
    if (typeof value === 'object') {
      const head = ['title', 'name', 'text', 'label', 'what', 'summary'].map(key => value[key]).find(item => typeof item === 'string' && item);
      const rest = Object.entries(value).filter(([key, item]) => item != null && item !== '' && !['id', 'title', 'name', 'text', 'label', 'what', 'summary'].includes(key)).slice(0, 8)
        .map(([key, item]) => key + ' ' + (typeof item === 'object' ? describe(item) : String(item)));
      return [head, ...rest].filter(Boolean).join(' · ');
    }
    return String(value);
  };
  const factText = value => describe(value);
  const useLabel = value => String(value || '').replace(/(?:[A-Za-z]:[\\/]|\\\\)[^\n·]+/g, path => path.trim().split(/[\\/]/).filter(Boolean).pop() || path);
  const middle = value => {
    const text = String(value || '');
    if (text.length <= 42) return text;
    return text.slice(0, 18) + '\u2026' + text.slice(-18);
  };
  const outputRecord = value => {
    if (value == null || value === '') return null;
    if (typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean') return {name: '', excerpt: String(value), thumb: ''};
    if (Array.isArray(value)) return outputRecord(value.find(item => item != null && item !== ''));
    const name = ['name', 'title', 'file', 'path'].map(key => value[key]).find(item => typeof item === 'string' && item) || '';
    const excerpt = ['excerpt', 'text', 'summary', 'preview'].map(key => value[key]).find(item => typeof item === 'string' && item) || describe(value);
    const thumb = ['thumbnail', 'thumb', 'image'].map(key => value[key]).find(item => typeof item === 'string' && /^https?:|^data:image\//.test(item)) || '';
    return excerpt || name || thumb ? {name, excerpt, thumb} : null;
  };
  const stepKeys = step => {
    if (step == null) return [];
    if (typeof step !== 'object') return [String(step)];
    return [step.id, step.key, step.title, step.name, step.what, step.text].filter(item => typeof item === 'string' && item);
  };
  const progressBag = progress => {
    if (!progress || typeof progress !== 'object' || Array.isArray(progress)) return null;
    const nested = progress.steps;
    if (nested && typeof nested === 'object' && !Array.isArray(nested)) return nested;
    return progress;
  };
  const recordedStep = (step, progress) => {
    const bag = progressBag(progress);
    if (!bag) return null;
    for (const key of stepKeys(step)) {
      if (Object.hasOwn(bag, key)) return bag[key];
    }
    return null;
  };
  const taskNotes = rows => (Array.isArray(rows) ? rows : []).filter(item => item && typeof item === 'object' && (!item.role || item.role === 'task'));
  const taskMessages = task => [...new Map([...taskNotes(task && task.fileMessages), ...taskNotes(task && task.agentLog), ...taskNotes(task && task.messages)].map((item, index) => [item.id || 'file-' + index, item])).values()];
  // A Workshop card's Show asks for the cursor in that thread's composer. The ask outlives the screen's remount when the
  // thread opens, and ends on the first composer render that shows that thread (focused) or another thread (dropped).
  let focusAsk = null, homeShown = '';
  // Home keeps no copy of its owners: its layout is the published homeLayout record (api state), so a remount draws from it at once.
  // A read that never answers ends as a Retry after a bound instead of leaving "Loading sessions" up.
  // The bound is the Home load budget the Workshop node owns (home_load_ms); with no budget the read is left to answer.
  const bounded = (read, what) => {
    const ms = Number(api.getSnapshot().runtimeParameters?.home_load_ms ?? window.ARCHHUB_BOOT?.home_load_ms);
    if (!Number.isSafeInteger(ms) || ms <= 0) return read;
    let timer;
    return Promise.race([read, new Promise((_, reject) => { timer = window.setTimeout(() => reject(Error(what + ' did not answer. Retry.')), ms); })])
      .finally(() => window.clearTimeout(timer));
  };
  const homeSessionToResume = (listing, selection, tasks = api.getSnapshot().tasks || []) => {
    const owners = new Map(tasks.map(row => [row.id, row]));
    const files = listing.groups.flatMap(group => group.sessions).filter(file => file.task && file.path && file.state !== 'archived' &&
      !registration(owners.get(file.task) || {id: file.task}));
    for (const id of [...selection, listing.recentTask]) {
      const file = files.find(file => file.task === id);
      if (file) return file;
    }
    return files.sort((a, b) => String(b.updated || '').localeCompare(String(a.updated || ''), 'en', {numeric: true}))[0];
  };
  const homeDestination = route => {
    if (route === 'workshop' || route === 'canvas') return {route: 'home', face: route, library: false};
    if (route === 'library' || route === 'skills') return {route: 'home', face: 'canvas', library: true};
    return null;
  };
  const stepOf = (step, progress) => {
    const recorded = recordedStep(step, progress);
    const raw = recorded == null || recorded === '' ? '' : (typeof recorded === 'object' ? String(recorded.status || recorded.state || '') : String(recorded));
    const named = source => source && typeof source === 'object' ? String(source.ownerName || source.owner || source.agent || source.who || '').trim() : '';
    const owner = (recorded && typeof recorded === 'object' && named(recorded)) || named(step) || '';
    const text = raw.trim();
    if (!text) return {kind: 'unreported', label: 'Planned', owner};
    if (/error|fail/i.test(text)) return {kind: 'error', label: 'error', owner};
    if (/block/i.test(text)) return {kind: 'blocked', label: 'blocked', owner};
    if (/done|complete|saved/i.test(text)) return {kind: 'done', label: 'done', owner};
    if (/await/i.test(text)) return {kind: 'awaiting', label: 'awaiting', owner};
    if (/work|current|wip/i.test(text)) return {kind: 'working', label: 'working', owner};
    if (/next|planned/i.test(text)) return {kind: 'next', label: text, owner};
    return {kind: 'recorded', label: text, owner};
  };
  const sameList = (before, after) => {
    const left = Array.isArray(before) ? before.map(item => JSON.stringify(item)) : [];
    const right = Array.isArray(after) ? after.map(item => JSON.stringify(item)) : [];
    return left.length === right.length && left.every((item, index) => item === right[index]);
  };
  const commitList = (before, after, save) => {
    if (sameList(before, after)) return false;
    save(after);
    return true;
  };
  const RP = window.ReactResizablePanels;
  const Group = RP ? RP.Group : ({children, className, id}) => <div id={id} className={className}>{children}</div>;
  const Column = RP ? RP.Panel : ({children, className}) => <div className={className}>{children}</div>;
  const Separator = RP ? RP.Separator : () => null;
  function ItemList({label, icon, items, choices, onCommit, action = 'Edit'}) {
    const source = Array.isArray(items) ? items : [];
    const stamp = JSON.stringify(source);
    const [hold, setHold] = React.useState({stamp, rows: source});
    const rows = hold.stamp === stamp ? hold.rows : source;
    const setRows = next => setHold({stamp, rows: typeof next === 'function' ? next(rows) : next});
    const commit = next => {
      const cleaned = (Array.isArray(next) ? next : []).filter(item => item !== '');
      if (!commitList(source, cleaned, onCommit)) return false;
      setRows(cleaned);
      return true;
    };
    return <details className="ah-disclosure dx-fact dx-edit-field" data-dx-list={label}>
      <summary aria-label={action.startsWith('Edit ') ? action : undefined}><span>{label}</span><span className="dx-edit-label">{action.startsWith('Edit ') ? 'Edit' : action}</span><b>{source.map(describe).join(' · ') || ''}</b></summary>
      {rows.map((row, index) => choices ? <window.UI.AgentPicker key={stamp + ':' + index} label={label + ' ' + (index + 1)} choices={choices} to={row} setTo={value => { if (value === row) return; const next = rows.slice(); next[index] = value; commit(next); }} /> : <input key={stamp + ':' + index} aria-label={label + ' ' + (index + 1)} defaultValue={describe(row)} onBlur={event => { if (event.target.value === describe(row)) return; const next = rows.slice(); next[index] = event.target.value; commit(next); }} />)}
      <button type="button" className="dx-link" onClick={() => executeAction('ui.select', () => setRows(current => [...current, '']))}>{choices ? '+ Add agent' : '+ Add'}</button>
    </details>;
  }
  // A session label is "agent / project folder / session id": people read the first two; the id stays in Workshop Inspect.
  const humanLabel = label => String(label || '').split(' / ').slice(0, 2).join(' · ');
  // One owner for the Home list and the header's count: every session row and the section it sits in.
  const sameHomePath = api.sameSessionPath;
  const registration = row => row.declaration === true || (String(row.id).startsWith('declared-') &&
    !(row.declarations || []).some(item => item.work === row.id));

  const homeRows = (s, layout) => {
    const hidden = layout?.hidden || [], order = layout?.order || [];
    const workspaces = s.workspaces || [];
    const projectLabel = (id, label) => {
      const workspace = workspaces.find(item => id ? item.id === id : label && (item.label || item.name) === label);
      const name = workspace?.label || workspace?.name || '';
      return workspace?.register?.number ? workspace.register.number + ' · ' + name : name;
    };
    // A held run names its session by task id or by the session file it runs in.
    // A card held in a group shows once, inside its group card (one decision for cards of one kind).
    const held = (s.approvals || []).filter(c => c.status === 'pending' && !c.group);
    const tasksAtPath = new Map();
    for (const row of s.tasks || []) {
      const path = api.sessionPathKey(row.sessionPath);
      if (path) tasksAtPath.set(path, tasksAtPath.has(path) ? null : row.id);
    }
    const ownersOf = card => {
      const refs = card.canvasNodes || [];
      const ids = new Set([card.taskId, card.task_id, ...(card.taskIds || []), ...refs.map(ref=>ref.taskId)].filter(Boolean));
      if (card.work && card.work !== card.id && !sameHomePath(card.work,card.path)) ids.add(card.work);
      const paths = refs.filter(ref=>!ref.taskId && !refs.some(other=>other.taskId && sameHomePath(other.path,ref.path))).map(ref=>ref.path);
      if (!refs.length && !ids.size) paths.push(card.path);
      for (const path of paths.filter(Boolean)) {
        const key = api.sessionPathKey(path);
        if (!tasksAtPath.has(key)) ids.add(path);
        else if (tasksAtPath.get(key)) ids.add(tasksAtPath.get(key));
      }
      return ids;
    };
    const owners = new Map(held.map(card=>[card,ownersOf(card)]));
    const waiting = new Set([...owners.values()].flatMap(ids=>[...ids]));
    const rank=id=>{const index=order.indexOf(id);return index<0?order.length:index;};
    const tasks = (s.tasks || []).filter(t => t.status !== 'ARCHIVED' && !registration(t)).sort((a,b)=>Number(waiting.has(b.id)||b.status==='IN REVIEW')-Number(waiting.has(a.id)||a.status==='IN REVIEW')||Number(!!b.homePinned)-Number(!!a.homePinned)||rank(a.id)-rank(b.id));
    const sessionRows = [
      ...(s.tasks||[]).filter(t=>!hidden.includes(t.id)).sort((a,b)=>tasks.indexOf(a)-tasks.indexOf(b)).map(t=>({...t,kind:(s.graphs||[]).find(row=>row.path===t.sessionPath)?.kind||'agent-session'})),
      ...(s.graphs||[]).filter(row=>row.kind==='workflow'&&!hidden.includes(row.path)&&!(s.tasks||[]).some(t=>t.sessionPath===row.path)).map(row=>({...row,id:row.path,title:row.title||row.name,sessionPath:row.path,fileOnly:true}))
    ];
    // One row per piece of work: a further live agent on it is an avatar on that row, never a second row.
    for(const agent of (s.agentGraph?.sessions||[]).filter(agent=>agent.status==='working')){
      // A row whose run record says it stopped (interrupted, limit reached) has nobody working on it now.
      const row=sessionRows.find(row=>row.id===agent.task);
      if(row&&!window.UI.taskRowReason(row)){
        row.workingNow=true;
        const members=[...(row.members||[])];
        const idx=members.findIndex(member=>member.id===agent.id||(member.roots||[]).includes(agent.id)||!member.id&&member.name===agent.name);
        if(idx>=0){members[idx]={...members[idx],live:true};row.members=members;}
        else if(agent.name){row.members=[...members,{id:agent.id,roots:[agent.id],name:agent.name,live:true}];}
      }
    }
    // A held run that belongs to no listed session is a row too: it needs him, so it is shown and counted.
    for(const card of held.filter((card,index)=>held.findIndex(other=>(other.input_digest||other.id)===(card.input_digest||card.id))===index))
      if(!sessionRows.some(row=>!registration(row)&&owners.get(card).has(row.id)))
        sessionRows.unshift({id:'approval:'+card.id,title:card.payload?.what||card.title||'A run waits for your approval',kind:'agent-session',approval:card.id,who:card.who||'',project:card.project||'',
          ...(card.taskTitle?{description:card.taskTitle}:{})});
    // A group he denied whole stays on Home as a notice until he has seen it ("nothing ran"), never a silent close.
    for(const card of (s.approvals||[]).filter(c=>['group','social','health'].includes(c.approvalKind)&&c.status!=='pending'&&c.notice&&!c.notice.seen))
      sessionRows.unshift({id:'approval:'+card.id,title:card.title,kind:'agent-session',approval:card.id,notice:card.notice,who:card.who||''});
    // A piece of work (F337) that lost its agent stays an open row; old per-agent-run rows go under Older.
    const isLiveMember=m=>m&&(typeof m==='object'?(m.live===true||(m.live!==false&&!m.left&&!m.stale)):Boolean(m));
    const pieceOfWork=row=>(row.members||[]).length>0&&!String(row.id).startsWith('declared-')&&row.status!=='DONE'&&row.status!=='ARCHIVED';
    // A dead piece of work (no live agent for 24 h) sits under Older and still offers Continue.
    const paused=row=>row.paused===true||[row.status,row.outcome,row.rowState].some(value=>String(value).toLowerCase()==='paused');
    const interruptedWork=row=>pieceOfWork(row)&&!row.workingNow&&!paused(row)&&
      (row.outcome==='interrupted'||window.UI.taskRowReason?.(row)==='interrupted'||row.outcome==='unknown'||!!row.stale||!(row.members||[]).some(isLiveMember));
    const sectionOf=row=>{
      if(held.some(card=>row.approval===card.id)||waiting.has(row.id))return 'Needs you';  // a held run needs him, whoever is working
      if(row.notice)return 'Today';
      if([row.outcome,row.status].some(value=>/^(failed|error)$/i.test(value||''))||(row.activity||[]).some(step=>/^(failed|error)$/i.test(step.status||''))||Object.values(progressBag(row.progress)||{}).some(value=>/fail|error/i.test(typeof value==='object'?value?.status||value?.state||'':String(value))))return 'Failed';
      if(window.UI.taskRowReason?.(row)||['interrupted','unknown'].includes(row.outcome)||row.capacity==='LIMIT_REACHED')return 'Failed';
      if(row.status==='IN REVIEW')return 'Needs you';
      if(paused(row))return 'Paused';
      if(row.workingNow&&!['DONE','ARCHIVED','STOPPED','FAILED','ERROR'].includes(row.status))return 'Working now';
      if(!row.stale&&row.status!=='stale'&&(interruptedWork(row)||!row.fileOnly&&!row.notice&&!['DONE','ARCHIVED'].includes(row.status)))return 'Queued';
      if(row.status==='ARCHIVED'||row.stale||row.status==='stale'||['interrupted','unknown'].includes(row.outcome)||window.UI.taskRowReason(row)==='interrupted')return 'Older / archived';
      const date=new Date(row.updated_at||row.modified||row.updatedAt||0),today=new Date();today.setHours(0,0,0,0);
      return date>=today?'Today':'Older / archived';
    };
    const list = tasks.filter(t => !hidden.includes(t.id));
    // The session Home shows selected: the one asked for, else the pinned one, else the first listed (the Canvas rail opens the same one).
    const resumed = focus => list.find(t => t.id === focus) || list.find(t=>t.homePinned) || list[0];
    // Needs you counts decisions and approvals. Failed agent steps stay in Sessions for their agents to repair.
    // Home, the header, Workshop, tab badges, the bell and BABOOM share this definition.
    const needs = row => sectionOf(row) === 'Needs you', working = row => sectionOf(row) === 'Working now';
    const shown = row => !hidden.includes(row.id) && !registration(row) && row.status !== 'ARCHIVED' && row.state !== 'archived' && !row.stale;
    // The held run of a row, when it has one (the card's "needs your approval" line opens it).
    const heldOf = row => held.find(card => owners.get(card).has(row.id) || row.approval === card.id);
    // One held run once: two cards of one run (same input digest) are one approval.
    const heldRuns = held.filter((card, index) => held.findIndex(other => (other.input_digest || other.id) === (card.input_digest || card.id)) === index);
    const isWaiting = card => heldRuns.includes(card);
    return {waiting, tasks, list, resumed, sessionRows, sectionOf, needs, working, heldOf, heldRuns, isWaiting, shown, interruptedWork,
      projectLabel, needsYou: sessionRows.filter(row => shown(row) && needs(row)).length,
      running: sessionRows.filter(row => shown(row) && working(row)).length};
  };
  const isWorkflowStep = (node, row) => {
    if (!node || node.fixed || node.kind === 'Session') return false;
    if (['fixed-agent', 'fixed-you', 'fixed-workshop', 'start'].includes(node.id)) return false;
    if (node.children?.length) return false;
    const t = String(node.type || '');
    if (t === 'note' || t === 'group' || /^thing\.(session|you|agent|setting|workshop)$/.test(t) || t.startsWith('trigger.')) return false;
    if (t.startsWith('param.')) return Boolean((row?.activity || []).some(item => item && item.id === node.id && item.status));
    return true;
  };
  // Inspector › This task › Session (design sessTabHTML): Done when, who works on it (read only each), inputs from other
  // sessions, run budget. Done when and input links are the session model's (POST /api/session-model); read-only agents and
  // the run budget are the Session node's own values, the same ones its card shows. One value, one owner each.
  function VerifiedWork({task}) {
    const {verified = 0, total = 0, results = {}} = task?.verification || {};
    const latest = Object.values(results).sort((a, b) => b.at.localeCompare(a.at))[0];
    return <div aria-label="Installed verification"><p>{total
      ? verified + ' of ' + total + ' checks verified (' + Math.round(100 * verified / total) + '%)'
      : 'Acceptance list missing'}</p>{latest && <small>Latest evidence · {latest.evidence}</small>}</div>;
  }

  function SessionInspector({s, u, task, onOpenAutomate, onOpenPeople}) {
    const path = api.getSessionPath(), session = s.graph.nodes.find(row => row.fixed && row.type === 'thing.session');
    const [attempt, setAttempt] = React.useState(0), [load, setLoad] = React.useState({status: 'waiting'});
    const stamp = path + ':' + (s.graph.revision || '') + ':' + s.graph.nodes.length + ':' + attempt;
    React.useEffect(() => {
      if (!path) return undefined;
      let current = true; setLoad(held => held.status === 'loaded' ? held : {status: 'waiting'});
      Promise.all([api.readSessionModel(path), api.sessionInputLinks(path)]).then(([row, rows]) => { if (current) setLoad({status: row ? 'loaded' : 'empty', row, links: rows || []}); },
        error => { if (current) setLoad({status: 'error', message: error.message}); });
      return () => { current = false; };
    }, [stamp]);
    // Per-session Density (design app.js:2188): this session's value wins while it is open; leaving it restores the Settings value.
    const sessionDensity = load.row?.settings?.['Appearance.Density'] || '', globalDensity = (s.settings || []).find(row => row.id === 'Appearance.Density')?.value;
    React.useEffect(() => {
      if (!sessionDensity) return undefined;
      document.body.classList.toggle('compact', sessionDensity === 'Compact');
      return () => document.body.classList.toggle('compact', globalDensity === 'Compact');
    }, [sessionDensity, globalDensity]);
    const setDensity = value => u.act(() => api.setSessionModel(path, {settings: {'Appearance.Density': value === 'Same as Settings' ? null : value}})
      .then(row => { if (row) setLoad(held => ({...held, row})); return row; }));
    if (!path) return null;
    if (load.status === 'waiting') return <section className="v48-session-inspector" aria-label="Session"><h3>Session</h3><p role="status">Reading this session…</p></section>;
    if (load.status === 'error') return <section className="v48-session-inspector" aria-label="Session"><h3>Session</h3><p role="alert">{load.message}</p><button type="button" className="dx-link" onClick={event => executeAction('ui.select', () => setAttempt(value => value + 1), event)}>Retry session</button></section>;
    if (load.status === 'empty') return <section className="v48-session-inspector" aria-label="Session"><h3>Session</h3><p className="muted">This file has no session record yet.</p></section>;
    const model = {state: 'loaded', row: load.row}, links = load.links, setModel = next => setLoad(held => ({...held, row: next.row}));
    const checks = s.graph.nodes.filter(row => !row.fixed && (/check/i.test(row.type) || /check/i.test(row.category || '') || /check/i.test(row.title || '')));
    const done = model.state === 'loaded' ? model.row.doneCheck : null, tries = done?.tries || 0;
    const doneState = !done ? 'Not set' : done.blocked ? 'Blocked · failed 3 of 3' : tries ? 'Failed ' + tries + ' of 3' : 'Not run yet';
    const setDone = node => u.act(() => api.setSessionModel(path, {doneCheck: node ? {node} : null}).then(row => { setModel({state: 'loaded', row}); return row; }));
    const readOnly = session?.params?.read_only_agents || [], members = (task?.members || []).map(row => row.name).concat(task?.members?.length ? [] : task?.agents || []);
    const setReadOnly = (name, on) => u.act(() => api.setNodeParam(session.id, 'read_only_agents', on ? [...new Set([...readOnly, name])] : readOnly.filter(row => row !== name)));
    const budget = (session?.parameterSchema || []).find(row => row.key === 'run_budget');
    const triggers = s.graph.nodes.filter(row => row.type?.startsWith('trigger.'));
    const armedCount = triggers.filter(row => row.params?.armed !== false).length;
    if (load.status === 'loaded') return <section className="v48-session-inspector" data-design="inspector.session" aria-label="Session">
      <h3>Session</h3>
      {task && <div className="sst-group"><span className="eyebrow">Identity</span>
        <div className="sst-row"><span>State</span><b>{statusText(task.status)}</b></div>
        <label className="sst-row"><span>Keep on Home</span><input type="checkbox" aria-label="Keep on Home" checked={!!task.homePinned} onChange={event => u.act(() => api.setTaskSession(task.id, {homePinned: event.target.checked}))} /></label>
      </div>}
      <div className="sst-group"><span className="eyebrow">Completion</span>
        <label className="grid">Done when<select data-design="inspector.session.donewhen" aria-label="Done when" value={done?.node || ''} onChange={event => setDone(event.target.value)}>
          <option value="">{checks.length ? 'Pick a check on this canvas…' : 'Add a Check node to this canvas first'}</option>{checks.map(row => <option key={row.id} value={row.id}>{row.title}</option>)}</select></label>
        <div className="sst-row"><p className="muted" data-design="inspector.session.donestate">{doneState}{done ? ' · three failures in a row block Done' : ''}</p>{done?.node && <button type="button" className="dx-link" onClick={event => executeAction('ui.select', () => setDone(''), event)}>Clear</button>}</div>
        <VerifiedWork task={task}/>
      </div>
      <div className="sst-group"><h4>Who works on it</h4>
        {/* Design archhub-directions app.js 2151: avatar, name, status, Read only switch; Continue hands the work to that agent. */}
        <div className="ssag">{members.map(name => { const member = (task?.members || []).find(row => row.name === name), live = !!member?.live;
          const ro = Array.isArray(task?.readOnlyAgents) ? task.readOnlyAgents.includes(name) : readOnly.includes(name);
          const toggle = () => typeof api.setTaskAgentAccess === 'function' && task ? u.act(() => api.setTaskAgentAccess(task.id, name, ro ? 'edit' : 'read-only')) : setReadOnly(name, !ro);
          return <span className="ssm" key={name} data-design="session.member"><window.UI.Av id={name} size={24}/><b dir="auto">{name}</b><em>{live ? 'Working' : 'Not running'}</em>
            <span className="ssro">Read only<button type="button" className={'sw sm' + (ro ? ' on' : '')} role="switch" aria-checked={ro} aria-label={name + ' read only'} disabled={!session && typeof api.setTaskAgentAccess !== 'function'} onClick={event => executeAction('ui.select', toggle, event)}><i/></button></span>
            {!live && task && typeof api.reassignTask === 'function' && <button type="button" className="dx-link ssgo" onClick={event => executeAction('ui.select', () => u.act(() => api.reassignTask(task.id, name)), event)}>Continue with {name}</button>}</span>; })}
          {!members.length && <p className="hint">No agent yet.</p>}</div>
        <div className="ssact2">{onOpenPeople && <Btn sm onClick={event => executeAction('ui.select', () => onOpenPeople(), event)}><Icon name="plus" size={12}/> Add an agent</Btn>}<button type="button" className="dx-link" onClick={event => executeAction('ui.select', () => u.go('settings/Agents'), event)}>People and agents…</button></div>
      </div>
      <div className="sst-group"><h4>Inputs from other sessions</h4>
        {links.length ? links.map(link => <p key={link.source.id + link.output} className="v48-session-param"><span title={u.advanced ? link.source.path : undefined}>{u.advanced ? link.source.path : String(link.source.title || link.source.path || '').split(/[\\/]/).pop().replace(/\.archhub$/i, '')}<em>{link.output}</em></span><b>{link.state === 'ready' ? 'Ready' : link.state === 'failed' ? 'Failed' : link.state === 'waiting' ? 'Waiting' : 'Source missing'}</b></p>) : <p className="muted">No input links. Wire another session's output into this one to make one.</p>}
      </div>
      <div className="sst-group"><span className="eyebrow">How it runs</span>
        {budget && window.UI.ValueWidget && <label className="grid">Run budget<window.UI.ValueWidget n={session} p={budget} value={session.params.run_budget} u={u}/></label>}
        <div className="sst-row"><span>Automation<em>{armedCount ? armedCount + ' armed' : triggers.length ? 'Paused' : 'No triggers'}</em></span>{onOpenAutomate && <button type="button" className="dx-link" onClick={event => executeAction('ui.select', () => onOpenAutomate(), event)}>{triggers.length ? 'Open Automate' : 'Make one'}</button>}</div>
      </div>
      {/* Design app.js:2188: Look for this session. Only Look settings differ per session; the value lives in this session file's settings. */}
      <div className="sst-group"><span className="eyebrow">Look for this session</span>
        <label className="sst-row"><span>Density<em>Only Look settings can differ per session</em></span><select aria-label="Density for this session" value={sessionDensity || 'Same as Settings'} onChange={event => setDensity(event.target.value)}>{['Same as Settings', 'Compact', 'Comfortable'].map(o => <option key={o}>{o}</option>)}</select></label>
      </div>
      {/* Design app.js:2190: the session's actions sit together at the end. */}
      {task && <div className="ssact"><Btn sm onClick={event => executeAction('ui.select', () => onOpenAutomate && onOpenAutomate(), event)}><Icon name="clock" size={13}/> Make an automation from it</Btn><button type="button" className="dx-quiet" onClick={event => executeAction('ui.select', () => u.act(() => api.duplicateHomeTask(task.id, path)), event)}>Duplicate</button><button type="button" className="dx-quiet" onClick={event => executeAction('ui.select', () => u.act(() => api.setTaskSession(task.id, {status: 'ARCHIVED'})), event)}>Archive</button></div>}
    </section>;
    return null;
  }

  function AutomateInspector({s, u, task, onInspect}) {
    const path = api.getSessionPath?.() || task?.sessionPath || '';
    const [localTriggers, setLocalTriggers] = React.useState([]);
    const [localArmed, setLocalArmed] = React.useState({});
    const [confirmDeleteId, setConfirmDeleteId] = React.useState('');
    const [localRuns, setLocalRuns] = React.useState([]);
    const [runsLoad, setRunsLoad] = React.useState({status: 'empty', rows: [], message: ''});
    const [attempt, setAttempt] = React.useState(0);
    const [busy, setBusy] = React.useState(false);
    const pausedAll = Boolean(s.desktop?.automationsPaused);
    React.useEffect(() => {
      if (!path || typeof api.sessionRuns !== 'function') {
        setRunsLoad({status: 'empty', rows: [], message: ''});
        return undefined;
      }
      let live = true;
      setRunsLoad({status: 'waiting', rows: [], message: ''});
      api.sessionRuns(path, 1000).then(
        rows => {
          if (!live) return;
          const list = Array.isArray(rows) ? rows.filter(Boolean) : [];
          setRunsLoad({status: list.length > 0 ? 'loaded' : 'empty', rows: list, message: ''});
        },
        error => {
          if (!live) return;
          setRunsLoad({status: 'error', rows: [], message: error?.message || 'Could not read automation runs.'});
        }
      );
      return () => { live = false; };
    }, [path, s.graph?.revision, attempt]);
    const graphTriggers = (s.graph?.nodes || []).filter(row => row.type?.startsWith('trigger.')).map(row => ({
      id: row.id,
      title: row.title || (row.type === 'trigger.file' ? 'File change' : row.type === 'trigger.schedule' ? 'Schedule' : 'Program event'),
      kind: row.type === 'trigger.file' ? 'file' : row.type === 'trigger.schedule' ? 'schedule' : 'program',
      armed: Object.hasOwn(localArmed, row.id) ? localArmed[row.id] : row.params?.armed !== false,
      detail: row.params?.cron || row.params?.every || row.params?.time || row.params?.folder || row.params?.program || 'Ready on this canvas',
      fromGraph: true,
    }));
    const allTriggers = [...graphTriggers, ...localTriggers.filter(lt => !graphTriggers.some(gt => gt.id === lt.id))];
    const addTriggerKind = kind => u.act(async () => {
      const label = kind === 'schedule' ? 'Schedule' : kind === 'file' ? 'File change' : 'Program event';
      const engine = kind === 'schedule' ? 'trigger.schedule' : kind === 'file' ? 'trigger.file' : 'trigger.program';
      const portItem = (s.libraryPorts || []).find(item => item.engine === engine || item.id === engine);
      if (portItem && typeof api.addNode === 'function') {
        const added = await api.addNode(portItem.id);
        if (added?.id) { onInspect?.({nodeId: added.id, wireId: null}); u.setToast?.(label + ' trigger added.'); return added; }
      }
      const id = 'trig-' + kind + '-' + (localTriggers.length + 1);
      const detail = kind === 'schedule' ? 'Every weekday · 09:00' : kind === 'file' ? 'Watches project folder' : 'On host model save';
      setLocalTriggers(prev => [...prev, {id, title: label, kind, armed: true, detail, fromGraph: false}]);
      u.setToast?.(label + ' trigger armed.');
      return {id};
    });
    const toggleTrigger = trig => u.act(async () => {
      const next = !trig.armed;
      setLocalArmed(prev => ({...prev, [trig.id]: next}));
      if (!trig.fromGraph) setLocalTriggers(prev => prev.map(item => item.id === trig.id ? {...item, armed: next} : item));
      else if (trig.fromGraph && typeof api.setNodeParam === 'function') {
        await api.setNodeParam(trig.id, 'armed', next);
      }
      u.setToast?.(trig.title + (next ? ' armed.' : ' paused.'));
    });
    const removeTrigger = trig => u.act(async () => {
      setConfirmDeleteId('');
      if (trig.fromGraph && typeof api.deleteNode === 'function') {
        await api.deleteNode(trig.id);
      } else {
        setLocalTriggers(prev => prev.filter(item => item.id !== trig.id));
      }
      u.setToast?.('Trigger removed.');
    });
    const runTriggerNow = trig => u.act(async () => {
      if (trig.fromGraph && typeof api.runNode === 'function') {
        try { await api.runNode(trig.id); } finally { setAttempt(v => v + 1); }  // the engine saved the run and its real state: read it
        return;
      }
      setLocalRuns(prev => [{id: 'run-' + (prev.length + 1), kind: trig.title, status: 'Not run', at: Date.now() / 1000}, ...prev]);
      u.setToast?.(trig.title + ': Not run');
    });
    // A saved canvas: its own history only. Studio's rows have no time and may belong to another canvas.
    const combinedRuns = [...localRuns, ...runsLoad.rows, ...(path ? [] : s.runs || [])].sort((a, b) => window.UI.runAt(b) - window.UI.runAt(a)).slice(0, 8).map(r => ({id: r.id, title: r.title, ...window.UI.runLine(r)}));
    const runsStatus = combinedRuns.length ? 'loaded' : runsLoad.status;
    return <section className="v48-automate-inspector" data-design="inspector.automate.panel" aria-label="Automate">
      {pausedAll && <div className="abanner" role="status"><span>All automations on this PC are paused.</span><button type="button" className="dx-quiet" disabled={busy} onClick={event => executeAction('projects.automations.togglePause', {api, u, paused: pausedAll, setBusy}, event)}>Resume all</button></div>}
      {!allTriggers.length ? <div className="aempty" data-automate-empty="">
        <b>No automation yet</b>
        <p className="muted">Start this canvas on a schedule, when a file changes, or when a connected program fires an event.</p>
        <div className="aadd">
          <button type="button" className="dx-quiet" data-automate-add="schedule" onClick={event => executeAction('ui.select', () => addTriggerKind('schedule'), event)}>+ Schedule</button>
          <button type="button" className="dx-quiet" data-automate-add="file" onClick={event => executeAction('ui.select', () => addTriggerKind('file'), event)}>+ File change</button>
          <button type="button" className="dx-quiet" data-automate-add="program" onClick={event => executeAction('ui.select', () => addTriggerKind('program'), event)}>+ Program event</button>
        </div>
      </div> : <>
        <h3>Triggers</h3>
        {allTriggers.map(trig => {
          const effectiveState = pausedAll ? 'Paused' : trig.armed ? 'Armed' : 'Off';
          return <article key={trig.id} className={'acard' + (!trig.armed || pausedAll ? ' off' : '')} data-trigger-card={trig.id}>
            <div className="ach2">
              <b>{trig.title}</b>
              <span className={'ast ' + (effectiveState === 'Armed' ? 's-ok' : effectiveState === 'Paused' ? 's-warn' : '')}>{effectiveState}</span>
            </div>
            <p className="muted">{trig.detail}</p>
            <div className="flex">
              <button type="button" className="dx-quiet" aria-pressed={trig.armed} onClick={event => executeAction('ui.select', () => toggleTrigger(trig), event)}>{trig.armed ? 'Pause' : 'Arm'}</button>
              <button type="button" className="dx-quiet" onClick={event => executeAction('ui.select', () => runTriggerNow(trig), event)}>Run now</button>
              {trig.fromGraph && <button type="button" className="dx-link" onClick={event => executeAction('ui.select', () => onInspect?.({nodeId: trig.id, wireId: null}), event)}>Show its trigger node</button>}
              <button type="button" className="dx-link" aria-label={'Delete ' + trig.title} onClick={event => executeAction('ui.select', () => setConfirmDeleteId(trig.id), event)}>Remove</button>
            </div>
            {confirmDeleteId === trig.id && <div className="abanner err" role="alert" data-trigger-delete-confirm="">
              <span>Delete this trigger?</span>
              <span className="flex">
                <button type="button" className="dx-quiet" onClick={event => executeAction('ui.select', () => setConfirmDeleteId(''), event)}>Cancel</button>
                <button type="button" className="dx-quiet" data-confirm-delete-trigger="" onClick={event => executeAction('ui.select', () => removeTrigger(trig), event)}>Delete trigger</button>
              </span>
            </div>}
          </article>;
        })}
        <div className="aadd">
          <button type="button" className="dx-quiet" data-automate-add="schedule" onClick={event => executeAction('ui.select', () => addTriggerKind('schedule'), event)}>+ Schedule</button>
          <button type="button" className="dx-quiet" data-automate-add="file" onClick={event => executeAction('ui.select', () => addTriggerKind('file'), event)}>+ File change</button>
          <button type="button" className="dx-quiet" data-automate-add="program" onClick={event => executeAction('ui.select', () => addTriggerKind('program'), event)}>+ Program event</button>
        </div>
      </>}
      <div className="sst-group"><span className="eyebrow">Automation runs</span>
        {runsStatus === 'waiting' && <p role="status">Reading automation runs…</p>}
        {runsStatus === 'error' && <div role="alert"><span>{runsLoad.message}</span><button type="button" className="dx-link" onClick={event => executeAction('ui.select', () => setAttempt(v => v + 1), event)}>Retry</button></div>}
        {runsStatus === 'empty' && <p className="muted" data-automate-runs-empty="">No automation runs recorded yet.</p>}
        {runsStatus === 'loaded' && <div className="aruns2" data-automate-runs="">{combinedRuns.slice(0, 8).map(run => <div className="arow2" key={run.id}><div className="arun2"><b>{run.title || run.kind}</b><span className="ast" style={{color: run.color}}>{run.word}</span><span className="muted">{run.time}</span></div></div>)}</div>}
      </div>
    </section>;
  }
  // The session's own file workspace (route task-file); Home itself is HomeBoard below.
  function Home() {
    const s = useData(), u = useApp();
    const [preview, setPreview] = React.useState(null), [previewError, setPreviewError] = React.useState('');
    const beside = u.canvasTabs?.split;
    React.useEffect(()=>{setPreview(null);setPreviewError('');},[beside]);
    React.useEffect(()=>{
      let live=true;
      if(!beside)return;
      const read=()=>api.readTaskPreview(beside).then(value=>{if(live){setPreview(value);setPreviewError('');}}).catch(error=>{if(live)setPreviewError(error.message);});
      read();
      return()=>{live=false;};
    },[beside,s.tasks]);
    const [layoutMenuOpen, setLayoutMenuOpen] = React.useState(false);
    const [saveLayoutPrompt, setSaveLayoutPrompt] = React.useState(false);
    const [saveLayoutName, setSaveLayoutName] = React.useState('');
    const [sending, setSending] = React.useState(false);
    const sendingRef = React.useRef(false);
    const [to, setTo] = React.useState(null);
    const [checkpoint, setCheckpoint] = React.useState('');
    const face = u.taskFace;
    const setFace = u.setTaskFace;
    const [threadShown, setThreadShown] = React.useState(false);
    const [detailId, setDetailId] = React.useState('');
    const [request, setRequest] = React.useState('loaded');
    const [failure, setFailure] = React.useState('');
    const [layoutReady, setLayoutReady] = React.useState(false);
    const retrySave = React.useRef(() => {});
    const canvasRef = React.useRef(null);
    const dockRef = React.useRef(null), dockWrites = React.useRef(Promise.resolve()), [mapHost, setMapHost] = React.useState(null);
    const shellRef = React.useRef(null), tabsRef = React.useRef(null), viewsRef = React.useRef(null);
    const [viewsWidth,setViewsWidth]=React.useState(0),[besideShown,setBesideShown]=React.useState(false);
    const singleCanvas=Boolean(beside)&&viewsWidth<646;
    const [shellWidth, setShellWidth] = React.useState(window.innerWidth - 64), [tabsWidth, setTabsWidth] = React.useState(600);
    React.useLayoutEffect(() => {
      const observer = new window.ResizeObserver(entries => {
        for (const entry of entries) {
          if (entry.target === shellRef.current) setShellWidth(entry.contentRect.width);
          if (entry.target === tabsRef.current) setTabsWidth(entry.contentRect.width);
          if (entry.target === viewsRef.current) setViewsWidth(entry.contentRect.width);
        }
      });
      if (shellRef.current) observer.observe(shellRef.current);
      if (tabsRef.current) observer.observe(tabsRef.current);
      if (viewsRef.current) observer.observe(viewsRef.current);
      return () => observer.disconnect();
    }, [layoutReady]);
    const inspectorSetting = s.settings.find(row => row.id === 'Appearance.Inspector width');
    const inspectorWidth = inspectorSetting?.value ?? 320;
    // Show / Hide Library and Add node keep working: they show or fold the Library panel of the dock.
    // Only his own Show / Hide moves the dock; the dock's state flowing back into libraryOpen moves nothing (opening never writes the layout).
    // The dock owns whether the Library shows; libraryOpen mirrors it and carries his asks. One effect handles both ways, so a value
    // it mirrored is never read back as an ask (two effects did, and a session opening with its thread looped: React error 185).
    const libraryOpenWas = React.useRef(u.libraryOpen), [libraryShown, setLibraryShown] = React.useState(null), libraryShownWas = React.useRef(null);
    React.useLayoutEffect(() => {
      const asked = libraryOpenWas.current !== u.libraryOpen, moved = libraryShownWas.current !== libraryShown;
      libraryOpenWas.current = u.libraryOpen;
      libraryShownWas.current = libraryShown;
      if (asked && dockRef.current && dockRef.current.visible('library') !== u.libraryOpen) {
        if (u.libraryOpen) dockRef.current.show('library'); else dockRef.current.hide('library');
      } else if (!asked && moved && libraryShown !== null && libraryShown !== u.libraryOpen) {
        libraryOpenWas.current = libraryShown;
        u.setLibraryOpen(libraryShown);
      }
    }, [u.libraryOpen, libraryShown]);
    const [inspection, setInspection] = React.useState({nodeId: null, wireId: null});
    const [propertyTab, setPropertyTab] = React.useState('Task');
    const inspectedNode = s.graph.nodes.find(node => node.id === inspection.nodeId);
    const inspectedWire = s.graph.wires.find(wire => wire.id === inspection.wireId);
    // Stable (it uses only state setters): the canvas is memoized and keeps its render when Home re-renders.
    const inspect = React.useCallback(value => {
      // Decided on the latest inspection, not this render's: a deferred select then clear must end cleared.
      setInspection(old => !value.nodeId&&!value.wireId&&!old.nodeId&&!old.wireId ? old : value);
      // Selecting a node never changes his layout: the Inspector shows the selection where he keeps it, and opens only when he opens it.
      setPropertyTab(value.nodeId || value.wireId ? 'Selection' : 'Task');
    }, []);
    const clearInspection = () => { canvasRef.current?.clearSelection(); inspect({nodeId:null,wireId:null}); };
    React.useEffect(() => {
      if (!inspectorSetting || layoutReady) return;
      const migrate = async () => {
        try {
          const legacy = s.homeLayout?.inner || JSON.parse(window.localStorage.getItem(KEY) || 'null')?.inner;
          if (legacy) {
            const width = inspectorSetting.overridden ? inspectorWidth : Math.max(240, Math.min(560, Math.round((window.innerWidth - 64) * legacy.params / 100)));
            const result = await writeInspectorWidth(width);
            if (result?.ok === false) throw Error(result.error || 'Could not migrate the Properties width.');
          }
          window.localStorage.removeItem(KEY);
          setLayoutReady(true);
        } catch (error) {
          setFailure(error instanceof Error ? error.message : String(error));
          setRequest('error'); retrySave.current = migrate;
        }
      };
      migrate();
    }, [inspectorSetting, s.homeLayout, layoutReady]);
    const rows = homeRows(s, s.homeLayout || {order: [], hidden: []}), {tasks} = rows;
    const task = tasks.find(t => t.id === u.task);
    React.useEffect(() => {
      if (!layoutReady || !dockRef.current || !u.homeInspector) return;
      if (task?.id === u.homeInspector.id) {
        setPropertyTab(u.homeInspector.tab);
        dockRef.current.show('insp');
      }
      u.setHomeInspector(null);
    }, [layoutReady,task?.id,u.homeInspector]);
    const people = window.UI.workshopPeople ? window.UI.workshopPeople(s) : {people: [], choices: [], whoIs: label => ({name: label || 'Agent'})};
    const ownerOf = t => {
      if (!t) return '';
      const live = (s.liveAgents || []).find(a => a.agent === t.owner || a.name === t.owner || (t.declarations || []).some(d => d.agent === a.agent));
      if (live) return live.name && live.name !== live.agent ? live.name : (live.name || '');
      return (s.providers || []).find(p => p.id === t.owner)?.name || t.owner || (t.agents || []).map(describe).filter(Boolean).join(' · ');
    };
    const declared = (Array.isArray(task?.declarations) ? task.declarations : []).find(item => item && typeof item === 'object') || null;
    const declaredPaths = Array.isArray(declared?.paths) ? declared.paths.filter(item => typeof item === 'string' && item) : [];
    const rules = Array.isArray(task?.rules) ? task.rules.map(item => typeof item === 'string' ? item : describe(item)) : [];
    const recordedAgents = Array.isArray(task?.agents) ? task.agents.map(item => typeof item === 'string' ? item : describe(item)).filter(Boolean) : [];
    const agents = recordedAgents.length ? recordedAgents : [ownerOf(task) || declared?.agent].filter(item => typeof item === 'string' && item);
    const folders = Array.isArray(task?.folders) ? task.folders : (task?.folders ? [task.folders] : declaredPaths);
    const references = Array.isArray(task?.references) ? task.references : (task?.references ? [task.references] : []);
    const scopeValue = describe(task?.scope) || declaredPaths.join(' · ');
    const session = task?.sessionPath || (typeof task?.session === 'string' ? task.session : '') || (typeof declared?.session === 'string' ? declared.session : '');
    const fileName = task?.sessionPath ? task.sessionPath.split(/[/\\]/).pop() : '';
    const plan = task?.planInferred ? [] : Array.isArray(task?.plan) ? task.plan : [];
    // A tab names its work: the listed task's title, else the title kept with the tab; a task no longer listed was removed.
    const tabTitle = tab => api.taskTitle((s.tasks || []).find(row => row.id === tab.id) || tab);
    const tabRemoved = tab => (s.tasks || []).length > 0 && !(s.tasks || []).some(row => row.id === tab.id);
    // The thread's one status: the run record's reason (Interrupted, Limit reached, Blocked by …) wins over the row state.
    const threadStatus = (reason => reason ? reason.charAt(0).toUpperCase() + reason.slice(1) : statusText(task?.status))(task ? window.UI.taskRowReason(task) : '');
    const activity = Array.isArray(task?.activity) ? task.activity : [];
    const outputs = (Array.isArray(task?.outputs) && task.outputs.length ? task.outputs : [task?.result, ...activity.map(row => row.output)]).map(outputRecord).filter(Boolean);
    const draftKey = JSON.stringify(['task-file', task?.id || '']);
    const text = u.composerDraft[draftKey]?.text || '';
    const setText = value => u.setComposerDraft(current => {
      const draft = current[draftKey] || {text: '', revision: 0};
      return {...current, [draftKey]: {text: typeof value === 'function' ? value(draft.text) : value, revision: draft.revision + 1}};
    });
    const messages = taskMessages(task);
    const showCanvas = React.useCallback(() => setFace('canvas'), [setFace]);
    // Continue, Open thread and restored task views all use the same dock door.
    React.useEffect(() => {
      if (layoutReady && ['thread', 'workshop', 'split'].includes(face)) { dockRef.current?.show('thread'); setFace('canvas'); }
    }, [face, layoutReady]);
    const openThread = () => dockRef.current?.show('thread');
    const toggleThread = () => threadShown ? dockRef.current?.hide('thread') : openThread();
    React.useEffect(() => {
      const toggle = () => dockRef.current?.visible('thread') ? dockRef.current.hide('thread') : dockRef.current?.show('thread');
      window.addEventListener('archhub:toggle-thread', toggle);
      return () => window.removeEventListener('archhub:toggle-thread', toggle);
    }, []);
    const resetDock = React.useCallback(() => dockRef.current?.reset(), []);
    const choices = window.UI.threadChoices(s, task, [...(people.choices || [])]);
    // An assigned agent that has not joined is listed but cannot receive yet (no handle), like the Workshop To-list.
    for (const name of agents) if (!choices.some(choice => [choice.name,choice.handle,choice.key].includes(name))) choices.push({key:name,handle:undefined,name});
    // In a session the composer talks to this session: All agents is its default, its thread's running chat comes first, BABOOM only by a pick.
    const allAgents = window.UI.sessionAll(choices, agents);
    choices.unshift(allAgents);
    const recipient = to ?? window.UI.threadDefault(s, task) ?? 'session';
    React.useEffect(() => { setTo(null); }, [task?.id]);  // a pick (BABOOM, one agent) belongs to the session it was made in
    const running = (s.hosts || []).filter(h => ['connected', 'listening', 'running'].includes(h.state));
    const footer = (running.length ? running.map(h => [h.name, h.file].filter(Boolean).join(' · ')).join(' · ') : 'No program selected.') + ' Model policy: Free first.';
    const persist = async (write, refusal) => {
      setRequest('waiting');
      let result;
      try { result = await write(); }
      catch (error) { result = {ok: false, error: error instanceof Error ? error.message : String(error)}; }
      if (result == null || result.ok === false) {
        setFailure(result?.error || refusal);
        setRequest('error');
        retrySave.current = () => persist(write, refusal);
        return result;
      }
      setFailure('');
      setRequest(tasks.length ? 'loaded' : 'empty');
      return result;
    };
    const persistWidth = value => persist(() => writeInspectorWidth(value), 'Could not save the Properties width.');
    // Dock layout edits are written in the order they were made; a refused write shows here with Retry.
    const saveDock = layout => { dockWrites.current = dockWrites.current.then(() => persist(() => api.setDockLayout(layout), 'Could not save the panel layout.')); };
    const showWork = async ({task: target, path, nodeId, approvalId}) => {
      // A held step in a file with no task opens that file and its step; only a card with neither opens the approval itself.
      if (!target && path) { const opened = await u.act(() => api.openSession(path)); if (opened && !opened.cancelled) { u.go('canvas', api.getSessionPath?.() || path); if (nodeId) { window.UI.centreWhenShown = {nodeId, path}; u.setSelectedNodeId(nodeId); } } return; }
      if (!target) { if (approvalId) u.show('Approve', {id: approvalId}); return; }
      if (target.id !== task?.id) await u.openTaskFile(target.id);
      // Show selects the step and brings it to the centre of the free area (design panTo), once the canvas draws it.
      if (nodeId) { window.UI.centreWhenShown = {nodeId, task: target.id}; u.setSelectedNodeId(nodeId); inspect({nodeId, wireId: null}); return; }
      // A Workshop card's Show of a thread: the one composer now has that task as its context; put the cursor in it.
      focusAsk = {task: target.id, from: target.id === task?.id ? '' : task?.id || ''};   // settled by placeComposer below
    };
    const [layoutName, setLayoutName] = React.useState('Build'), [dockCmd, setDockCmd] = React.useState(undefined);
    const syncDock = layout => {  // a report only; the effect above mirrors it
      setLibraryShown(window.UI.dockModel.visible(layout, 'library'));
      setThreadShown(window.UI.dockModel.visible(layout, 'thread'));
      setLayoutName(window.UI.dockModel.presetName(layout));  // read from the dock's own layout record, never kept beside it
      setDockCmd(layout.cmd || null);
    };
    // Agents working on other tasks right now (the live agent owner); the toolbar pill lists them and opens their task.
    const workingElsewhere = [...agents.slice(5).map(name=>({id:name,name,task:task?.id})),...(s.agentGraph?.sessions || []).filter(agent => agent.status === 'working' && agent.task !== task?.id)];
    const saveSession = patch => {
      if (!task) return Promise.resolve(false);
      setRequest('waiting');
      retrySave.current = () => saveSession(patch);
      return u.act(() => api.setTaskSession(task.id, patch)).then(result => {
        if (result == null || result.ok === false) {
          setFailure(result?.message || result?.error || 'Could not save the task parameters.');
          setRequest('error');
          return result;
        }
        setFailure('');
        setRequest('loaded');
        return result;
      }).catch(error => {
        setFailure(error instanceof Error ? error.message : String(error));
        setRequest('error');
        return {ok: false, error: error instanceof Error ? error.message : String(error)};
      });
    };
    const agentChoices = (s.liveAgents || []).map(agent => ({key: agent.handle || agent.agent, handle: agent.handle ? agent.agent : undefined, name: agent.name && agent.name !== agent.agent ? agent.name : agent.agent, gate: agent.gate, breaches: agent.breaches}));
    // Meeting notes (moved from the Workshop page): pasted notes go to this thread through the same send as the composer.
    const [notesOpen, setNotesOpen] = React.useState(false), [notes, setNotes] = React.useState('');
    // The composer's + > Meeting notes (design meetbox) opens the box in this session's thread.
    React.useEffect(() => {
      const open = () => { openThread(); setNotesOpen(true); };
      window.addEventListener('archhub:meeting-notes', open);
      return () => window.removeEventListener('archhub:meeting-notes', open);
    }, []);
    const send = async override => {
      const own = typeof override !== 'string';
      const body = (own ? text : override).trim();
      if (!body || sendingRef.current) return;
      sendingRef.current = true;
      setSending(true);
      const files = s.composerAttachments || [];
      if (recipient === 'session' && !allAgents.handles.length) { sendingRef.current = false; setSending(false); u.setToast('No agent of this session has joined yet. Add one in Session › Who works on it, or pick BABOOM.'); return; }
      const turn = recipient === 'session' ? window.UI.sessionTurn(allAgents, body) : window.UI.chatTurn(choices, recipient, body);
      const prompt = turn.prompt + (files.length ? '\nAttached project file nodes: ' + JSON.stringify(files.map(file=>({id:file.id,path:file.path}))) : '');
      const clearedRevision = (u.composerDraft[draftKey]?.revision || 0) + 1;
      if (own) setText('');
      try {
        const result = await u.act(() => api.sendChatTurn({...turn, prompt}, undefined, task && !task.fileOnly ? task.id : undefined));
        if (result != null && turn.agent !== 'BABOOM') setTo(null);   // the thread's chat is now the default (threadDefault)
        if (result == null && turn.resume) setTo(null);               // ended: the default becomes Start again
        if (result == null && own) u.setComposerDraft(current => {
          const held = current[draftKey];
          return held?.revision === clearedRevision ? {...current,[draftKey]:{text:body,revision:held.revision+1}} : current;
        });
        else {for(const file of files) await api.removeComposerAttachment(file.id);await api.listTasks?.();}
        return result;
      } finally {
        sendingRef.current = false;
        setSending(false);
      }
    };
    const reasonOf = t => {
      const review = Array.isArray(t.reviews) ? t.reviews.find(item => item && (item.summary || item.title || item.text || item.reason)) : null;
      const text = review ? (review.summary || review.title || review.text || review.reason) : (t.reason || t.result || t.detail || t.note || '');
      const summary = typeof t.summary === 'string' ? t.summary.split('\n').map(line => line.trim()) : [];
      const reason = typeof text === 'string' && text.trim() ? text.trim().split('\n')[0] : summary.find(line => line && line !== t.title && !['In progress', 'Planned, not started', 'Done', 'Needs you', 'No result yet', 'Keep going', 'Nothing further', 'Not started', 'Waiting for a decision'].includes(line)) || '';
      return /^[A-Z_]+$/.test(reason) ? reason.toLowerCase().replace(/_/g, ' ') : reason;
    };
    const openOwner = (t, name=ownerOf(t)) => {
      const agent=[...(s.agents||[]),...(s.providers||[])].find(a=>a.id===name||a.name===name||!name&&a.id===t.owner);
      if(agent)u.show('Agent',{id:agent.id});else u.go('settings/Agents');
    };
    const openFile = () => u.openSavedSession();
    const saveFile = asCopy => u.act(() => asCopy ? api.saveSessionAs() : api.saveSession());
    const fileKeys = event => {
      if (!(event.ctrlKey || event.metaKey) || event.altKey) return;
      const tag = event.target && event.target.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || (event.target && event.target.isContentEditable)) return;
      const key = String(event.key || '').toLowerCase();
      if (key === 'n') { event.preventDefault(); u.show('New task'); }
      else if (key === 'o') { event.preventDefault(); openFile(); }
      else if (key === 's') { event.preventDefault(); saveFile(event.shiftKey); }
    };
    const replyToMessage = message => {
      const sender = message.sender_key || message.who || '';
      const choice = choices.find(item => item.handle === sender || item.name === sender || item.key === sender);
      if (choice && choice.handle) setTo(choice.handle);
      const field = document.querySelector('.dx-composer textarea');
      if (field) field.focus();
    };
    const taskParameters = (<section className="dx-params" data-dx="params" aria-label="Task parameters">
                  <div className="dx-params-head"><h2>Task parameters</h2><p>Applies to this task file</p></div>
                  <details className="ah-disclosure dx-fact dx-edit-field"><summary><span>Scope</span><span className="dx-edit-label">Edit</span><b>{useLabel(scopeValue) || ''}</b></summary><input key={(task?.id || '') + ':scope:' + scopeValue} aria-label="Scope" title={scopeValue} defaultValue={scopeValue} onBlur={e => { if (e.target.value === scopeValue) return false; return saveSession({scope: e.target.value}); }} /></details>
                  <ItemList action="Add" label="Rules" icon="shield" items={rules} onCommit={next => saveSession({rules: next})} />
                  <ItemList action="Add" label="Assigned agents" icon="users" items={agents} choices={agentChoices} onCommit={next => saveSession({agents: next})} />
                  <ItemList action="Edit references" label="References" icon="link" items={references} onCommit={next => saveSession({references: next})} />
                  {(full => <details className="ah-disclosure dx-fact dx-edit-field"><summary><span>Saved node</span><span className="dx-edit-label">Details</span><b>{middle(full)}</b></summary><p>{(task?.workflow || []).length} nodes · {(task?.parameters || []).length} parameter groups</p></details>)(factText((fileName || session) && task?.title ? task.title + '.archhub' : 'Not saved'))}
                  <details className="ah-disclosure dx-fact dx-edit-field"><summary><span>Checkpoints</span><button type="button" className="dx-link dx-edit-label" onClick={event => {event.preventDefault();return executeAction('ui.select', () => u.act(() => api.checkpointTask(task.id)));}}>Save checkpoint</button><b>{task?.checkpoints?.find(c => c.id === checkpoint)?.title || ((task?.checkpoints || []).length ? 'No checkpoint selected' : 'No checkpoints yet')}</b></summary>
                    <span className="dx-checkpoint-row">
                      {(task?.checkpoints || []).length ? <select aria-label="Checkpoints" value={checkpoint} onChange={e => setCheckpoint(e.target.value)}><option value="">No checkpoint selected</option>{task.checkpoints.map(c => <option key={c.id} value={c.id}>{c.title || c.id}</option>)}</select> : null}
                      <button type="button" className="dx-quiet" disabled={!task || !checkpoint} onClick={() => executeAction('ui.select', () => u.act(() => api.restoreTaskCheckpoint(task.id, checkpoint)))}>Restore</button>
                    </span>
                  </details>
                  <ItemList action="Edit folders" label="Folders" icon="folder" items={folders} onCommit={next => saveSession({folders: next})} /><div className="dx-fact"><span>Recurrence</span><b>{(s.schedules || []).find(row => row.taskId === task?.id)?.time || "Not scheduled"}</b><button type="button" className="dx-link" onClick={() => executeAction("ui.select", () => u.schedule(task.id))}>Edit</button></div>
                  <details className="ah-disclosure dx-plan-summary"><summary><span>Plan and progress</span><b>{plan.length ? plan.filter(step => stepOf(step, task?.progress).kind === 'done').length + ' of ' + plan.length + ' steps complete' : 'No plan recorded'}</b></summary><ol className="dx-stepper">{plan.map((step, index) => {
                        const recorded = stepOf(step, task?.progress);
                        const label = typeof step === 'object' ? (step.title || step.text || step.name || step.what || describe(step)) : String(step);
                        return <li key={index} data-step={recorded.kind}><Icon name={recorded.kind === 'done' ? 'check' : recorded.kind === 'working' ? 'clock' : 'arrow'} size={14} /><b>{label}</b><span>{recorded.label}</span><small>{recorded.owner}</small></li>;
                      })}</ol></details>
                </section>);
    const composerDockRef = React.useRef(null), cmdDragRef = React.useRef(null);
    const activeCmd = dockCmd === undefined ? (window.UI.dockModel?.normalize(s.dockLayout?.layout, window.innerWidth)?.cmd || null) : dockCmd;
    const writeDockCmd = nextCmd => {
      if (dockRef.current?.setCmd) dockRef.current.setCmd(nextCmd);
      else if (window.UI.dockModel) saveDock(window.UI.dockModel.setCmd(window.UI.dockModel.normalize(s.dockLayout?.layout, window.innerWidth), nextCmd));
    };
    const applyCmdPixels = (dockEl, stageX, stageY) => {
      const stage = viewsRef.current || shellRef.current, shell = shellRef.current || stage;
      if (!dockEl || !stage || !shell) return null;
      const sr = stage.getBoundingClientRect(), hr = shell.getBoundingClientRect();
      const W = stage.clientWidth || sr.width, H = stage.clientHeight || sr.height;
      const w = dockEl.offsetWidth || dockEl.getBoundingClientRect().width || 0;
      const h = dockEl.offsetHeight || dockEl.getBoundingClientRect().height || 0;
      if (W <= 0 || H <= 0) return null;
      const nx = Math.max(8, Math.min(Math.max(8, W - w - 8), stageX));
      const ny = Math.max(8, Math.min(Math.max(8, H - h - 8), stageY));
      const leftPx = ((sr.left - hr.left) + nx) + 'px', topPx = ((sr.top - hr.top) + ny) + 'px';
      dockEl.style.setProperty('--cmd-left', leftPx);
      dockEl.style.setProperty('--cmd-top', topPx);
      dockEl.style.left = leftPx;
      dockEl.style.top = topPx;
      return {nx, ny, W, H};
    };
    React.useLayoutEffect(() => {
      const dockEl = composerDockRef.current;
      if (!dockEl || cmdDragRef.current) return;
      if (!activeCmd) {
        dockEl.style.removeProperty('--cmd-left');
        dockEl.style.removeProperty('--cmd-top');
        dockEl.style.left = '';
        dockEl.style.top = '';
        return;
      }
      const stage = viewsRef.current || shellRef.current;
      const W = stage ? (stage.clientWidth || stage.getBoundingClientRect().width) : 0;
      const H = stage ? (stage.clientHeight || stage.getBoundingClientRect().height) : 0;
      if (W > 0 && H > 0) applyCmdPixels(dockEl, activeCmd.x * W, activeCmd.y * H);
    }, [face, activeCmd?.x, activeCmd?.y, viewsWidth, shellWidth]);
    const startGripDrag = event => {
      if (event.button) return;
      const dockEl = composerDockRef.current, stage = viewsRef.current || shellRef.current;
      if (!dockEl || !stage) return;
      event.preventDefault();
      event.stopPropagation();
      const sr = stage.getBoundingClientRect(), dr = dockEl.getBoundingClientRect();
      const ox = dr.left - sr.left, oy = dr.top - sr.top;
      cmdDragRef.current = {ox, oy, sx: event.clientX, sy: event.clientY, nx: ox, ny: oy, moved: false};
      dockEl.classList.add('moved', 'dragging');
      applyCmdPixels(dockEl, ox, oy);
      if (typeof event.currentTarget.setPointerCapture === 'function') event.currentTarget.setPointerCapture(event.pointerId);
    };
    const moveGripDrag = event => {
      const d = cmdDragRef.current, dockEl = composerDockRef.current;
      if (!d || !dockEl) return;
      const placed = applyCmdPixels(dockEl, d.ox + (event.clientX - d.sx), d.oy + (event.clientY - d.sy));
      if (placed) { d.nx = placed.nx; d.ny = placed.ny; d.W = placed.W; d.H = placed.H; d.moved = true; }
    };
    const endGripDrag = event => {
      const d = cmdDragRef.current, dockEl = composerDockRef.current;
      if (!d) return;
      cmdDragRef.current = null;
      dockEl?.classList.remove('dragging');
      if (event.type !== 'pointercancel' && d.moved && d.W > 0 && d.H > 0) {
        writeDockCmd({x: Math.max(0, Math.min(1, d.nx / d.W)), y: Math.max(0, Math.min(1, d.ny / d.H))});
      } else if (!activeCmd) {
        dockEl?.classList.remove('moved');
      }
    };
    const resetGripDrag = event => {
      event.preventDefault();
      event.stopPropagation();
      cmdDragRef.current = null;
      composerDockRef.current?.classList.remove('dragging', 'moved');
      writeDockCmd(null);
    };
    const composerForm = <window.UI.TaskComposer docked choices={choices} to={recipient} setTo={setTo} draft={text} setDraft={setText} onSend={send} busy={sending} />;
    const placeComposer = element => {
      composerDockRef.current = element;
      if (!element || !focusAsk || (task?.id || '') === focusAsk.from) return;
      if (task?.id === focusAsk.task) element.querySelector('textarea')?.focus();
      focusAsk = null;
    };
    const composer = <div className={'v22g-composer-dock' + (activeCmd ? ' moved' : '')} ref={placeComposer} data-composer-task={task?.id || ''}>
      <span className="dgrip" role="button" tabIndex={0} aria-label="Drag composer" title="Drag composer · Double-click to reset"
        onPointerDown={startGripDrag} onPointerMove={moveGripDrag} onPointerUp={endGripDrag} onPointerCancel={endGripDrag}
        onDoubleClick={event => executeAction('ui.select', () => resetGripDrag(event), event)}
        onKeyDown={event => { if (event.key === 'Backspace' || event.key === 'Delete') executeAction('ui.select', () => resetGripDrag(event), event); }}><i aria-hidden="true" /></span>
      {composerForm}
    </div>;
    const tabs = u.canvasTabs?.tabs || [], [hiddenTabIds,setHiddenTabIds] = React.useState([]);
    const visibleTabs = tabs, hiddenTabs = tabs.filter(tab => hiddenTabIds.includes(tab.id));
    React.useLayoutEffect(() => {
      const strip=tabsRef.current;if(!strip)return;
      const rows=[...strip.querySelectorAll('.v22g-tab')],more=strip.querySelector('.v22g-tab-overflow'),hidden=[];
      rows.forEach(row=>row.hidden=false);if(more)more.hidden=true;
      for(let i=rows.length-1;i>=0&&strip.scrollWidth>strip.clientWidth+1;i--){
        if(rows[i].dataset.active==='true')continue;
        rows[i].hidden=true;hidden.unshift(tabs[i].id);if(more)more.hidden=false;
      }
      setHiddenTabIds(old=>JSON.stringify(old)===JSON.stringify(hidden)?old:hidden);
    },[tabsWidth,JSON.stringify(tabs.map(tab=>[tab.id,tabTitle(tab)])),task?.id]);
    const liveNodes=task?.sessionOpen?s.graph.nodes:[];
    const work=(task?.workflow||[]).filter(node=>isWorkflowStep(node,task));
    const resumeSteps=(work.length?work:plan.map((step,index)=>({id:stepKeys(step)[0]||String(index),title:describe(step),planStep:step}))).map(step=>{
      const live=liveNodes.find(node=>node.id===step.id), activityRow=activity.find(row=>row.id===step.id);
      const planned=stepOf(step.planStep||step,task?.progress),ran=row=>row&&row.status&&row.status!=='Idle';
      const state=ran(live)?stepOf(step,{[step.id]:live.status}):ran(activityRow)?stepOf(step,{[step.id]:activityRow.status}):planned;
      const value=live?.output??activityRow?.output??recordedStep(step.planStep||step,task?.progress)?.output,output=value&&typeof value==='object'&&'approvalId' in value?null:outputRecord(value);
      return {...step,state,value,output:useLabel(output?.name||output?.excerpt||''),preview:useLabel(output?.excerpt||'')};
    });
    // The canvas gets the same objects while their values hold, so the memoized canvas skips Home's re-renders.
    const doneSteps=resumeSteps.filter(step=>step.state.kind==='done').length, totalSteps=resumeSteps.length;
    const canvasSteps=React.useMemo(()=>({done:doneSteps,total:totalSteps}),[doneSteps,totalSteps]);
    const plannedKey=work.length?'':JSON.stringify(resumeSteps.map(step=>[step.title,step.state.kind,step.state.label]));
    const canvasPlanned=React.useMemo(()=>plannedKey?JSON.parse(plannedKey).map(([title,kind,label])=>({title,kind,label})):null,[plannedKey]);
    const approvalSteps=(s.approvals||[]).filter(card=>card.status==='pending'&&(card.taskId===task?.id||card.work===task?.id||card.taskIds?.includes(task?.id))).filter((card,index,cards)=>cards.findIndex(row=>(row.input_digest||row.id)===(card.input_digest||card.id))===index).map(card=>{
      const refs=card.canvasNodes?.length?card.canvasNodes:[{nodeId:card.nodeId,path:card.path,taskId:card.taskId||card.work}];
      const index=resumeSteps.findIndex(step=>refs.some(ref=>ref.nodeId===step.id&&ref.path===task?.sessionPath&&ref.taskId===task?.id));
      return {card,index};
    });
    const heldIndex=approvalSteps.find(row=>row.index>=0)?.index??-1;
    const currentStep=heldIndex>=0?heldIndex:Math.max(0,resumeSteps.findIndex(step=>step.state.kind!=='done'));
    const hasActiveAutomation = s.graph.nodes.some(row => row.type?.startsWith('trigger.') && row.params?.armed !== false) ||
      (s.schedules || []).some(row => row.enabled !== false && row.taskId === task?.id);
    const hasUnapprovedEffects = approvalSteps.length > 0 ||
      s.graph.nodes.some(node => !node.fixed && (node.pure === false || /approval/i.test(node.status || '')) && !['Done', 'Solved'].includes(node.status));
    // The design's Inspector: This task · Session · Properties · Automate, with the eyebrow naming what is shown (REVIT NODE, SESSION SETTINGS, THIS TASK).
    const selectionEyebrow = inspectedWire ? 'WIRE' : inspectedNode ? String(inspectedNode.fixed ? inspectedNode.kind || 'Session' : (inspectedNode.category && inspectedNode.category !== 'Node' ? inspectedNode.category : inspectedNode.kind) || 'Step').toUpperCase() + ' NODE' : 'PROPERTIES';
    const propertiesPane = <aside className="shared-properties" data-properties-pane="" aria-label="Properties">
      <header className="shared-properties-head">
        <span className="properties-eyebrow">{propertyTab === 'Selection' ? selectionEyebrow : propertyTab === 'Session' ? 'SESSION SETTINGS' : 'THIS TASK'}</span>
        <h2>{propertyTab === 'Selection' ? inspectedNode?.title || task?.title || s.graph.name : task?.title || s.graph.name || 'Task'}</h2>
        <div data-design="inspector.tab" role="tablist" aria-label="Properties view">
          <button data-design="inspector.task" type="button" role="tab" aria-label="This task" aria-selected={propertyTab === 'Task'} onClick={() => executeAction('ui.select', () => setPropertyTab('Task'))}>This task</button>
          <button data-design="inspector.tab.session" type="button" role="tab" aria-label="Session" aria-selected={propertyTab === 'Session'} onClick={() => executeAction('ui.select', () => setPropertyTab('Session'))}>Session</button>
          <button data-design="inspector.selection" type="button" role="tab" aria-label="Properties" aria-selected={propertyTab === 'Selection'} onClick={() => executeAction('ui.select', () => setPropertyTab('Selection'))}>Properties</button>
          <button data-design="inspector.automate" type="button" role="tab" aria-label="Automate" aria-selected={propertyTab === 'Automate'} onClick={() => executeAction('ui.select', () => setPropertyTab('Automate'))}>Automate{hasActiveAutomation && <i className="adot" data-automate-dot="" aria-hidden="true" />}</button>
        </div>
      </header>
      <div className="shared-properties-task" hidden={propertyTab !== 'Task'}>{task ? <>{propertyTab==='Task' && u.modal?.kind!=='Approve' && approvalSteps.map(({card})=><section key={card.id} className="v48-current-approval"><span>Needs your approval</span><h3>{s.graph.nodes.find(node=>node.id===card.nodeId)?.title || card.title}</h3><window.UI.ApprovalCard id={card.id} compact/>{card.text && <details className="ah-disclosure v48-approval-parameters"><summary>All parameters</summary><pre>{card.text}</pre></details>}</section>)}<div className="v48-task-progress" role="progressbar" aria-label="Task progress" aria-valuemin={0} aria-valuemax={resumeSteps.length || 1} aria-valuenow={resumeSteps.filter(step=>step.state.kind==='done').length}>{resumeSteps.map((step,index)=><i key={step.id} data-state={approvalSteps.some(row=>row.index===index)?'awaiting':step.state.kind}/>)}</div><p className="v48-progress-line">{resumeSteps.filter(step=>step.state.kind==='done').length} of {resumeSteps.length} steps done{resumeSteps[currentStep] ? <>, now <b>{resumeSteps[currentStep].title}</b></> : ''}</p><label className="grid">Description<textarea data-design="inspector.describe" aria-label="Workflow description" rows={6} key={task.id+':description'} defaultValue={s.graph.documentation || task.scope || task.description || ''} onBlur={e=>{if(e.target.value!==(s.graph.documentation||task.scope||task.description||''))u.act(()=>api.updateGraph(s.graph.id,{documentation:e.target.value}));}} /></label>{resumeSteps.some(step=>step.output) ? <div className="v48-made"><h3>What it made</h3>{resumeSteps.filter(step=>step.output).map(step=><button type="button" key={step.id} onClick={event=>executeAction('ui.select',()=>inspect({nodeId:step.id,wireId:null}),event)}><span><window.UI.ResultPreview value={step.value??step.preview}/></span><div><b>{step.title}</b><small>{step.output}</small></div></button>)}</div> : !resumeSteps.some(step=>['done','error','working','awaiting','recorded','blocked'].includes(step.state.kind)) ? <p className="muted v48-made-hint">Nothing has run yet. Press Run, or ask the agent in the thread.</p> : null}</> : <p className="muted">Select a task</p>}</div>
      <div className="shared-properties-task" hidden={propertyTab !== 'Session'}>{task ? <SessionInspector s={s} u={u} task={task} onOpenAutomate={() => setPropertyTab('Automate')} onOpenPeople={() => dockRef.current?.show('people')} /> : <p className="muted">Select a task</p>}</div>
      <div className="shared-properties-task" hidden={propertyTab !== 'Automate'}><AutomateInspector s={s} u={u} task={task} onInspect={inspect} /></div>
      <div className="shared-properties-selection" hidden={propertyTab !== 'Selection'}>{inspectedWire ? <window.UI.WireInspector embedded wire={inspectedWire} s={s} u={u} onClose={clearInspection} /> : inspectedNode ? <>{(s.approvals||[]).filter(card=>card.status==='pending'&&card.nodeId===inspectedNode.id&&(!card.path||card.path===api.getSessionPath?.())).slice(0,1).map(card=><window.UI.ApprovalCard key={card.id} id={card.id} compact/>)}<window.UI.NodeInspector embedded n={inspectedNode} s={s} u={u}>{inspectedNode.fixed && inspectedNode.type === 'thing.workshop' && <ItemList label="Rules" icon="shield" items={rules} onCommit={next => saveSession({rules: next})} />}</window.UI.NodeInspector></> : task ? <>{taskParameters}<window.UI.GraphProperties g={s.graph} s={s} u={u}/></> : <p>Select a node or wire.</p>}</div>
    </aside>;
    const continuing = React.useRef(new Set());
    const continueCard = card => u.act(async () => {
      if (continuing.current.has(card.task)) return;
      continuing.current.add(card.task);
      try {
        return await continueHomeWork(card, tasks, u.openTaskFile, row => {
          const prompt = 'Continue task ' + row.id + ' in its existing canvas. Report your next change or why you cannot run.';
          const target = window.UI.threadDefault(s, row);
          if (target?.startsWith('chat:')) {
            const turn = window.UI.chatTurn(window.UI.threadChoices(s, row, []), target, prompt);
            if (turn.resume) return turn;
          }
          return {agent: 'BABOOM', prompt, taskPeer: true};
        }, api.sendChatTurn, u.setToast, api.listTasks);
      } finally {
        continuing.current.delete(card.task);
      }
    });
    if (!Array.isArray(s.tasks)) return <div className="dx-home-root dx-loading-layout" data-home-loading="" aria-busy="true" aria-label="Loading tasks"><div>{[0,1,2].map(row=><div className="dx-skeleton" key={row} />)}</div><aside>{[0,1,2].map(row=><div className="dx-skeleton" key={row} />)}</aside></div>;
    const handleHomeKeys = event => {
      if (event.key === 'Escape' && (inspection.nodeId || inspection.wireId)) { event.preventDefault(); event.stopPropagation(); clearInspection(); return; }
      fileKeys(event);
    };
    // Thread content uses the dock header, collapse, drag and stacking controls.
    const threadPane = <div className="v22g-thread" data-dock-thread="">
                  <div className="dx-thread-layout"><aside className="dx-threads" aria-label="Threads"><header><h2>Threads</h2><button type="button" className="dx-quiet" onClick={() => executeAction('ui.select', () => u.go('home'))}>All tasks</button></header>{tasks.map(t => <button type="button" className="dx-thread-row" key={t.id} aria-selected={t.id === task?.id} onClick={() => executeAction('ui.select', () => u.openTaskFile(t.id, 'workshop'))}><b>{api.taskTitle(t)}</b>{ownerOf(t) ? <span>You → {ownerOf(t)}</span> : null}<span>{window.UI.taskRowReason(t) || statusText(t.status)}{reasonOf(t) ? ' · ' + reasonOf(t) : ''}</span></button>)}</aside>
                  <div className="dx-work-scroll">
                  <div className="dx-mid" data-plan={plan.length ? 'shown' : 'hidden'}>
                    <div className="dx-stage">
                    <section className="dx-talk dx-thread" data-dx="conversation" aria-label="Conversation">
                      <div className="spread v22g-thread-head"><div><b>Thread</b><p>{ownerOf(task) || task?.title} · <span data-design="thread.status">{threadStatus}</span>{plan.length ? <span className="prog"> · {plan.filter(step => step && typeof step === 'object' && step.status === 'done').length} of {plan.length} steps</span> : null}</p></div></div><button type="button" data-design="thread.rules" className="dx-quiet" onClick={event=>executeAction('ui.select',()=>{const node=s.graph.nodes.find(row=>row.fixed && row.type==='thing.workshop');if(node){inspect({nodeId:node.id});dockRef.current?.show('insp');}},event)}>Rules · {rules.length ? rules.join(' · ') : 'No rules set'}</button>
                      {/* One status, from the run record (design: Interrupted · waiting for an agent, with Continue). */}
                      {window.UI.taskRowReason(task || {}) === 'interrupted' ? <div className="dx-task-notice" role="status" data-design="thread.interrupted"><p>Interrupted · waiting for an agent{reasonOf(task) ? ' · ' + reasonOf(task) : ''}</p><button type="button" className="dx-link" title="Any agent continues on the same canvas and the same thread" onClick={event => executeAction('ui.select', () => continueCard({task: task.id}), event)}>Continue</button></div> : null}
                      {window.UI.taskRowReason(task || {}) === 'limit reached' ? <div className="dx-task-notice" role="status"><p>Limit reached{task?.limits ? ' · ' + describe(task.limits) : ''}{reasonOf(task) ? ' · ' + reasonOf(task) : ''}</p><button type="button" className="dx-link" onClick={() => executeAction('ui.select', () => u.show('App health'))}>View active runs</button></div> : null}
                      {task?.blocked_by ? <div className="dx-task-notice" role="status"><p>Blocked by {describe(task.blocked_by)}</p>{tasks.some(t => t.id === task.blocked_by) ? <button type="button" className="dx-link" onClick={() => executeAction('ui.select', () => u.openTaskFile(task.blocked_by, 'workshop'))}>View dependency</button> : null}</div> : null}
                      {!messages.length ? <p className="dx-empty-task" data-dx="empty">No messages yet. Write below; it lands in this session.</p> : null}
                      {messages.map((m, mi) => {
                        const own = Boolean(m.sender_key) && m.sender_key === m.viewer_key || m.who === 'You';
                        // Check fresh source: the question this answer replied to goes back into the composer, asking for a dated web source. He sends it.
                        // His question is recorded with its answer, just before it (workshop_live.record_answer); never another answer.
                        const checkFresh = () => { const before = messages[mi - 1], asked = before && !before.provenance ? before : null; setText('Check a fresh source with a web search and cite each URL with its date: ' + String(asked?.text || m.text || '').slice(0, 2000)); };
                        const sender = own ? 'You' : (people.whoIs ? people.whoIs(m.who, m.sender_key).name : m.who);
                        const delivery = ((m.live || []).length ? m.live : m.delivery || []).map(d => [d.state || d.reason, d.agent ? (people.whoIs ? people.whoIs(d.agent).name : d.agent) : ''].filter(Boolean).join(' · ').replace(/_/g, ' ')).filter(Boolean).join(' · ') || String(m.state || '').replace(/_/g, ' ');
                        const attention = window.UI.deliveryAttention?.(m);
                        const who = m.sender_key || m.who || sender;
                        const open = detailId === (m.id || who);
                        return <article key={m.id} data-design="thread.message" data-pinned={task?.pinnedMessages?.includes(m.id)} className="dx-msg" onContextMenu={e=>{e.preventDefault();u.show('Task message menu',{taskId:task.id,message:m,open:()=>replyToMessage(m)});}}>{own ? <window.UI.UserAvatar size={28} tone="me" /> : <span className="dx-avatar" style={{background:'var(--color-bg-soft)',color:'var(--color-ink-soft)'}} aria-hidden="true" title={sender}>{String(sender || '?').trim().split(/\s+/).map(word => word[0]).join('').slice(0,2).toUpperCase()}</span>}<div className="dx-msg-line"><div><div className="dx-msg-heading"><b>{sender}</b><span>→ {m.to ? (people.whoIs ? people.whoIs(m.to).name : m.to) : own ? ownerOf(task) || 'Agent' : 'You'}</span>{!own && window.UI.ProvenanceBadge ? <window.UI.ProvenanceBadge message={m} onCheck={checkFresh} /> : null}</div><p dir="auto">{typeof m.text === 'object' ? describe(m.text) : m.text}</p><span hidden={!attention} className="dx-delivery-chip" data-delivery-attention={attention || undefined} role="status">{attention}</span>{m.event ? <p className="dx-delivery">Task event: {describe(m.event)}</p> : null}{open ? <p className="dx-delivery">{[m.id, m.created_at, delivery].filter(Boolean).join(' · ') || 'No delivery record'}</p> : null}</div><span className="dx-msg-actions" style={{pointerEvents: 'auto'}}><button type="button" className="dx-quiet" onClick={() => executeAction('ui.select', () => replyToMessage(m))}>Reply</button><button type="button" className="dx-quiet" aria-expanded={open} onClick={() => executeAction('ui.select', () => setDetailId(open ? '' : (m.id || who)))}>Details</button></span></div></article>;
                      })}
                      {/* Design: a held step of this task is answered inside the thread too: Review shows the step, Ask why asks the agent in the composer. */}
                      {approvalSteps.map(({card}) => { const step = s.graph.nodes.find(node => node.id === card.nodeId)?.title || card.title;
                        return <section key={card.id} className="v48-thread-approval" data-design="thread.approval" data-approval={card.id}><span>Needs your approval</span><b>{step}</b>
                          <p>{card.who ? card.who + ' asked' : 'Asked'}{card.summary ? ' · ' + card.summary : ''}</p>
                          <div className="flex"><button type="button" className="dx-quiet" onClick={event => executeAction('ui.select', () => showWork({task, nodeId: card.nodeId, approvalId: card.id}), event)}>Review on the node</button>
                            <button type="button" className="dx-primary-run" onClick={event => executeAction('ui.select', () => u.act(() => api.approve(card.id)), event)}>Approve</button>
                            <button type="button" className="dx-quiet" onClick={event => executeAction('ui.select', () => setText('Why do you need to run ' + step + '?'), event)}>Ask why</button>
                            <button type="button" className="dx-quiet" onClick={event => executeAction('ui.select', () => u.act(() => api.decline(card.id)), event)}>Reject</button></div></section>; })}
                      {notesOpen ? <section className="v48-thread-approval" data-design="thread.meetbox"><span>Meeting notes</span>
                        <textarea dir="auto" aria-label="Meeting notes" rows={4} maxLength={4000} value={notes} onChange={event => setNotes(event.target.value)} placeholder="Paste meeting notes…" />
                        <div className="flex"><button type="button" className="dx-primary-run" disabled={!notes.trim() || !task} onClick={event => executeAction('ui.select', () => u.act(async () => { const result = await api.attachMeetingNotes(task.id, notes); if (result) { setNotes(''); setNotesOpen(false); } return result; }), event)}>Send to the thread</button>
                          <button type="button" className="dx-quiet" disabled={!notes.trim() || sending} onClick={event => executeAction('ui.select', async () => { const sent = await send('Meeting notes:\n' + notes); if (sent != null) { setNotes(''); setNotesOpen(false); } }, event)}>Send to {choices.find(c => c.handle === recipient)?.name || 'the agents'}</button>
                          <button type="button" className="dx-quiet" onClick={event => executeAction('ui.select', () => u.go('meetings'), event)}>Agent joins a meeting</button>
                          <button type="button" className="dx-quiet" onClick={event => executeAction('ui.select', () => setNotesOpen(false), event)}>Cancel</button></div></section> : null}
                    </section>
                    </div>
                  </div>
                  {(activity.length || outputs.length) ? <div className="dx-low">
                    {outputs.length ? <section className="dx-panel dx-slim" id="dx-outputs" tabIndex={-1} data-dx="outputs" aria-label="Outputs">
                      <h2>Outputs</h2>
                      {outputs.map((row, index) => <article key={index} className="dx-output" data-output=""><span className="dx-output-preview">{row.thumb ? <img alt="" src={row.thumb} /> : <Icon name="docs" size={18} />}</span><div><b>{row.name || 'Output'}</b>{row.excerpt ? <p>{row.excerpt}</p> : null}</div></article>)}
                    </section> : null}
                  </div> : null}
                  </div>
                  </div>
                  <div className="dx-task-activity">
                    <section className="dx-panel" data-dx="activity" aria-label="Activity"><h2>Activity</h2>{activity.length ? activity.map(row => <p key={row.id}>{[statusText(row.status),describe(row.output)].filter(Boolean).join(' · ')}</p>) : <div className="dx-empty-activity"><p>Nothing has run yet.</p><button type="button" className="dx-link" onClick={() => executeAction('projects.ds_screens.Run.15', {api,u})}>Run workflow</button></div>}</section></div>
                  <p className="dx-foot" data-dx="footer">{footer}</p>
                </div>;
    return <div ref={shellRef} className="dx-home-root" data-screen="task-file" data-start={document.documentElement.dataset.start || 'cold'} onKeyDown={handleHomeKeys}>
      {request === 'waiting' ? <p role="status">Saving</p> : null}
      {request === 'error' ? <p role="alert">{failure} <button type="button" onClick={() => executeAction('ui.select', () => retrySave.current())}>Retry</button></p> : null}
      {request === 'loaded' ? <span data-home-ready="" /> : null}
      {request === 'empty' ? <p role="status">This session has no task yet.</p> : null}
      <div className="dx-home">
          <div className="dx-workspace" data-dx="workspace" data-task-face={face}>
            <div className="v22g-strip">
              <div ref={tabsRef} className="v22g-tabs" role="tablist" aria-label="Open tasks" onKeyDown={event => {
                if (!['ArrowLeft', 'ArrowRight'].includes(event.key) || !visibleTabs.length) return;
                const cur = visibleTabs.findIndex(t => t.id === task?.id);
                const next = visibleTabs[(cur + (event.key === 'ArrowRight' ? 1 : -1) + visibleTabs.length) % visibleTabs.length];
                if (next && next.id !== task?.id) { event.preventDefault(); u.openTaskFile(next.id); }
              }}>{visibleTabs.map(tab => <div key={tab.id} className="v22g-tab" hidden={hiddenTabIds.includes(tab.id)} data-design={tab.id === task?.id ? 'tab.active' : undefined} data-active={tab.id === task?.id} draggable onDragStart={e => {e.dataTransfer.setData('text/archhub-tab', tab.id);e.dataTransfer.setData('task',tab.id);}} onDragOver={e => e.preventDefault()} onDrop={e => {e.preventDefault();const from=e.dataTransfer.getData('text/archhub-tab'),held=u.canvasTabs;const moved=held.tabs.find(t=>t.id===from);if(!moved||from===tab.id)return;const tabs=held.tabs.filter(t=>t.id!==from);tabs.splice(tabs.findIndex(t=>t.id===tab.id),0,moved);u.act(()=>u.saveCanvasTabs({...held,tabs}));}} onContextMenu={e => {e.preventDefault();u.show('Task tab menu',{id:tab.id});}} onAuxClick={event => { if (event.button === 1) executeAction('ui.select', () => u.act(() => u.closeTaskTab(tab.id)), event); }}>
                <span className="v22g-tab-state" aria-hidden="true" style={{background:tab.id===task?.id && s.graph.nodes.some(node=>node.status==='Running') ? 'var(--color-accent)' : s.approvals.some(card=>card.work===tab.id && card.status==='pending') ? 'var(--color-warn)' : tasks.find(row=>row.id===tab.id)?.status==='DONE' ? 'var(--color-ok)' : 'var(--v22g-ink3)'}}/><button type="button" role="tab" aria-selected={tab.id === task?.id} data-preview={!tab.kept} onClick={event=>executeAction('ui.select',() => {if(tab.id!==task?.id)u.openTaskFile(tab.id);},event)} onDoubleClick={event => executeAction('ui.select', () => u.act(() => u.keepTaskTab(tab.id)), event)}>{tabTitle(tab)}{tabRemoved(tab) && <span className="v22g-tab-removed" data-design="tab.removed"> · Removed</span>}</button>
                {/* Design tab: how many of this task's sessions need him (the one Home count: itself and its subsessions), and a dot while its file saves. */}
                {(count => count > 0 && <span className="v22g-tab-needs" data-design="tab.needs" aria-label={count + (count === 1 ? ' needs you' : ' need you')} title={count + (count === 1 ? ' needs you' : ' need you')}>{count}</span>)(homeRows(s, s.homeLayout).needsYou)}
                {tab.id === task?.id && s.sessionDirty && <span className="v22g-tab-saving" data-design="tab.saving" role="status" aria-label="Saving" title="Saving"/>}
                <button type="button" data-design={tab.id === task?.id ? 'tab.close' : undefined} aria-label={'Close ' + tabTitle(tab)} onClick={event=>executeAction('ui.select',() => u.act(() => u.closeTaskTab(tab.id)),event)}><Icon name="close" size={12} /></button>
              </div>)}{<details hidden={!hiddenTabs.length} className="ah-disclosure ah-disclosure-menu v22g-tab-overflow"><summary>{hiddenTabs.length} more</summary><div role="menu" aria-label="More open tasks">{hiddenTabs.map(tab=><button key={tab.id} type="button" role="menuitem" onClick={event=>executeAction("ui.select",()=>{event.currentTarget.closest("details").open=false;return u.openTaskFile(tab.id);})}>{tabTitle(tab)}{tabRemoved(tab) ? ' · Removed' : ''}</button>)}</div></details>}<button type="button" className="dx-quiet" data-design="tab.add" aria-label="Open another task" title="Open another task" onClick={event => executeAction('ui.select', () => u.show('Open tasks'), event)}>+</button></div>
              <div className="v22g-toolbar v48-toolbar"><div className="v48-toolbar-agents">{agents.slice(0,5).map(name=><button type="button" className="button-reset" key={name} title={name} aria-label={'Open agent '+name} onClick={event=>executeAction('ui.select',()=>openOwner(task,name),event)}><window.UI.Av id={name} size={28}/></button>)}
                {workingElsewhere.length>0 && <details className="ah-disclosure ah-disclosure-menu v22g-tab-overflow"><summary data-design="toolbar.agents.more" aria-label={workingElsewhere.length+' more agent'+(workingElsewhere.length>1?'s':'')+' working'} title="Agents working on other tasks">+{workingElsewhere.length}</summary><div role="menu" aria-label="Agents working on other tasks">{workingElsewhere.map(agent=><button key={agent.id} type="button" role="menuitem" onClick={event=>executeAction('ui.select',()=>{event.currentTarget.closest('details').open=false;return agent.task?u.openTaskFile(agent.task):u.go('settings/Agents');},event)}>{[agent.name,'working',tasks.find(row=>row.id===agent.task)?.title].filter(Boolean).join(' · ')}</button>)}</div></details>}</div><div className="v48-save"><button type="button" className="dx-quiet" aria-label="Save" onClick={event=>executeAction('ui.select',()=>saveFile(false),event)}><Icon name="export" size={13}/><span className="blab">Save</span></button><details className="ah-disclosure ah-disclosure-menu"><summary aria-label="Save menu"><span aria-hidden="true" /></summary><div className="v48-save-menu">{[['Save as…',()=>saveFile(true)],['Save as skill…',()=>u.show('Save skill')]].map(([label,run])=><button type="button" key={label} onClick={event=>executeAction('ui.select',()=>{event.currentTarget.closest('details').open=false;return run();},event)}>{label}</button>)}</div></details></div><button type="button" data-design="toolbar.automate" className="dx-quiet v48-secondary" aria-label="Automate" onClick={event=>executeAction('ui.select',()=>{setPropertyTab('Automate');dockRef.current?.show('insp');},event)}><Icon name="clock" size={13}/><span className="blab">Automate</span>{hasActiveAutomation && <i className="adot" data-automate-dot="" aria-hidden="true" />}</button><button type="button" data-design="toolbar.run" className="dx-quiet dx-primary-run" disabled={singleCanvas&&besideShown} onClick={event=>executeAction('ui.select',() => u.act(async () => {await u.keepTaskTab(task.id);return canvasRef.current?.run();}),event)}>{hasUnapprovedEffects ? 'Run · needs Approve' : 'Run all'}</button>{[['Undo','undo',()=>u.act(api.undo)],['Redo','redo',()=>u.act(api.redo)]].map(([label,icon,run])=><button key={label} type="button" className="dx-quiet v48-secondary" aria-label={label} title={label} onClick={event=>executeAction('ui.select',run,event)}><Icon name={icon} size={14}/></button>)}<div className="v48-layout-split"><button type="button" data-design="toolbar.layout" className="dx-quiet v48-secondary" aria-label={'Layout: '+layoutName} title={'Layout: '+layoutName} aria-pressed={layoutName==='Build'} aria-expanded={layoutMenuOpen} onClick={event=>executeAction('ui.select',()=>setLayoutMenuOpen(v=>!v),event)}><Icon name="arrange" size={14}/></button>{layoutMenuOpen && <div className="v48-layout-menu" role="menu" aria-label="Layout">
                  {['Build', 'Review', 'Meeting'].map(preset => <button key={preset} type="button" role="menuitem" onClick={event => executeAction('ui.select', () => { setLayoutMenuOpen(false); dockRef.current?.usePreset?.(preset); }, event)}><span>{preset}</span>{layoutName === preset && <span aria-hidden="true">✓</span>}</button>)}
                  {(dockRef.current?.savedLayouts?.() || []).map(saved => <button key={'saved:' + saved} type="button" role="menuitem" onClick={event => executeAction('ui.select', () => { setLayoutMenuOpen(false); dockRef.current?.useSavedLayout?.(saved); }, event)}><span>{saved}</span>{layoutName === saved && <span aria-hidden="true">✓</span>}</button>)}
                  <hr />
                  {!saveLayoutPrompt ? <button type="button" role="menuitem" onClick={event => executeAction('ui.select', () => { setSaveLayoutName(''); setSaveLayoutPrompt(true); }, event)}><span>Save layout as…</span></button>
                    : <form className="flex" onSubmit={event => { event.preventDefault(); return executeAction('ui.select', () => { if (dockRef.current?.saveNamedLayout?.(saveLayoutName)) { setSaveLayoutPrompt(false); setLayoutMenuOpen(false); u.setToast?.('Saved layout ' + saveLayoutName.trim() + '.'); } }, event); }}><input aria-label="Layout name" placeholder="Layout name" value={saveLayoutName} onChange={e => setSaveLayoutName(e.target.value)} /><button type="submit" className="dx-quiet">Save</button></form>}
                  <button type="button" role="menuitem" onClick={event => executeAction('ui.select', () => { setLayoutMenuOpen(false); dockRef.current?.reset?.(); }, event)}><span>Reset layout</span></button>
                  <button type="button" role="menuitem" onClick={event => executeAction('ui.select', () => { setLayoutMenuOpen(false); dockRef.current?.showAll?.(); }, event)}><span>Show all panels</span></button>
                  <button type="button" role="menuitem" onClick={event => executeAction('ui.select', () => { setLayoutMenuOpen(false); toggleThread(); }, event)}><span>{threadShown ? 'Hide the thread' : 'Show the thread'}</span></button>
                  <button type="button" role="menuitem" onClick={event => executeAction('ui.select', () => { setLayoutMenuOpen(false); dockRef.current?.toggleFocus?.(); }, event)}><span>Focus mode</span><kbd>F11</kbd></button>
                  <button type="button" role="menuitem" onClick={event => executeAction('ui.select', () => { setLayoutMenuOpen(false); u.go('settings/Appearance'); }, event)}><span>UI scale and panel sizes</span></button>
                </div>}</div><button type="button" data-design="toolbar.thread" className="dx-quiet v22g-foldable" aria-label="Thread" aria-pressed={threadShown} onClick={event=>executeAction('ui.select',() => toggleThread(),event)}><Icon name="workshop" size={14} /></button><button type="button" data-design="toolbar.more" className="dx-quiet" aria-label="More canvas actions" onClick={event=>executeAction('ui.select',() => canvasRef.current?.more(),event)}>…</button></div>
            </div>
            <window.UI.Dock rightWidth={inspectorWidth} onRightWidth={persistWidth} onSave={saveDock} onLayout={syncDock} controls={dockRef} onMapHost={setMapHost}
              panels={{workshop: <window.UI.DockWorkshop onShow={showWork} />, library: <window.UI.LibraryShelf onClose={() => u.setLibraryOpen(false)} />, insp: propertiesPane, thread: threadPane, onShowWork: showWork}}>
              <div className="dx-col dx-task-column">
                <div className="dx-surface-body"><div className="v22g-views-frame" ref={viewsRef}>{singleCanvas&&<div className="v22g-canvas-switch" role="group" aria-label="Visible canvas"><button type="button" aria-pressed={!besideShown} onClick={()=>executeAction('ui.select',()=>setBesideShown(false))}>{api.taskTitle(task)}</button><button type="button" aria-pressed={besideShown} onClick={()=>executeAction('ui.select',()=>setBesideShown(true))}>{s.tasks.find(row=>row.id===beside)?.title}</button></div>}<Group className="v22g-views" orientation="horizontal">{(!singleCanvas||!besideShown)&&<Column id="task-canvas" minSize={320}><div className="v22g-canvas" data-design="canvas.stage"><window.UI.Canvas active embedded externalInspector steps={canvasSteps} planned={canvasPlanned} controlsRef={canvasRef} onInspect={inspect} onHandoff={showCanvas} docked mapHost={mapHost} onResetDock={resetDock} /></div></Column>}{beside&&(!singleCanvas||besideShown) && <>{!singleCanvas&&<Separator className="pane-splitter" aria-label="Resize session split" />}<Column id="beside-canvas" minSize={320}><div className="v22g-beside" data-peek-pane=""><header className="v22g-peek-head"><span className="v22g-tab-state" aria-hidden="true" style={{background:'var(--color-accent)'}} /><b>{s.tasks.find(row=>row.id===beside)?.title || 'Task'}</b><span className="v22g-peek-hint">Its own file. Click inside to work here</span><span className="fill" /><button type="button" className="dx-quiet" data-peek-work-here="" onClick={event=>executeAction('ui.select',()=>u.openTaskFile(beside),event)}>Work here</button><button type="button" className="dx-quiet" aria-label="Close split" onClick={event=>executeAction('ui.select',()=>u.act(()=>u.saveCanvasTabs({...u.canvasTabs,split:''})),event)}>×</button></header>{previewError ? <p role="alert">{previewError}</p> : preview ? <window.UI.Canvas key={beside} active embedded externalInspector preview={preview} onActivate={()=>u.openTaskFile(beside)} /> : <p role="status">Loading task…</p>}</div></Column></>}</Group></div></div>
              </div>
            </window.UI.Dock>
          </div>
      </div>
      {composer}
    </div>;
  }
  // ===== Home (approved 11-27, design archhub-directions app.js 1c0f3198): a board of parametric blocks on a 4-column grid that
  // fills the window. Each block has its own parameters, saved per user in the Home owner record (homeLayout.board), and can be
  // added, removed, duplicated, moved and resized. Session = task = thread: Sessions lists sessions with subsessions nested; a row
  // opens in place with its small canvas and latest words. Every value comes from its owner: tasks and held runs (homeRows),
  // projects (the workspace register), Brain memories and suggestions, Community groups, the update owner and the account.
  const HB_T = {sessions: ['Sessions', 'tray'], projects: ['Projects', 'folder'], brain: ['Brain', 'brain'], community: ['Community', 'users'], news: ['New features', 'update'], account: ['Account', 'user']};
  const HB_DEF = () => ({v: 3, blocks: [{id: 'b1', type: 'sessions', w: 2, h: 4, p: {}}, {id: 'b2', type: 'projects', w: 1, h: 2, p: {}}, {id: 'b3', type: 'brain', w: 1, h: 2, p: {}},
    {id: 'b4', type: 'community', w: 1, h: 2, p: {}}, {id: 'b5', type: 'news', w: 1, h: 1, p: {}}, {id: 'b6', type: 'account', w: 1, h: 1, p: {}}]});
  const HB_ST = [['need', 'Needs you', 'warn', 'bell'], ['run', 'Running', 'accent', 'play'], ['plan', 'Queued', 'ink-soft', 'clock'], ['done', 'Done', 'ok', 'check']];
  const HB_SK = {'Needs you': 'need', Running: 'run', Queued: 'plan', Planned: 'plan', Done: 'done'}, HB_O = {need: 0, run: 1, plan: 2, done: 3};
  const boardOf = layout => layout?.board?.v === 3 && Array.isArray(layout.board.blocks) ? layout.board : HB_DEF();
  // Design (archhub-directions app.js): at phone width Home is a list, and a session opens on its thread.
  const PHONE = () => window.matchMedia('(max-width:760px)').matches;
  function HomeBoard() {
    const s = useData(), u = useApp();
    const [layout, setLayout] = React.useState(() => s.homeLayout || null);
    const [listing, setListing] = React.useState({groups: null});
    const [sel, setSel] = React.useState(''), [cfg, setCfg] = React.useState(''), [cust, setCust] = React.useState(false), [menu, setMenu] = React.useState(null);
    const [fixing, setFixing] = React.useState({});  // notice id -> 'busy' | 'done' while its Repair runs and shows
    const [retrying, setRetrying] = React.useState({});
    // A block's menu closes on Esc like every other menu (it covered Home until clicked away).
    React.useEffect(() => { if (!menu) return; const key = e => { if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); setMenu(null); } }; window.addEventListener('keydown', key, true); return () => window.removeEventListener('keydown', key, true); }, [menu]);
    const [preview, setPreview] = React.useState(null), gridRef = React.useRef(null), [rowH, setRowH] = React.useState(180);
    const writes = React.useRef(Promise.resolve());
    const [commItem, setCommItem] = React.useState(null);
    // Home is the blocks only, full width (founder 2026-12-05 "No panels on Home"); the docks live on the Canvas.
    // Home reads its layout, the session files and the Community catalogue from their owners; each read shows its own state.
    const layoutRead = window.UI.useAction(), listRead = window.UI.useAction(), commRead = window.UI.useAction();
    const readHome = () => {
      layoutRead.run(() => bounded(api.readHomeLayout(), 'The Home layout').then(r => { setLayout(r.homeLayout); return r; }));
      listRead.run(() => bounded(api.listSessionModel(), 'The session list').then(r => { setListing({groups: r.groups, recentTask: r.recentTask}); return r; }));
      commRead.run(() => api.refreshCommunity()); };
    React.useEffect(() => { readHome(); }, []);
    // A change made elsewhere (a header count sets the Sessions filter) arrives through the owner's published record.
    const published = Array.isArray(s.homeLayout?.hidden) ? JSON.stringify(s.homeLayout) : '';
    // A record published while this board's own writes are still on their way is older than what it shows: only a settled one is taken.
    const inFlight = React.useRef(0);
    React.useEffect(() => { if (published && !inFlight.current) setLayout(JSON.parse(published)); }, [published]);
    const board = boardOf(layout);
    const save = next => { const value = {...(layout || {width: 300, collapsed: false, resume: '', order: [], hidden: []}), board: next};
      setLayout(value);
      inFlight.current += 1;
      writes.current = writes.current.then(() => api.setHomeLayout(value)).catch(() => u.setToast('Your Home layout could not be saved.')).finally(() => { inFlight.current -= 1; }); };
    const edit = fn => { const next = JSON.parse(JSON.stringify(board)); fn(next); save(next); };
    React.useLayoutEffect(() => { const g = gridRef.current; if (!g) return undefined;
      const o = new window.ResizeObserver(() => setRowH(Math.max(120, (g.clientHeight - 36) / 4))); o.observe(g); return () => o.disconnect(); }, []);
    // The composer floats over the board; a block it covers gets room at its bottom so nothing hides under it (design hbPlaceGc).
    React.useLayoutEffect(() => { const c = document.querySelector('.hb-composer'), g = gridRef.current; if (!c || !g) return;
      const r = c.getBoundingClientRect();
      g.querySelectorAll('[data-hbb]').forEach(e => { const q = e.getBoundingClientRect(); e.classList.toggle('undergc', q.left < r.right && q.right > r.left && q.bottom > r.top - 8); }); });
    // --- data, from the owners ---
    const rows = homeRows(s, layout || s.homeLayout || {order: [], hidden: []});
    const selection = window.UI.useApprovalSelection();
    const all = rows.sessionRows.filter(rows.shown);
    const byId = new Map(all.map(r => [r.id, r]));
    const stateOf = r => retrying[r.id] ? 'run' : rows.needs(r) ? 'need' : rows.working(r) ? 'run' : r.status === 'DONE' ? 'done' : 'plan';
    const failedOf = r => !retrying[r.id] && rows.sectionOf(r) === 'Failed';
    const failedStep = r => { const a = (r.activity || []).find(x => /fail|error/i.test(String(x?.status || ''))); return a ? {id: a.id, title: ((r.workflow || []).find(n => n.id === a.id) || {}).title || a.id} : null; };
    const reasonOf = r => describe(r.reason || r.error || r.detail || r.result || '');
    // A project id never shows: one no longer registered reads "Unregistered folder" (founder 2026-12-01).
    const projOf = r => rows.projectLabel(r.workspace, r.project) || rows.projectLabel(r.project) || (/^workspace:/.test(r.project || '') ? 'Unregistered folder' : r.project) || 'No project';
    const live = m => m && typeof m === 'object' ? m.live === true || (m.live !== false && !m.left && !m.stale) : Boolean(m);
    const agentOf = r => humanLabel(((r.members || []).find(live) || (r.members || [])[0] || {}).name || r.who || r.owner || '');
    const titleOf = r => api.taskTitle(r);
    const files = new Map((listing.groups || []).flatMap(g => g.sessions).filter(f => f.task).map(f => [f.task, f]));
    const stepsOf = r => { const f = files.get(r.id), plan = Array.isArray(r.plan) && !r.planInferred ? r.plan : f?.context?.plan || [];
      return plan.map(step => stepOf(step, r.progress).kind); };
    const kidsOf = r => all.filter(x => x.parent === r.id);
    const projectWorkspaces = (s.workspaces || []).filter(w => !w.builtIn);
    const registeredProjects = projectWorkspaces.map(w => rows.projectLabel(w.id, w.label || w.name));
    const projects = [...new Set([...registeredProjects, ...all.map(projOf)])];
    const agents = [...new Set(all.map(agentOf).filter(Boolean))];
    React.useEffect(() => { if (!s.approvedProjects && api.readApprovals) api.readApprovals().catch(() => {}); }, []);  // which projects are approved up front
    const proposals = (s.suggestions || []).filter(x => x && (x.text || x.title));
    const P = {
      sessions: [['title', 'Title', 'text', 'Sessions'], ['project', 'Project', ['All', ...projects], 'All'], ['state', 'State', ['All', 'Needs you', 'Running', 'Queued', 'Done'], 'All'], ['agent', 'Agent', ['All', ...agents], 'All'],
        ['group', 'Group by', ['State', 'Project', 'Agent', 'None'], 'State'], ['sort', 'Sort', ['Needs you first', 'Recent', 'Name'], 'Needs you first'], ['subs', 'Subsessions', ['Nested', 'Hidden'], 'Nested'],
        ['density', 'Density', ['Comfortable', 'Compact'], 'Comfortable'], ['show', 'Columns', ['Agent', 'Project', 'Progress', 'Time'], ['Agent', 'Project', 'Progress', 'Time'], 'multi']],
      projects: [['title', 'Title', 'text', 'Projects'], ['sort', 'Sort', ['Needs you first', 'Name'], 'Needs you first'], ['show', 'Show', ['Counts', 'Team', 'Canvases'], ['Counts', 'Team', 'Canvases'], 'multi']],
      brain: [['title', 'Title', 'text', 'Brain'], ['rows', 'Rules shown', ['0', '1', '3', '5'], '3']],
      community: [['title', 'Title', 'text', 'Community'], ['scope', 'From', ['All', 'Office', 'Public', 'Ours'], 'All'], ['rows', 'Items', ['2', '3', '5'], '3']],
      news: [['title', 'Title', 'text', 'New features'], ['rows', 'Items', ['1', '2', '3'], '2']],
      account: [['title', 'Title', 'text', 'Account'], ['show', 'Show', ['Plan', 'Agents', 'Devices'], ['Plan', 'Agents'], 'multi']]};
    const pv = (b, k) => { const d = (P[b.type] || []).find(x => x[0] === k); return b.p[k] !== undefined ? b.p[k] : d ? d[3] : undefined; };
    const setP = (b, k, v) => edit(n => { const x = n.blocks.find(y => y.id === b.id); if (v === undefined) delete x.p[k]; else x.p[k] = v; });
    const sessBlock = board.blocks.find(b => b.type === 'sessions');
    const whenOf = r => String(r.updated_at || r.updatedAt || r.modified || '');
    const ago = r => { const t = Date.parse(whenOf(r)); if (!t) return ''; const m = Math.round((Date.now() - t) / 60000); return m < 1 ? 'now' : m < 60 ? m + ' min' : m < 1440 ? Math.round(m / 60) + ' h' : Math.round(m / 1440) + ' d'; };
    const open = r => r.approval && !String(r.id).startsWith('approval:') ? u.openTaskFile(r.id) : String(r.id).startsWith('approval:') ? u.show('Approve', {id: r.approval}) : r.fileOnly ? u.openSavedSession(r.sessionPath) : u.openTaskFile(r.id);
    const approve = id => u.act(() => api.approve(id)), reject = id => u.act(() => api.decline(id));
    const restoreWorkflow = (path, state = 'open') => u.act(async () => {
      await api.setSessionModel(path, {state});
      await api.refreshLibraryPorts();
    });
    const archiveRow = r => u.act(async () => {
      if (String(r.id).startsWith('approval:')) return;
      if (r.fileOnly) {
        await api.setSessionModel(r.sessionPath, {state:'archived'});
        await api.refreshLibraryPorts();
        u.setToast({text:titleOf(r) + ' archived.', label:'Undo', action:() => restoreWorkflow(r.sessionPath, r.state || 'open')});
      } else {
        const result = await api.archiveTask(r.id);
        if (result?.ok === false) throw Error(result.error);
        if (result?.revision) u.setToast({text:titleOf(r) + ' archived.', label:'Undo', action:() => u.act(() => api.restoreArchivedTask(r.id, result.revision))});
      }
      if (sel === r.id) setSel('');
    });
    // A notice's one-step Repair: the agent's own channel repair (preview, then apply that exact plan), the repaired
    // state for a moment, then his OK on its behalf so the card leaves Home; a failed repair keeps the card as it was.
    const repairNotice = r => { const id = r.approval, put = v => setFixing(m => { const n = {...m}; if (v) n[id] = v; else delete n[id]; return n; });
      put('busy');
      return u.act(async () => { try { const plan = await api.previewAgentChannel(r.notice.repair); await api.repairAgentChannel(r.notice.repair, plan.plan_digest); }
        catch (error) { put(''); throw error; }
        // The repaired state stays as long as a notice does (toast_visible_ms, the Settings row "Notices stay for").
        put('done'); const shown = Number(api.getSnapshot().runtimeParameters?.toast_visible_ms ?? window.ARCHHUB_BOOT?.toast_visible_ms); if (Number.isSafeInteger(shown) && shown > 0) await new Promise(ok => setTimeout(ok, shown));
        try { return await api.seenGroupNotice(id); } finally { put(''); } }); };
    const retry = r => u.act(async () => {
      setRetrying(current => ({...current, [r.id]: true}));
      try { return await api.retryTask(r.id); }
      finally { setRetrying(current => { const next = {...current}; delete next[r.id]; return next; }); }
    });
    const pick = id => { setSel(id === sel ? '' : id); setPreview(null); };
    React.useEffect(() => { homeShown = sel && byId.get(sel) && !String(sel).startsWith('approval:') ? sel : '';
      if (!sel || !byId.get(sel)?.sessionPath) return undefined; let ok = true;
      api.readTaskPreview(sel).then(g => { if (ok) setPreview(g); }).catch(() => {}); return () => { ok = false; }; }, [sel]);
    const ctx = (e, items) => { e.preventDefault(); e.stopPropagation(); setMenu({x: e.clientX, y: e.clientY, items}); };
    // --- the Sessions block ---
    const Row = ({r, b, kid}) => { const st = stateOf(r), held = rows.heldOf(r), fl = failedOf(r), who = agentOf(r) || 'No agent', show = pv(b, 'show'), on = sel === r.id, steps = stepsOf(r), nk = kidsOf(r).length;
      const sub = held ? <><b>{held.who || who}</b>{held.session && held.session !== titleOf(r) ? <> ({held.session})</> : null} asks to <b>{String(held.payload?.what || held.title || 'run a step').toLowerCase()}</b>{held.where ? <> in <b>{held.where}</b></> : null}</> : fl ? <><b>{(failedStep(r) || {}).title || 'A step'}</b> failed</> :
        st === 'run' ? who + ': working' + (steps.length ? ', step ' + (steps.filter(k => k === 'done').length + 1) + ' of ' + steps.length : '') : st === 'done' ? who + ': all ' + steps.length + ' steps done' : who + ': ' + steps.length + ' step' + (steps.length === 1 ? '' : 's') + ' planned, not started';
      const grp = held?.approvalKind === 'group' ? held : null;
      if (grp) return GroupRow({r, b, grp, kid});
      if (r.notice) return GroupRow({r, b, grp: null, kid});
      const why = held ? '' : fl ? reasonOf(r) : '';
      const acts = held ? <span className="hbacts"><Btn p sm plain data-hbok={held.id} onClick={ev => executeAction('ui.select', () => approve(held.id), ev)}><Icon name="check" size={13} /> Approve</Btn><Btn sm plain data-hbno={held.id} onClick={ev => executeAction('ui.select', () => reject(held.id), ev)}>Reject</Btn></span>
        : fl ? <span className="hbacts"><Btn p sm plain onClick={ev => executeAction('ui.select', () => retry(r), ev)}><Icon name="refresh" size={13} /> Retry</Btn><Btn sm plain onClick={ev => executeAction('ui.select', () => open(r), ev)}>Open canvas</Btn></span> : null;
      const tag = show.includes('Project') && !kid && pv(b, 'project') === 'All' && pv(b, 'group') !== 'Project' ? <span className="hbtag">{projOf(r)}</span> : null;
      const bar = show.includes('Progress') && st !== 'need' && steps.some(k => k !== 'unreported' && k !== 'next') ? <span className="hbbar" aria-label={steps.filter(k => k === 'done').length + ' of ' + steps.length + ' steps done'}>{steps.map((k, i) => <i key={i} className={'k-' + (k === 'working' ? 'running' : k === 'error' ? 'failed' : k === 'awaiting' ? 'approval' : k)} />)}</span> : null;
      const more = !kid && nk && pv(b, 'subs') === 'Hidden' ? <span className="hbtag">{nk} subsession{nk === 1 ? '' : 's'}</span> : null, low = acts || bar;
      return <div key={r.id} className={'hbrow s-' + st + (kid ? ' kid' : '') + (on ? ' on' : '') + (show.includes('Agent') ? '' : ' noav')} data-hbrow={r.id} data-home-task={String(r.id).startsWith('approval:') ? undefined : r.id} data-home-session-path={r.sessionPath || undefined} data-home-state={HB_ST.find(x => x[0] === st)[1]} role="treeitem" aria-level={kid ? 2 : 1} aria-expanded={on} tabIndex={0}
        onClick={ev => { if (!ev.target.closest('button,input,details,.hbpeek')) executeAction('ui.select', () => (PHONE() && !String(r.id).startsWith('approval:') && !r.fileOnly ? u.openTaskFile(r.id, 'workshop') : pick(r.id)), ev); }}
        onDoubleClick={ev => { if (!ev.target.closest('button,input,details,.hbpeek')) executeAction('ui.select', () => open(r), ev); }}
        onKeyDown={ev => { if (ev.target !== ev.currentTarget) return; if (ev.key === 'Enter') open(r); else if (ev.key === ' ') { ev.preventDefault(); pick(r.id); } else if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') { ev.preventDefault(); const all2 = [...ev.currentTarget.closest('[data-hbb]').querySelectorAll('[data-hbrow]')], j = all2.indexOf(ev.currentTarget); all2[j + (ev.key === 'ArrowDown' ? 1 : -1)]?.focus(); } }}
        onContextMenu={ev => ctx(ev, [[on ? 'Close it here' : 'Open it here', () => pick(r.id)], ['Open canvas', () => open(r)], ...(held ? [['-'], ['Approve: ' + (held.payload?.what || held.title || 'this step'), () => approve(held.id)], ['Reject', () => reject(held.id)]] : []), ...(fl ? [['-'], ['Retry', () => retry(r)]] : []), ['-'],
          ...(sessBlock ? [['Show only ' + projOf(r), () => setP(sessBlock, 'project', projOf(r))], ...(agentOf(r) ? [['Show only ' + agentOf(r), () => setP(sessBlock, 'agent', agentOf(r))]] : [])] : []), ...(!String(r.id).startsWith('approval:') ? [['Archive',()=>archiveRow(r)],...(!r.fileOnly?[['Delete…',()=>u.show('Delete task',{id:r.id,title:titleOf(r),revision:r.revision})]]:[])]:[]), ['Message its agents', () => { setSel(r.id); window.requestAnimationFrame(() => document.querySelector('.hb-composer textarea')?.focus()); }]])}>
        {held ? selection.tick(held) : null}{!held && show.includes('Agent') ? <window.UI.Av id={who} size={kid ? 22 : 26} /> : null}
        <div className="hbrx"><div className="hbr1">{held ? null : <b className="hbname" dir="auto">{titleOf(r)}</b>}{low ? null : <>{tag}{more}</>}{show.includes('Time') ? <span className="hbtime">{ago(r)}</span> : null}</div>
          <div className="hbr2">{held ? <window.UI.ApprovalDescription card={held} /> : sub}</div>{why ? <div className="hbr3">{describe(why)}</div> : null}{low ? <div className="hbr4">{acts}{bar}<span className="fill" />{tag}{more}</div> : null}{on ? Peek({r}) : null}</div></div>; };
    // The founder may approve a whole group after the same confirmation as the top action.
    const GroupRow = ({r, b, grp, kid}) => { const show = pv(b, 'show'), who = grp ? grp.who : r.who || 'An agent';
      const verb = String(grp ? grp.action : 'requests').toLowerCase(), place = grp && grp.pathClass === 'his files' ? ' in your files' : '';
      const fix = grp ? '' : fixing[r.approval] || '';
      const sub = grp ? <><b>{who}</b> asks to <b>{verb}</b> {grp.waiting} of {grp.members.length} items{place}</> : fix === 'done' ? <span role="status">Repaired. {who} can run again.</span> : <>{r.notice.text}</>;
      // Card rule (what, who, where): every request is shown in full before any Approve here can be pressed.
      const acts = grp ? <span className="hbacts" data-hbgroupok={grp.id}>{selection.buttons(api.pendingApprovals([grp, ...s.approvals.filter(card => card.group === grp.id)]))}
          <Btn sm plain data-hbgroupno={grp.id} onClick={ev => executeAction('ui.select', () => u.act(() => api.decideGroup(grp.id, 'deny')), ev)}>Reject all</Btn></span>
        // WhatsApp approvals paused: a state, not an event, so no OK; his one click records exactly the numbers shown.
        : r.notice.action === 'confirm-numbers' ? <span className="hbacts"><Btn p sm plain data-hbconfirmnumbers={r.approval} onClick={ev => executeAction('ui.select', () => u.act(() => api.confirmWhatsAppNumbers()), ev)}><Icon name="check" size={13} /> These numbers are mine</Btn></span>
        : r.notice.numbers ? null
        : <span className="hbacts">{r.notice.repair && fix !== 'done' ? <Btn p sm plain disabled={!!fix} data-hbnoticerepair={r.approval} onClick={ev => executeAction('ui.select', () => repairNotice(r), ev)}><Icon name="refresh" size={13} /> {fix ? 'Repairing…' : 'Repair'}</Btn> : null}
          {r.notice.action === 'reinstall' ? <Btn p sm plain data-hbnoticereinstall={r.approval} onClick={ev => executeAction('ui.select', () => u.act(() => api.reinstallArchHub()), ev)}><Icon name="refresh" size={13} /> Reinstall ArchHub</Btn> : null}
          {fix === 'done' ? null : <Btn sm plain disabled={!!fix} data-hbnoticeseen={r.approval} onClick={ev => executeAction('ui.select', () => u.act(() => api.seenGroupNotice(r.approval)), ev)}>OK</Btn>}</span>;
      const numbers = !grp && r.notice.numbers?.length ? <div role="list" aria-label="Linked numbers">{r.notice.numbers.map((n, i) => <div key={i} className="hbr3" role="listitem" dir="ltr" data-hbnumber="">{n}</div>)}</div> : null;
      const detail = !grp && r.notice.detail && fix !== 'done' ? <details className="ah-disclosure hbr3" data-hbnoticedetail={r.approval}><summary>Advanced</summary><span dir="auto" style={{overflowWrap: 'anywhere'}}>{r.notice.detail}</span></details> : null;
      const items = grp ? grp.members.filter(m => m.status === 'pending').map(m => {
        const card = {...m,who:grp.who,...s.approvals.find(c => c.id === m.id)};
        return <div key={m.id} className="hbr4" role="listitem" data-hbgroupitem={m.id}>{selection.tick(card)}<window.UI.ApprovalDescription card={card} group="hb" member={m} /><span className="fill" />
          <span className="hbacts"><Btn p sm plain disabled={!!m.missing || !grp.members.every(o => o.status !== 'pending' || o.text || o.missing)} data-hbok={m.id} onClick={ev => executeAction('ui.select', () => approve(m.id), ev)}>Approve</Btn><Btn sm plain data-hbno={m.id} onClick={ev => executeAction('ui.select', () => reject(m.id), ev)}>Reject</Btn></span></div>; }) : null;
      return <div key={r.id} className={'hbrow s-' + (rows.needs(r) ? 'need' : 'plan') + (kid ? ' kid' : '') + (show.includes('Agent') ? '' : ' noav')} data-hbrow={r.id} data-hbgroup={grp ? grp.id : undefined} data-home-state={rows.sectionOf(r)} role="treeitem" aria-level={kid ? 2 : 1} tabIndex={0}>
        {show.includes('Agent') ? <window.UI.Av id={who} size={kid ? 22 : 26} /> : null}
        <div className="hbrx"><div className="hbr1"><b className="hbname" dir="auto">{fix === 'done' ? who + ' safety check repaired' : titleOf(r)}</b></div>
          <div className="hbr2">{sub}</div>{numbers}{detail}
          <div role="list" aria-label="Requests in this group">{items}</div><div className="hbr4">{acts}</div></div></div>; };
    const Peek = ({r}) => { const ms = taskMessages(r), m = [...ms].reverse().find(x => x.who !== 'You') || ms[ms.length - 1];
      return <div className="hbpeek">{preview && preview.nodes?.length ? Mini({g: preview, r}) : null}
        {m ? <div className="hbm"><window.UI.Av id={m.who || 'Agent'} size={26} /><div><div className="hbm1"><b>{m.who || 'Agent'}</b><span className="fill" /><em>{ms.length} message{ms.length === 1 ? '' : 's'} in its thread</em></div><p dir="auto">{describe(m.text)}</p></div></div> : <p className="hbr3">No messages yet.</p>}
        <div className="hbacts"><Btn p sm plain data-hbcanvas={r.id} onClick={ev => executeAction('ui.select', () => open(r), ev)}><Icon name="canvas" size={13} /> Open canvas</Btn><Btn sm plain data-hbmsg={r.id} onClick={ev => executeAction('ui.select', () => document.querySelector('.hb-composer textarea')?.focus(), ev)}><Icon name="workshop" size={13} /> Message its agents</Btn></div></div>; };
    // The small canvas: the session's real nodes at their real places, scaled to fit; wires are its real wires.
    const Mini = ({g, r}) => { const ns = (g.nodes || []).filter(n => !n.group && Number.isFinite(n.x) && Number.isFinite(n.y)).slice(0, 40); if (!ns.length) return null;
      const NW = 250, x0 = Math.min(...ns.map(n => n.x)), y0 = Math.min(...ns.map(n => n.y)), bw = Math.max(...ns.map(n => n.x)) - x0 + NW, bh = Math.max(...ns.map(n => n.y)) - y0 + 96;
      const kx = Math.max(.4, Math.min(560 / bw, .62)), ky = Math.min(kx, 104 / Math.max(1, bh - 96)), w = NW * kx, h = 50, pos = {};
      ns.forEach(n => { pos[n.id] = {x: 12 + (n.x - x0) * kx, y: 12 + (n.y - y0) * ky}; });
      const H = Math.round(Math.max(...ns.map(n => pos[n.id].y)) + h + 12), IW = Math.round(Math.max(...ns.map(n => pos[n.id].x)) + w + 12);
      const wires = (g.wires || []).filter(x => pos[x.from] && pos[x.to]).map(x => { const a = pos[x.from], c = pos[x.to], ax = a.x + w, ay = a.y + h / 2, bx = c.x, by = c.y + h / 2, d = Math.max(18, (bx - ax) / 2); return <path key={x.id} d={`M${ax} ${ay} C${ax + d} ${ay} ${bx - d} ${by} ${bx} ${by}`} />; });
      return <div className="hbmini" title="Double-click to open the canvas" onDoubleClick={() => open(r)}><div className="hbmin" style={{width: IW, height: H}}><svg width={IW} height={H} aria-hidden="true">{wires}</svg>
        {ns.map(n => <button type="button" key={n.id} className={'hbnode k-' + (n.status || n.state || 'pending')} style={{left: pos[n.id].x, top: pos[n.id].y, width: w}} title={n.title} onClick={ev => executeAction('ui.select', () => { u.openTaskFile(r.id); window.UI.centreWhenShown = {nodeId: n.id, task: r.id}; u.setSelectedNodeId(n.id); }, ev)}><span className="hbni"><Icon name={n.icon || 'canvas'} size={12} /></span><span className="hbnt">{n.title || n.id}</span></button>)}</div></div>; };
    const ArchivedWorkflows = () => {
      const archived = rows.sessionRows.filter(r => r.fileOnly && r.state === 'archived');
      return archived.length ? <details className="ah-disclosure hbarchived"><summary>Archived workflows ({archived.length})</summary>{archived.map(r => <div className="hbr3" key={r.id}><span>{titleOf(r)}</span><Btn sm plain aria-label={'Restore ' + titleOf(r)} onClick={ev => executeAction('ui.select', () => restoreWorkflow(r.sessionPath), ev)}>Restore</Btn></div>)}</details> : null;
    };
    const Sessions = ({b}) => { if (!all.length) return <>{Zero()}<ArchivedWorkflows /></>;
      const pr = pv(b, 'project'), stF = HB_SK[pv(b, 'state')], ag = pv(b, 'agent'), grp = pv(b, 'group'), so = pv(b, 'sort'), nest = pv(b, 'subs') === 'Nested';
      const match = r => (pr === 'All' || projOf(r) === pr) && (ag === 'All' || agentOf(r) === ag) && (!stF || stateOf(r) === stF);
      const kids = r => nest ? kidsOf(r).filter(match) : [], roll = r => Math.min(HB_O[stateOf(r)], ...kids(r).map(k => HB_O[stateOf(k)] <= 1 ? HB_O[stateOf(k)] : 9));
      const cmp = (a, c) => so === 'Name' ? titleOf(a).localeCompare(titleOf(c)) : so === 'Recent' ? whenOf(c).localeCompare(whenOf(a)) : roll(a) - roll(c) || whenOf(c).localeCompare(whenOf(a));
      const top = all.filter(r => !r.parent || !byId.has(r.parent)).filter(r => match(r) || kids(r).length).sort(cmp);
      if (!top.length) return <div className="hbempty sm"><Icon name="search" size={18} /><b>Nothing matches</b><p>No session fits this block's filters.</p><Btn sm plain onClick={ev => executeAction('ui.select', () => edit(n => { const x = n.blocks.find(y => y.id === b.id); ['project', 'state', 'agent'].forEach(k => delete x.p[k]); }), ev)}>Clear filters</Btn></div>;
      const item = r => <React.Fragment key={r.id}>{Row({r, b})}{kids(r).length ? <div className="hbkids" role="group">{kids(r).sort(cmp).map(k => Row({r: k, b, kid: true}))}</div> : null}</React.Fragment>;
      const groups = grp === 'None' ? [[null, '', null, null, top]] : grp === 'Project' ? projects.map(p => [p, p, null, 'folder', top.filter(r => projOf(r) === p)]) : grp === 'Agent' ? agents.map(a => [a, a, null, 'user', top.filter(r => agentOf(r) === a)])
        : HB_ST.map(([k, l, c, ic]) => [k, l, c, ic, top.filter(r => ['need', 'run', 'plan', 'done'][roll(r)] === k)]);
      return <><div role="tree" aria-label={pv(b, 'title')}>{groups.map(([k, l, c, ic, rs]) => k === null ? rs.map(item) : rs.length || (k === 'need' && !stF) ? <section className="hbgrp" key={k} data-hbgrp={k}><h3 className="hbgh" style={c ? {'--k': 'var(--color-' + c + ')'} : undefined}><Icon name={ic} size={13} /><span>{l}</span><em>{k === 'need' ? rows.needsYou : rs.length}</em></h3>{rs.length ? rs.map(item) : <p className="hbnone"><Icon name="check" size={13} /> Nothing waits for you.</p>}</section> : null)}</div><ArchivedWorkflows /></>; };
    const Zero = () => <div className="hbzero"><span className="hbzi"><Icon name="canvas" size={26} /></span><h2>What do you need?</h2><p>Say it in the box below. ArchHub starts a session with its own canvas and thread, and lists it here.</p></div>;
    // --- the side blocks ---
    const Projects = ({b}) => { if (!registeredProjects.length) return <div className="hbempty sm"><Icon name="folder" size={20} /><b>No projects yet</b><p>Create a project or register an existing folder.</p><Btn sm plain onClick={ev => executeAction('ui.select', () => u.show('Workspaces', {newProject:true}), ev)}>New project</Btn></div>;
      const show = pv(b, 'show'), need = p => all.filter(r => projOf(r) === p && stateOf(r) === 'need').length;
      return registeredProjects.slice().sort((a, c) => pv(b, 'sort') === 'Name' ? a.localeCompare(c) : need(c) - need(a)).map(p => { const ts = all.filter(r => projOf(r) === p), cnt = k => ts.filter(r => stateOf(r) === k).length, team = [...new Set(ts.map(agentOf).filter(Boolean))], on = !!sessBlock && pv(sessBlock, 'project') === p;
        const scope = () => sessBlock ? setP(sessBlock, 'project', on ? undefined : p) : u.setToast('Add a Sessions block to filter by project.');
        const ws = projectWorkspaces.find(w => rows.projectLabel(w.id, w.label || w.name) === p), wid = ws && (ws.root_id || ws.id);
        const upFront = (s.approvedProjects || []).find(x => x.id === wid)?.approved;
        const approveUpFront = () => u.act(() => api.setProjectApproved(wid, !upFront));
        return <article className={'hbpj' + (on ? ' on' : '')} key={p} data-hbproj={p} onContextMenu={ev => ctx(ev, [[on ? 'Show every project in Sessions' : 'Show only ' + p + ' in Sessions', scope], ['Open its canvases', () => ts[0] && open(ts[0])], ...(wid ? [[upFront ? 'Stop approving ' + p + ' up front' : 'Approve everything in ' + p + ' up front', approveUpFront]] : []), ['Project settings', () => u.go('settings/Projects')]])}>
          <div className="hbpjh"><span className="hbpji"><Icon name="folder" size={14} /></span><span className="hbpjt"><button type="button" className="hbpjn" aria-pressed={on} onClick={ev => executeAction('ui.select', scope, ev)}>{p}</button>{show.includes('Canvases') ? <span className="hbpjf"><span className="hbfile">{ts.length} canvas{ts.length === 1 ? '' : 'es'}</span></span> : null}</span>
            {show.includes('Team') ? <span className="hbavs"><window.UI.Av id={s.profile?.name || 'You'} size={22} />{team.map(x => <window.UI.Av key={x} id={x} size={22} />)}</span> : null}<Btn sm plain disabled={!wid || ws?.removable === false} aria-label={'Delete ' + p} title={ws?.removable === false ? 'This registered workspace is protected' : 'Remove project from ArchHub; keep its files'} onClick={ev => executeAction('ui.select', () => u.act(async () => { await api.removeWorkspace(wid); u.setToast({text:p + ' removed from ArchHub.', label:'Undo', action:() => u.act(() => api.addWorkspace({folder:ws.folder,privacy:ws.privacy,profile:ws.profile}))}); }), ev)}>Delete</Btn></div>
          {show.includes('Counts') ? <div className="hbpjb">{[['plan', 'Planned', 'ink-soft'], ['run', 'Running', 'accent'], ['need', 'Needs you', 'warn'], ['done', 'Done', 'ok']].map(([k, l, c]) => <button type="button" key={k} className={'hbpc' + (cnt(k) ? '' : ' z')} style={{'--k': 'var(--color-' + c + ')'}} title={'Show ' + l.toLowerCase() + ' in ' + p}
            onClick={ev => executeAction('ui.select', () => sessBlock && edit(n => { const x = n.blocks.find(y => y.id === sessBlock.id); x.p.project = p; x.p.state = l; }), ev)}><b>{cnt(k)}</b><span>{l}</span></button>)}</div> : null}</article>; }); };
    const Brain = ({b}) => { const n = +pv(b, 'rows'), mem = window.UI.officeRules ? window.UI.officeRules(s) : [];
      return <>{proposals.slice(0, 1).map(x => <div className="hbask" key={x.id}><div className="hbask1"><window.UI.Av id={x.who || 'BABOOM'} size={22} /><span><b>{x.who || 'BABOOM'}</b> proposes a rule</span><span className="fill" /><span className="hbacts">
        <Btn p sm plain onClick={ev => executeAction('ui.select', () => u.act(async () => { await api.remember(x.text || x.title); return api.dismissSuggestion(x.id); }), ev)}><Icon name="check" size={13} /> Add</Btn><Btn sm plain onClick={ev => executeAction('ui.select', () => u.act(() => api.dismissSuggestion(x.id)), ev)}>Reject</Btn></span></div><p className="hbdiff" dir="auto">{x.text || x.title}</p></div>)}
        <div className="hbl">{mem.slice(0, n).map(r => <button type="button" className="hbli" key={r.code} onClick={ev => executeAction('ui.select', () => u.go('docs'), ev)} onContextMenu={ev => ctx(ev, [['Read the rule', () => u.go('docs')], ['Open the Brain', () => u.go('settings/Brain')]])}><span className="hbtile"><Icon name="shield" size={13} /></span><span className="hblx"><b dir="auto">{String(r.summary || r.title).split(':')[0]}</b><em>{r.code}{String(r.summary).includes(':') ? ': ' + String(r.summary).split(':').slice(1).join(':').trim() : ''}</em></span></button>)}</div>
        {mem.length ? <button type="button" className="hbmore" onClick={ev => executeAction('ui.select', () => u.go('settings/Brain'), ev)}>All {mem.length} office rules <Icon name="arrow" size={11} /></button> : <div className="hbempty sm"><b>No office rules yet</b><p>Set the office standard folder in Settings, Projects.</p></div>}</>; };
    const Community = ({b}) => { const sc = pv(b, 'scope'), cs = (window.UI.communityWorkflows ? window.UI.communityWorkflows(s) : []).filter(c => sc === 'All' || c.scope === sc).sort((a, c) => !!c.update - !!a.update || (c.uses || 0) - (a.uses || 0)).slice(0, +pv(b, 'rows'));
      return <><div className="hbl">{cs.map(c => <div className="hbli" key={c.id} data-hbcomm={c.id} onClick={ev => { if (!ev.target.closest('button')) executeAction('ui.select', () => setCommItem(c), ev); }} onContextMenu={ev => ctx(ev, [['Preview', () => setCommItem(c)], ['Open Community', () => u.go('canvas')]])}><span className="hbtile"><Icon name={c.update ? 'update' : 'canvas'} size={13} /></span><span className="hblx"><b>{c.name}</b><em>{c.by}{c.update ? ' · new version' : c.uses != null ? ' · ' + c.uses + ' installs' : ''}</em></span><Btn sm plain onClick={ev => executeAction('ui.select', () => setCommItem(c), ev)}>{c.update ? 'Update' : 'Preview'}</Btn></div>)}</div>
        {commRead.state === 'loaded' && !cs.length ? <div className="hbempty sm"><b>Nothing shared with you yet</b><p>Workflows from your office and the people you follow appear here.</p></div> : null}<button type="button" className="hbmore" onClick={ev => executeAction('ui.select', () => { window.UI.openLibraryCommunity = true; window.dispatchEvent(new Event('archhub:library-community')); return u.go('canvas'); }, ev)}>Browse Community <Icon name="arrow" size={11} /></button></>; };
    const news = () => { const up = s.update || {}, ready = !!up.available, word = updateWord(up);
      // The sentence comes from the one release status owner (quiet_update.release_status).
      return [['update', word === 'Up to date' ? 'ArchHub is up to date' : word, ready ? (up.next || up.detail || 'Installs when no agent runs') : (up.release?.line || (up.installed ? 'Build ' + up.installed : up.detail || '')), ready ? 'Install' : '', () => u.act(() => api.installUpdate())],
        ...(s.docs?.whatsNew || []).map(x => ['docs', x.title || x, x.summary || '', 'Open', () => u.go('docs')])]; };
    const News = ({b}) => <div className="hbl">{news().slice(0, +pv(b, 'rows')).map(([ic, l, t, bt, fn], i) => <div className="hbli" key={i}><span className="hbtile"><Icon name={ic} size={13} /></span><span className="hblx"><b>{l}</b><em>{t}</em></span>{bt ? <Btn sm plain onClick={ev => executeAction('ui.select', fn, ev)}>{bt}</Btn> : null}</div>)}</div>;
    const Account = ({b}) => { const show = pv(b, 'show'), pr = s.profile || {}, ags = [...new Set((s.providers || []).filter(x => x.enabled !== false && x.installed !== false).map(x => x.name))];
      return <><div className="hbacc"><window.UI.UserAvatar size={32} /><span className="hblx"><b>{pr.name || 'You'}</b><em>{pr.email || (pr.signedIn ? 'Signed in' : 'Not signed in')}</em></span>{show.includes('Plan') && (s.billing?.plan || pr.plan) ? <span className="hbplan">{s.billing?.plan || pr.plan}</span> : null}</div>
        {show.includes('Agents') ? <div className="hbkv"><span>Agents on this PC</span><b>{ags.join(', ') || 'None found'}</b></div> : null}{show.includes('Devices') ? <div className="hbkv"><span>Signed in on</span><b>{(s.devices || []).map(d => d.name || d).join(', ') || 'This PC'}</b></div> : null}
        <div className="hbacts pad"><Btn sm plain onClick={ev => executeAction('ui.select', () => u.go('settings/You'), ev)}>Profile</Btn><Btn sm plain onClick={ev => executeAction('ui.select', () => u.go('settings/Connections'), ev)}>Connections</Btn></div></>; };
    const BODY = {sessions: Sessions, projects: Projects, brain: Brain, community: Community, news: News, account: Account};
    const count = {sessions: b => { const n = rows.needsYou; return n ? n + ' need you' : ''; },
      projects: () => registeredProjects.length || '', brain: () => { const n = window.UI.officeRules ? window.UI.officeRules(s).length : 0; return n ? n + ' rules' : ''; }, community: () => '', news: () => s.update?.available ? '1 ready' : '', account: () => ''};
    // --- block chrome, parameters and menus ---
    const addMenu = () => Object.keys(HB_T).map(k => ['Add ' + HB_T[k][0], () => { const id = 'b' + Date.now(); edit(n => n.blocks.push({id, type: k, w: k === 'sessions' ? 2 : 1, h: 2, p: {}})); setCfg(id); }]);
    const move = (id, d, before) => edit(n => { const i = n.blocks.findIndex(x => x.id === id), [x] = n.blocks.splice(i, 1); if (before) n.blocks.splice(n.blocks.findIndex(y => y.id === before), 0, x); else n.blocks.splice(Math.max(0, Math.min(n.blocks.length, i + d)), 0, x); });
    const blockMenu = b => { const i = board.blocks.findIndex(x => x.id === b.id), t = pv(b, 'title'), size = (k, d) => edit(n => { n.blocks[i][k] += d; });
      return [['Parameters', () => setCfg(b.id)], ...(b.type === 'sessions' ? [['Group by state', () => setP(b, 'group', 'State')], ['Group by project', () => setP(b, 'group', 'Project')], [pv(b, 'density') === 'Compact' ? 'Comfortable rows' : 'Compact rows', () => setP(b, 'density', pv(b, 'density') === 'Compact' ? 'Comfortable' : 'Compact')]] : []), ['-'],
        ...(b.w < 4 ? [['Wider', () => size('w', 1)]] : []), ...(b.w > 1 ? [['Narrower', () => size('w', -1)]] : []), ...(b.h < 4 ? [['Taller', () => size('h', 1)]] : []), ...(b.h > 1 ? [['Shorter', () => size('h', -1)]] : []),
        ...(i > 0 ? [['Move earlier', () => move(b.id, -1, '')]] : []), ...(i < board.blocks.length - 1 ? [['Move later', () => move(b.id, 1, '')]] : []), ['-'],
        ['Duplicate', () => edit(n => { const c = JSON.parse(JSON.stringify(b)); c.id = 'b' + Date.now(); c.p.title = t + ' (copy)'; n.blocks.splice(i + 1, 0, c); })],
        ['Remove block', () => { const was = board; edit(n => n.blocks.splice(i, 1)); u.setToast({text: t + ' removed from Home.', label: 'Undo', action: () => save(was)}); }], ['-'], ...addMenu()]; };
    const Cfg = ({b}) => <div className="hbcfg" role="group" aria-label={pv(b, 'title') + ' parameters'}>{P[b.type].map(([k, l, o, , m]) => { const v = pv(b, k);
      return <div className="hbcr" key={k}><span className="hbcrl">{l}</span>{o === 'text' ? <input className="hbfield" aria-label={l} defaultValue={v} onBlur={ev => { const x = ev.target.value.trim(); if (x !== v) setP(b, k, x || HB_T[b.type][0]); }} onKeyDown={ev => { if (ev.key === 'Enter') ev.target.blur(); }} />
        : m === 'multi' ? <span className="hbsw">{o.map(x => <button type="button" key={x} className={v.includes(x) ? 'on' : ''} aria-pressed={v.includes(x)} onClick={ev => executeAction('ui.select', () => setP(b, k, v.includes(x) ? v.filter(y => y !== x) : [...v, x]), ev)}>{x}</button>)}</span>
        : o.length <= 4 ? <span className="hbseg">{o.map(x => <button type="button" key={x} className={v === x ? 'on' : ''} aria-pressed={v === x} onClick={ev => executeAction('ui.select', () => setP(b, k, x), ev)}>{x}</button>)}</span>
        : <select className="hbfield" aria-label={l} value={v} onChange={ev => setP(b, k, ev.target.value)}>{o.map(x => <option key={x}>{x}</option>)}</select>}</div>; })}
      {[['w', 'Width', 'columns'], ['h', 'Height', 'rows']].map(([k, l, x]) => <div className="hbcr" key={k}><span className="hbcrl">{l}</span><span className="hbseg" aria-label={l}>{[1, 2, 3, 4].map(n => <button type="button" key={n} className={b[k] === n ? 'on' : ''} aria-pressed={b[k] === n} onClick={ev => executeAction('ui.select', () => edit(nn => { nn.blocks.find(y => y.id === b.id)[k] = n; }), ev)}>{n}</button>)}</span><span className="hbcrx">{x}</span></div>)}
      <div className="hbcr end"><Btn sm plain onClick={ev => executeAction('ui.select', () => edit(n => { n.blocks.find(y => y.id === b.id).p = {}; }), ev)}>Reset block</Btn><Btn p sm plain onClick={ev => executeAction('ui.select', () => setCfg(''), ev)}>Done</Btn></div></div>;
    const resize = (ev, b) => { ev.preventDefault(); const sec = ev.currentTarget.closest('[data-hbb]'), g = gridRef.current.getBoundingClientRect(), cw = (g.width - 36) / 4 + 12, rh = rowH + 12, x0 = ev.clientX, y0 = ev.clientY, w0 = b.w, h0 = b.h; let w = w0, h = h0;
      ev.currentTarget.setPointerCapture(ev.pointerId); sec.classList.add('sizing');
      ev.currentTarget.onpointermove = m => { w = Math.max(1, Math.min(4, w0 + Math.round((m.clientX - x0) / cw))); h = Math.max(1, Math.min(4, h0 + Math.round((m.clientY - y0) / rh))); sec.style.gridColumn = 'span ' + w; sec.style.gridRow = 'span ' + h; };
      ev.currentTarget.onpointerup = e2 => { e2.currentTarget.onpointermove = e2.currentTarget.onpointerup = null; sec.classList.remove('sizing'); edit(n => { const x = n.blocks.find(y => y.id === b.id); x.w = w; x.h = h; }); }; };
    const Block = ({b}) => { const B = BODY[b.type], c = count[b.type](b), t = pv(b, 'title'), chips = b.type !== 'sessions' ? [] : ['project', 'state', 'agent'].filter(k => pv(b, k) !== 'All');
      return <section key={b.id} className={'hbb hbb-' + b.type + (pv(b, 'density') === 'Compact' ? ' compact' : '')} data-hbb={b.id} style={{gridColumn: 'span ' + Math.min(4, b.w), gridRow: 'span ' + b.h}} aria-label={t}
        onContextMenu={ev => { if (!ev.defaultPrevented && !ev.target.closest('.hbcfg')) ctx(ev, blockMenu(b)); }}
        onDragOver={cust ? ev => { ev.preventDefault(); ev.currentTarget.classList.add('dropto'); } : undefined} onDragLeave={ev => ev.currentTarget.classList.remove('dropto')}
        onDrop={cust ? ev => { ev.preventDefault(); ev.currentTarget.classList.remove('dropto'); const id = ev.dataTransfer.getData('text/plain'); if (id && id !== b.id) move(id, 0, b.id); } : undefined}>
        <header className="hbph" draggable={cust} onDragStart={ev => ev.dataTransfer.setData('text/plain', b.id)} title={cust ? 'Drag to move this block' : undefined}>{cust ? <span className="hbgrip" aria-hidden="true"><Icon name="arrange" size={13} /></span> : <Icon name={HB_T[b.type][1]} size={14} />}<b>{t}</b>{c ? <em>{c}</em> : null}{b.type==='sessions'&&<span className="hbacts">{selection.buttons(undefined,{"data-home-approve-all":""})}</span>}
          {chips.map(k => <button type="button" key={k} className="hbfchip" title="Clear this filter" onClick={ev => executeAction('ui.select', () => { ev.stopPropagation(); setP(b, k, undefined); }, ev)}>{pv(b, k)} <Icon name="close" size={11} /></button>)}<span className="fill" />
          <button type="button" className={'hbib' + (cfg === b.id ? ' on' : '')} aria-label={t + ' parameters'} aria-expanded={cfg === b.id} title="Parameters" onClick={ev => executeAction('ui.select', () => { ev.stopPropagation(); setCfg(cfg === b.id ? '' : b.id); }, ev)}><Icon name="settings" size={13} /></button>
          <button type="button" className="hbib" aria-label={t + ' options'} title="Options" onClick={ev => executeAction('ui.select', () => { ev.stopPropagation(); const r = ev.currentTarget.getBoundingClientRect(); setMenu({x: r.right - 200, y: r.bottom + 4, items: blockMenu(b)}); }, ev)}><Icon name="more" size={14} /></button></header>
        {cfg === b.id ? Cfg({b}) : null}<div className="hbpb">{B ? B({b}) : null}</div><span className="hbrz" title="Drag to resize" onPointerDown={ev => resize(ev, b)} /></section>; };
    // The status line counts what the header counts (homeRows): one number in both places.
    const hr = new Date().getHours(), pl = (k, w) => k + ' ' + w + (k === 1 ? '' : 's'), need = all.filter(rows.needs), nHeld = need.filter(r => rows.heldOf(r)).length, nFail = need.filter(r => !rows.heldOf(r) && failedOf(r)).length, nRev = rows.needsYou - nHeld - nFail, run = rows.running;
    const sum = !all.length ? 'Nothing is open yet. Start your first session below.' : (rows.needsYou ? rows.needsYou + ' need you' + (why => why ? ' (' + why + ')' : '')([nHeld && pl(nHeld, 'approval'), nFail && pl(nFail, 'failed step'), nRev > 0 && nRev + ' to review'].filter(Boolean).join(', ')) : 'Nothing needs you') + ', ' + run + ' running, ' + pl(registeredProjects.length, 'project') + '.';
    const selTask = sel && !String(sel).startsWith('approval:') ? (s.tasks || []).find(t => t.id === sel) : null;
    React.useEffect(() => { const esc = ev => { if (ev.key !== 'Escape' || menu || document.querySelector('[role="dialog"]')) return; if (cfg) setCfg(''); else if (sel) setSel(''); else if (cust) setCust(false); };
      window.addEventListener('keydown', esc); return () => window.removeEventListener('keydown', esc); }, [cfg, sel, cust, menu]);
    return <div className="dx-home-root" data-screen="home" data-home-page="" data-home-board="">
      <div className="dx-home"><div className="dx-workspace home-docked" data-dx="workspace">
      {/* Design (archhub-directions): no bar under the header on Home; the header carries the counts, and its count filters Sessions. */}
      {/* Founder 2026-12-05 "No panels on Home": Home is the blocks only, full width; the docks live on the Canvas. */}
      <div className="hb-stage">
      <div className={'hb' + (cust ? ' cust' : '')} onContextMenu={ev => { if (!ev.defaultPrevented && !ev.target.closest('[data-hbb]')) ctx(ev, [['New session', () => { setSel(''); document.querySelector('.hb-composer textarea')?.focus(); }], ...addMenu(), ['-'], [cust ? 'Finish customising' : 'Customise Home', () => setCust(!cust)], ['Reset Home', () => save(HB_DEF())]]); }}>
        {layoutRead.state === 'waiting' && <p className="hbstate" role="status">Reading Home…</p>}
        {layoutRead.state === 'error' && <p className="hbstate" role="alert">{layoutRead.error} <button type="button" onClick={ev => executeAction('ui.select', readHome, ev)}>Retry</button></p>}
        {listRead.state === 'error' && <p className="hbstate" role="alert">{listRead.error} <button type="button" onClick={ev => executeAction('ui.select', readHome, ev)}>Retry</button></p>}
        {commRead.state === 'error' && <p className="hbstate" role="alert">{commRead.error} <button type="button" onClick={ev => executeAction('ui.select', readHome, ev)}>Retry</button></p>}
        {layoutRead.state === 'empty' && <span data-home-unread="" hidden />}
        {layoutRead.state === 'loaded' && <span data-home-ready="" hidden />}
        <div className="hbtop"><div className="hbhi"><h1>Good {hr < 12 ? 'morning' : hr < 18 ? 'afternoon' : 'evening'}, {String(s.profile?.name || 'there').split(' ')[0]}</h1><p data-home-status="">{sum}</p>{s.approvalNotice ? <p role="status" data-design="approval.closed">{s.approvalNotice}</p> : null}</div><span className="fill" />
          <Btn sm plain p={cust} id="hbcust" aria-pressed={cust} onClick={ev => executeAction('ui.select', () => setCust(!cust), ev)}><Icon name="arrange" size={13} /> {cust ? 'Done' : 'Customise'}</Btn></div>
        {cust ? <div className="hbcbar" role="toolbar" aria-label="Customise Home"><b>Customising Home</b><span className="hbcl">Drag a title to move a block, its corner to resize it.</span><span className="fill" />
          <Btn sm plain onClick={ev => executeAction('ui.select', () => { const r = ev.currentTarget.getBoundingClientRect(); setMenu({x: r.left, y: r.bottom + 4, items: addMenu()}); }, ev)}><Icon name="plus" size={13} /> Add block</Btn><Btn sm plain onClick={ev => executeAction('ui.select', () => { const was = board; save(HB_DEF()); setCfg(''); u.setToast({text: 'Home is back as it was first.', label: 'Undo', action: () => save(was)}); }, ev)}>Reset Home</Btn></div> : null}
        <div className="hbgrid" ref={gridRef} style={{gridAutoRows: rowH + 'px'}}>{board.blocks.length ? board.blocks.map(b => Block({b})) : <div className="hbempty"><Icon name="arrange" size={22} /><b>Home has no blocks</b><p>Add the blocks you want to see here.</p><Btn sm plain onClick={ev => executeAction('ui.select', () => { const r = ev.currentTarget.getBoundingClientRect(); setMenu({x: r.left, y: r.bottom + 4, items: addMenu()}); }, ev)}>Add block</Btn></div>}</div>
      </div>
      {/* The composer floats over the board; the selected session is its recipient, none selected starts a new session. */}
      <div className="global-composer hb-composer"><window.UI.Composer compact homeSession={selTask || undefined} key={selTask?.id || ''} {...(selTask ? {} : {placeholder: 'Start a new session: say what you need'})} /></div>
      </div></div></div>
      {commItem && window.UI.CommunityPreview ? <window.UI.CommunityPreview item={commItem} onClose={() => setCommItem(null)} /> : null}
      {menu ? <div className="hbmenu-scrim" onClick={ev => executeAction('ui.select', () => setMenu(null), ev)} onContextMenu={ev => { ev.preventDefault(); setMenu(null); }}><div className="hbmenu" role="menu" aria-label="Block options" style={{left: Math.min(menu.x, window.innerWidth - 230), top: Math.min(menu.y, window.innerHeight - 40 - menu.items.length * 30)}} onClick={ev => executeAction('ui.select', () => ev.stopPropagation(), ev)}>
        {menu.items.map(([l, fn], i) => l === '-' ? <hr key={i} /> : <button type="button" role="menuitem" key={i} onClick={ev => { setMenu(null); executeAction('ui.select', fn, ev); }}>{l}</button>)}</div></div> : null}
    </div>;
  }
  window.UI.Home = Home;
  window.UI.HomeBoard = HomeBoard;
  window.UI.homeBoardOf = boardOf;
  window.UI.homeShown = () => homeShown;  // the session Home shows selected now (its own optimistic list), '' if none
  async function continueHomeWork(card, tasks, open, turnFor, send, show, refresh) {
    // Cards sharing a file still identify different work. Only the selected task may receive this turn.
    const row = tasks.find(item => card.task && item.id === card.task);
    if (!row?.sessionPath) throw Error('The selected task is unavailable. Refresh Home and choose it again.');
    if (!await open(row.id, 'thread')) return;
    const turn = turnFor(row);
    const reply = await send(turn, undefined, row.id);
    show((reply.provider || turn.agent) + ' · ' + (reply.answer || 'No result was returned.'));
    // A settled turn has already been sent. Refresh failure must never turn it into a retry.
    // The receipt remains visible in this thread; the failed refresh is logged, never retried as a send.
    try { await refresh(); } catch (error) { console.warn('Home refresh after Continue failed:', error.message); }
    return reply;
  }
  window.UI.continueHomeWork = continueHomeWork;
  window.UI.homeRows = homeRows;
  // One word per update state (the update owner's s.update.state): the header, About and Home's New features say the same.
  // "Up to date" only when the updater checked and found nothing newer, and the release status owner
  // (quiet_update.release_status) does not report a newer published release than the installed build.
  const updateWord = up => { const st = up?.state, rel = up?.release, newer = rel && rel.upToDate === false && rel.latest;
    return st === 'ready' ? 'Update ready' : st === 'failed' ? 'Update failed' : st === 'checking' ? 'Checking for updates' : st === 'restarting' ? 'Restarting to update' : st === 'idle' ? (newer ? 'Release ' + rel.latest + ' is out' : 'Up to date') : 'Update status unavailable'; };
  window.UI.updateWord = updateWord;
  window.UI.Sheet = Sheet;
  window.UI.SessionInspector = SessionInspector;
  window.UI.homeListSame = sameList;
  window.UI.homeCommitList = commitList;
  window.UI.homeDescribe = describe;
  window.UI.homeStepOf = stepOf;
  window.UI.homeDestination = homeDestination;
  window.UI.isHomeRegistration = registration;
  window.UI.homeSessionToResume = homeSessionToResume;
  window.UI.homeTaskMessages = taskMessages;
  window.UI.homeMiddle = middle;
})();
