(() => {
  const WIRE_DEPENDENCIES_JSX_ACTIONS = {
  "settings.dependencies.choose-folder": "chooseFolder",
  "settings.dependencies.DependenciesAction1": "DependenciesAction1",
  "settings.dependencies.DependenciesAction3": "DependenciesAction3",
  "settings.dependencies.DependenciesAction4": "DependenciesAction4",
  "settings.dependencies.DependenciesAction5": "DependenciesAction5",
  "settings.dependencies.DependenciesAction6": "DependenciesAction6",
  "settings.dependencies.DependenciesAction8": "DependenciesAction8",
  "settings.dependencies.DependenciesAction9": "DependenciesAction9",
  "settings.dependencies.DependenciesAction10": "DependenciesAction10",
  "settings.dependencies.DependenciesRetry": "DependenciesRetry",
  "settings.dependencies.DependenciesOpen": "DependenciesOpen",
  "settings.dependencies.DependenciesDone": "DependenciesDone",
  "settings.dependencies.DependenciesHold": "DependenciesHold",
  "settings.dependencies.StartWithout": "StartWithout",
  "settings.dependencies.CancelWait": "CancelWait"
};
  const {
      A,
      D,
      api,
      useData,
      useApp,
      Btn,
      Chip,

    } = window.UI,
    Icon = window.AHIcon;
  // Settings › This PC › Dependencies (founder 2026-11-26: all settings in one place, never a page of its own).
  // Its owner is managed_dependencies: every program agents need, what ArchHub brings and how far it is (REQ-24b6532f07);
  // host programs and their connections are Connections'.
  // The list is read when the section opens: waiting, the refusal with Retry, or the real rows; never zeros unread.
  const MOVING = ['Next in line', 'Downloading', 'Setting up', 'Waiting'];
  const rereadPrograms = () => Promise.resolve().then(() => api.checkDependencies()).catch(() => null);  // the next look says it again
  // While something is on its way the rows are read again every program_wait_ms, one read at a time.
  function useProgramProgress(rows) {
    const moving = rows.some(t => MOVING.includes(t.state) || t.checking), pause = useData().runtimeParameters?.program_wait_ms;
    React.useEffect(() => {
      if (!moving || !(pause > 0)) return undefined;
      let timer, open = true;
      const again = () => { timer = setTimeout(() => rereadPrograms().then(() => { if (open) again(); }), pause); };
      again();
      return () => { open = false; clearTimeout(timer); };
    }, [moving, pause]);
  }
  function useProgramRows() {
    const rows = useData().dependencies || [];
    React.useEffect(() => { rereadPrograms(); }, []);
    useProgramProgress(rows);
    return rows;
  }
  function useDependencyLoad() {
    const s = useData(),
      [load, setLoad] = React.useState({status: (s.dependencies || []).length ? 'loaded' : 'waiting'}),
      [attempt, setAttempt] = React.useState(0);
    React.useEffect(() => {
      if (!attempt && (api.getSnapshot().dependencies || []).length) { rereadPrograms(); return undefined; }  // shown at once, then current
      let current = true;
      setLoad({status: 'waiting'});
      window.UI.budgetedRead('The list of programs', () => api.checkDependencies(), 90000).then(() => { if (current) setLoad({status: (api.getSnapshot().dependencies || []).length ? 'loaded' : 'empty'}); },
        error => { if (current) setLoad({status: 'error', message: error.message || String(error)}); });
      return () => { current = false; };
    }, [attempt]);
    useProgramProgress(s.dependencies || []);
    return [load, () => setAttempt(value => value + 1)];
  }
  // The set every agent needs, while it is on its way; he is never stopped by it, and it goes away when all are ready.
  function BaseProgramsLine({rows}) {
    const base = rows.filter(t => t.group === 'Tools your agents use'), ready = base.filter(t => ['Ready', 'Update ready'].includes(t.state)).length;
    if (!base.length || ready === base.length || !base.some(t => MOVING.includes(t.state))) return null;
    const said = text => base.some(t => t.state === 'Waiting' && (t.detail || '').includes(text));
    return <p role="status" className="muted" data-base-programs="">{said('internet') ? ready + ' of ' + base.length + ' ready. The rest continues when you are online.'
      : said('data limit') ? ready + ' of ' + base.length + ' ready. The rest waits because this connection has a data limit. Press Get now in Settings, This PC, Dependencies.'
      : 'Getting the tools your agents use: ' + ready + ' of ' + base.length + ' ready. You can start working.'}</p>;
  }
  // First run › Your programs: he picks an agent program and ArchHub gets it; none is fetched by itself.
  function AgentPrograms() {
    const s = useData(), u = useApp(), [load, retry] = useDependencyLoad(), all = s.dependencies || [], agents = all.filter(t => t.group === 'Agents');
    const {runAction, actionState, retryAction} = window.UI.useRegisteredActions(WIRE_DEPENDENCIES_JSX_ACTIONS, {DependenciesRetry: () => retry(),
      DependenciesHold: t => u.act(() => api.manageDependency(t.id, t.button.action))});
    return <section className="dependencies-section" aria-label="Agent programs" data-agent-programs="">
      <BaseProgramsLine rows={all} />
      {actionState.status === 'error' && <window.UI.RegisteredActionStatus state={actionState} retry={retryAction} />}
      {load.status === 'waiting' && <p role="status" className="muted">Looking for agent programs on this PC…</p>}
      {load.status === 'error' && <p role="alert">{load.message} <Btn sm onClick={event => runAction('settings.dependencies.DependenciesRetry', event)}>Retry</Btn></p>}
      <div className="dependency-rows" role="list">{agents.map(t => <div role="listitem" key={t.id} className="sheet-property-row dependency-row" data-program={t.id}>
        <span className="sheet-property-copy">{t.name}<small>{t.detail || (t.state === 'Ready' ? 'Ready. Sign in with your ' + t.maker + ' account when you first use it.' : t.state)}</small></span>
        <div className="sheet-property-control">{t.button && <Btn sm aria-label={t.button.label + ' ' + t.name} onClick={event => runAction('settings.dependencies.DependenciesHold', t, event)}>{t.button.label}</Btn>}</div></div>)}</div>
    </section>;
  }
  // An action he pressed that needs a program still on its way (managed_dependencies.need): what it waits for, and Cancel.
  function ProgramWait() {
    const u = useApp(), waits = useProgramRows().filter(t => (t.waitingFor || []).length);
    const {runAction, actionState, retryAction} = window.UI.useRegisteredActions(WIRE_DEPENDENCIES_JSX_ACTIONS, {
      StartWithout: t => u.act(() => api.manageDependency(t.id, 'Start without')),
      CancelWait: () => u.act(async () => { for (const t of waits) await api.manageDependency(t.id, 'Cancel'); })});
    if (!waits.length) return null;
    return <div role="status" className="flex app-toast" data-program-wait="" style={{position: 'fixed', right: 20, bottom: 20, zIndex: 199, maxWidth: 'min(520px, calc(100vw - 40px))',
      border: '1px solid ' + A.line, borderRadius: 10, background: 'var(--color-bg-panel, #15151a)', padding: '10px 16px', gap: 10}}>
      <span>{waits.map(t => { const action = t.waitingFor.join(', ');
        return <span key={t.id} style={{display: 'block'}}>{t.state === 'Waiting' ? action + ' needs ' + t.name + ', which is not on this PC yet. ' + t.detail
          : 'Getting ' + t.name + ' first' + (t.detail ? ' (' + t.detail.toLowerCase().replace(' mb', ' MB') + ')' : '') + '. ' + action + ' starts by itself after that.'}</span>; })}</span>
      {waits.filter(t => t.mayStartWithout).map(t => <Btn sm key={t.id} title={'The agent starts now and uses Windows PowerShell. ' + t.name + ' still finishes downloading.'} onClick={event => runAction('settings.dependencies.StartWithout', t, event)}>Start without {t.name}</Btn>)}
      <Btn sm ghost onClick={event => runAction('settings.dependencies.CancelWait', event)}>Cancel</Btn>
      {actionState.status === 'error' && <window.UI.RegisteredActionStatus state={actionState} retry={retryAction} />}</div>;
  }
  // Design: Settings › This PC › Dependencies, one row "Tools ArchHub manages" with how many are ready and Open.
  function DependenciesSection() {
    const s = useData(), u = useApp(), [load, retry] = useDependencyLoad(), all = s.dependencies || [];
    const {runAction, actionState, retryAction} = window.UI.useRegisteredActions(WIRE_DEPENDENCIES_JSX_ACTIONS, {
      DependenciesRetry: () => retry(), DependenciesOpen: () => u.show('Dependencies')});
    return <section className="sheet-pc-card sheet-owner-card dependencies-section" data-design-section="Dependencies" aria-label="Dependencies">
      <header className="sheet-card-head"><span className="sheet-card-icon fam-check"><Icon name="arrange" size={12} /></span><h3>Dependencies</h3></header>
      <window.UI.RegisteredActionStatus state={actionState} retry={retryAction} />
      <div className="sheet-property-row" data-kind="deps" data-row="dependencies"><span className="sheet-property-copy">Tools ArchHub manages<small>Everything your agents need, and the tools that work on this PC. ArchHub gets what is missing by itself; agent programs come when you pick one</small></span>
      <div className="sheet-property-control">
        {load.status === 'waiting' && <span role="status">Reading the programs on this PC…</span>}
        {load.status === 'error' && <span role="alert">{load.message} <Btn sm onClick={event => runAction('settings.dependencies.DependenciesRetry', event)}>Retry</Btn></span>}
        {load.status === 'empty' && <span>Nothing to manage.</span>}
        {load.status === 'loaded' && <span>{all.filter(t => ['Ready', 'Update ready'].includes(t.state)).length} of {all.length} ready</span>}
        <Btn sm onClick={event => runAction('settings.dependencies.DependenciesOpen', event)}>Open</Btn>
      </div></div>
      <BaseProgramsLine rows={all} />
    </section>;
  }
  // Design Dependencies dialog (also Tool check): what ArchHub installed or found, and the actions on each one.
  function DependenciesList() {
    const s = useData(),
      u = useApp(),
      [q, setQ] = React.useState(''),
      [id, setId] = React.useState(''),
      [load, retry] = useDependencyLoad();
    const all = s.dependencies || [];
    const rows = all.filter(t => !q || (t.name + ' ' + t.group).toLowerCase().includes(q.toLowerCase()));
    const selected = all.find(t => t.id === id);
    const {runAction, actionState, retryAction} = window.UI.useRegisteredActions(WIRE_DEPENDENCIES_JSX_ACTIONS, {
      DependenciesAction1: () => u.act(async () => { await api.manageDependency('git', 'Check'); retry(); }),
      DependenciesDone: () => u.close(),
      DependenciesAction3: (t, event) => (() => setId(id === t.id ? '' : t.id))(event),
      DependenciesAction4: (t, event) => (() => u.act(() => api.manageDependency(t.id, 'Install')))(event),
      DependenciesAction5: (t, event) => (() => u.act(() => api.manageDependency(t.id, 'Update')))(event),
      DependenciesAction6: (t, event) => (() => u.act(() => api.manageDependency(t.id, 'Repair')))(event),
      DependenciesHold: t => u.act(() => api.manageDependency(t.id, t.button.action)),
      DependenciesAction8: (event) => (() => u.act(() => api.manageDependency(selected.id, 'Check')))(event),
      DependenciesAction9: (event) => (() => u.download('Dependency logs'))(event),
      DependenciesAction10: (event) => (() => u.act(() => api.manageDependency(selected.id, 'Remove')))(event)});
    const count = state => all.filter(t => t.state === state).length;
    // Design: Settings › This PC › Dependencies (archhub-directions, row 'deps').
    const moving = all.filter(t => MOVING.includes(t.state)).length;
    const metrics = [['Ready', count('Ready')], ...(moving ? [['On the way', moving]] : []), ['Updates', count('Update ready')], ['Needs repair', count('Needs repair')], ['Not installed', count('Not installed')]];
    const check = <Btn sm p disabled={load.status === 'waiting'} onClick={event => runAction('settings.dependencies.DependenciesAction1', event)}>Check all</Btn>;
    return <div className="cov-wide dependencies-dialog" data-dependencies="">
      <p className="cov-dsub">What ArchHub brought or found on this PC, and what needs each one. Downloads run in the background; open work is kept.</p>
      <BaseProgramsLine rows={all} />
      <window.UI.RegisteredActionStatus state={actionState} retry={retryAction} />
      <div>
      {load.status === 'waiting' && <div className="dependency-metrics"><span role="status">Reading the programs on this PC…</span></div>}
      {load.status === 'empty' && <div className="dependency-metrics"><span>The list of programs came back empty.</span><span className="fill" />{check}</div>}
      {load.status === 'error' && <div className="dependency-metrics" role="alert"><span>{load.message}</span><span className="fill" /><Btn sm onClick={event => runAction('settings.dependencies.DependenciesAction1', event)}>Retry</Btn></div>}
      {load.status === 'loaded' && <><div className="dependency-metrics">{metrics.map(([label, value]) => <div className="dependency-metric" key={label}><b>{value}</b><small>{label}</small></div>)}<span className="fill" />{check}</div>
      <input className="dependency-find" aria-label="Find a tool" placeholder="Find a tool…" value={q} onChange={event => setQ(event.target.value)} />
      <div className="dependency-rows" role="list">{rows.map(t => <div role="listitem" key={t.id} className={'sheet-property-row dependency-row' + (selected?.id === t.id ? ' selected' : '')}>
        <button type="button" className="button-reset sheet-property-copy" aria-expanded={selected?.id === t.id} onClick={event => runAction('settings.dependencies.DependenciesAction3', t, event)}><b>{t.name}</b><small>{[t.maker || t.group, t.version, t.detail].filter(Boolean).join(' · ')}</small></button>
        <div className="sheet-property-control"><Chip c={t.state === 'Ready' ? A.ok : t.state === 'Update ready' ? A.accent : t.state === 'Not installed' || MOVING.includes(t.state) || t.state === 'Paused' ? A.inkSoft : A.warn}>{t.state}</Chip>
          {t.state === 'Not installed' && <Btn sm onClick={event => runAction('settings.dependencies.DependenciesAction4', t, event)}>{t.button?.label || 'Install'}</Btn>}
          {t.button && !['Not installed', 'Update ready', 'Needs repair'].includes(t.state) && <Btn sm onClick={event => runAction('settings.dependencies.DependenciesHold', t, event)}>{t.button.label}</Btn>}
          {t.state === 'Update ready' && <Btn sm onClick={event => runAction('settings.dependencies.DependenciesAction5', t, event)}>Update</Btn>}
          {t.state === 'Needs repair' && <Btn sm onClick={event => runAction('settings.dependencies.DependenciesAction6', t, event)}>Repair</Btn>}</div></div>)}
        {!rows.length && <p>No tool matches “{q}”.</p>}</div></>}
      {selected && <div className="package-detail"><h4>{selected.name}</h4><p className="muted">{selected.description}</p>
        <div className="package-facts">{[['Version', selected.version], ['Available', selected.availableVersion], ['Disk', selected.diskMb + ' MB'], ['Memory', selected.ramMb == null ? 'Not running' : Math.round(selected.ramMb) + ' MB'], ['Integrity', selected.integrity]].map(([label, value]) => <div className="spread" key={label}><span className="muted">{label}</span><span>{value}</span></div>)}</div>
        <div className="spread"><b>Activity</b><Btn sm aria-label="Refresh logs" title="Refresh logs" onClick={event => runAction('settings.dependencies.DependenciesAction8', event)}><Icon name="refresh" size={14} /></Btn></div>
        <div className="package-log">{(selected.logs || []).map((log, i) => <p key={i}>{log}</p>)}</div>
        <div className="flex"><Btn sm onClick={event => runAction('settings.dependencies.DependenciesAction9', event)}>Export logs</Btn><Btn sm disabled={selected.state === 'Not installed' || selected.removable === false} title={selected.removable === false ? selected.group === 'Agents' ? 'Not installed by ArchHub. Remove it with the program that installed it' : 'Your agents and ArchHub use it, so it stays' : undefined} onClick={event => runAction('settings.dependencies.DependenciesAction10', event)}>Remove</Btn></div></div>}
      </div>
      <footer className="cov-foot"><Btn p onClick={event => runAction('settings.dependencies.DependenciesDone', event)}>Done</Btn></footer>
    </div>;
  }
  function CapabilitySettings({
    id
  }) {
    useData();
    const u = useApp(),
      c = api.getCapabilityState(id);
    const {runAction, actionState, retryAction} = window.UI.useRegisteredActions(WIRE_DEPENDENCIES_JSX_ACTIONS, {chooseFolder: key => api.pickCapabilityFolder(id, key)});
    if (!c) return <window.UI.Empty>Open this capability node on its canvas to edit the exact instance.</window.UI.Empty>;
    return <><window.UI.RegisteredActionStatus state={actionState} retry={retryAction} /><div className="capability-parameters">{api.getCapabilityParameters(id).map(p => <label className="parameter-row" key={p.key}><span>{p.label}<small className="muted"> · {p.type}{p.unit ? ' · ' + p.unit : ''}</small></span>{p.type === 'boolean' ? <D.Toggle label={c.name + ' ' + p.label} checked={c.params[p.key]} onCheckedChange={v => u.act(() => api.setCapabilityParameter(id, p.key, v))} /> : p.options?.length ? <select aria-label={c.name + ' ' + p.label} value={c.params[p.key]} onChange={e => u.act(() => api.setCapabilityParameter(id, p.key, e.target.value))}>{p.options.map(v => <option key={v}>{v}</option>)}</select> : <span className="flex"><input aria-label={c.name + ' ' + p.label} type={p.type === 'number' ? 'number' : p.type === 'color' ? 'color' : 'text'} value={c.params[p.key]} onChange={e => u.act(() => api.setCapabilityParameter(id, p.key, p.type === 'number' ? Number(e.target.value) : e.target.value))} />{p.type === 'path' && <button className="icon-button" title={'Choose ' + p.label} aria-label={'Choose ' + c.name + ' ' + p.label} onClick={() => runAction('settings.dependencies.choose-folder', p.key)}><Icon name="folder" size={15} /></button>}</span>}</label>)}</div></>;
  }
  Object.assign(window.UI, {
    DependenciesSection,
    DependenciesList,
    AgentPrograms,
    ProgramWait,
    CapabilitySettings
  });
})();
