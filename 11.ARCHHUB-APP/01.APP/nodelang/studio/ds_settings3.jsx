// DSYS-083/084/085/086/087: Frame/Nav/P/R row grammar retained; each of
// the Book's 15 pages is now a live projection of the single settings schema.
(() => {
  const WIRE_DS_SETTINGS3_JSX_ACTIONS = {
  "settings.ds_settings3.PermissionsSave": "PermissionsSave",
  "settings.ds_settings3.PermissionsRefresh": "PermissionsRefresh",
  "settings.ds_settings3.PermissionsRemove": "PermissionsRemove",
  "settings.ds_settings3.PermissionsAdd": "PermissionsAdd",
  "settings.ds_settings3.ApprovalsRefresh": "ApprovalsRefresh",
  "settings.ds_settings3.StandingApproval": "StandingApproval",
  "settings.ds_settings3.ApprovalsMode": "ApprovalsMode",
  "settings.ds_settings3.ApprovalsScope": "ApprovalsScope",
  "settings.ds_settings3.ApprovalsLock": "ApprovalsLock",
  "settings.ds_settings3.ApprovalsRevoke": "ApprovalsRevoke",
  "settings.ds_settings3.ApprovalsProject": "ApprovalsProject",
  "settings.ds_settings3.ConnectionsAction0": "ConnectionsAction0",
  "settings.ds_settings3.ConnectionsAction1": "ConnectionsAction1",
  "settings.ds_settings3.ConnectionsAction2": "ConnectionsAction2",
  "settings.ds_settings3.EditLocalClient": "EditLocalClient",
  "settings.ds_settings3.SaveProjectRegister": "SaveProjectRegister",
  "settings.ds_settings3.PickProjectRegister": "PickProjectRegister",
  "settings.ds_settings3.WorkspaceRowsAction0": "WorkspaceRowsAction0",
  "settings.ds_settings3.WorkspaceRowsAction1": "WorkspaceRowsAction1",
  "settings.ds_settings3.WorkspaceRowsAction2": "WorkspaceRowsAction2",
  "settings.ds_settings3.WorkspaceRowsAction3": "WorkspaceRowsAction3",
  "settings.ds_settings3.WorkspaceRowsAction4": "WorkspaceRowsAction4",
  "settings.ds_settings3.NewProject": "NewProject",
  "settings.ds_settings3.CreateProject": "CreateProject",
  "settings.ds_settings3.CancelProject": "CancelProject",
  "settings.ds_settings3.PickProjectTemplate": "PickProjectTemplate",
  "settings.ds_settings3.AccountAction0": "AccountAction0",
  "settings.ds_settings3.AccountAction1": "AccountAction1",
  "settings.ds_settings3.AccountAction2": "AccountAction2",
  "settings.ds_settings3.StorageAction0": "StorageAction0",
  "settings.ds_settings3.StorageAction1": "StorageAction1",
  "settings.ds_settings3.StorageAction2": "StorageAction2"
};
  const {
    A,
    D,
    api,
    useData,
    useApp,
    Btn,
    Card,
    Chip,
    Empty,
    SettingControl
  } = window.UI;
  const sections = [
    {name:'Account', pages:['Account','Privacy'], tabs:['Profile','Privacy']},
    {name:'Connections', pages:['Connections'], tabs:['Connections']},
    {name:'Automation & Brain', pages:['BABOOM','Agents','Brain','Workshop','Automations'], tabs:['Preferences','Agents','Brain','Workshop','Automations']},
    {name:'Interface', pages:['Appearance'], tabs:['Preferences']},
    {name:'System', pages:['System graph','Library & Mods','Hooks','Dependencies','Updates & About','Advanced'], tabs:['Preferences','Library & Mods','Hooks','Dependencies','Updates & About','Advanced']}
  ];
  // Founder: at most five Settings pages, every setting kept. Each former area is a page inside one of the five.
  const sheetAreas = [
    {label:'Account', target:'Account', pages:['Account','Brain'], icon:'user', description:'Your ArchHub account: the same values in the app and on archhub.io. Change one in either place'},
    {label:'Projects', target:'Projects', pages:['Projects'], icon:'folder', description:'Units, the standard, templates, naming and folders'},
    {label:'Agents', target:'Agents', pages:['Agents','BABOOM','Hooks','Workshop','Automations','Library & Mods'], icon:'users', description:'Who works for you, on which model, what they may do, the Workshop, automations and tools'},
    {label:'Connections', target:'Connections', pages:['Connections'], icon:'link', description:'Accounts, programs, your phone and notifications'},
    {label:'This PC', target:'Appearance', pages:['Appearance','Privacy','Advanced','System graph','Dependencies','Updates & About'], icon:'settings', description:'This PC: how ArchHub looks, workspaces, files, privacy, updates and the app'}
  ];
  const formerPageLabels = {
    Account:'Account, Social, Brain', Agents:'Models, Permissions, Hooks, Workshop, Library & Mods, Automations',
    Connections:'Connections', 'This PC':'Look, Appearance, System, Advanced, Updates & About'
  };
  // Former page names stay valid links: [the page that holds them now, the section to scroll to].
  const formerAreas = {Look:['Appearance'], Interface:['Appearance'], You:['Privacy','Workspaces and files'], System:['System graph','Agents on this PC'], Models:['Agents','Models'], BABOOM:['Agents','BABOOM'], Permissions:['Agents','What agents may do'], Hooks:['Agents','What agents may do'], Workshop:['Agents','Workshop'], Automations:['Agents','Automations'], 'Library & Mods':['Agents','Tools in the Library'], Brain:['Account','Brain and cloud sync'], Social:['Connections','Accounts'], Community:['Account','Community'], Access:['Account','Plan & access'], Team:['Account','Plan & access'], Providers:['Connections','AI providers','advanced'],
    // Pages merged into Settings (founder 2026-11-26): each opens at the card that now holds it.
    Meetings:['Agents','Meetings'], 'Model review':['Agents','Models'], Watcher:['Agents','Automations'], 'X-RAY':['Agents','Tools in the Library'], 'Interface studio':['Appearance']};
  // Display metadata from the Settings design. Values and writes belong to the settings owners.
  const areaCardSpecs = [
    {area:"Projects", id:"register", title:"Project register", icon:"docs", family:"model", wide:false, rows:[
      ["projNumber", "Project number", "Used in file names, title blocks and the register", "text", ""],
      ["projClient", "Client", "Stays on this PC; never sent with shared items", "text", ""],
      ["projStage"],
      ["projEnd", "Project end date", "After it, the project goes read only and its sessions archive. Agents stop picking it", "date", ""],
      ["projConf", "Confidentiality", "Confidential and Secret never leave this PC", "seg", ["Internal", "Confidential", "Secret"]],
      ["projOverride", "This project overrides office defaults", "Units, templates and naming set here win for this project", "bool", ""],
    ]},
    {area:"Projects", id:"units", title:"Units and precision", icon:"arrange", family:"model", wide:false, rows:[
      ["lenUnit"],
      ["areaUnit"],
      ["lenDecimals"],
      ["areaDecimals"],
      ["angleDecimals"],
      ["dateFormat"],
    ]},
    {area:"Projects", id:"std", title:"Office standard", icon:"docs", family:"check", wide:false, rows:[
      ["officeFolder", "Office server folder", "The shared folder on the office server that projects, templates and the standard live in", "server", "Choose the server folder"],
      ["stdFolder"],
      ["stdVersion", "Standard version", "Agents follow and cite this one", "select", ["Office standard, current", "Office standard, previous"]],
      ["stdSite"],
      ["paramDict"],
      ["knowsStd"],
    ]},
    {area:"Projects", id:"tpl", title:"Templates", icon:"canvas", family:"model", wide:false, rows:[
      ["revitTpl"],
      ["acadTpl"],
      ["titleBlock"],
      ["sheetSize"],
      ["drawLang"],
      ["lod"],
      ["coords"],
      ["projTpl", "New project folders", "The folder tree a new project gets", "select", ["ISO 19650 CDE tree", "Office project tree"]],
    ]},
    {area:"Projects", id:"loc", title:"Location", icon:"pin", family:"model", wide:false, rows:[
      ["surveyE"],
      ["surveyN"],
      ["surveyElev"],
      ["gridNorth"],
    ]},
    {area:"Projects", id:"workshare", title:"Revit worksharing", icon:"users", family:"model", wide:false, rows:[
      ["centralPath"],
      ["syncEvery"],
      ["relinquish"],
    ]},
    {area:"Projects", id:"exch", title:"IFC and BCF", icon:"refresh", family:"list", wide:false, rows:[
      ["ifcVersion"],
      ["ifcSetup"],
      ["bcfVersion"],
    ]},
    {area:"Projects", id:"print", title:"Print and PDF", icon:"docs", family:"effect", wide:false, rows:[
      ["ctb"],
      ["pdfSet"],
      ["defaultScale"],
    ]},
    {area:"Projects", id:"cadstd", title:"CAD", icon:"canvas", family:"list", wide:false, rows:[
      ["layerStd"],
      ["colorWeight"],
      ["dwgSetup"],
      ["dwgVer"],
    ]},
    {area:"Projects", id:"naming", title:"File naming", icon:"edit", family:"list", wide:false, rows:[
      ["namePattern"],
      ["originator"],
      ["revScheme"],
      ["nameCheck"],
    ]},
    {area:"Projects", id:"cde", title:"CDE folders", icon:"folder", family:"list", wide:false, rows:[
      ["cdeRoot"],
      ["cdeOrder"],
      ["disciplines"],
    ]},
    {area:"Agents", id:"agents", title:"Your agents", icon:"users", family:"agent", wide:true, rows:[
    ]},
    {area:"Agents", id:"models", title:"Models", icon:"brain", family:"agent", wide:false, rows:[
      ["model", "Default model", "New agent sessions start with it", "select", []],
      ["effort"],
      ["composerModel", "Composer model", "Writes the plan when you type a request", "select", []],
      ["preferFree", "Prefer free models", "Paid models only when a free one cannot do the step", "bool", ""],
      ["switchOnLimit"],
      ["fallback", "Fallback order", "Tried in this order when a model is busy", "list", ""],
      ["maxTokens", "Longest reply", "Tokens per reply before the model stops", "range", ""],
      ["temperature", "Creativity", "0 answers the same way every time; higher varies the wording", "range", "", true],
      ["topP", "Sampling breadth", "1 keeps every likely word; lower narrows the wording", "range", "", true],
      ["localModels"],
    ]},
    {area:"Agents", id:"approvals", title:"Approvals", icon:"check", family:"check", wide:false, rows:[
      ["runMode"],
      ["approvedProjects", "Projects approved up front", "No approval card here, except money, deploys, public sends and writes into Revit, AutoCAD or 3ds Max", "list", ""],
      ["approvalScope", "Applies to", "Everywhere is your default. A project or a session can set its own; the narrowest one wins", "seg", ["Everywhere", "This project", "This session"]],
      ["approvalLock", "Lock for this office", "Office admins only. Projects, sessions and agents cannot loosen it", "bool", ""],
      ["approvalRules", "Always allowed", "Made by \"Always allow\" on an Approve card. Revoke and that step asks again", "list", ""],
    ]},
    {area:"Agents", id:"perm", title:"What agents may do", icon:"shield", family:"check", wide:false, rows:[
      ["toolRules", "Tool rules", "One tool can follow its own mode, whatever the run mode is", "list", ""],
      ["finishReport"],
      ["hostEffects", "Programs agents may change", "Off: agents only read the program; writes and launches there are refused", "list", ""],
      ["agentComputer", "Sandboxed computer for agents", "Off: agents use only the programs and apps listed in Connections", "bool", ""],
      ["scanSkills", "Skills are scanned before install", "Approve, Caution or Reject, from the skill’s own files", "status", ""],
      ["budgetRun", "Budget per run", "A run stops and asks you before it spends more. Shown in your currency; ArchHub never bills you", "range", "", true],
      ["runSecs"],
      ["runCalls"],
      ["elemLimit"],
      ["dailyTokens"],
      ["budgetWindow"],
      ["budgetCurrency", "Show budgets in", "Token use shown in this currency, at today’s rate", "select", ["US dollars", "Saudi riyals", "Egyptian pounds", "UAE dirhams"]],
      ["questionsDay"],
      ["maxRuns"],
      ["loopCap",null,null,null,null,true],
      ["gradMinRuns", "Runs before a step can become a script", "Same result this many times, then it may run without a model", "range", "", true],
      ["driftCheck"],
      ["drift", "Checks changed outside ArchHub", "Accept keeps the change as the check you approve", "list", ""],
    ]},
    {area:"Agents", id:"workshop", title:"Workshop", icon:"workshop", family:"agent", wide:false, rows:[
      ["wsWho"],
      ["wsApprove", "Who approves", "Writes, sends and spending wait for this", "select", ["Only you", "You, or the coordinator for routine work"]],
      ["awayDelegate", "When you are away", "Who answers approvals while you are out", "select", ["Nobody, it waits for me", "The coordinator, for routine work only"]],
      ["autoTo"],
      ["wsRelease", "Release a silent claim after", "A task an agent claimed and went quiet on goes back to the queue", "range", ""],
      ["wsArchive", "Archive quiet threads after", "Archived threads stay searchable", "range", ""],
      ["auto_resume", "Resume stopped work", "A stopped session goes back to its agent, or to another live one; approvals still apply", "bool", ""],
      ["resume_max_attempts", "Resume attempts", "After this many unanswered tries it is archived as stale, with the reason", "range", ""],
      ["wsTick", "Housekeeping every", "Releases claims and archives threads on this beat", "range", "", true],
    ]},
    {area:"Agents", id:"auto", title:"Automations", icon:"clock", family:"effect", wide:false, rows:[
      ["trigConcurrency"],
      ["trigCatchUp"],
    ]},
    {area:"Agents", id:"meet", title:"Meetings", icon:"voice", family:"agent", wide:false, rows:[
      ["meetJoin"],
      ["meetName"],
      ["meetLang"],
      ["meetAnswer"],
      ["meetSilence"],
    ]},
    {area:"Agents", id:"baboom", title:"BABOOM", icon:"voice", family:"effect", wide:false, rows:[
      ["bbStart"],
      ["bbShowsAs"],
      ["bbPinned", "Pin in place", "He stays where you put him", "bool", ""],
      ["bbPresence"],
      ["bbDnd"],
      ["bbPersona"],
      ["bbDisclose", "Says he is an AI assistant", "To other people, in meetings and messages", "status", ""],
      ["bbModel", "His model", "The model BABOOM answers with", "select", []],
      ["bbSpeech"],
      ["bbVoice"],
      ["sttEngine", "Speech recognition", "Windows speech on this PC; the local Egyptian model is not installed", "status", ""],
      ["sttLang", "He listens for", "The language Windows speech is set to on this PC", "status", ""],
      ["voiceHold", "Hold to talk after", "How long you hold before he listens", "range", ""],
      ["moments"],
      ["bbThrottle"],
      ["panes", "Revit and CAD panes", "He docks inside Revit and AutoCAD", "bool", ""],
    ]},
    {area:"Agents", id:"tools", title:"Tools in the Library", icon:"library", family:"list", wide:true, rows:[
    ]},
    {area:"Connections", id:"progs", title:"Programs", icon:"canvas", family:"model", wide:true, rows:[
      ["prog.Revit", "Revit", "Live status. ArchHub works inside it through its broker; its tools appear in the Library", "prog", ""],
      ["prog.AutoCAD", "AutoCAD", "Live status. ArchHub works inside it through its broker; its tools appear in the Library", "prog", ""],
      ["prog.3ds Max", "3ds Max", "Live status. ArchHub works inside it through its broker; its tools appear in the Library", "prog", ""],
      ["prog.Rhino", "Rhino", "Live status. ArchHub works inside it through its broker; its tools appear in the Library", "prog", ""],
      ["prog.Blender", "Blender", "Live status. ArchHub works inside it through its broker; its tools appear in the Library", "prog", ""],
      ["prog.Excel", "Excel", "Live status. ArchHub works inside it through its broker; its tools appear in the Library", "prog", ""],
      ["prog.Outlook", "Outlook", "Live status. ArchHub works inside it through its broker; its tools appear in the Library", "prog", ""],
    ]},
    {area:"Connections", id:"accts", title:"Accounts", icon:"link", family:"model", wide:true, rows:[
      ["acct.Autodesk Construction Cloud", "Autodesk Construction Cloud", "Posts and messages wait for your Approve", "conn", ""],
      ["acct.Procore", "Procore", "Posts and messages wait for your Approve", "conn", ""],
      ["acct.LinkedIn", "LinkedIn", "Posts and messages wait for your Approve", "conn", ""],
      ["acct.Instagram", "Instagram", "Posts and messages wait for your Approve", "conn", ""],
      ["acct.Facebook", "Facebook", "Posts and messages wait for your Approve", "conn", ""],
      ["acct.X", "X", "Posts and messages wait for your Approve", "conn", ""],
      ["acct.TikTok", "TikTok", "Posts and messages wait for your Approve", "conn", ""],
      ["acct.WhatsApp", "WhatsApp", "Linked to your phone, one or more numbers. Replies wait for your Approve", "conn", ""],
      ["acct.Telegram", "Telegram", "Linked to your phone, one or more accounts. Replies wait for your Approve", "conn", ""],
      ["acct.Google", "Google", "Posts and messages wait for your Approve", "conn", ""],
      ["acct.Notion", "Notion", "Posts and messages wait for your Approve", "conn", ""],
    ]},
    {area:"Connections", id:"subs", title:"Subscriptions", icon:"brain", family:"model", wide:false, rows:[
      ["sub.Claude Code", "Claude Code", "Signs in through its own app, in your browser. ArchHub never asks for its key", "sub", ""],
      ["sub.Codex", "Codex", "Signs in through its own app, in your browser. ArchHub never asks for its key", "sub", ""],
      ["sub.GitHub Copilot", "GitHub Copilot", "Signs in through its own app, in your browser. ArchHub never asks for its key", "sub", ""],
      ["sub.Gemini CLI", "Gemini CLI", "Signs in through its own app, in your browser. ArchHub never asks for its key", "sub", ""],
      ["sub.OpenCode", "OpenCode", "Signs in through its own app, in your browser. ArchHub never asks for its key", "sub", ""],
      ["sub.Antigravity", "Antigravity", "Signs in inside its own app", "sub", ""],
      ["sub.Cursor", "Cursor", "Signs in through its own app, in your browser. ArchHub never asks for its key", "sub", ""],
      ["sub.Grok", "Grok", "Signs in through its own app, in your browser. ArchHub never asks for its key", "sub", ""],
    ]},
    {area:"Connections", id:"mcps", title:"Tool servers (MCP)", icon:"link", family:"model", wide:true, rows:[
      ["mcp", "Your MCP servers", "Paste an address, a command or an mcp.json snippet. Its tools become Library nodes every agent can use; keys and sign-ins go to Windows Credential Manager", "mcps", ""],
      ["cockpit", "Cockpit", "Office admins only. The Cockpit tools (people, community, billing, feedback) as a tool server for your agents", "cockpit", ""],
    ]},
    {area:"Connections", id:"progopt", title:"Program options", icon:"settings", family:"model", wide:false, rows:[
      ["autoConnect"],
      ["revitVer"],
      ["revitPaths", "Revit found on this PC", "Read from the installed programs; the same list as the Programs tiles", "status", ""],
      ["acadVer"],
      ["acadPaths", "AutoCAD found on this PC", "Read from the installed programs; the same list as the Programs tiles", "status", ""],
      ["uiaApps"],
    ]},
    {area:"Connections", id:"ai", title:"AI providers", icon:"brain", family:"model", wide:false, rows:[
      ["openrouter", "OpenRouter free models", "The free route every agent starts on", "bool", ""],
      ["providerKeys", "Other providers", "Keys go to Windows Credential Manager; ArchHub keeps only a reference", "action", ""],
      ["providerPrefs", "Model per provider", "Each provider starts with this model", "list", ""],
    ]},
    {area:"Connections", id:"phone", title:"Phone and cloud", icon:"link", family:"model", wide:false, rows:[
      ["phone", "ArchHub on your phone", "The same Workshop threads and BABOOM, as an app on your phone", "phone", "Pair a phone"],
      ["cloudReach"],
      ["cloudPublish"],
    ]},
    {area:"Connections", id:"net", title:"Network", icon:"link", family:"model", wide:false, rows:[
      ["proxy"],
      ["offline"],
    ]},
    {area:"Connections", id:"notify", title:"Notifications", icon:"bell", family:"model", wide:false, rows:[
      ["notifyNeeds"],
      ["notifyDone"],
      ["notifyEvery"],
      ["desktopNotify"],
      ["sound"],
      ["toastSecs", "Notices stay for", "Before they fade into the bell", "range", ""],
      ["quietFrom"],
      ["quietTo"],
    ]},
    // WhatsApp choices: each row is its owner's value (settings_owner) and a From Settings node in the Library.
    {area:"Connections", id:"whatsapp", title:"WhatsApp", icon:"link", family:"model", wide:false, rows:[
      ["waChannel"],
      ["waFollowups"],
      ["waResponder"],
      ["waResponders"],
      ["waAskEmoji"],
      ["waUrgent"],
      ["waNoticePerHour"],
      ["waNoticeDedupeMin"],
      ["waTriggerMin"],
      ["waCardS"],
    ]},
    {area:"Account", id:"me", title:"Account", icon:"user", family:"agent", wide:false, rows:[
      ["account", "Account", "One sign-in. The account is the identity, never the machine", "acct", ""],
      ["photo"],
      ["name"],
      ["role"],
      ["firm", "Firm", "Shown on invites and receipts", "text", ""],
      ["email", "Email", "For invites and receipts", "text", ""],
      ["language"],
      ["rtl"],
      ["numerals"],
      ["replyLang"],
      ["timezone"],
    ]},
    {area:"Account", id:"people", title:"Plan & access", icon:"users", family:"agent", wide:false, rows:[
      ["plan", "Plan", "Free until ArchHub is finished. Studio and Firm add seats and one shared Brain for your team", "select", ["Solo", "Studio", "Firm"]],
      ["devices", "Signed in on", "Every PC and browser using this account. Sign out ends that one only", "list", ""],
      ["office", "Active office", "Whose Library and people you see", "select", ["Personal", "Office"]],
      ["policyLock"],
      ["inviteRole"],
      ["accessEnds"],
      ["officeInvites", "Invitations to other offices", "Accept or decline offices that invited you", "action", ""],
    ]},
    {area:"Account", id:"community", title:"Community", icon:"users", family:"list", wide:false, rows:[
      ["commProfile"],
      ["commHandle"],
      ["commPublished", "What you published", "Workflows and nodes in the Community. Unpublish keeps your copy", "list", ""],
      ["commNotify"],
    ]},
    {area:"Account", id:"social", title:"Social media", icon:"send", family:"effect", wide:false, rows:[
      ["socialAutoSend"],
      ["socialDigest"],
    ]},
    {area:"Account", id:"memory", title:"Brain and cloud sync", icon:"brain", family:"agent", wide:false, rows:[
      ["memory", "What agents remember about you", "Every agent reads the same Brain. Forget removes a line; BABOOM confirms it in his thread", "list", ""],
      ["brainContext"],
      ["syncBrain"],
      ["syncSettings"],
      ["syncFiles"],
    ]},
  ];
  // Card rows whose owner is the application settings file (settings_owner._APPLICATION_SETTING_SPECS, read and
  // written by readApplicationSettings / setApplicationSetting): [owner key, unit, factor from the stored value, min, max, step].
  const APP_SETTING_ROWS = {
    wsRelease: ['stale_claim_after_idle_minutes', 'min', 1, 1, 1440, 1], wsArchive: ['archive_after_idle_days', 'days', 1, 1, 3650, 1],
    wsTick: ['tick_cadence_minutes', 'min', 1, 1, 1440, 1], auto_resume: ['auto_resume'], resume_max_attempts: ['resume_max_attempts', '', 1, 1, 10, 1], voiceHold: ['voice_hold_ms', 'ms', 1, 100, 5000, 50],
    toastSecs: ['toast_visible_ms', 's', 1000, 1, 60, 1], updCheck: ['update_check_interval_minutes', 'min', 1, 1, 1440, 1],
    updIdle: ['update_idle_minutes', 'min', 1, 1, 1440, 1], backups: ['backup_count', '', 1, 1, 100, 1],
    backupLimit: ['backup_budget_bytes', 'GB', 1073741824, 1, 1024, 1], tray: ['keep_running_in_tray'], updChannel: ['update_preview_channel'],
    retireAgents: ['forget_idle_agents_hours', 'h', 1, 1, 72, 1], logKeep: ['log_keep_days', 'days', 1, 1, 90, 1], cacheLimit: ['cache_limit_gb', 'GB', 1, 1, 32, 1]};
  // Projects › Standard version: the open session's Session node 'standard' parameter (one owner: the .archhub file).
  function SessionStandardControl() {
    const s=useData(),u=useApp(),node=(s.graph?.nodes||[]).find(row=>row.fixed&&row.type==='thing.session');
    const def=(node?.parameterSchema||[]).find(row=>row.key==='standard');
    if(!node||!def)return <span className="muted">Open a session: its Session node holds the standard it follows.</span>;
    return <select aria-label="Standard version" value={node.params.standard||def.options?.[0]||''} onChange={event=>{const value=event.target.value;return u.act(()=>api.setNodeParam(node.id,'standard',value));}}>
      {(def.options||[]).map(option=><option key={option}>{option}</option>)}</select>;
  }
  // Every Settings row read has a budget and a stated end (spec §3.2): the owner's answer, or why not with Retry; never an
  // endless "Reading…". Rows that ask the same owner at once share one request, so a page sends one read per owner.
  const readsInFlight=new Map();
  function budgetedRead(name,read,waitMs=8000){
    if(readsInFlight.has(name))return readsInFlight.get(name);
    let timer;
    const answer=Promise.race([Promise.resolve().then(read),new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error(name+' did not answer within '+Math.round(waitMs/1000)+' s.')),waitMs);})])
      .finally(()=>{clearTimeout(timer);readsInFlight.delete(name);});
    readsInFlight.set(name,answer);
    return answer;
  }
  // [load, setLoad, retry]: load.status is waiting, then shape(answer) or {status:'error',message}; a change of `watch` reads again.
  function useOwnerRead(name,read,shape,initial,watch){
    const [load,setLoad]=React.useState({...initial,status:'waiting'}),[attempt,setAttempt]=React.useState(0);
    React.useEffect(()=>{
      let current=true;
      setLoad(held=>({...held,status:'waiting'}));
      budgetedRead(name,read).then(answer=>{if(current)setLoad(shape(answer));},error=>{if(current)setLoad(held=>({...held,status:'error',message:error.message||String(error)}));});
      return ()=>{current=false;};
    },[attempt,watch]);  // read is fixed per mount (key)
    return [load,setLoad,()=>setAttempt(value=>value+1)];
  }
  function ReadRefused({load,retry}){
    return <span role="alert">{load.message} <Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:retry},event)}>Retry</Btn></span>;
  }
  const appSettingsShape=saved=>({status:saved&&Object.keys(saved).length?'loaded':'empty',saved:saved||{}});
  const readAppSettings=()=>api.getApplicationSettings();
  function AppSettingControl({id,label}) {
    const s=useData(),u=useApp(),[key,unit,factor,min,max,step]=APP_SETTING_ROWS[id];
    const [load,setLoad,retry]=useOwnerRead('App settings',readAppSettings,appSettingsShape,{saved:{}},null);
    const stored=load.saved[key]??load.saved._defaults?.[key]??s.runtimeParameters?.[key];
    const save=value=>u.act(()=>api.setApplicationSetting(key,value)).then(saved=>{if(saved)setLoad({status:'loaded',saved});});
    if(load.status==='waiting')return <span role="status">Reading…</span>;
    if(load.status==='error')return <ReadRefused load={load} retry={retry}/>;
    if(stored===undefined)return <span role="status">Not reported by the app yet.</span>;
    if(id==='updChannel')return <span className="sheet-segments" role="group" aria-label={label}>{['Stable','Preview'].map(option=><button type="button" key={option} aria-pressed={(option==='Preview')===!!stored} onClick={event=>executeAction('projects.controls.activate',{handler:()=>save(option==='Preview')},event)}>{option}</button>)}</span>;
    if(typeof stored==='boolean')return <D.Toggle variant="settings" label={label} checked={!!stored} onCheckedChange={value=>save(value)}/>;
    const shown=Math.round(Number(stored)/factor);
    // empty: no saved value yet, the row shows the app's running value until the first edit.
    return <span className="sheet-stepper" data-app-setting={key} data-saved={load.status==='loaded'&&key in load.saved?'':undefined}>
      <input type="number" aria-label={label} min={min} max={max} step={step} key={shown} defaultValue={shown} onBlur={event=>{if(event.target.value!==''&&event.target.validity.valid&&event.target.valueAsNumber!==shown)save(Math.round(event.target.valueAsNumber*factor));}} onKeyDown={event=>{if(event.key==='Enter')event.currentTarget.blur();}}/>{unit&&<span>{unit}</span>}{load.status==='empty'&&<small className="muted">App default</small>}{load.status==='loaded'&&<small className="muted">{key in load.saved?'Saved':'App default'}</small>}</span>;
  }
  const SearchCard=React.createContext(null);
  // Design nodeChip: a card whose values a canvas node shows opens the current session's canvas with that node selected
  // (the Settings row and the node parameter are the same value in the same owner).
  const NODE_LINKS = {me:['You node','thing.you','The You node on every canvas shows these values'],
    workshop:['Thread node','thing.workshop','New Thread nodes start with these rules; each canvas can change its own'],
    models:['Session node › Model','thing.session','The Session node holds the model this session runs on'],
    ai:['Session node › Model','thing.session','The Session node holds the model this session runs on'],
    perm:['Session node › Model','thing.session','The Session node holds what this session may do'],
    approvals:['Session node › Model','thing.session','Each session node has its own Model parameter']};
  function AreaDesignCards({area,live={},extras={},heads={},bodies={},focused}) {
    const s=useData(),u=useApp();
    const openSettingNode=type=>u.act(async()=>{
      const task=u.task||(s.tasks||[]).find(row=>row.status!=='ARCHIVED'&&row.sessionPath)?.id;
      if(!task)throw Error('Open a session first: its canvas holds this node.');
      const opened=await u.openTaskFile(task,'canvas');
      if(!opened)return null;
      const nodes=api.getSnapshot().graph.nodes||[];
      const node=nodes.find(row=>row.fixed&&row.type===type)||nodes.find(row=>row.fixed&&row.type==='thing.session');
      if(node)u.setSelectedNodeId(node.id);
      return opened;
    });
    const [expanded,setExpanded]=React.useState({});
    const searchCard=React.useContext(SearchCard);
    return areaCardSpecs.filter(card=>card.area===area).map(card=>{
      const rows=card.rows;
      const visible=rows.filter(spec=>{
        if(!spec[5]||expanded[card.id]||searchCard===card.id)return true;
        const row=cardOwner(s.settings,area,spec);
        return row && row.default!==undefined && JSON.stringify(row.default)!==JSON.stringify(row.value);
      });
      return <section className={'sheet-pc-card sheet-owner-card'+(card.wide?' sheet-card-wide':'')} data-design-section={card.title} key={card.id}>
        <header className="sheet-card-head"><span className={'sheet-card-icon fam-'+card.family}><window.AHIcon name={card.icon} size={12}/></span><h3>{card.title}</h3>{NODE_LINKS[card.id]&&<button type="button" className="sheet-action secondary" data-design="settings.nodelink" title={NODE_LINKS[card.id][2]} onClick={event=>executeAction('projects.controls.activate',{handler:()=>openSettingNode(NODE_LINKS[card.id][1])},event)}><window.AHIcon name="canvas" size={12}/> {NODE_LINKS[card.id][0]}</button>}</header>
        {heads[card.id]&&<div className="sheet-card-acts">{heads[card.id]}</div>}
        {bodies[card.id]||<>{visible.map(spec=>{
          const id=spec[0], {owner,label,help:description,presentation,unit}=specText(s.settings,area,spec);
          return <div className="sheet-property-row" data-kind={owner?owner.presentation||owner.type:spec[3]} data-row={id} key={id}>
            <span className="sheet-property-copy">{window.UI.productLabel(label,s.settings)}<small>{window.UI.productLabel(description,s.settings)}</small></span>
            <div className="sheet-property-control">{live[id]??(owner?<SettingControl row={owner} presentation={presentation} unit={unit}/>:APP_SETTING_ROWS[id]?<AppSettingControl id={id} label={label}/>:<UpcomingControl spec={spec}/>)}</div>
          </div>;
        })}{visible.length<rows.length&&<Btn sm ghost onClick={event=>executeAction('projects.controls.activate',{handler:()=>setExpanded(state=>({...state,[card.id]:true}))},event)}>{rows.length-visible.length} more</Btn>}</>}
        {extras[card.id]}
        {focused?.title===card.title && focused.content}
      </section>;
    });
  }

  function ProfileField({label,field,value}) {
    const u=useApp(),[draft,setDraft]=React.useState(value);
    function save(){
      const next=draft.trim();
      setDraft(value);
      if(!next || next===value)return;
      if(field==='role')u.saveProfileFields({role:next});else u.act(()=>api.updateProfile({[field]:next}));
    }
    return <input dir="auto" aria-label={label} maxLength={120} value={draft} placeholder={'Add your '+field}
      onChange={event=>setDraft(event.target.value)} onBlur={save}
      onKeyDown={event=>{if(event.key==='Enter')event.currentTarget.blur();if(event.key==='Escape')setDraft(value);}}/>;
  }

  function AccountDesignCards({checking,focused}) {
    const s=useData(),u=useApp(),profile=s.profile;
    const open=(label,action)=><Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:action},event)}>{label}</Btn>;
    const live={
      account:<><span className="sheet-account-state" data-online={profile.signedIn} title={profile.signedIn?profile.email:undefined}>{checking?'Checking…':profile.signedIn?(profile.email?'Signed in as '+profile.email:'Signed in'):'Local session'}</span>
        {profile.signedIn?open('Sign out',()=>u.act(()=>api.signIn(false))):open('Sign in with Google',()=>u.show('Sign in'))}</>,
      name:<ProfileField key={JSON.stringify([profile.id,profile.name])} field="name" label="Name" value={profile.name||''}/>,
      firm:<ProfileField key={JSON.stringify([profile.id,profile.firm])} field="firm" label="Firm" value={profile.firm||''}/>,
      email:<input readOnly aria-label="Email" value={profile.email||''} placeholder="Add an email" title="Browser sign-in manages your email"/>,
      // One plan vocabulary: labels and options come from the account owner (settings_owner.PLAN_LABELS).
      plan:(s.billing?.planOptions||[]).length>1?<select aria-label="Plan" value={profile.plan||''} onChange={event=>u.act(()=>api.setAccountPlan(event.target.value))}>
        {!profile.plan&&<option value="" disabled>Not reported</option>}{s.billing.planOptions.map(plan=><option key={plan}>{plan}</option>)}</select>:<span role="status">{profile.plan||'Not reported'}</span>,
      devices:<DeviceRows/>,
      memory:<MemoryRows/>
    };
    live.role=<ProfileField key={JSON.stringify([profile.id,profile.role])} field="role" label="Role" value={profile.role||''}/>;
    live.photo=<window.UI.PhotoControl value={u.userPhoto||''}/>;
    // One office (or none: Personal) is the only choice there is, so the list shows it without inviting a press.
    const oneOffice='Join or create an office to switch';
    live.office=s.firms?.length?<select aria-label="Active office" disabled={s.firms.length<2} title={s.firms.length<2?oneOffice:undefined} value={s.activeFirm||''} onChange={event=>u.act(()=>api.selectFirm(event.target.value))}>
      {s.firms.map(firm=><option key={firm.id} value={firm.id}>{firm.name}</option>)}</select>:<select aria-label="Active office" disabled title={oneOffice} value="Personal"><option>Personal</option></select>;
    live.commPublished=open('Publish a workflow',()=>u.show('Publish to Community'));
    if(Array.isArray(s.officeInvitations))live.officeInvites=<div>
      {s.controlErrors?.officeInvitations?<span role="status">{s.controlErrors.officeInvitations}</span>:!s.officeInvitations.length&&<span>No office invitations.</span>}
      {s.officeInvitations.map(invite=><div key={invite.id}><b>{invite.office}</b> · {invite.status}
        {!['Accepted','Declined','Expired'].includes(invite.status)&&<>{open('Accept invitation',()=>u.act(()=>api.acceptOfficeInvitation(invite.id)))}{open('Decline invitation',()=>u.act(()=>api.declineOfficeInvitation(invite.id)))}</>}</div>)}</div>;

    // Community groups and invitations (community_owner.py) open as the Groups dialog.
    const extras={community:<div className="sheet-property-row" data-row="groups"><span className="sheet-property-copy">Groups<small>Groups you run or joined, and their invitations</small></span><div className="sheet-property-control">{open('Groups',()=>u.show('Groups'))}</div></div>};
    // Design card actions under the card title: Team and Connected devices, Open inbox, Open Brain.
    const waiting=(s.social?.inbox||[]).filter(m=>m.unread!==false).length;
    const heads={people:<>{open('Team',()=>u.show('Team'))}{open('Connected devices',()=>u.show('Connected devices'))}</>,
      social:<><Btn sm p onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.show('Social inbox')},event)}>Open inbox</Btn><span className="hint">{waiting} waiting</span></>,
      memory:open('Open Brain',()=>u.show('Brain'))};
    return <AreaDesignCards area="Account" live={live} extras={extras} heads={heads} focused={focused}/>;
  }
  // The Groups dialog: list, create, invite and revoke on the Community owner; joining and leaving
  // answer from the owner (joining needs the cloud join code; leaving has no owner yet).
  function GroupsDialog() {
    const s=useData(),u=useApp(),[load,setLoad]=React.useState({status:'waiting'}),[attempt,setAttempt]=React.useState(0);
    const [name,setName]=React.useState(''),[emails,setEmails]=React.useState({});
    React.useEffect(()=>{let live=true;setLoad({status:'waiting'});Promise.resolve().then(()=>api.refreshCommunity()).then(()=>{if(live)setLoad({status:(api.getSnapshot().community?.groups||[]).length?'loaded':'empty'});},error=>{if(live)setLoad({status:'error',message:error.message});});return()=>{live=false;};},[attempt]);
    const act=fn=>executeAction('projects.controls.activate',{handler:()=>u.act(fn).then(result=>{setLoad({status:(api.getSnapshot().community?.groups||[]).length?'loaded':'empty'});return result;})});
    const groups=s.community?.groups||[];
    const create=<form className="sheet-list-row" aria-label="New group" onSubmit={event=>{event.preventDefault();if(name.trim())act(()=>api.createCommunityGroup(name.trim()).then(()=>setName('')));}}>
      <input aria-label="Group name" placeholder="New group name" value={name} maxLength={80} onChange={event=>setName(event.target.value)}/>
      <span className="flex"><Btn sm disabled={!name.trim()} onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.act(()=>api.createCommunityGroup(name.trim())).then(result=>{if(result)setName('');setLoad({status:(api.getSnapshot().community?.groups||[]).length?'loaded':'empty'});return result;})},event)}>Create group</Btn>
      <Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.act(()=>api.joinCommunityGroup())},event)}>Join with a code</Btn></span></form>;
    if(load.status==='waiting')return <p role="status">Reading your groups…</p>;
    if(load.status==='error')return <p role="alert">{load.message} <Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:()=>setAttempt(value=>value+1)},event)}>Retry</Btn></p>;
    if(load.status==='empty')return <div className="sheet-list-rows" data-groups="">{create}<p>No groups yet.</p></div>;
    return load.status==='loaded'&&<div className="sheet-list-rows" data-groups="">{create}{groups.map(group=><section key={group.id} className="sheet-group" aria-label={group.name}>
      <div className="sheet-list-row"><span><b>{group.name}</b> <small>{group.status} · {(group.members||[]).join(', ')}</small></span>
        <window.UI.Soon label={'Leave '+group.name}><span className="sheet-action secondary" aria-disabled="true">Leave</span></window.UI.Soon></div>
      {(group.invites||[]).map(invite=><div className="sheet-list-row" key={invite.id}><span>{invite.email} <small>{invite.status}</small></span>
        {invite.status!=='Revoked'&&<Btn sm ghost onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.act(()=>api.revokeCommunityInvite(group.id,invite.id))},event)}>Revoke</Btn>}</div>)}
      <div className="sheet-list-row"><input type="email" aria-label={'Invite to '+group.name} placeholder="colleague@office.com" value={emails[group.id]||''} onChange={event=>setEmails(state=>({...state,[group.id]:event.target.value}))}/>
        <Btn sm disabled={!(emails[group.id]||'').trim()} onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.act(()=>api.issueCommunityInvite(group.id,emails[group.id].trim())).then(result=>{if(result)setEmails(state=>({...state,[group.id]:''}));return result;})},event)}>Invite</Btn></div>
    </section>)}</div>;
  }
  // Design "Tools in the Library": one summary line; Manage lists each source's nodes; Import installs a mod.
  function LibraryTools() {
    const s=useData(),u=useApp(),[open,setOpen]=React.useState(false);
    const nodes=s.catalogue||[],groups=[...new Set(nodes.map(row=>row.family))];
    if(!s.catalogue)return <span role="status">Reading the Library…</span>;
    const off=new Set(s.libraryOff||[]),on=rows=>rows.filter(row=>!off.has(row.id)).length;
    return <><div className="sheet-library-summary"><span><b>{on(nodes)}</b> of {nodes.length} nodes on, from {groups.length} sources</span>
      <Btn sm aria-expanded={open} onClick={event=>executeAction('projects.controls.activate',{handler:()=>setOpen(value=>!value)},event)}>{open?'Hide':'Manage'}</Btn>
      <Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.show('Install mod')},event)}>Import</Btn></div>
      {open&&<div className="sheet-library-groups">{groups.map(group=>{const rows=nodes.filter(row=>row.family===group);return <details className="ah-disclosure" key={group}><summary>{group} <em>{on(rows)} of {rows.length}</em></summary>
        {rows.map(row=><div className="sheet-property-row" data-row={'lib.'+row.id} key={row.id}><span className="sheet-property-copy">{row.name}<small>{row.description}</small></span>
          <div className="sheet-property-control"><D.Toggle variant="settings" label={row.name} checked={!off.has(row.id)} onCheckedChange={value=>u.act(()=>api.setLibraryNodeEnabled(row.id,value))}/></div></div>)}</details>;})}</div>}</>;
  }
  // Design row "Signed in on": every PC and browser on this account, read from the account owner.
  function DeviceRows() {
    const u=useApp(),[load,setLoad]=React.useState({status:'waiting'}),[attempt,setAttempt]=React.useState(0);
    const shown=result=>({status:(result?.devices||[]).some(device=>!device.current)?'loaded':'empty',devices:result?.devices||[]});
    React.useEffect(()=>{let live=true;setLoad({status:'waiting'});Promise.resolve().then(()=>api.readDevices()).then(result=>{if(live)setLoad(shown(result));},error=>{if(live)setLoad({status:'error',message:error.message});});return()=>{live=false;};},[attempt]);
    if(load.status==='waiting')return <span role="status">Reading your devices…</span>;
    if(load.status==='error')return <span role="alert">{load.message} <Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:()=>setAttempt(value=>value+1)},event)}>Retry</Btn></span>;
    if(load.status==='empty')return <span>Only this PC.</span>;
    return load.status==='loaded'&&<div className="sheet-list-rows">{load.devices.map(device=><div className="sheet-list-row" key={device.id} data-device={device.id}><span><b>{device.name}</b> <small>{device.status}</small></span>
      {!device.current&&<Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.act(()=>api.signOutDevice(device.id).then(result=>setLoad(shown(result))))},event)}>Sign out</Btn>}</div>)}</div>;
  }
  // Design row "What agents remember about you": the Brain's lines; Forget removes one.
  function MemoryRows() {
    const s=useData(),u=useApp(),[load,setLoad]=React.useState({status:'waiting'}),[attempt,setAttempt]=React.useState(0);
    React.useEffect(()=>{let live=true;setLoad({status:'waiting'});Promise.resolve().then(()=>api.refreshBrain()).then(()=>{if(live)setLoad({status:(api.getSnapshot().brain||[]).length?'loaded':'empty'});},error=>{if(live)setLoad({status:'error',message:error.message});});return()=>{live=false;};},[s.profile.id,attempt]);
    if(load.status==='waiting')return <span role="status">Reading the Brain…</span>;
    if(load.status==='error')return <span role="alert">{load.message} <Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:()=>setAttempt(value=>value+1)},event)}>Retry</Btn></span>;
    if(load.status==='empty')return <span>Agents have not learned anything yet.</span>;
    return load.status==='loaded'&&<div className="sheet-list-rows">{(s.brain||[]).map(row=><div className="sheet-list-row" key={row.id}><span dir="auto">{row.text}</span>
      <Btn sm ghost onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.act(()=>api.forgetMemory(row.id))},event)}>Forget</Btn></div>)}</div>;
  }
  function requestGroups(requests, agents, providers) {
    const groups = new Map();
    for (const row of requests) {
      const identity = [...agents,...providers].find(agent => agent.id === row.agent || agent.name === row.agent || agent.sessions?.some(session=>session.root===row.agent));
      const agent = identity?.name || row.agent_name || (/^(BABOOM|Claude Code|Codex|OpenCode|Gemini|Goose)$/i.test(row.agent||'') ? row.agent : 'Unidentified agent');
      const key = JSON.stringify([identity?.id||row.agent||agent,row.model,row.provider]);
      if (!groups.has(key)) groups.set(key,{key,agent,model:row.model,provider:row.provider,count:0,tokens:0,measuredTokens:0,ms:0,measuredTime:0});
      const group = groups.get(key); group.count++;
      if (Number.isFinite(row.tokens)) {group.tokens+=row.tokens;group.measuredTokens++;}
      if (Number.isFinite(row.ms) && row.ms > 0) {group.ms+=row.ms;group.measuredTime++;}
    }
    return [...groups.values()];
  }
  // The Profiling dialog (Agents > Models): model requests per agent, model and provider, from the router's request record.
  function ProfilingDialog() {
    const s=useData(),[load,setLoad]=React.useState({status:'waiting'}),[attempt,setAttempt]=React.useState(0);
    React.useEffect(()=>{let live=true;setLoad({status:'waiting'});Promise.resolve().then(()=>api.refreshRouter(attempt>0)).then(r=>{if(live)setLoad({status:(r?.requests||[]).length?'loaded':'empty'});},error=>{if(live)setLoad({status:'error',message:error.message});});return()=>{live=false;};},[attempt]);
    if(load.status==='waiting')return <p role="status">Reading model requests…</p>;
    if(load.status==='error')return <p role="alert">{load.message} <Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:()=>setAttempt(value=>value+1)},event)}>Retry</Btn></p>;
    if(load.status==='empty')return <p>No model requests yet.</p>;
    const groups=requestGroups(s.router?.requests||[],s.agents||[],s.providers||[]);
    const time=row=>row.measuredTime?`${row.ms.toLocaleString()} ms${row.measuredTime<row.count?' (partial)':''}`:'Not measured';
    const tokens=row=>row.measuredTokens?`${row.tokens.toLocaleString()}${row.measuredTokens<row.count?' (partial)':''}`:'Not reported';
    return load.status==='loaded'&&<div className="router-table-scroll"><table className="router-requests" aria-label="Model requests"><thead><tr><th scope="col">Agent</th><th scope="col">Model</th><th scope="col">Provider</th><th scope="col">Requests</th><th scope="col">Tokens</th><th scope="col">Measured time</th></tr></thead>
      <tbody>{groups.map(row=><tr key={row.key}><th scope="row">{row.agent}</th><td>{row.model}</td><td>{row.provider}</td><td>{row.count}</td><td>{tokens(row)}</td><td>{time(row)}</td></tr>)}</tbody></table></div>;
  }
  // Agents > Automations: each schedule is a row with on/off; Edit opens the automation's canvas (desktop owner schedules).
  function ScheduleRows() {
    const s=useData(),u=useApp(),[load,setLoad]=React.useState({status:'waiting'}),[attempt,setAttempt]=React.useState(0);
    React.useEffect(()=>{let live=true;setLoad({status:'waiting'});Promise.resolve().then(()=>api.readDesktop()).then(()=>{if(live)setLoad({status:(api.getSnapshot().schedules||[]).length?'loaded':'empty'});},error=>{if(live)setLoad({status:'error',message:error.message});});return()=>{live=false;};},[attempt]);
    if(load.status==='waiting')return <div className="sheet-property-row" data-row="schedules"><span role="status">Reading automations…</span></div>;
    if(load.status==='error')return <div className="sheet-property-row" data-row="schedules"><span role="alert">{load.message} <Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:()=>setAttempt(value=>value+1)},event)}>Retry</Btn></span></div>;
    if(load.status==='empty')return <div className="sheet-property-row" data-row="schedules"><span className="sheet-property-copy">Automations<small>No automations yet. Automate from a canvas toolbar.</small></span></div>;
    return load.status==='loaded'&&(s.schedules||[]).map(t=><div className="sheet-property-row" data-row={'schedule.'+t.id} key={t.id}>
      <span className="sheet-property-copy">{t.title}<small>{t.daily?'Daily at '+t.time:t.time}</small></span>
      <div className="sheet-property-control"><D.Toggle variant="settings" label={t.title+' automation'} checked={!!t.enabled} onCheckedChange={value=>u.act(()=>api.setScheduleEnabled(t.id,value))}/>
        <Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.go('canvas',t.taskId||t.task_id||t.path)},event)}>Edit</Btn></div></div>);
  }

  function ConnectionDesignCards({programNotice,focused}) {
    const s=useData(),u=useApp();
    const [chosen,setChosen]=React.useState('');
    const open=(label,action)=><Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:action},event)}>{label}</Btn>;
    const live={
      // Design: Pair a phone = open the account's Studio on the phone and sign in with the same account (identity = account).
      // Opened that way (window.ARCHHUB_REMOTE), this row turns on notifications for that phone.
      phone:window.ARCHHUB_REMOTE?<Btn sm data-design="settings.phone" onClick={event=>executeAction('projects.controls.activate',{handler:()=>window.archhubPhonePush().then(()=>u.toast?.('This phone gets notifications.'))},event)}>Notify this phone</Btn>
        :<span className="sheet-account-state" data-design="settings.phone" title={'Sign in there with '+(s.profile?.email||'this account')}>Open api.archhub.io/studio</span>,
      mcp:<ToolServers/>,
      cockpit:<CockpitServer/>,
      // Design: Add a provider opens a dialog; keys go to Windows Credential Manager through My secrets.
      providerKeys:open('Add a provider',()=>u.show('My secrets')),
      // Design P1 row: each provider's model is agents[id].model in settings/router.json, the same value its agent profile edits.
      providerPrefs:(s.providers||[]).some(row=>row.models?.length)?<div className="sheet-list-rows">{s.providers.filter(row=>row.models?.length).map(row=><label className="sheet-list-row setting-row" data-setting={'Router.agents.'+row.id+'.model'} key={row.id}><span>{row.modelChanged&&<span className="changed" title="Changed">● </span>}{row.name}</span>
        <select aria-label={'Model for '+row.name} value={row.model||''} onChange={event=>u.act(()=>api.setProviderModel(row.id,event.target.value))}>{[...new Set([row.model,...row.models].filter(Boolean))].map(model=><option key={model}>{model}</option>)}</select>
        {row.modelChanged&&<button type="button" className="reset" aria-label={'Reset '+row.name+' model'} title={'Reset to '+(row.defaultModel||'the default model')} onClick={event=>{event.preventDefault();executeAction('projects.controls.activate',{handler:()=>u.act(()=>api.setProviderModel(row.id,null))},event);}}>Reset</button>}</label>)}</div>:<span>Every provider uses the default model.</span>
    };
    const hosts=s.hosts||[],accounts=(s.connections||[]).filter(row=>!row.host);
    const selected=hosts.find(host=>host.id===chosen);
    // Read from the installed programs: the same host records as the Programs tiles.
    const found=name=>{const row=hosts.find(host=>host.name===name);return <span>{row?[row.state||'Status unavailable',row.version||row.detail].filter(Boolean).join(' · '):'Not found on this PC'}</span>;};
    live.revitPaths=found('Revit');live.acadPaths=found('AutoCAD');
    const openrouter=s.router?.providers?.openrouter;
    live.openrouter=openrouter?<D.Toggle variant="settings" label="OpenRouter free models" checked={openrouter.enabled} onCheckedChange={value=>u.act(()=>api.setRouterSettings({providers:{openrouter:{...openrouter,enabled:value}}}))}/>:open('Read the model router',()=>u.act(()=>api.refreshRouter()));
    const followups=s.settings.find(row=>row.id==='Connections.Answer replies to agent messages');
    if(followups?.value===false)live.waFollowups=<><window.UI.Soon label="Answer replies to agent messages"><span>Off</span></window.UI.Soon><small>Enable by asking in your WhatsApp channel.</small></>;
    const socialProviders={LinkedIn:'linkedin',Instagram:'instagram',Facebook:'facebook',WhatsApp:'whatsapp',Telegram:'telegram',X:'x',TikTok:'tiktok',YouTube:'youtube'};
    function tiles(cardId,records,program) {
      const specs=areaCardSpecs.find(card=>card.id===cardId).rows;
      const byName=new Map(records.filter(row=>row.name).map(row=>[row.name,row]));
      const names=[...new Set([...specs.map(spec=>spec[1]),...byName.keys()])];
      return <div className="sheet-connection-tiles">{names.map(name=>{
        // A social account the cloud can connect stays clickable before the accounts read lands.
        const provider=program?'':socialProviders[name],record=byName.get(name)||(provider&&{id:provider,name,connected:false}),connected=program?['connected','listening'].includes(record?.state):Boolean(record?.connected);
        const status=record?(program?(record.state||'Status unavailable'):connected?(record.status||record.display_name||'Connected'):(record.status||record.blocker||'Not connected')):program?'Not found on this PC':'Not connected';
        // No record: a program the host probe did not find, or an account with no connection yet (Connect lists what can connect).
        const activate=()=>{if(provider&&!byName.has(name))api.refreshSocialConnections().catch(()=>{});return program?setChosen(chosen===record.id?'':record.id):!record?u.show('Connect'):record.credential?u.show('My secrets'):u.show(connected?'Connection':'Connect',{id:record.id,name:record.name});};
        return <button type="button" key={name} className="sheet-connection-tile" disabled={program&&!record} data-connected={connected} aria-label={name+' · '+status} title={specs.find(spec=>spec[1]===name)?.[2]} onClick={event=>executeAction('projects.controls.activate',{handler:activate},event)}>
          <span aria-hidden="true">{name[0]}</span><b>{name}</b><small>{status}</small></button>;
      })}</div>;
    }
    // A subscription whose agent this PC does not have: its own app is not installed here.
    for(const spec of areaCardSpecs.find(card=>card.id==='subs').rows)live[spec[0]]=<span role="status">{s.providers?.length?'Not found on this PC':'Checking…'}</span>;
    for(const provider of (s.providers||[]).filter(row=>typeof row.signIn==='boolean')){
      const status=provider.state==='not installed'?'Not installed':provider.signedIn===true?'Signed in':provider.signedIn===false?'Not signed in':'Installed · sign-in not checked';
      if(provider.state==='not supported')continue;
      live['sub.'+provider.name]=<><span>{status}</span>{provider.signIn&&provider.signedIn!==true&&open('Sign in',()=>u.act(()=>api.signInProvider(provider.id)))}</>;
    }
    const extras={
      progs:<>{programNotice}{selected&&<p aria-live="polite">{[selected.name,selected.document||selected.document_name||selected.detail||'No document reported',(selected.agents||[]).map(agent=>agent.name||agent).join(', ')].filter(Boolean).join(' · ')}</p>}</>,
    };
    return <AreaDesignCards area="Connections" focused={focused} live={live} extras={extras} bodies={{progs:tiles('progs',hosts,true),accts:tiles('accts',accounts,false)}}/>;
  }

  // Presentation only: all values and mutations remain with their Settings owners.
  // Settings › This PC › System graph (design sysGraphHTML): a read-only picture of the running app, never an editor.
  // Owners and their wires come from the System graph route; agents and programs from their own owners.
  const SYS_PAGE={'owner:canvas':'Projects','owner:library':'Library & Mods','owner:workshop':'Workshop','owner:router':'Models','owner:profiling':'Models',
    'owner:brokers':'Connections','owner:settings':'Look','owner:secrets':'Connections','owner:social':'Social','owner:community':'Access'};
  const SYS_ROUTES=['owner:workshop','owner:router','owner:settings','owner:library','owner:social'];  // the owners agents call first
  function SystemMap() {
    const s=useData(),u=useApp(),[load,setLoad]=React.useState({status:'waiting'}),[attempt,setAttempt]=React.useState(0),[sel,setSel]=React.useState('owner:workshop');
    React.useEffect(()=>{
      let current=true;setLoad({status:'waiting'});
      if(!(api.getSnapshot().hosts||[]).length)api.readHostAvailability().catch(()=>{});  // programs fill in when their owner answers
      budgetedRead('The System graph',()=>api.readSystemGraph()).then(graph=>{if(current)setLoad(!Array.isArray(graph?.nodes)?{status:'error',message:'The System graph route answered without its owners.'}:graph.nodes.length?{status:'loaded',graph:{nodes:graph.nodes,wires:graph.wires||[]}}:{status:'empty'});},
        error=>{if(current)setLoad({status:'error',message:error.message||String(error)});});
      return ()=>{current=false;};
    },[attempt]);
    if(load.status==='waiting')return <span role="status">Reading how the app is wired…</span>;
    if(load.status==='error')return <span role="alert">{load.message} <Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:()=>setAttempt(n=>n+1)},event)}>Retry</Btn></span>;
    if(load.status==='empty')return <span>The System graph route reported no owners.</span>;
    return load.status==='loaded'&&<SystemMapView graph={load.graph} s={s} u={u} sel={sel} setSel={setSel}/>;
  }
  // Design "System graph" dialog (Settings › This PC › System graph › Open full map): the same live map, full size.
  function SystemMapDialog() {
    const u=useApp();
    return <div className="cov-wide sysmap-dialog"><p className="cov-dsub">How the app is wired right now: agents, the owners that hold each kind of data, model routes and program brokers. A view, not an editor.</p>
      <SystemMap/>
      <footer className="cov-foot"><Btn onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.go('settings/System graph')},event)}>Open in Settings</Btn>
        <Btn p onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.close()},event)}>Close</Btn></footer></div>;
  }
  window.UI.SystemMapDialog=SystemMapDialog;
  function SystemMapView({graph,s,u,sel,setSel}) {
    const NW=150,NH=38,col=(x,list)=>list.map((n,i)=>({...n,x,y:24+i*52}));
    // Only the app's own nodes (the route's owners): a user's work never draws on the System graph.
    const owners=[...new Map(graph.nodes.filter(n=>n.application).map(n=>[n.id,n])).values()].map(n=>({id:n.id,t:n.title,k:n.kind||'Owner',st:'ok',d:'Stored in '+(n.params?.['stored in']||'its owner'),own:n.category,file:n.params?.['stored in']||'',page:SYS_PAGE[n.id]}));
    const presence={working:'Working',idle:'Idle',waiting:'Needs you',stopped:'Not running',unknown:'Status unknown'};
    const agents=col(16,(s.agents||[]).map(a=>({id:'agent:'+a.name,t:a.name,k:'Agent',st:a.gate==='missing'?'warn':['working','idle','waiting'].includes(a.presence)?'ok':'off',
      d:(presence[a.presence]||a.presence||'Status unknown')+' · gates '+(a.gate==='live'?'on':a.gate==='missing'?'missing':'not checked'),own:'Its own app on this PC',file:'',page:'Permissions'})));
    const routes=col(186,owners.filter(n=>SYS_ROUTES.includes(n.id))), stores=col(356,owners.filter(n=>!SYS_ROUTES.includes(n.id)));
    const programs=col(526,(s.hosts||[]).map(h=>{const on=['connected','listening'].includes(h.state);
      return {id:'host:'+h.id,t:h.name,k:'Program',st:on?'ok':'off',d:[h.state||'Status unavailable',h.version||h.detail].filter(Boolean).join(' · '),own:'Host brokers',file:'',page:'Connections'};}));
    const all=[...agents,...routes,...stores,...programs],at=id=>all.find(n=>n.id===id);
    const edges=[...agents.flatMap(a=>['owner:workshop','owner:canvas','owner:router'].map(b=>[a.id,b])),
      ...graph.wires.filter(w=>w.from!==w.to).map(w=>[w.from,w.to]),...programs.map(p=>['owner:brokers',p.id])].filter(([a,b])=>at(a)&&at(b));
    const n=at(sel)||routes[0]||all[0];
    const linked=id=>id===n.id||edges.some(([a,b])=>a===n.id&&b===id||b===n.id&&a===id);
    const height=Math.max(...all.map(x=>x.y))+NH+24;
    const path=(a,b)=>{const [l,r]=a.x<=b.x?[a,b]:[b,a],x1=l.x+NW,y1=l.y+NH/2,x2=r.x,y2=r.y+NH/2,m=(x1+x2)/2;return `M${x1},${y1} C${m},${y1} ${m},${y2} ${x2},${y2}`;};
    return <div className="sysmap" data-design="settings.sysgraph">
      <div className="sysmap-canvas" style={{height}}>
        <div className="sysmap-cols">{[[16,'Agents'],[186,'Routes and owners'],[356,'Owners and brokers'],[526,'Programs']].map(([x,label])=><span key={label} style={{left:x}}>{label}</span>)}</div>
        <svg className="sysmap-wires" viewBox={`0 0 692 ${height}`} aria-hidden="true">{edges.map(([a,b])=>{const p=at(a),q=at(b);
          return <path key={a+'>'+b} d={path(p,q)} className={(a===n.id||b===n.id?'on':'')+(q.st==='off'?' off':'')}/>;})}</svg>
        {all.map(x=><button type="button" key={x.id} data-sysmap-node={x.id} aria-pressed={x.id===n.id} className={'sysmap-node st-'+x.st+(x.id===n.id?' on':'')+(linked(x.id)?'':' dim')} style={{left:x.x,top:x.y}}
          onClick={event=>executeAction('projects.controls.activate',{handler:()=>setSel(x.id)},event)}><i/><b>{x.t}</b><em>{x.k}</em></button>)}
      </div>
      <aside className="sysmap-detail" aria-live="polite"><small>{n.k}</small><h4>{n.t}</h4><p>{n.d}</p>
        <div className="spread"><span>Owner</span><b>{n.own}</b></div>
        {n.file&&<div className="spread"><span>File</span><b className="mono">{n.file}</b></div>}
        <div className="spread"><span>State</span><b className={'st-'+n.st}>{n.st==='ok'?'Running':n.st==='warn'?'Needs a look':'Not running'}</b></div>
        {n.page&&<button type="button" className="dx-link" onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.go('settings/'+n.page)},event)}>Open its settings: {n.page}</button>}
        <p className="muted">A picture of the running app. Change things on their own settings page.</p></aside>
    </div>;
  }
  const pcCards = [
    { id:"theme", title:"Theme and colour", icon:"palette", family:"look", rows:[
      ["theme"],
      ["themeSet"],
      ["accent"],
      ["highContrast"],
      ["lookIO", "Share the look", "Copy your colours and sizes; paste them on another PC from the ⋯ menu", "action", "Copy the look"],
      ["bgPanel"],
      ["bgCanvas"],
      ["ink"],
    ] },
    { id:"size", title:"Size and density", icon:"eye", family:"look", rows:[
      ["uiScale"],
      ["textSize"],
      ["density"],
      ["reduceMotion"],
    ] },
    { id:"layout", title:"Panels", icon:"arrange", family:"look", rows:[
      ["layout", "Layout", "How panels are arranged when a task opens. Save your own from the layout button", "seg", ["Build", "Review", "Meeting"]],
      ["dockL", "Left panel width", "Drag the panel edge or set it here", "step", ""],
      ["dockR"],
      ["dockB", "Bottom panel height", "Drag the panel edge or set it here", "step", ""]
    ] },
    { id:"canvas", title:"Canvas", icon:"canvas", family:"look", rows:[
      ["grid"],
      ["snapGrid"],
      ["wireVis"],
      ["defaultZoom"],
      ["radius",null,null,null,null,true],
      ["row",null,null,null,null,true],
      ["wire",null,null,null,null,true],
      ["cyan",null,null,null,null,true],
      ["warn",null,null,null,null,true],
      ["ok",null,null,null,null,true],
      ["purple",null,null,null,null,true],
    ] },
    { id:"keys", title:"Keyboard", icon:"code", family:"look", rows:[
      ["shortcuts", "Keyboard shortcuts", "One shortcut per action, the same in menus and Ctrl K. Change any of them", "action", "Show all"]
    ] },
    { id:"pc", title:"Agents on this PC", icon:"shield", family:"check", rows:[
      ["gate.Claude Code", "Claude Code", "Stop and PreToolUse gates keep it inside your rules", "gate", ""],
      ["gate.Codex", "Codex", "Stop and PreToolUse gates keep it inside your rules", "gate", ""],
      ["gate.OpenCode", "OpenCode", "Stop and PreToolUse gates keep it inside your rules", "gate", ""],
      ["gate.Gemini CLI", "Gemini CLI", "Stop and PreToolUse gates keep it inside your rules", "gate", ""],
      ["gate.BABOOM", "BABOOM", "Stop and PreToolUse gates keep it inside your rules", "gate", ""],
      ["gate.Antigravity", "Antigravity", "Stop and PreToolUse gates keep it inside your rules", "gate", ""],
      ["retireAgents", "Forget idle agents after", "An agent that stopped reporting drops off the list", "range", ""]
    ] },
    { id:"files", title:"Workspaces and files", icon:"folder", family:"model", rows:[
      ["ws", "Workspace folder", "Workflow files travel with you; local paths stay editable", "folder", ""],
      ["sessions", "Default project folder", "Where new projects and workflows are saved as .archhub files", "folder", ""],
      ["wsPrivacy", "Workspace privacy", "Confidential and Secret never leave this PC; Secret also keeps learning private", "seg", ["Internal", "Confidential", "Secret"]],
      ["wsReadOnly", "Read-only for agents", "Agents read this workspace but never write to it", "bool", ""],
      ["wsRules", "Workspace rules", "Every agent in this workspace reads them; new Workshop nodes start from them", "text", ""],
      ["wsCloudPaths", "Cloud model paths", "Autodesk Docs:// or BIM 360:// prefixes for this workspace, one per line", "text", ""],
      ["canvasWs", "Workspaces a canvas can use", "Folders an agent on any canvas may open", "list", "Add workspace"],
      ["wsShareLearn", "Share what agents learn with the team", "Off when the workspace is Secret", "bool", ""],
      ["settingsScope", "Settings apply to", "Just you, or everyone who works in this workspace", "seg", ["User", "Workspace"]],
      ["activeWs", "Workspace whose settings apply", "Used when Settings apply to a workspace", "select", []]
    ] },
    { id:"privacy", title:"Privacy and keys", icon:"shield", family:"check", rows:[
      ["reviewShare", "Review before sharing", "Anything that leaves your PC waits for your Approve", "bool", ""],
      ["askTranscribe", "Ask before meeting transcription", "The meeting agent asks the room before it records", "bool", ""],
      ["secrets", "Protected connections", "Keys live in Windows Credential Manager, never in .archhub files or prompts", "list", "Add key"],
      ["auditLog", "What agents did", "Every write, send and approval with its receipt", "action", "Open"],
      ["retention", "Conversation retention", "Conversations become knowledge, then the transcript moves to the archive (still readable)", "select", ["20 days", "30 days", "90 days", "Keep"]],
      ["telemetry", "Send anonymous usage data", "Counts and timings only, never file contents", "bool", ""]
    ] },
    { id:"app", title:"The app", icon:"settings", family:"model", rows:[
      ["updMode", "Updates", "New versions install from main only", "select", ["Install when idle", "Ask me first", "Install when I quit"]],
      ["updChannel", "Channel", "Preview gets builds a day earlier", "seg", ["Stable", "Preview"]],
      ["updCheck", "Check for updates every", "Quietly, in the background", "range", ""],
      ["updIdle", "Install after you are idle for", "Only when no agent is running", "range", ""],
      ["tray", "Keep running in the tray", "Closing the window keeps agents and BABOOM running", "bool", ""],
      ["backups", "Backups kept", "Settings and .archhub files, before every update", "range", ""],
      ["backupTo", "Back up to", "Copies stay off this PC when it is not This PC", "select", ["This PC", "Office server", "OneDrive", "Google Drive"]],
      ["backupDir", "Backup folder", "Used when backing up to this PC", "folder", ""],
      ["backupLimit", "Backup space", "Oldest backups go first above it", "range", ""],
      ["backupNow", "Back up now", "One backup of settings and open files", "action", "Back up now"],
      ["cacheLimit", "Cache size", "Thumbnails, catalogue and docs kept offline", "range", ""],
      ["logKeep", "Keep logs for", "Then they are deleted", "range", ""],
      ["diagExport", "Diagnostics", "One file with logs and app health, no keys and no client data", "action", "Export diagnostics"],
      ["profileIO", "Settings profile", "Move all your settings to another PC", "action", "Export or import"]
    ] },
    { id:"sysgraph", title:"System graph", icon:"link", family:"agent", rows:[
      ["sysgraph", "How the app is wired now", "Read only. Agents, the owners that hold each kind of data, the model routes and the program brokers, wired the way they run right now. Click a node for its owner, file and state", "sysgraph", ""]
    ] }
  ];
  const designSearchRows=[...areaCardSpecs,...pcCards].flatMap(card=>{
    const area=card.area||'This PC', page=sheetAreas.find(item=>item.label===area).target;
    const fields=card.rows.map(([id,label,description,,options,advanced])=>({
      id:'design.'+card.id+'.'+id, field:id, card:card.id, group:card.title, page, area, label, description,
      options:Array.isArray(options)?options:[], advanced:!!advanced
    }));
    return [{id:'card.'+card.id,card:card.id,group:card.title,page,area,label:card.title},...fields];
  });
  const pcAnchors = {Look:'Theme and colour', Privacy:'Workspaces and files', Advanced:'Workspaces and files', System:'Agents on this PC', 'System graph':'Agents on this PC', 'Updates & About':'The app', Dependencies:'Dependencies', 'Interface studio':'Theme and colour'};
  // This PC rows -> their owner row id (the join; label, help and options are the owner's).
  const pcOwnerIds = Object.fromEntries([
    ['theme', 'Theme'], ['themeSet', 'Theme set'], ['accent', 'Accent colour'], ['highContrast', 'High contrast'],
    ['bgPanel', 'Panel colour'], ['bgCanvas', 'Canvas colour'], ['ink', 'Text colour'], ['uiScale', 'UI scale'],
    ['textSize', 'Text scale'], ['density', 'Density'], ['reduceMotion', 'Reduce motion'], ['dockR', 'Inspector width'],
    ['grid', 'Canvas grid'], ['snapGrid', 'Snap to grid'], ['wireVis', 'Wires'], ['defaultZoom', 'Default zoom'],
    ['radius', 'Node radius'], ['row', 'Row spacing'], ['wire', 'Wire width'],
    ['cyan', 'Event socket colour'], ['warn', 'Number socket colour'], ['ok', 'File socket colour'], ['purple', 'Yes / no socket colour']
  ].map(([id, owner]) => [id, 'Appearance.' + owner]));
  function pcOwner(settings, spec) {
    if(pcOwnerIds[spec[0]])return settings.find(row=>row.id===pcOwnerIds[spec[0]]);
    return spec[1]?settings.find(row=>row.id==='Appearance.'+spec[1])||settings.find(row=>row.label===spec[1] && row.page==='Appearance'):undefined;
  }
  // A card row is [id] when a settings owner holds it: its owner row (joined by storage key) gives the label, help,
  // type, options and design control. Only rows no owner holds yet keep their own text here.
  function cardOwner(settings, area, spec) {
    if(area==='This PC')return pcOwner(settings, spec);
    const pages=sheetAreas.find(item=>item.label===area)?.pages||[], id=spec[0];
    const keys=[id,'agents.'+id,'profile'+id[0].toUpperCase()+id.slice(1)];
    return settings.find(row=>pages.includes(row.page)&&keys.includes(row.storageKey));
  }
  function specText(settings, area, spec) {
    const owner=cardOwner(settings, area, spec);
    return {owner, label:owner?.label??spec[1]??'', help:owner?.help??spec[2]??'',
      presentation:owner?owner.presentation:spec[3], unit:owner?.unit??(spec[3]==='step'?spec[4]:undefined),
      options:owner?.options??(Array.isArray(spec[4])?spec[4]:[])};
  }
  // Agents on this PC: the runtime each gate row reports on (workshop_live.live_agents 'app').
  const GATE_APPS={'Claude Code':'claude',Codex:'codex',OpenCode:'opencode','Gemini CLI':'gemini',BABOOM:'baboom',Antigravity:'antigravity'};
  function AgentSetupButton({name,gates=false}) {
    const u=useApp(),id=GATE_APPS[name],label=gates?'Set up gates':'Connect';
    if(!['claude','codex','opencode','gemini'].includes(id))return <window.UI.Soon label={name+' '+label}><span className="sheet-action secondary" aria-disabled="true">{label}</span></window.UI.Soon>;
    return <Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.show('Agent channel',{id,name})},event)}>{label}</Btn>;
  }
  // Settings > Updates: one choice over the two update owner values (application_update.default_update_policy).
  const UPDATE_MODES={'Install when idle':[true,true],'Ask me first':[false,true],'Install when I quit':[true,false]};
  function UpdateModeControl({label,options}) {
    const u=useApp();
    const [load,setLoad,retry]=useOwnerRead('App settings',readAppSettings,appSettingsShape,{saved:{}},null);
    if(load.status==='waiting')return <span role="status">Reading…</span>;
    if(load.status==='error')return <ReadRefused load={load} retry={retry}/>;
    // empty: nothing saved yet, so both owner values are the app defaults (install automatically, also when idle).
    const auto=load.saved.update_auto_apply_on_quit!==false, idle=load.saved.update_install_when_idle!==false;
    const value=!auto?'Ask me first':idle?'Install when idle':'Install when I quit';
    const choose=async mode=>{const [a,i]=UPDATE_MODES[mode];await u.act(()=>api.setApplicationSetting('update_auto_apply_on_quit',a));const saved=await u.act(()=>api.setApplicationSetting('update_install_when_idle',i));if(saved)setLoad({status:'loaded',saved});};
    return <><select aria-label={label} value={value} onChange={event=>choose(event.target.value)}>{options.map(option=><option key={option}>{option}</option>)}</select>{load.status==='empty'&&<small className="muted">App default</small>}{load.status==='loaded'&&<small className="muted">Saved</small>}</>;
  }
  // One on/off owned by another settings owner: Review before sharing (hook permissions) and Read-only for agents
  // (the workspace's workspaces.json row). read() gives the owner's value; write(on) saves it and returns the new value.
  function OwnerSwitch({label,read,write,disabled=false,note=''}) {
    const u=useApp(),[load,setLoad,retry]=useOwnerRead(label,read,value=>({status:typeof value==='boolean'?'loaded':'empty',value:value===true}),{value:false},null);
    if(load.status==='waiting')return <span role="status">Reading…</span>;
    if(load.status==='error')return <ReadRefused load={load} retry={retry}/>;
    if(load.status==='empty')return <span role="status">The app reported no value. <Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:retry},event)}>Retry</Btn></span>;
    return <>{load.status==='loaded'&&<span className="visually-hidden" role="status">Read from the app</span>}{note&&<small className="muted">{note}</small>}<D.Toggle variant="settings" label={label} disabled={disabled} checked={load.value} onCheckedChange={value=>u.act(()=>write(value)).then(saved=>{if(typeof saved==='boolean')setLoad({status:'loaded',value:saved});})}/></>;
  }
  function WorkspaceCloudPaths({id,label}) {
    const u=useApp();
    const read=()=>id?api.readWorkspaceCloudBindings():Promise.resolve({workspaceCloudBindings:{}});
    const [load,setLoad,retry]=useOwnerRead('Cloud model paths',read,result=>({status:'loaded',paths:result.workspaceCloudBindings?.[id]?.cloud_paths||[]}),{paths:[]},null);
    if(load.status==='waiting')return <span role="status">Reading…</span>;
    if(load.status==='error')return <ReadRefused load={load} retry={retry}/>;
    const value=load.paths.join('\n');
    return <textarea key={JSON.stringify([id,load.paths])} aria-label={label} disabled={!id} rows={3} maxLength={16000}
      defaultValue={value} onBlur={event=>{
        const paths=event.target.value.split(/\r?\n/).map(path=>path.trim()).filter(Boolean);
        if(JSON.stringify(paths)!==JSON.stringify(load.paths))u.act(()=>api.setWorkspaceCloudBindings(id,{cloud_paths:paths})).then(result=>{
          if(result)setLoad({status:'loaded',paths:result.workspaceCloudBindings[id].cloud_paths});
        });
      }}/>;
  }
  // Conversation retention: days before an inactive transcript moves to the archive (still readable; nothing deleted).
  const RETENTION_DAYS={'20 days':20,'30 days':30,'90 days':90,Keep:0};
  function RetentionControl({label,options}) {
    const u=useApp();
    const [load,setLoad,retry]=useOwnerRead('App settings',readAppSettings,appSettingsShape,{saved:{}},null);
    if(load.status==='waiting')return <span role="status">Reading…</span>;
    if(load.status==='error')return <ReadRefused load={load} retry={retry}/>;
    const days=load.saved.conversation_retention_days??load.saved._defaults?.conversation_retention_days??20;
    const value=Object.keys(RETENTION_DAYS).find(key=>RETENTION_DAYS[key]===days)||days+' days';
    const choose=option=>u.act(()=>api.setApplicationSetting('conversation_retention_days',RETENTION_DAYS[option])).then(saved=>{if(saved)setLoad({status:'loaded',saved});});
    return <><select aria-label={label} value={value} onChange={event=>choose(event.target.value)}>{[...new Set([...options,value])].map(option=><option key={option} disabled={!(option in RETENTION_DAYS)}>{option}</option>)}</select>
      {load.status==='empty'&&<small className="muted">App default</small>}{load.status==='loaded'&&<small className="muted">Archived, never deleted</small>}</>;
  }
  const readReviewShare=()=>api.readPermissions().then(r=>(r?.permissions||r)?.reviewBeforeSharing);
  const writeReviewShare=on=>api.setPermissions({reviewBeforeSharing:on}).then(r=>(r?.permissions||r)?.reviewBeforeSharing);
  // Settings > The app: backup place, folder, Back up now and Diagnostics (settings_owner.maintenance_settings).
  function MaintenanceControl({id,label,options}) {
    const u=useApp(),[load,setLoad,retry]=useOwnerRead('Backup settings',()=>api.readMaintenance(),result=>({status:result?.maintenance?'loaded':'empty',held:result?.maintenance||null}),{held:null},null);
    if(load.status==='waiting')return <span role="status">Reading…</span>;
    if(load.status==='error')return <ReadRefused load={load} retry={retry}/>;
    if(load.status==='empty')return <span role="status">The app reported no backup settings. <Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:retry},event)}>Retry</Btn></span>;
    const shown=load.status==='loaded'&&<span className="visually-hidden" role="status">Read from the app</span>;
    const held=load.held, keep=result=>{if(result?.maintenance)setLoad({status:'loaded',held:{...held,...result.maintenance}});return result;};
    const save=(key,value)=>u.act(()=>api.setMaintenance(key,value)).then(keep);
    if(id==='backupTo')return <>{shown}<select aria-label={label} value={held.backupTo} onChange={event=>save('backupTo',event.target.value)}>{options.map(option=><option key={option}>{option}</option>)}</select></>;
    if(id==='backupDir')return <>{shown}<input aria-label={label} key={held.backupDir} defaultValue={held.backupDir} placeholder={held.defaultBackupDir} onBlur={event=>{const v=event.target.value.trim();if(v!==held.backupDir)save('backupDir',v);}} onKeyDown={event=>{if(event.key==='Enter')event.currentTarget.blur();}}/></>;
    if(id==='backupNow')return <>{shown}<Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.act(api.backUpNow).then(keep).then(r=>{if(r?.maintenance)u.setToast('Backed up to '+r.maintenance.lastBackup.path);})},event)}>Back up now</Btn>{held.lastBackup&&<small className="muted" title={held.lastBackup.path}>Last: {new Date(held.lastBackup.at).toLocaleString([], window.UI.zoned())}</small>}</>;
    return <>{shown}<Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.act(api.exportDiagnostics).then(r=>{if(r?.maintenance)u.setToast('Diagnostics saved to '+r.maintenance.diagnostics);})},event)}>Export diagnostics</Btn></>;
  }
  // Share the look: the Look rows as one JSON on the clipboard; Paste applies each through its own owner.
  // Design: Copy the look sits on the row; Paste the look sits in the Settings ⋯ menu.
  function LookTransfer({paste=false}) {
    const s=useData(),u=useApp();
    const look=()=>Object.fromEntries(s.settings.filter(row=>row.page==='Appearance'&&String(row.id).startsWith('Appearance.')).map(row=>[row.id,row.value]));
    const copy=async()=>{await navigator.clipboard.writeText(JSON.stringify({format:'archhub.look',version:1,values:look()},null,1));u.setToast('Look copied. Paste it on another PC from Share the look.');};
    const pasteLook=async()=>{
      const held=JSON.parse(await navigator.clipboard.readText());
      if(held?.format!=='archhub.look'||held.version!==1||!held.values||typeof held.values!=='object')throw Error('Copy a look from Share the look first.');
      const known=new Set(s.settings.map(row=>row.id));
      for(const [id,value] of Object.entries(held.values))if(known.has(id)&&String(id).startsWith('Appearance.'))await api.setSetting(id,value);
      u.setToast('Look applied.');
    };
    return paste?<Btn sm ghost onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.act(pasteLook)},event)}>Paste the look</Btn>:<Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.act(copy)},event)}>Copy the look</Btn>;
  }
  // Panels: the user's one dock layout (settings_owner.dock_layout through dock.jsx), set from here.
  function DockLayoutControl({id,label,options}) {
    const s=useData(),u=useApp(),M=window.UI.dockModel;
    if(!M?.save)return <span role="status">Reading the panel layout…</span>;  // dock.jsx loads with the studio
    const layout=M.current(s.dockLayout?.layout);
    const save=next=>u.act(()=>M.save(next));
    if(id==='layout'){const name=M.presetName(layout).replace(' (changed)','');
      return <span className="sheet-segments" role="group" aria-label={label}>{options.map(option=><button type="button" key={option} aria-pressed={name===option} onClick={event=>executeAction('projects.controls.activate',{handler:()=>save(M.presetLayout(option,window.innerWidth))},event)}>{option}</button>)}</span>;}
    const bottom=id==='dockB', range=bottom?M.BOTTOM:M.LEFT, value=bottom?layout.bottom?.h:layout.left.w;
    if(bottom&&!layout.bottom)return <span className="muted">Drag a panel to the bottom edge to open the bottom panel</span>;
    return <span className="sheet-stepper"><input type="number" aria-label={label} min={range.min} max={range.max} step={10} key={value} defaultValue={value} onBlur={event=>{const v=event.target.valueAsNumber;if(event.target.validity.valid&&v!==value)save(bottom?M.setBottomHeight(layout,v):M.setLeftWidth(layout,v));}} onKeyDown={event=>{if(event.key==='Enter')event.currentTarget.blur();}}/><span>px</span></span>;
  }
  function UpcomingControl({spec}) {
    const s=useData(),u=useApp(),[,label,,type,options]=spec;
    // No Projects or Look row from the Settings owner means its read has not answered (or failed), not that the row
    // is unbuilt: say so with Retry instead of marking every row "Coming soon".
    if(!(s.settings||[]).some(row=>/^(Projects|Appearance)\./.test(row.id)))
      return <span className="sheet-owner-unread" role="status" data-design="settings.unread">{s.controlErrors?.settings||'Settings not read yet'} <Btn sm aria-label={'Retry reading '+label} onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.act(()=>api.refreshSettingsControls())},event)}>Retry</Btn></span>;
    let control;
    switch(type){
      case 'seg': control=<div className="sheet-segments" role="group" aria-label={label}>{options.map(option=><button type="button" disabled key={option} onClick={event=>executeAction('projects.controls.activate',{handler:()=>{}},event)}>{option}</button>)}</div>; break;
      case 'select': control=<select disabled aria-label={label}>{options.map(option=><option key={option}>{option}</option>)}</select>; break;
      case 'step': case 'range': control=<input disabled type="range" aria-label={label}/>; break;
      case 'color': control=<input disabled type="color" aria-label={label}/>; break;
      case 'bool': control=<D.Toggle disabled variant="settings" label={label} checked={false} onCheckedChange={()=>{}}/>; break;
      case 'text': control=<input disabled aria-label={label}/>; break;
      case 'date': control=<input disabled type="date" aria-label={label}/>; break;
      default: control=<span className="sheet-action secondary" aria-disabled="true">{options||({gate:'Manage gates',folder:'Choose a folder'}[type])||label}</span>;
    }
    return <window.UI.Soon label={label}>{control}</window.UI.Soon>;
  }
  function PcSettingsCards({page,advanced,setAdvanced,additional,requested}) {
    const s=useData(),u=useApp();
    const workspace=(s.workspaces||[]).find(w=>w.id===s.activeWorkspace);
    const policy=workspace?.policy||{};  // its row in settings/workspaces.json
    const destination=s.settingsDestination;
    const scopeDisabled=!destination||s.settingsScopePending;
    const chooseScope=(scope,id=undefined)=>u.act(()=>api.setSettingsScope(scope,destination,id));
    const selectWorkspace=event=>chooseScope('Workspace',event.target.value);
    const actButton=(text,handler,title=undefined)=><Btn sm title={title} onClick={event=>executeAction('projects.controls.activate',{handler},event)}>{text}</Btn>;
    function control(spec) {
      const id=spec[0], {owner,label,options,presentation}=specText(s.settings,'This PC',spec);
      if(id==='accent'&&owner){
        const choose=color=>u.act(()=>api.setSetting(owner.id,color,destination));
        return <div className="sheet-accent-swatches" role="group" aria-label={label} data-setting={owner.id}>
          {['#d97757','#e5b25a','#7ec18e','#5fb3b3','#7898d6','#a98cd6'].map(color=><button type="button" key={color} aria-label={label+' '+color} aria-pressed={String(owner.value).toLowerCase()===color} disabled={scopeDisabled} style={{'--swatch':color}} onClick={event=>executeAction('projects.controls.activate',{handler:()=>choose(color)},event)}/>)}
          <label><input type="color" aria-label={'Pick '+label} value={owner.value} disabled={scopeDisabled} onChange={e=>choose(e.target.value)}/><span>{owner.value}</span></label>
          {isChangedOwner(owner)&&<Btn sm ghost aria-label={'Reset '+label} disabled={scopeDisabled} onClick={event=>executeAction('sharedUI.Reset.21',{api,row:owner,u,destination},event)}>Reset</Btn>}
        </div>;
      }
      if(owner&&presentation==='color'){
        const choose=color=>u.act(()=>api.setSetting(owner.id,color,destination));
        return <div className="sheet-accent-swatches" role="group" aria-label={label} data-setting={owner.id}>
          <label><input type="color" aria-label={'Pick '+label} value={owner.value} disabled={scopeDisabled} onChange={e=>choose(e.target.value)}/><span>{owner.value}</span></label>
          {isChangedOwner(owner)&&<Btn sm ghost aria-label={'Reset '+label} disabled={scopeDisabled} onClick={event=>executeAction('sharedUI.Reset.21',{api,row:owner,u,destination},event)}>Reset</Btn>}
        </div>;
      }
      if(owner)return <SettingControl row={owner} raw={advanced} presentation={presentation==='seg'&&id!=='theme'?'seg':undefined}/>;
      switch(id) {
        case 'shortcuts': return actButton('Show all',()=>u.show('Keyboard shortcuts'));
        case 'sessions': return actButton(shortPath(s.sessionsFolder||'Choose a folder'),()=>u.act(api.chooseDefaultSessionsFolder),s.sessionsFolder);
        case 'ws': return actButton(shortPath(workspace?.path||workspace?.folder||'Choose a folder'),()=>u.act(api.addWorkspace),workspace?.path||workspace?.folder);
        case 'wsCloudPaths': return <WorkspaceCloudPaths key={workspace?.id||''} id={workspace&&!workspace.builtIn?workspace.id:''} label={label}/>;
        case 'wsPrivacy': case 'wsRules': case 'wsShareLearn': {
          const key={wsPrivacy:'privacy',wsRules:'rules',wsShareLearn:'shareLearning'}[id];
          const save=value=>u.act(()=>api.setWorkspaceRules(workspace.id,{[key]:value}));
          const unavailable=!workspace || workspace.builtIn || workspace.privacy==='public';
          if(id==='wsPrivacy')return <select disabled={unavailable} aria-label={label} value={policy.privacy||''} onChange={e=>save(e.target.value)}><option value="" disabled>Choose privacy</option>{options.map(item=><option key={item}>{item}</option>)}</select>;
          if(id==='wsRules')return <textarea key={JSON.stringify([workspace?.id,policy.rules])} aria-label={label} disabled={unavailable} defaultValue={policy.rules||''} maxLength={16000} onBlur={e=>{if(e.target.value!==(policy.rules||''))save(e.target.value);}}/>;
          return <input type="checkbox" role="switch" aria-label={label} disabled={unavailable||policy.privacy==='Secret'} checked={!!policy.shareLearning} onChange={e=>save(e.target.checked)}/>;
        }
        case 'canvasWs': return <details className="ah-disclosure"><summary>Manage workspaces</summary><WorkspaceRows/></details>;
        case 'settingsScope': return <select aria-label={label} disabled={scopeDisabled} value={s.settingsScope||'User'} onChange={e=>chooseScope(e.target.value)}>{['User','Workspace','Session'].map(item=><option key={item} disabled={item!=='User'&&!s.settingsScopes?.[item]}>{item}</option>)}</select>;
        case 'activeWs': return <select aria-label={label} disabled={scopeDisabled} value={s.settingsScope==='Workspace'?destination?.workspace||'':''} onChange={selectWorkspace}><option value="" disabled>Choose a workspace</option>{(s.workspaces||[]).filter(w=>!w.builtIn&&w.available!==false).map(w=><option value={w.id} key={w.id}>{w.name}</option>)}</select>;
        case 'secrets': return actButton('Manage protected connections',()=>u.go('settings/Connections'));
        case 'auditLog': return actButton('Open',()=>u.show('Receipts'));
        case 'profileIO': return actButton('Export or import',()=>u.show('Settings profile'));
        case 'sysgraph': return <SystemMap/>;
        case 'lookIO': return <LookTransfer/>;
        case 'layout': case 'dockL': case 'dockB': return <DockLayoutControl id={id} label={label} options={options}/>;
        case 'updMode': return <UpdateModeControl label={label} options={options}/>;
        case 'backupTo': case 'backupDir': case 'backupNow': case 'diagExport': return <MaintenanceControl id={id} label={label} options={options}/>;
        case 'telemetry': return <span className="muted">Off · ArchHub sends no usage data</span>;
        case 'reviewShare': return <OwnerSwitch label={label} read={readReviewShare} write={writeReviewShare}/>;
        case 'retention': return <RetentionControl label={label} options={options}/>;
        case 'wsReadOnly': {
          const id=workspace&&!workspace.builtIn?workspace.id:'';
          return <OwnerSwitch key={id} label={label} disabled={!id} note={id?'':'Choose a registered workspace first'}
            read={()=>id?api.readWorkspaceAccess().then(r=>r.readOnlyWorkspaces.includes(id)):Promise.resolve(false)}
            write={on=>api.setWorkspaceReadOnly(id,on).then(r=>r.readOnlyWorkspaces.includes(id))}/>;
        }
        case 'askTranscribe': return <><span className="muted">Always on · transcription starts only after everyone agrees</span>{actButton('Open Meetings',()=>u.go('meetings'))}</>;
      }
      if(id.startsWith('gate.')){
        const agent=(s.agents||[]).find(a=>a.name===label);
        // Design 'gate' row: one pill for the state, and Install gates only where a gate is missing.
        if(agent?.gate==='live')return <Chip c={A.ok}>Gates on</Chip>;
        const live=(s.liveAgents||[]).find(a=>a.app===GATE_APPS[label]||a.name===label);
        if(!agent&&!live)return <Chip c={A.inkSoft}>Not running on this PC</Chip>;
        return <><Chip c={A.warn}>{agent?.gate==='missing'?'Stop gate missing':'Gates '+(live?.governance||'not checked')}</Chip><AgentSetupButton name={label} gates/></>;
      }
      if(APP_SETTING_ROWS[id])return <AppSettingControl id={id} label={label}/>;
      return <UpcomingControl spec={spec}/>;
    }
    const isChangedOwner=row=>!!row && window.UI.settingOverridden(row);
    // Design order: ... The app, Dependencies, System graph.
    return pcCards.flatMap(card=>{
      const visible=card.rows.filter(spec=>!spec[5]||advanced||isChangedOwner(pcOwner(s.settings,spec)));
      return [card.id==='sysgraph'&&window.UI.DependenciesSection&&<window.UI.DependenciesSection key="dependencies"/>,<section key={card.id} data-design-section={card.title} className={'sheet-pc-card sheet-owner-card pc-'+card.id+(card.id==='sysgraph'?' sheet-card-wide':'')}><header className="sheet-card-head"><span className={'sheet-card-icon fam-'+card.family}><window.AHIcon name={card.icon} size={12}/></span><h3>{card.title}</h3></header>
        {card.id==='sysgraph'&&<div className="sheet-card-acts">{actButton('Open full map',()=>u.show('System graph'))}</div>}
        {visible.map(spec=><div className={'sheet-property-row'+(['theme','themeSet','accent','density','layout'].includes(spec[0])?' sheet-property-visual':'')+(spec[0]==='sysgraph'?' sheet-property-full':'')} data-row={spec[0]} key={spec[0]}>{(({label,help})=><span className="sheet-property-copy">{label}<small>{help}</small></span>)(specText(s.settings,'This PC',spec))}<div className="sheet-property-control">{control(spec)}</div></div>)}
        {visible.length<card.rows.length&&actButton((card.rows.length-visible.length)+' more',()=>setAdvanced(true))}
        {additional[card.title]?.length>0&&<details className="ah-disclosure" open={advanced||undefined}><summary>More controls</summary>{additional[card.title].map(row=><SettingControl key={row.id} row={row} raw={advanced}/>)}</details>}
      </section>];
    });
  }
  const pageLabels = {BABOOM:'Models & BABOOM', Appearance:'Look', Privacy:'Workspaces & privacy', 'System graph':'System'};
  // Settings › Agents › Checks changed outside ArchHub: every agent hook hashed against the set you approved (hook_drift).
  function HookDrift() {
    const s=useData(),u=useApp(),watching=s.settings.find(row=>row.id==='Agents.Watch agent checks for outside changes')?.value;
    const show=result=>{const drift=result?.hookDrift;
      const rows=drift?[...drift.added.map(row=>[row,'added']),...drift.changed.map(row=>[row,'changed']),...drift.removed.map(row=>[row,'removed'])]:[];
      return !drift?{status:'error',message:'The hook check did not answer.'}:{status:rows.length||drift.state==='no-baseline'?'loaded':'empty',drift,rows};};
    const [load,setLoad,retry]=useOwnerRead('Agent checks',()=>api.readHookDrift(),show,{},watching);
    const accept=label=><Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.act(()=>api.acceptHookDrift()).then(result=>setLoad(show(result)),failure=>setLoad({status:'error',message:failure.message||String(failure)}))},event)}>{label}</Btn>;
    if(load.status==='waiting')return <span role="status">Reading…</span>;
    if(load.status==='error')return <ReadRefused load={load} retry={retry}/>;
    if(load.drift.state==='off')return <span className="muted">Off. Turn on Watch agent checks to see changes here.</span>;
    if(load.status==='empty')return <span>No check changed since you approved them.</span>;
    if(load.drift.state==='no-baseline')return <span>{load.drift.hooks} checks, none approved yet. {accept('Approve these checks')}</span>;
    return load.status==='loaded'?<div className="sheet-hook-drift">{load.rows.map(([row,how])=><div className="spread" key={row.id+how}><span title={row.source}>{row.event} · {row.command||row.source}</span><small>{how} outside ArchHub</small></div>)}{accept('Accept')}</div>:null;
  }
  // Settings › Agents › Programs agents may change: settings.json host_effects, one switch per program (read by every
  // host write and launch, native_host_tools._allow_effect).
  function HostEffects() {
    const u=useApp(),show=result=>Array.isArray(result?.hostEffects)?{status:result.hostEffects.length?'loaded':'empty',rows:result.hostEffects}:{status:'error',message:'The program switches did not answer.'};
    const [load,setLoad,retry]=useOwnerRead('Program switches',()=>api.readHostEffects(),show,{},null);
    if(load.status==='waiting')return <span role="status">Reading…</span>;
    if(load.status==='error')return <ReadRefused load={load} retry={retry}/>;
    if(load.status==='empty')return <span>No programs reported.</span>;
    return load.status==='loaded'?<div className="sheet-host-effects">{load.rows.map(row=><div className="spread" key={row.key} data-host-effect={row.key}><span>{row.name}</span><D.Toggle variant="settings" label={row.name} checked={row.on} onCheckedChange={value=>u.act(()=>api.setHostEffect(row.key,value)).then(result=>setLoad(show(result)),failure=>setLoad({status:'error',message:failure.message||String(failure)}))}/></div>)}</div>:null;
  }
  // Design Settings › Agents › Approvals (D-057): the run mode, the scope it applies to, the office lock and the
  // Always allow rules, read from and written to the one approval owner (settings_owner readApprovals).
  function ApprovalsCard() {
    const settings=useData();
    const [standingScope,setStandingScope]=React.useState('General'),[standingOwner,setStandingOwner]=React.useState('');
    const [saving,setSaving]=React.useState(false),[attempt,setAttempt]=React.useState(0),[load,setLoad]=React.useState({status:'waiting'});
    const shown=value=>({status:value?.modes?.length?'loaded':'empty',approvals:value});
    React.useEffect(()=>{
      let current=true;setLoad({status:'waiting'});
      budgetedRead('Approvals',()=>api.readApprovals()).then(value=>{if(current)setLoad(shown(value));},error=>{if(current)setLoad({status:'error',message:error.message});});
      return()=>{current=false;};
    },[attempt,settings.settingsScope,settings.settingsDestination?.session,settings.settingsDestination?.workspace]);
    const change=async operation=>{
      setSaving(true);
      try {const value=await operation();setLoad(shown(value));return value;}
      finally{setSaving(false);}
    };
    const {runAction,actionState,retryAction}=window.UI.useRegisteredActions(WIRE_DS_SETTINGS3_JSX_ACTIONS,{
      ApprovalsRefresh:()=>setAttempt(value=>value+1),
      StandingApproval:({action,value})=>change(()=>api.setStandingApproval(standingScope,standingOwner,action,value)),
      ApprovalsMode:mode=>change(()=>api.setApprovals(({User:'Everywhere',Workspace:'Project',Session:'Session'})[settings.settingsScope]||'Everywhere',mode)),
      ApprovalsScope:scope=>change(async()=>{await api.setSettingsScope(scope);return api.readApprovals();}),
      ApprovalsLock:on=>change(()=>api.setApprovalsLock(on)),
      ApprovalsRevoke:id=>change(()=>api.revokeApprovalRule(id)),
      ApprovalsProject:({id,on})=>change(()=>api.setProjectApproved(id,on))
    });
    const spec=Object.fromEntries(areaCardSpecs.find(card=>card.id==='approvals').rows.map(row=>[row[0],row]));
    const text=id=>specText(settings.settings||[],'Agents',spec[id]);
    const row=(id,control)=><div className="sheet-property-row" data-kind={spec[id][3]} data-row={id} key={id}>
      <span className="sheet-property-copy">{text(id).label}<small>{text(id).help}</small></span><div className="sheet-property-control">{control}</div></div>;
    if(load.status==='waiting')return <p role="status">Reading approvals…</p>;
    if(load.status==='error')return <div role="alert">{load.message}<Btn sm onClick={event=>runAction('settings.ds_settings3.ApprovalsRefresh',event)}>Retry approvals</Btn></div>;
    if(load.status==='empty')return <p>The approval owner reported no modes.</p>;
    const approvals=load.approvals;
    const inherited=action=>{
      let value=['read','local write','host-model read'].includes(action)?'Allow':'Ask',source='Registered workspace default';
      const take=(rows,label)=>{if(rows?.[action]){value=rows[action];source=label;}};
      if(standingScope!=='General')take(approvals.standing?.General,'General');
      if(standingScope!=='General')for(const id of approvals.projects.find(project=>project.id===standingOwner)?.workspaceChain||[]){
        if(standingScope==='Workspace'&&id===standingOwner)break;
        take(approvals.standing?.Workspace?.[id],'Workspace: '+(approvals.projects.find(project=>project.id===id)?.name||'registered folder'));
      }
      return action==='host-model read'?'Allow · read-only host queries':value+' · '+source;
    };
    return load.status==='loaded'&&<><window.UI.RegisteredActionStatus state={actionState} retry={retryAction}/>
      <div className="sheet-property-row" data-row="standingScope"><span className="sheet-property-copy">Standing approvals<small>Project overrides Workspace, which overrides General. Every action is recorded.</small></span>
        <div className="sheet-property-control"><label>Scope<select aria-label="Standing approval scope" value={standingScope} disabled={saving}
          onChange={event=>{setStandingScope(event.target.value);setStandingOwner('');}}>{['General','Workspace','Project'].map(level=><option key={level}>{level}</option>)}</select></label>
        {standingScope!=='General'&&<label>{standingScope}<select aria-label={'Standing approval '+standingScope.toLowerCase()} value={standingOwner} disabled={saving}
          onChange={event=>setStandingOwner(event.target.value)}><option value="">Choose a registered folder</option>{approvals.projects.map(project=><option key={project.id} value={project.id}>{project.name}</option>)}</select></label>}</div></div>
      {(approvals.actionClasses||[]).map(action=>{const values=standingScope==='General'?approvals.standing?.General:approvals.standing?.[standingScope]?.[standingOwner];
        const labels={'read':'Read','local write':'Local write in the workspace','host-model read':'Host-model read','host-model write':'Host-model write','send':'Send to others','publish':'Publish','delete':'Delete','spend':'Spend'};
        return <div key={action} className="sheet-property-row" data-row={'standing-'+action}><span className="sheet-property-copy">{labels[action]}<small>{action==='host-model read'?'Read-only model queries run without a card.':(['read','local write'].includes(action)?'Registered workspace default: Allow.':'Default: Ask. Allow only at the scope you choose.')}</small></span><div className="sheet-property-control"><select aria-label={labels[action]+' standing policy'} value={values?.[action]||'Inherit'} disabled={saving||action==='host-model read'||(standingScope!=='General'&&!standingOwner)}
          onChange={event=>runAction('settings.ds_settings3.StandingApproval',{action,value:event.target.value},event)}>{['Inherit','Allow','Ask'].map(value=><option key={value}>{value}</option>)}</select><small>{values?.[action]&&action!=='host-model read'?values[action]+' · '+standingScope:inherited(action)}</small></div></div>;})}
      {row('runMode',<div className="sheet-segments" role="group" aria-label={spec.runMode[1]}>{approvals.modes.map(mode=>
        <button type="button" key={mode} disabled={saving||approvals.locked} aria-pressed={approvals.selectedMode===mode}
          onClick={event=>runAction('settings.ds_settings3.ApprovalsMode',mode,event)}>{mode}</button>)}</div>)}
      {row('approvalScope',<div className="sheet-segments" role="group" aria-label={spec.approvalScope[1]}>{Object.entries({User:'Everywhere',Workspace:'This project',Session:'This session'}).map(([scope,label])=>
        <button type="button" key={scope} disabled={saving||(scope!=='User'&&!settings.settingsScopes?.[scope])} aria-pressed={settings.settingsScope===scope}
          onClick={event=>runAction('settings.ds_settings3.ApprovalsScope',scope,event)}>{label}</button>)}</div>)}
      {row('approvalLock',<D.Toggle variant="settings" label={spec.approvalLock[1]} checked={!!approvals.locked} disabled={saving||settings.settingsScope!=='User'||!approvals.canLock}
        onCheckedChange={on=>runAction('settings.ds_settings3.ApprovalsLock',on)}/>)}
      {row('approvalRules',approvals.alwaysAllow.length?<div>{approvals.alwaysAllow.map(rule=><div className="spread" key={rule.id}>
        <span>{rule.label} · always allowed in this {String(rule.scope).toLowerCase()} ({rule.ownerName})</span>
        <Btn sm disabled={saving} onClick={event=>runAction('settings.ds_settings3.ApprovalsRevoke',rule.id,event)}>Revoke</Btn></div>)}</div>
        :<span>Nothing is always allowed. Every step follows the mode above.</span>)}
      {row('approvedProjects',approvals.projects?.length?<div>{approvals.projects.map(project=><div className="spread" key={project.id} data-approved-project={project.name}>
        <span>{project.name}</span><D.Toggle variant="settings" label={project.name} checked={!!project.approved} disabled={saving||approvals.locked}
          onCheckedChange={on=>runAction('settings.ds_settings3.ApprovalsProject',{id:project.id,on})}/></div>)}</div>
        :<span>No projects yet. Add a project folder in Settings › Projects.</span>)}</>;
  }
  // Per-tool modes and workspace rules: parameters of the one decision every agent's hook runs.
  function Permissions({rulesOnly=false}) {
    const [saving,setSaving]=React.useState(false);
    const [p,setP]=React.useState(null),[tool,setTool]=React.useState('');
    const [attempt,setAttempt]=React.useState(0),[load,setLoad]=React.useState({status:'waiting'});
    React.useEffect(()=>{
      let current=true;setLoad({status:'waiting'});
      const shown=r=>{if(current){setP(r);setLoad({status:Object.keys(r.tools||{}).length?'loaded':'empty'});}};
      const reading=Promise.resolve().then(()=>api.readPermissions());
      budgetedRead('Permissions',()=>reading).then(shown,
        error=>{if(current)setLoad({status:'error',message:error.message});});
      // An answer that lands after the budget still shows: a slow first read is not a dead end behind Retry.
      reading.then(shown,()=>{});
      return()=>{current=false;};
    },[attempt]);
    const save=async values=>{
      setSaving(true);
      try {
        const result=await api.setPermissions(values);
        setP(result);
        setLoad({status:Object.keys(result.tools||{}).length?'loaded':'empty'});
        return result;
      } finally {setSaving(false);}
    };
    const {runAction,actionState,retryAction}=window.UI.useRegisteredActions(WIRE_DS_SETTINGS3_JSX_ACTIONS,{
      PermissionsRefresh:()=>setAttempt(value=>value+1),
      PermissionsSave:values=>save(values),
      PermissionsRemove:name=>{const next={...p.tools};delete next[name];return save({tools:next});},
      PermissionsAdd:()=>save({tools:{...p.tools,[tool.trim()]:'Ask'}}).then(r=>{setTool('');return r;})
    });
    if(load.status==='waiting')return <p role="status">Reading permissions…</p>;
    if(load.status==='error')return <div role="alert">{load.message}<Btn sm onClick={event=>runAction('settings.ds_settings3.PermissionsRefresh',event)}>Retry permissions</Btn></div>;
    const ruleModes=p.ruleModes||[];
    const rules=<fieldset className="sheet-workspace-rules"><legend>Workspace rules</legend>
      {Object.entries(p.rules||{}).map(([id,saved])=>{
        const schema=p.ruleCatalogue?.[id], title=schema?.title||p.ruleTitles?.[id]||id.replaceAll('-',' ');
        const rule=typeof saved==='string'?{state:saved}:saved;
        const change=patch=>runAction('settings.ds_settings3.PermissionsSave',{rules:{[id]:patch}});
        const textField=(label,value,patch,maxLength)=><label className="sheet-property-row" key={label}><span>{label}</span>
          <input key={value} aria-label={label} defaultValue={value} maxLength={maxLength} disabled={saving}
            onKeyDown={event=>{if(event.key==='Escape')event.currentTarget.value=value;if(event.key==='Enter')event.currentTarget.blur();}}
            onBlur={event=>{const next=event.currentTarget.value;event.currentTarget.value=value;if(next!==value)change(patch(next));}}/></label>;
        return <fieldset key={id}><legend>{schema?.standard&&<small>STD {schema.standard} · </small>}{title}</legend>
          <label className="sheet-property-row"><span>State</span><select aria-label={title} disabled={saving||!ruleModes.length} value={rule.state}
            onChange={event=>change(schema?{state:event.target.value}:event.target.value)}>
            {ruleModes.map(choice=><option key={choice}>{choice}</option>)}</select></label>
          {schema&&<><label className="sheet-property-row"><span>When broken</span><select disabled={saving} value={rule.onViolation}
            onChange={event=>change({onViolation:event.target.value})}>{(p.ruleViolations||[]).map(choice=><option key={choice}>{choice}</option>)}</select></label>
            {textField('Applies to',rule.appliesTo||'All agents',value=>({appliesTo:value}),400)}
            {Object.entries(schema.params||{}).map(([name,fallback])=>textField(name,rule.params?.[name]??fallback,value=>({params:{[name]:value}}),1000))}
          </>}
        </fieldset>;
      })}
      {!Object.keys(p.rules||{}).length&&<p>No workspace rules reported.</p>}
    </fieldset>;
    if(rulesOnly)return <><window.UI.RegisteredActionStatus state={actionState} retry={retryAction}/>{rules}</>;
    return <Card style={{padding:18}}><window.UI.RegisteredActionStatus state={actionState} retry={retryAction} /><h2>Permissions</h2>
      <p className="muted">Routine work in your own folders never asks. When an agent must ask is set in Approvals.</p>
      {load.status==='empty'&&<p>No tool modes yet: every tool follows the run mode.</p>}
      {load.status==='loaded'&&<table aria-label="Tool modes"><thead><tr><th>Tool</th><th>Mode</th><th /></tr></thead><tbody>{Object.entries(p.tools).map(([name,mode])=><tr key={name}><td>{name}</td><td><select aria-label={'Mode for '+name} value={mode} onChange={e=>runAction('settings.ds_settings3.PermissionsSave',{tools:{...p.tools,[name]:e.target.value}})}>{p.toolModes.map(m=><option key={m}>{m}</option>)}</select></td><td><Btn sm ghost aria-label={'Remove '+name} onClick={()=>runAction('settings.ds_settings3.PermissionsRemove',name)}>×</Btn></td></tr>)}</tbody></table>}
      <div className="flex"><input aria-label="Tool name or pattern" placeholder="Tool name, e.g. WebFetch or mcp__slack__*" value={tool} onChange={e=>setTool(e.target.value)} /><Btn sm disabled={!tool.trim()} onClick={event=>runAction('settings.ds_settings3.PermissionsAdd',event)}>Add tool</Btn></div>{rules}</Card>;
  }
  function Connections() {
    const s = useData(),
      u = useApp();
    const [filter, setFilter] = React.useState('All');
    const [attempt, setAttempt] = React.useState(0), [load, setLoad] = React.useState({status:'waiting'});
    React.useEffect(()=>{
      let current=true;
      setLoad({status:'waiting'});
      Promise.allSettled([['Accounts',api.refreshSocialConnections],['Programs',api.readHostAvailability],['Settings',api.refreshSettingsControls]].map(([name,read])=>budgetedRead(name,read))).then(results=>{
        if(!current)return;
        const errors=results.filter(r=>r.status==='rejected').map(r=>r.reason.message);
        setLoad({status:errors.length?'error':'loaded',message:errors.join(' ')});
      });
      return()=>{current=false;};
    },[s.profile?.id,attempt]);
    const connections = [...(s.hosts||[]).map(c=>({...c,id:'host:'+c.id,host:true,connected:['connected','listening'].includes(c.state)})), ...s.connections,
      ...s.secrets.filter(c=>!s.connections.some(row=>row.vault_entry===c.vault_entry&&c.vault_entry)).map(c=>({...c,id:'credential:'+c.id,credential:true}))];
    const status=load.status==='loaded'&&!connections.length?'empty':load.status;
    const group = c => c.host || ['Revit', 'AutoCAD', 'Rhino', '3ds Max', 'Office'].includes(c.name) ? 'Programs' : ['Instagram', 'Facebook', 'WhatsApp', 'Telegram', 'LinkedIn', 'X', 'TikTok', 'YouTube'].includes(c.name) ? 'Social' : 'Work apps';
    const {runAction, actionState, retryAction} = window.UI.useRegisteredActions(WIRE_DS_SETTINGS3_JSX_ACTIONS, {ConnectionsAction0: (g, event) => (() => setFilter(g))(event),
ConnectionsAction1: (c, event) => (() => c.host ? u.go(c.connected?'watcher':'settings/Dependencies') : c.credential ? u.show('My secrets') : c.connected ? u.show('Connection', {
              id: c.id
            }) : u.show('Connect', {
              id: c.id
            }))(event),ConnectionsAction2:()=>setAttempt(value=>value+1)});
    return <><window.UI.RegisteredActionStatus state={actionState} retry={retryAction} /><div className="grid">{status==='waiting'&&<p role="status">Reading programs and accounts…</p>}{s.hostsProbing&&status!=='waiting'&&<p role="status">Checking programs…</p>}{s.hostError&&<p role="alert">{s.hostError}</p>}{status==='error'&&<div role="alert">{load.message}<Btn sm onClick={event=>runAction('settings.ds_settings3.ConnectionsAction2',event)}>Retry Connections</Btn></div>}<div className="flex">{['All', 'Programs', 'Social', 'Work apps'].map(g => <Btn sm ghost key={g} aria-pressed={filter === g} onClick={event => runAction('settings.ds_settings3.ConnectionsAction0', g, event)}>{g}</Btn>)}</div><Card>{status==='loaded'&&<div style={{
          display: 'grid',
          gridTemplateColumns: '1fr 130px',
          padding: '14px 16px 8px',
          fontSize: 'calc(11px * var(--text-scale,1))',
          color: A.inkSoft
        }}><span>PROGRAM OR ACCOUNT</span><span /></div>}{connections.filter(c => filter === 'All' || group(c) === filter).map((c, i) => <div key={c.id} style={{
          display: 'grid',
          gridTemplateColumns: '1fr 130px',
          alignItems: 'center',
          padding: '8px 16px',
          borderTop: '1px solid ' + A.lineSoft
        }}><div className="flex"><span style={{
              width: 36,
              height: 36,
              borderRadius: 9,
              background: [A.blue, A.ok, A.purple, A.accent][i % 4],
              color: '#fff',
              display: 'grid',
              placeItems: 'center',
              fontWeight: 800
            }}>{c.name[0]}</span><div><h3>{c.name}</h3><span className="muted" style={{
                fontSize: 'calc(12px * var(--text-scale,1))'
              }}>{c.host ? c.detail||c.state : c.credential ? 'Saved in Windows Credential Manager' : c.connected ? c.display_name||'Connected to your account' : c.blocker||'Connect this account to use it'}{c.checked ? ' · checked' : ''}</span></div></div><div style={{
            justifySelf: 'end'
          }}><Btn sm onClick={event => runAction('settings.ds_settings3.ConnectionsAction1', c, event)}>{c.credential ? 'Details' : c.connected ? 'Open' : c.host?'Manage':'Connect'}</Btn></div></div>)}</Card>{status==='empty'&&<Empty>Connect an account or start a program with its ArchHub bridge, then refresh Connections.</Empty>}</div></>;
  }
  function ProjectRegister({workspace}) {
    const s = useData(), u = useApp();
    const register = workspace?.register;
    const [number, setNumber] = React.useState(register?.number || '');
    const [override, setOverride] = React.useState(register?.override || false);
    React.useEffect(()=>setNumber(register?.number||''),[register?.number]);
    React.useEffect(()=>setOverride(Boolean(register?.override)),[register?.override]);
    const [saving, setSaving] = React.useState(false);
    const [naming, setNaming] = React.useState(register?.namingRegister || '');
    const [issued, setIssued] = React.useState(register?.issuedRegister || '');
    const [destination, setDestination] = React.useState(register?.issuedDestination || '');
    const pickedProject = React.useRef(workspace?.id);
    pickedProject.current = workspace?.id;
    // A saved or switched register shows its owner value (a picked path comes back project-relative).
    React.useEffect(() => { setNaming(register?.namingRegister || ''); setIssued(register?.issuedRegister || ''); setDestination(register?.issuedDestination || ''); },
      [workspace?.id, register?.namingRegister, register?.issuedRegister, register?.issuedDestination]);
    const changed = register && (number !== register.number || override !== register.override
      || naming !== (register.namingRegister || '') || issued !== (register.issuedRegister || '') || destination !== (register.issuedDestination || ''));
    const saveRegister = async () => {
      if (saving) return;
      setSaving(true);
      try { await u.act(()=>api.updateProjectRegister(workspace,number,override,{namingRegister:naming.trim(),issuedRegister:issued.trim(),issuedDestination:destination.trim()})); } finally { setSaving(false); }
    };
    // A picked file fills the field; a cancelled pick leaves it as it was. Saving still goes through the owner.
    const [pick, setPick] = React.useState({state: 'empty', error: '', result: null, last: null});
    const pickRegister = async (key, title) => {
      setPick({state: 'waiting', error: '', result: null, last: [key, title]});
      try {
        const id = workspace?.id;
        const result = await api.pickProjectRegister(title, key === 'issuedDestination');
        if (id !== pickedProject.current) { setPick({state:'empty',error:'',result:null,last:null}); return null; }
        if (result.path) (key === 'namingRegister' ? setNaming : key === 'issuedDestination' ? setDestination : setIssued)(result.path);
        setPick({state: result.note ? 'error' : 'loaded', error: result.note || '', result, last: [key, title]});
        return result;
      } catch (failure) {
        setPick({state: 'error', error: failure.message || String(failure), result: null, last: [key, title]});
        return null;
      }
    };
    pick.retry = () => pick.last && pickRegister(...pick.last);
    const {runAction, actionState, retryAction} = window.UI.useRegisteredActions(WIRE_DS_SETTINGS3_JSX_ACTIONS, {SaveProjectRegister:saveRegister, PickProjectRegister:pickRegister, EditLocalClient:()=>u.act(()=>api.editLocalProjectClient(workspace.id))});
    const files = workspace?.registerFiles || {};
    const fileState = (key, value) => !value ? '' : value !== (register[key] || '') ? 'Checked when you save.'
      : files[key] === 'usable' ? 'Found in this project.' : files[key] === 'missing' ? 'File not found in this project folder.' : 'No longer a valid register path; choose it again.';
    const registerField = (key, label, value, setValue) => <div className="grid" data-register-field={key}>
      <label>{label}<input aria-label={label} value={value} maxLength={240} placeholder={key === 'issuedDestination' ? 'Optional folder inside this project' : 'A file inside this project folder'} onChange={event=>setValue(event.target.value)}/></label>
      <button type="button" className="sheet-action" aria-label={'Choose ' + label.toLowerCase()} onClick={event=>runAction('settings.ds_settings3.PickProjectRegister', key, 'Choose the ' + label.toLowerCase(), event)}>Choose…</button>
      {value && key !== 'issuedDestination' && <small role="status" data-register-state={value !== (register[key] || '') ? 'pending' : files[key] || 'refused'}>{fileState(key, value)}</small>}</div>;
    const fields=areaCardSpecs.find(card=>card.id==='register').rows;
    const controls={
      projNumber:<input aria-label="Project number" disabled={!register} value={number} maxLength={80} onChange={event=>setNumber(event.target.value)}/>,
      projOverride:<D.Toggle label="This project overrides office defaults" disabled={!register} checked={override} onCheckedChange={setOverride}/>,
      // The client name is kept by the desktop app's own editor on this PC, never in a shared file.
      projClient:<Btn sm aria-label="Edit local client" disabled={!register||!workspace?.nativeClientEditor} title={workspace?.nativeClientEditor?undefined:'Opens in the ArchHub desktop app'} onClick={event=>runAction('settings.ds_settings3.EditLocalClient',event)}>Edit client on this PC</Btn>,
      projConf:<select aria-label="Confidentiality" disabled={!register||workspace?.builtIn} value={workspace?.policy?.privacy||''} onChange={event=>{const privacy=event.target.value;return u.act(()=>api.setWorkspaceRules(workspace.id,{privacy}));}}>
        <option value="" disabled>Choose privacy</option>{['Internal','Confidential','Secret'].map(item=><option key={item}>{item}</option>)}</select>
    };
    const stage=s.settings.find(row=>row.id==='Projects.Stage');
    if(stage)controls.projStage=<SettingControl row={stage}/>;
    return <form aria-label="Edit project register" onSubmit={event=>{event.preventDefault();if(changed)runAction('settings.ds_settings3.SaveProjectRegister',event);}}>
      <window.UI.RegisteredActionStatus state={actionState} retry={retryAction}/>
      {fields.map(spec=><div key={spec[0]} className="sheet-property-row">{(({label,help})=><span className="sheet-property-copy">{label}<small>{help}</small></span>)(specText(s.settings,'Projects',spec))}
        <div className="sheet-property-control">{controls[spec[0]]||<UpcomingControl spec={spec}/>}</div></div>)}
      <div className="sheet-registered-project">
      <label className="sheet-property-row"><span className="sheet-property-copy">Registered project<small>Choose the project whose register you want to edit.</small></span><span className="sheet-property-control"><select aria-label="Registered project" value={workspace?.id || ''} onChange={event=>u.act(()=>api.selectWorkspace(event.target.value))}>
        <option value="" disabled>Choose a project</option>{s.workspaces.filter(row=>!row.builtIn && row.available !== false).map(row=><option key={row.id} value={row.id}>{row.name}</option>)}</select></span></label>
      {register&&<>        {registerField('namingRegister', 'Naming register', naming, setNaming)}
        {registerField('issuedRegister', 'Issued register', issued, setIssued)}
        {registerField('issuedDestination', 'Issued destination folder', destination, setDestination)}
        <small>The naming and issued-containers registers this project has adopted. ArchHub keeps only where they are, never their contents.</small>
        <div aria-live="polite">{pick.state === 'waiting' && <p role="status">Choose the file in the window that opened…</p>}
          {pick.state === 'error' && <div role="alert"><p>{pick.error}</p><window.UI.RegisteredActionStatus state={{status:'error',message:pick.error}} retry={()=>pick.retry()}/></div>}
          {pick.state === 'empty' && <span className="visually-hidden">No file chosen.</span>}
          {pick.state === 'loaded' && <span className="visually-hidden">{pick.result?.path ? 'Register chosen; save to keep it.' : 'Nothing chosen; the register is unchanged.'}</span>}</div>
</>}</div>
      {register&&<button type="submit" className="sheet-action" disabled={saving||!changed}>Save register</button>}
    </form>;
  }
  function WorkspaceRows({startNew=false}) {
    const s = useData(),
      u = useApp();
    // The list is read from its owner (settings/workspaces.json) when it opens; the boot read stops once the Canvas is in front.
    const [load,,retry]=useOwnerRead('Workspaces',()=>api.listWorkspaces(),list=>({status:Array.isArray(list)&&list.some(w=>!w.builtIn)?'loaded':'empty'}),{},null);
    const [newProject,setNewProject]=React.useState(Boolean(startNew)), [projectName,setProjectName]=React.useState(''),
      [projectParent,setProjectParent]=React.useState(''), [projectTemplate,setProjectTemplate]=React.useState(''), [templateSource,setTemplateSource]=React.useState(''), [creating,setCreating]=React.useState(false);
    const createProject=async()=>{
      if(creating)return;
      setCreating(true);
      try {
        const result=await u.act(()=>api.addWorkspace({create:true,parent:projectParent,name:projectName,template:projectTemplate,templateSource:projectTemplate==='Office project tree'?templateSource:''}));
        if(result?.root){setNewProject(false);setProjectName('');setTemplateSource('');setProjectTemplate('');}
      } finally {setCreating(false);}
    };
    const {runAction, actionState, retryAction} = window.UI.useRegisteredActions(WIRE_DS_SETTINGS3_JSX_ACTIONS, {WorkspaceRowsAction0: (event) => (() => u.pickWorkspace())(event),
WorkspaceRowsAction1: (w, event) => (async () => {
            const opened=await u.act(() => api.selectWorkspace(w.id));
            if(opened?.ok)u.go('home');
          })(event),
WorkspaceRowsAction2: (w, event) => (() => u.show('Workspace rules', {
            id: w.id
          }))(event),
WorkspaceRowsAction3: (w, event) => (() => u.confirm('Remove this workspace from the list?', () => api.removeWorkspace(w.id)))(event),
WorkspaceRowsAction4: (event) => (() => u.act(api.listWorkspaces))(event),
NewProject:()=>{
      // Settings › Projects › CDE folders › Projects folder: the registered folder new projects go into.
      const key=path=>String(path||'').replace(/[\/]+$/,'').toLowerCase(),root=key(s.settings.find(row=>row.id==='Projects.Projects folder')?.value);
      const home=root&&s.workspaces.find(w=>!w.builtIn&&w.available!==false&&key(w.folder)===root);
      if(home&&!projectParent)setProjectParent(home.id);
      setNewProject(value=>!value);
    }, CreateProject:createProject, CancelProject:()=>setNewProject(false), PickProjectTemplate:async()=>{const picked=await u.act(()=>api.chooseProjectTemplate());if(picked?.path)setTemplateSource(picked.path);}});
    return <><window.UI.RegisteredActionStatus state={actionState} retry={retryAction} /><Card><div className="spread" style={{
        padding: 16
      }}><div><h2>Workspaces</h2><small className="muted">Choose the folders ArchHub and your agents work in.</small></div><div className="flex"><Btn sm onClick={event=>runAction('settings.ds_settings3.NewProject',event)}>New project</Btn><Btn sm onClick={event => runAction('settings.ds_settings3.WorkspaceRowsAction0', event)}>Add workspace</Btn></div></div>{newProject&&<form className="row grid" aria-label="New project" onSubmit={event=>{event.preventDefault();runAction('settings.ds_settings3.CreateProject',event);}}><label>Project name<input aria-label="Project name" value={projectName} disabled={creating} onChange={event=>setProjectName(event.target.value)}/></label><label>Parent workspace<select aria-label="Parent workspace" value={projectParent} disabled={creating} onChange={event=>setProjectParent(event.target.value)}><option value="">Choose a registered folder</option>{s.workspaces.filter(w=>!w.builtIn&&w.available!==false).map(w=><option key={w.id} value={w.id}>{w.name}</option>)}</select></label><label>New project folders<select aria-label="New project folders" value={projectTemplate} disabled={creating} onChange={event=>setProjectTemplate(event.target.value)}><option value="">{s.workspaces.find(w=>w.id===projectParent)?.projectTemplate||'Parent default'}</option><option value="ISO 19650 CDE tree">ISO 19650 CDE tree (Settings › Projects › CDE folders)</option><option value="Office project tree">Office project tree</option></select></label>{projectTemplate==='Office project tree'&&<div><Btn sm disabled={creating} onClick={event=>runAction('settings.ds_settings3.PickProjectTemplate',event)}>Choose template folder</Btn><span role="status">{templateSource?'Template folder selected.':'Choose the approved template folder.'}</span><p>Copies folders only, outside the ArchHub workspace. Files and the source stay unchanged.</p></div>}<p>Existing folders stay as they are.</p><div className="flex"><button type="submit" className="sheet-action" onClick={event=>{event.preventDefault();runAction('settings.ds_settings3.CreateProject',event);}} disabled={creating||!projectName.trim()||!projectParent||(projectTemplate==='Office project tree'&&!templateSource)}>{creating?'Creating…':'Create project'}</button><Btn sm ghost disabled={creating} onClick={event=>runAction('settings.ds_settings3.CancelProject',event)}>Cancel</Btn></div></form>}<div className="row muted" role={s.workspaceHealth?.state === 'error' ? 'alert' : 'status'}>{s.workspaceHealth?.message || 'Reading workspaces…'}{s.workspaceHealth?.state === 'error' && <Btn sm ghost onClick={event => runAction('settings.ds_settings3.WorkspaceRowsAction4', event)}>Retry</Btn>}</div>{s.workspaceHealth?.recovery && <div className="row muted">{s.workspaceHealth.recovery.message}</div>}{load.status==='waiting'&&<p className="row muted" role="status">Reading workspaces…</p>}{load.status==='error'&&<ReadRefused load={load} retry={retry}/>}{(load.status==='loaded'||load.status==='empty')&&s.workspaces.map(w => <div key={w.id} className="spread row"><D.Toggle label={'Use ' + w.name} checked={(s.graph.workspaceIds || []).includes(w.id)} onCheckedChange={v => u.act(() => api.setGraphWorkspaces(v ? [...new Set([...(s.graph.workspaceIds || []), w.id])] : (s.graph.workspaceIds || []).filter(id => id !== w.id)))} /><div className="fill"><h3>{w.name}</h3><span className="muted" style={{
            fontSize: 'calc(12px * var(--text-scale,1))'
          }}>{w.folder} · {w.available === false ? 'Folder unavailable' : (s.workspaceHealth?.state === 'ready' || (s.workspaceHealth?.state === 'idle' && w.builtIn)) ? 'Ready' : 'Checking…'}</span></div><div className="flex"><Btn sm onClick={event => runAction('settings.ds_settings3.WorkspaceRowsAction1', w, event)}>Open</Btn><Btn sm ghost aria-label={'Privacy ' + w.name} title="Workspace privacy" onClick={event => runAction('settings.ds_settings3.WorkspaceRowsAction2', w, event)}><window.AHIcon name="shield" size={16} /></Btn>{!w.builtIn && w.removable !== false && <Btn sm ghost onClick={event => runAction('settings.ds_settings3.WorkspaceRowsAction3', w, event)}>Remove</Btn>}</div></div>)}{load.status==='empty' && !s.workspaces.some(w => !w.builtIn) && <Empty>No other workspaces yet.</Empty>}</Card></>;
  }
  function Account() {
    const s = useData(),
      u = useApp();
    const {runAction, actionState, retryAction} = window.UI.useRegisteredActions(WIRE_DS_SETTINGS3_JSX_ACTIONS, {AccountAction0: (event) => (() => u.act(api.syncAccount))(event),
AccountAction1: (event) => (() => s.profile.signedIn ? u.act(() => api.signIn(false)) : u.show('Sign in'))(event),
AccountAction2: (label, event) => (() => u.show(label))(event)});
    return <><window.UI.RegisteredActionStatus state={actionState} retry={retryAction} /><div className="account-overview">
      <section className="account-identity" aria-label="Your identity">
        <window.UI.UserAvatar size={64} />
        <div className="fill"><div className="flex"><h2>{s.profile.name}</h2><Chip c={s.profile.signedIn ? A.ok : A.inkSoft}>{s.profile.signedIn ? 'Signed in' : 'Signed out'}</Chip></div><p className="muted">{s.profile.email}</p><div className="account-sync"><span className="status-dot" /><span>{s.sync}</span><Btn sm ghost onClick={event => runAction('settings.ds_settings3.AccountAction0', event)}>Sync</Btn></div></div>
        <Btn sm ghost onClick={event => runAction('settings.ds_settings3.AccountAction1', event)}>{s.profile.signedIn ? 'Sign out' : 'Sign in with your browser'}</Btn>
      </section>
      <div className="account-shortcuts">{[['My profile','user','How you appear to your team'],['My secrets','shield','Your protected connections'],['My files','docs',s.files.length+' project files']].map(([label, icon, detail]) => <button className="account-shortcut" key={label} aria-label={label} onClick={event => runAction('settings.ds_settings3.AccountAction2', label, event)}><span className="account-shortcut-icon"><window.AHIcon name={icon} size={20} /></span><span className="fill"><b>{label}</b><small>{detail}</small></span><window.AHIcon name="arrow" size={15} /></button>)}</div>
      <window.UI.AccountIdentity />
      <WorkspaceRows />
    </div></>;
  }
  function Storage() {
    const s = useData(),
      u = useApp();
    const {runAction, actionState, retryAction} = window.UI.useRegisteredActions(WIRE_DS_SETTINGS3_JSX_ACTIONS, {StorageAction0: (event) => (() => u.act(api.archiveActivity))(event),
StorageAction1: (event) => (() => u.act(api.backUpNow))(event),
StorageAction2: (b, event) => (() => u.confirm('Prepare this verified backup for recovery?', () => api.rollBack(b.id)))(event)});
    return <><window.UI.RegisteredActionStatus state={actionState} retry={retryAction} /><Card style={{
      padding: 16,
      display: 'grid',
      gap: 12
    }}><h2>Where your work lives</h2><p className="muted">Workflows and settings stay with your account. Client work stays on this machine.</p><div className="flex">{api.supportsAction?.('archiveActivity') !== false && <Btn sm onClick={event => runAction('settings.ds_settings3.StorageAction0', event)}>Archive old activity</Btn>}<window.UI.Soon label="Cloud backup — coming"><Btn sm onClick={event => runAction('settings.ds_settings3.StorageAction1', event)}>Back up now</Btn></window.UI.Soon></div>{s.backups.map(b => <div className="spread" key={b.id}><span>{b.name}</span><Btn sm onClick={event => runAction('settings.ds_settings3.StorageAction2', b, event)}>Roll back</Btn></div>)}</Card></>;
  }
  // The one update card: current build, update state and Check for updates (api.checkForUpdates).
  function PreviousVersion() {
    const s=useData(),u=useApp(),[versions,setVersions]=React.useState(null),[build,setBuild]=React.useState(''),[error,setError]=React.useState('');
    const read=async()=>{try{setError('');setVersions(await api.listPublishedVersions());}catch(e){setError(e.message);}};
    return <section className="sheet-fields"><h3>Previous version</h3><p>The version you choose stays until you choose otherwise.</p>{s.update?.hotfixAvailable&&<Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.act(api.installHotfix)},event)}>Install fix</Btn>}{s.update?.hotfixNumber>0&&<Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.act(api.undoHotfix)},event)}>Undo hotfix</Btn>}
      {versions===null?<Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.act(read)},event)}>Show published versions</Btn>:<><select aria-label="Published version" value={build} onChange={e=>setBuild(e.target.value)}><option value="">Choose a version</option>{versions.map(v=><option key={v.build_id} value={v.build_id}>{v.build_id}</option>)}</select>
      <Btn sm disabled={!build} onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.act(()=>api.goBackToVersion(build))},event)}>Go back to this version</Btn>{!versions.length&&<p>No older published versions found.</p>}</>}{error&&<p role="alert">{error}</p>}</section>;
  }
  // Settings → System → Updates: the update card with its own action owner, so its failure shows here.
  const SHEET_ACTIONS = {'settings.sheet.Refresh':'Refresh'};
  function executeAction(...args) {return window.executeAction(...args);}
  // Board r1963: one-line value box; the full value lives in the tooltip.
  function SheetField({label,value,children,onClick,description,title,unit,named}) {
    const full=title ?? (typeof value==='string'?value:undefined);
    return <div className="sheet-field" data-unit={unit||undefined} data-named={named||undefined}><span>{label}{description&&<small>{description}</small>}</span><div>{children || (onClick ? <button className="button-reset sheet-value" title={full} onClick={event=>executeAction('projects.controls.activate',{handler:onClick},event)}>{value}</button> : <span className="sheet-value" title={full}>{value ?? 'Not reported'}</span>)}</div></div>;
  }
  const shortPath=folder=>{const parts=String(folder).split(/[\\/]/).filter(Boolean);return parts.length>2?'…\\'+parts.slice(-2).join('\\'):folder;};
  function SheetPreference({label,match,raw=false}) {
    const s=useData(),row=s.settings.find(match || (r=>r.label===label));
    // Every element acts or goes: a preference with no settings-owner row is not shown.
    if(!row)return null;
    const unit=row.id==='Appearance.Default zoom'?'%':'';const named=row.id==='Appearance.Text scale'&&row.value===100?'Default':'';
    return <SheetField label={label} unit={unit} named={named} description={({Theme:row.value==='System'?'Follow the operating system':'Choose the application theme','Text size':'Adjust interface text size','Reduce motion':'Limit interface animation',Grid:'Show the grid when a workflow opens','Default zoom':'Set the starting zoom for a workflow','Review before sharing':'Check anything before it leaves this computer','Ask before meeting transcription':'Ask before a meeting is transcribed'})[label]}><SettingControl row={row} raw={raw} /></SheetField>;
  }
  // Subscriptions he already pays for: each signs in through its own app or CLI, never a key typed here.
  // The person's own MCP servers: one field takes an address, a command or an mcp.json snippet.
  // A tool server whose sign-in service registers no app by itself: the client its provider gave him, and the return
  // address to register there. The secret goes to Credential Manager and is never read back into the window.
  function ToolServerClient({server}) {
    const u=useApp(),client=server.client,[id,setId]=React.useState(client.id),[secret,setSecret]=React.useState('');
    const save=()=>u.act(async()=>{const result=await api.setMcpClient(server.id,id.trim(),secret.trim(),client.sendsTo);setSecret('');return result;});
    return <form className="sheet-fields" aria-label={'Sign-in details for '+server.name} onSubmit={event=>{event.preventDefault();if(id.trim())save();}}>
      <small className="muted">{server.name} registers no app by itself. Create an app at its provider with this return address, then enter the client ID and client secret it gives you.</small>
      <label className="grid">Return address<input readOnly value={client.returnTo} onFocus={event=>event.target.select()}/></label>
      <label className="grid">Client ID<input value={id} maxLength={1024} autoComplete="off" spellCheck={false} onChange={event=>setId(event.target.value)}/></label>
      <label className="grid">Client secret<input type="password" value={secret} maxLength={1024} autoComplete="new-password" placeholder={client.saved?'Saved in Credential Manager':''} onChange={event=>setSecret(event.target.value)}/></label>
      {client.problem&&<small role="alert">{client.problem}</small>}
      <small>The secret will be sent to <b>{client.sendsTo}</b>. Enter it only if that is your provider's address.</small>
      <span><Btn sm disabled={!id.trim()||client.saved&&!secret.trim()} onClick={event=>executeAction('projects.controls.activate',{handler:save},event)}>Save and sign in</Btn></span></form>;
  }
  function ToolServers() {
    const s=useData(),u=useApp(),[text,setText]=React.useState(''),[load,setLoad]=React.useState({status:'waiting'}),[attempt,setAttempt]=React.useState(0);
    React.useEffect(()=>{let current=true;setLoad({status:'waiting'});budgetedRead('Tool servers',()=>api.refreshMcpServers()).then(rows=>{if(current)setLoad({status:rows?.length?'loaded':'empty'});},error=>{if(current)setLoad({status:'error',message:error?.message||'Could not read tool servers.'});});return()=>{current=false;};},[attempt]);
    const rows=(s.mcpServers||[]).filter(r=>!r.builtin);  // the built-in Cockpit server has its own row
    const signing=rows.some(r=>String(r.status).startsWith('Signing in'));  // it ends in the browser: read the row until it does
    React.useEffect(()=>{const pause=s.runtimeParameters?.session_poll_ms;if(!signing||!(pause>0))return;const timer=setInterval(()=>api.refreshMcpServers().catch(error=>setLoad({status:'error',message:error?.message||'Could not read tool servers.'})),pause);return()=>clearInterval(timer);},[signing,s.runtimeParameters?.session_poll_ms]);
    const wants=r=>r.client&&r.enabled&&!String(r.status).startsWith('Signing in')&&(!r.signedIn||String(r.status).startsWith('Sign'));
    const row=r=><React.Fragment key={r.id}><div className="spread row"><span><b>{r.name}</b><small className="muted" style={{display:'block'}}>{r.where}{r.secrets?' · '+r.secrets+(r.secrets>1?' keys':' key')+' in Credential Manager':''}</small><small style={{display:'block'}}>{r.status}</small></span><span className="flex">{(r.client?r.client.saved&&wants(r):r.status==='Sign in needed')&&<Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.act(()=>api.signInMcpServer(r.id))},event)}>Sign in</Btn>}{String(r.status).startsWith('Signing in')&&<Btn sm aria-label={'Cancel the sign-in of '+r.name} onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.act(()=>api.cancelMcpSignIn(r.id))},event)}>Cancel</Btn>}<Btn sm ghost disabled={!r.enabled} onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.act(()=>api.discoverMcpTools(r.id))},event)}>Check</Btn><D.Toggle label={(r.enabled?'Switch off ':'Switch on ')+r.name} checked={r.enabled} onCheckedChange={on=>u.act(()=>api.setMcpServerEnabled(r.id,on))} /><Btn sm ghost aria-label={'Remove '+r.name} onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.act(()=>api.removeMcpServer(r.id))},event)}>Remove</Btn></span></div>{wants(r)&&<ToolServerClient server={r}/>}</React.Fragment>;
    return <div className="sheet-tool-servers">{load.status==='waiting'&&<p role="status">Reading tool servers…</p>}{load.status==='error'&&<div role="alert">{load.message}<Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:()=>setAttempt(value=>value+1)},event)}>Retry tool servers</Btn></div>}{load.status==='empty'&&<p>No tool servers yet.</p>}{load.status==='loaded'&&<div className="sheet-fields">{rows.map(row)}</div>}<textarea aria-label="Add a tool server" rows={3} placeholder={'https://… · npx -y @scope/server · {"mcpServers": {…}}'} value={text} onChange={event=>setText(event.target.value)} /><Btn sm disabled={!text.trim()} onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.act(async()=>{const result=await api.addMcpServer(text);setText('');setLoad({status:'loaded'});return result;})},event)}>Add tool server</Btn></div>;
  }
  // Design row Tool servers › Cockpit: the account's built-in Cockpit server (custom_mcp, admins only).
  function CockpitServer() {
    const s=useData(),u=useApp(),row=(s.mcpServers||[]).find(r=>r.builtin&&r.id==='cockpit');
    if(!row)return <span>Office admins only</span>;
    const checked=row.status!=='Not checked',failed=/failed|Sign in/i.test(row.status||'');
    return <span className="flex">{failed?<span role="status">{row.status}</span>:<Chip>Connected · admin</Chip>}
      <Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.act(()=>api.openCockpit())},event)}>Open Cockpit</Btn>
      {checked?<Btn sm ghost onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.show('Cockpit (admins): tools')},event)}>{(row.tools||[]).length} tools</Btn>
        :<Btn sm ghost onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.act(()=>api.discoverMcpTools('cockpit'))},event)}>Check tools</Btn>}</span>;
  }
  function CockpitToolsDialog() {
    const s=useData(),u=useApp(),tools=(s.mcpServers||[]).find(r=>r.builtin&&r.id==='cockpit')?.tools||[];
    return <div><p className="cov-dsub">Each tool is a Library node. Off: no agent can call it. Calls that change something pass the Approve card.</p>
      {tools.length?<div className="cov-list">{tools.map(tool=><div className="cov-row" key={tool.id}><span className="slt"><b>{tool.id}</b><em>{tool.name}</em></span>
        <window.UI.Soon label={'Switch '+tool.id}><D.Toggle label={tool.id} checked disabled onCheckedChange={()=>null}/></window.UI.Soon></div>)}</div>:<p className="cov-empty">This server has no tools.</p>}
      <footer className="cov-foot"><Btn p onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.close()},event)}>Close</Btn></footer></div>;
  }
  window.UI.CockpitToolsDialog = CockpitToolsDialog;
  function PreferencesTransfer() {
    const s=useData(),u=useApp(),input=React.useRef(null),last=React.useRef(null);
    const [load,setLoad]=React.useState({status:'empty'});
    const destination=s.settingsDestination,scope=s.settingsScope||'User',label={User:'Everywhere',Workspace:'Current workspace',Session:'Current session'}[scope];
    const run=action=>{last.current=action;setLoad({status:'waiting'});return u.act(async()=>{try{const result=await action();setLoad({status:'loaded'});return result;}catch(error){setLoad({status:'error',message:error.message||String(error)});throw error;}});};
    return <section aria-label="Transfer settings"><div className="flex">
      <Btn sm ghost onClick={event=>executeAction('projects.controls.activate',{handler:()=>run(async()=>{
        const {content}=await api.exportData('Settings','All');
        await navigator.clipboard.writeText(content);
        u.setToast('Settings copied.');
      })},event)}>Copy all settings</Btn>
      <Btn sm ghost disabled={!destination||s.settingsScopePending} onClick={event=>executeAction('projects.controls.activate',{handler:()=>run(async()=>{
        const {content}=await api.exportData('Settings',scope);
        u.show('Paste settings',{text:content,destination,label});
      })},event)}>Paste settings…</Btn>
      <Btn sm ghost onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.download('Settings',scope)},event)}>Export {label}</Btn>
      <Btn sm ghost onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.download('Settings','All')},event)}>Export all scopes</Btn>
      <Btn sm ghost disabled={!destination||s.settingsScopePending||load.status==='waiting'} onClick={event=>executeAction('projects.controls.activate',{handler:()=>input.current?.click()},event)}>Import into {label}</Btn>
      <input ref={input} type="file" accept=".json,application/json" aria-label="Import settings file" hidden onChange={event=>{const file=event.target.files?.[0];event.target.value='';if(!file)return;executeAction('projects.controls.activate',{handler:()=>run(async()=>{if(file.size>1048576)throw Error('Choose a settings export up to 1 MiB.');return api.importPreferences(JSON.parse(await file.text()),destination);})},event);}} />
      <Btn sm ghost disabled={!destination||s.settingsScopePending||load.status==='waiting'} onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.confirm('Reset all settings in '+label+'? Other scopes stay as they are.',()=>run(()=>api.resetPreferences(destination)))},event)}>Reset {label}</Btn>
    </div><p className="muted">Transfers Look, project and keyboard preferences. Accounts, sign-ins, permissions and layouts stay with their own controls. Import applies only to {label}.</p>
    {load.status==='waiting'&&<p role="status">Applying settings...</p>}{load.status==='empty'&&<span className="visually-hidden">No settings transfer requested.</span>}{load.status==='loaded'&&<p role="status">Settings applied to {label}.</p>}{load.status==='error'&&<div role="alert">{load.message}<Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:()=>run(last.current)},event)}>Retry settings transfer</Btn></div>}
    </section>;
  }

  function PasteSettings({initial, destination, label, close}) {
    const [text,setText]=React.useState(initial), [error,setError]=React.useState(''), [busy,setBusy]=React.useState(false);
    const submit=async copy=>{
      setError('');
      setBusy(true);
      try {
        if(copy) {
          await navigator.clipboard.writeText(text);
        } else {
          if(new Blob([text]).size>1048576) throw Error('Paste a settings export up to 1 MiB.');
          await api.importPreferences(JSON.parse(text),destination);
          close();
        }
      } catch(e) { setError(e.message||String(e)); }
      finally { setBusy(false); }
    };
    return <div className="grid"><p>Apply these settings to {label}.</p>
      <textarea aria-label="Settings as JSON" rows={12} spellCheck={false} value={text} onChange={e=>setText(e.target.value)}/>
      {error&&<p role="alert">{error}</p>}
      <div className="flex"><Btn p disabled={busy} onClick={event=>executeAction('projects.controls.activate',{handler:()=>submit(false)},event)}>Apply</Btn>
        <Btn disabled={busy} onClick={event=>executeAction('projects.controls.activate',{handler:()=>submit(true)},event)}>Copy</Btn>
        <Btn ghost onClick={event=>executeAction('projects.controls.activate',{handler:close},event)}>Back to rows</Btn></div>
    </div>;
  }
  function KeyboardSettings({changedOnly=false}) {
    const s=useData(),u=useApp(),[capturing,setCapturing]=React.useState('');
    const [load,setLoad]=React.useState({status:'waiting'}),failed=React.useRef(null);
    const destination=s.settingsDestination;
    React.useEffect(()=>{if(s.settingsScopePending||!destination)setCapturing('');},[s.settingsScopePending,destination]);
    const rows=(s.keyboardCommands||[]).filter(row=>!changedOnly||row.changed);
    React.useEffect(()=>{setLoad(s.keyboardPending?{status:'waiting'}:s.keyboardError?{status:'error',message:s.keyboardError}:{status:rows.length?'loaded':'empty'});},[s.keyboardPending,s.keyboardError,s.keyboardCommands,changedOnly]);
    const run=action=>{failed.current=action;setLoad({status:'waiting'});return u.act(async()=>{try{const result=await action();setLoad({status:(result.keyboardCommands||[]).some(row=>!changedOnly||row.changed)?'loaded':'empty'});return result;}catch(error){setLoad({status:'error',message:error.message||String(error)});throw error;}});};
    React.useEffect(()=>{
      if(!capturing)return undefined;
      const capture=event=>{
        event.preventDefault();event.stopImmediatePropagation();
        if(event.key==='Escape'){setCapturing('');return;}
        const chord=window.UI.shortcutFromEvent(event);
        if(!chord)return;
        setCapturing('');run(()=>api.setKeybinding(capturing,chord,destination));
      };
      document.addEventListener('keydown',capture,true);
      return()=>document.removeEventListener('keydown',capture,true);
    },[capturing]);
    const groupOf = row => row.contexts.includes('navigation') ? 'Everywhere' : row.contexts.includes('session') ? 'In a task' : 'Canvas';
    return <div className="sheet-keybindings"><p>Keyboard shortcuts use the selected scope. One shortcut per action, shared by menus and the actual command. Choose a key, then press its replacement. Escape cancels.</p>
      {load.status==='error'&&<div role="alert">{load.message}<Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:()=>run(failed.current||(()=>api.refreshSettingsControls()))},event)}>Retry keyboard shortcuts</Btn></div>}
      {capturing&&<p role="status">Press the new shortcut. Escape cancels.</p>}
      {load.status==='waiting'&&<p role="status">Reading keyboard shortcuts...</p>}{load.status==='empty'&&<p>No keyboard shortcuts to show.</p>}
      {load.status==='loaded'&&['Everywhere','In a task','Canvas'].map(group=>{
        const commands=rows.filter(row=>groupOf(row)===group);
        return commands.length>0 && <section key={group} aria-label={group}><h3>{group}</h3>{commands.map(row=><div className="spread row" key={row.id} data-setting={'Keyboard.'+row.id}><span><b>{row.label}</b></span><div className="flex"><Btn sm disabled={!destination||s.settingsScopePending} aria-label={'Change shortcut for '+row.label} onClick={event=>executeAction('projects.controls.activate',{handler:()=>setCapturing(row.id)},event)}>{capturing===row.id?'Press keys...':row.value||'Unbound'}</Btn>{row.changed&&<Btn sm ghost disabled={!destination||s.settingsScopePending} aria-label={'Reset shortcut for '+row.label} onClick={event=>executeAction('projects.controls.activate',{handler:()=>run(()=>api.setKeybinding(row.id,null,destination))},event)}>Reset</Btn>}<Btn sm ghost disabled={!destination||s.settingsScopePending||!row.value} aria-label={'Unbind '+row.label} onClick={event=>executeAction('projects.controls.activate',{handler:()=>run(()=>api.setKeybinding(row.id,'',destination))},event)}>Clear</Btn></div></div>)}</section>;
      })}
      <Btn sm ghost disabled={!destination||s.settingsScopePending} onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.confirm('Reset all keyboard shortcuts?',()=>run(()=>api.resetKeybindings(destination)))},event)}>Reset all shortcuts</Btn>
      <section aria-label="Fixed"><h3>Fixed</h3><p><kbd>Escape</kbd> Back out</p><p><kbd>Space + drag</kbd> Pan the canvas</p><p><kbd>Wheel</kbd> Zoom at the pointer</p></section>
    </div>;
  }
  function Settings(props) {
    const [page,query]=(props.page||'Account').split('?');
    const find=query?new URLSearchParams(query).get('find'):'';
    return <SettingsSheet {...props} page={page} initialReveal={find}/>;
  }
  function SettingsSheet({page='Account',full=false,initialReveal=''}) {
    const requestedPage=page,former=formerAreas[page],focusSection=pcAnchors[page]||former?.[1]||'';
    page=former?former[0]:page;
    const s=useData(),u=useApp();
    const group=sections.find(section=>section.name===page || section.pages.includes(page)) || sections[0];
    const deep=page==='Advanced' || (page!=='Hooks' && page!=='Updates & About' && group.pages.includes(page) && page!==group.pages[0]);
    const [advancedOpen,setAdvancedOpen]=React.useState(deep||former?.[2]==='advanced');
    React.useEffect(()=>{if(former?.[2]==='advanced')setAdvancedOpen(true);},[focusSection]);
    const [query,setQuery]=React.useState('');
    const searchInput=React.useRef(null);
    React.useEffect(()=>{
      const focusSearch=event=>{
        if(event.key!=='/' || event.ctrlKey || event.metaKey || event.altKey || event.target.closest?.('input,select,textarea,[contenteditable="true"]'))return;
        event.preventDefault();
        searchInput.current?.focus();
      };
      document.addEventListener('keydown',focusSearch);
      return ()=>document.removeEventListener('keydown',focusSearch);
    },[]);
    const [changedOnly,setChangedOnly]=React.useState(false);
    const [router,setRouter]=React.useState(null),[attempt,setAttempt]=React.useState(0),[sources,setSources]=React.useState({});
    const [sessionChoices,setSessionChoices]=React.useState([]);
    const retrySource=React.useRef({});
    const {runAction,actionState,retryAction}=window.UI.useRegisteredActions(SHEET_ACTIONS,{Refresh:name=>name?retrySource.current[name]?.():setAttempt(value=>value+1)});
    React.useEffect(()=>{
      let current=true;
      setSources({});
      const reads={sessions:()=>api.listSessionModel(),models:()=>api.refreshRouter(),programs:()=>api.readHostAvailability(),accounts:()=>api.refreshSocialConnections(),agents:()=>api.listAgentsWorking(),
        controls:()=>api.refreshSettingsControls(),folder:()=>api.readSessionsFolder(),workspaces:()=>api.listWorkspaces()};
      const read=async name=>{
        try {
          const value=await budgetedRead({sessions:'Sessions',models:'The model router',programs:'Programs',accounts:'Accounts',agents:'Agents',controls:'Settings',folder:'The sessions folder',workspaces:'Workspaces'}[name],reads[name]);
          if(!current)return;
          if(name==='models')setRouter(value);
          if(name==='sessions')setSessionChoices((value?.groups||[]).flatMap(group=>group.sessions).filter(row=>row.path && row.state!=='archived' && !window.UI.isHomeRegistration?.({id:row.task})));
          setSources(previous=>({...previous,[name]:{ready:true}}));
        } catch(error) {
          if(current)setSources(previous=>({...previous,[name]:{error:error.message||String(error)}}));
        }
      };
      for(const name of Object.keys(reads)){
        retrySource.current[name]=()=>{
          setSources(previous=>({...previous,[name]:undefined}));
          return read(name);
        };
        read(name);
      }
      return ()=>{current=false;retrySource.current={};};
    },[attempt]);
    // The page's overall read state. It never hides the settings: each source still fills only its own rows.
    const sourceNames=['models','programs','agents','controls','folder'];
    const load=sourceNames.some(name=>sources[name]?.error)?{status:'error'}
      :sourceNames.every(name=>sources[name]?.ready)?{status:(s.settings||[]).length?'loaded':'empty'}:{status:'waiting'};
    const sourceNotice=(name,waiting)=>{
      const result=sources[name];
      if(result?.error)return <span role="alert">{result.error} <Btn sm onClick={()=>runAction('settings.sheet.Refresh',name)}>Retry {name==='controls'?'settings':name}</Btn></span>;
      return result?.ready?null:<span role="status">{waiting}</span>;
    };
    const go=route=>u.go(route),act=fn=>u.act(fn);
    const [reveal,setReveal]=React.useState(initialReveal),[revealedCard,setRevealedCard]=React.useState(null);
    const searchTarget=designSearchRows.find(item=>item.id===reveal);
    // The account check ends: after the account request budget (runtime parameter account_http_ms) the row reads Local session.
    const [checkExpired,setCheckExpired]=React.useState(false);
    React.useEffect(()=>{setCheckExpired(false);if(!s.profile.checking)return undefined;const budget=s.runtimeParameters?.account_http_ms,timer=setTimeout(()=>setCheckExpired(true),Number.isSafeInteger(budget)&&budget>0?budget:0);return()=>clearTimeout(timer);},[s.profile.checking,s.runtimeParameters?.account_http_ms]);
    const area=sheetAreas.find(area=>area.pages.includes(page)||area.label===page) || sheetAreas[0];
    const currentCategory=area.pages.includes(page)?page:area.target;
    // Put on Canvas places the page these rows live on; an area page (You, This PC) uses its first owner page, as the Library does.
    const putPage=(s.settings.some(row=>row.page===currentCategory)?currentCategory:'')||(s.settings.find(row=>area.pages.includes(row.page))||{}).page||'';
    const isChanged=row=>window.UI.settingOverridden(row);
    const changedKeys=(s.keyboardCommands||[]).filter(row=>row.changed);
    const changedForArea=item=>s.settings.filter(row=>item.pages.includes(row.page)&&isChanged(row)).length+(item.pages.includes('Appearance')?changedKeys.length:0);
    const needle=query.trim().toLowerCase().replace(/^(where (is|are|do i (change|set|find))|how do i (change|set)|find|change|set)\s+/, '').replace(/^the\s+/, '');
    const words=needle.split(/\s+/).filter(word=>word&&!['mode','setting','settings','option','my','the','a'].includes(word));
    const settingValue=value=>value==null?'':typeof value==='object'?JSON.stringify(value):String(value);
    const settingText=row=>`${row.label||''} ${row.group||''} ${row.page||''} ${row.description||''} ${(row.options||[]).join(' ')} ${settingValue(row.value)}`.toLowerCase();
    const matched=React.useMemo(()=>{
      if(!needle)return [];
      const represented=new Set();
      const design=designSearchRows.map(spec=>{
        const owner=spec.field&&cardOwner(s.settings,spec.area,[spec.field,spec.label]);
        if(owner)represented.add(owner.id);
        return {...spec,label:owner?.label??spec.label??'',description:owner?.help??spec.description,options:owner?.options??spec.options,
          value:owner?.value,terms:[spec.area,owner?.label,owner?.help].filter(Boolean).join(' ')};
      });
      const keyboard=(s.keyboardCommands||[]).map(row=>({id:'Keyboard.'+row.id,label:row.label+' shortcut',group:'Keyboard',page:'Appearance',value:row.value}));
      const score=row=>words.filter(word=>row.label.toLowerCase().includes(word)).length;
      return [...s.settings.filter(row=>!represented.has(row.id)),...keyboard,...design]
        .filter(row=>words.every(word=>(settingText(row)+' '+(row.terms||'').toLowerCase()).includes(word)))
        .sort((a,b)=>score(b)-score(a));
    },[needle,s.settings,s.keyboardCommands]);
    const revealSetting=row=>{
      setChangedOnly(false);
      setQuery('');
      if(row.page!==page){
        go('settings/'+row.page+'?find='+encodeURIComponent(row.id));
        return;
      }
      setReveal(row.id);
      if(row.advanced)setAdvancedOpen(true);
    };
    React.useEffect(()=>{
      if(!reveal||query)return;
      if((searchTarget?.advanced||s.settings.some(row=>row.id===reveal&&row.advanced))&&!advancedOpen){
        setAdvancedOpen(true);return;
      }
      const inSheet=content.current;
      const card=searchTarget&&[...inSheet.querySelectorAll('[data-design-section]')].find(el=>el.dataset.designSection===searchTarget.group);
      const node=(searchTarget?.field&&card?.querySelector('[data-row="'+window.CSS.escape(searchTarget.field)+'"]')) ||
        (searchTarget?card:inSheet.querySelector('[data-setting="'+window.CSS.escape(reveal)+'"]'));
      if(!node)return;
      for(let ancestor=node.closest('details');ancestor;ancestor=ancestor.parentElement?.closest('details'))ancestor.open=true;
      node.tabIndex=-1;
      node.focus({preventScroll:true});
      if(searchTarget)setRevealedCard(searchTarget.card);
      scrollToSection(node,true);
      setReveal('');
    },[reveal,advancedOpen,page,query,s.settings,searchTarget]);
    const status=(s.agents||[]).map(agent=>`${agent.session_count ?? agent.sessions?.length ?? 0} ${agent.name} sessions ${agent.presence||'unknown'}`).join(' · ');
    const reportedAgents=(s.agents||[]).filter(agent=>agent.kind!=='observation');
    const agentNames=[...new Set(['Claude Code','Codex','OpenCode','Gemini CLI','BABOOM','Antigravity',...reportedAgents.map(row=>row.name)])];
    const preference=(label,match=undefined)=>{const row=s.settings.find(match||(row=>row.label===label));return !row||changedOnly&&JSON.stringify(row.value)===JSON.stringify(row.default)?null:<SheetPreference key={label} label={label} match={match} raw={advancedOpen} />;};
    const ownerPage={Models:'BABOOM',Permissions:'Hooks',Providers:'BABOOM'}[requestedPage]||requestedPage;
    const shownLabels=new Set(currentCategory==='Account'?['Review before sharing','Ask before meeting transcription']:currentCategory==='BABOOM'?['Finish and report','Only notify when action is needed','Conversation retention']:[]);
    // A page shows its own rows; a row whose page is in no area stays on that area's first page so nothing is lost.
    const onThisPage=row=>row.page===currentCategory||(currentCategory===area.target&&!sheetAreas.some(item=>item.pages.includes(row.page)));
    const isPcDesign=!changedOnly&&area.label==='This PC';
    const designArea=currentCategory===area.target && area.label!=='This PC' && !changedOnly;
    const placedOnCard=row=>designArea && areaCardSpecs.some(card=>card.area===area.label && (area.label!=='Projects'||card.title===row.group) && card.rows.some(spec=>cardOwner(s.settings,area.label,spec)?.id===row.id||spec[1]===row.label));
    const visibleRows=s.settings.filter(row=>!placedOnCard(row) && !(isPcDesign && pcCards.some(card=>card.rows.some(spec=>pcOwner(s.settings,spec)===row))) && (changedOnly?isChanged(row):onThisPage(row)&&!shownLabels.has(row.label))&&(!row.advanced||advancedOpen||changedOnly));
    const extraRows=former && requestedPage!=='Social' && area.label!=='This PC' && !changedOnly
      ? s.settings.filter(row=>row.page===ownerPage && !placedOnCard(row)
          && !['Finish and report','Stale claim after idle minutes','Archive after idle days'].includes(row.label)
          && (!row.advanced||advancedOpen)) : [];
    const focused=former && area.label!=='This PC' ? {title:focusSection,content:<>
      {requestedPage==='Workshop'&&<Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:()=>go('workshop')},event)}>Open the thread</Btn>}
      {extraRows.map(row=><SettingControl key={row.id} row={row} raw={advancedOpen}/>)}
    </>} : null;
    const lookFamilies={
      'Theme and colour':['Theme','High contrast','Accent colour','Node header colour'],
      'Size and density':['Text scale','Reduce motion','Row spacing'],
      'Panels':['Inspector width'],
      'Canvas':['Canvas grid','Default zoom','Node radius','Zoom percentage'],
      'Keyboard':[]
    };
    const rowFamily=row=>row.page==='Appearance' ? Object.entries(lookFamilies).find(([,labels])=>labels.includes(row.label))?.[0]||row.group||'Canvas' : row.group||'Preferences';
    const groupTitle=row=>(changedOnly?row.page+' \u203a ':'')+rowFamily(row);
    const additional={};
    if(isPcDesign)for(const row of visibleRows){
      const title=groupTitle(row);
      if(pcCards.some(card=>card.title===title))(additional[title]||=[]).push(row);
    }
    const rowGroups=[...new Set(visibleRows.map(groupTitle))].filter(title=>!additional[title]);
    const [outline,setOutline]=React.useState([]);
    const content=React.useRef(null);
    React.useEffect(()=>{
      const cards=[...(content.current?.querySelectorAll('.sheet-columns > section, .sheet-owner-cards > .sheet-owner-card')||[])];
      setOutline(cards.map((node,index)=>{node.id='settings-section-'+index;return {id:node.id,label:node.querySelector('h2,h3')?.textContent||'Preferences'};}));
    },[page,advancedOpen,changedOnly,query,sources,s.settings]);
    const registerWorkspace = (s.workspaces || []).find(row=>row.id===s.activeWorkspace && !row.builtIn && row.available!==false);
    function scrollToSection(node,center=false){
      const pane=content.current;
      if(!node||!pane?.contains(node))return;
      const offset=center?(pane.clientHeight-node.clientHeight)/2:0;
      pane.scrollTop+=node.getBoundingClientRect().top-pane.getBoundingClientRect().top-Math.max(0,offset);
    }
    // A section already in view still answers the click: the card takes focus and its outline entry shows as current.
    const [outlineAt,setOutlineAt]=React.useState('');
    const jump=id=>{const node=document.getElementById(id);if(node){node.tabIndex=-1;node.focus({preventScroll:true});setOutlineAt(id);}scrollToSection(node);};
    // Opens the existing New project form in Project folders (the workspace owner's own control).
    // The design opens New project as a dialog: the Workspaces dialog with its New project form open.
    const openNewProject=()=>u.show('Workspaces',{newProject:true});
    React.useEffect(()=>{
      if(!focusSection||initialReveal||reveal)return;
      const heading=[...(content.current?.querySelectorAll('h2,h3')||[])].find(node=>node.textContent.trim()===focusSection);
      scrollToSection(heading);
    },[focusSection,page,sources,advancedOpen]);

    return <SearchCard.Provider value={searchTarget?.card||revealedCard}><div data-screen={'settings/'+currentCategory} data-settings-full={full?'1':'0'} className="settings-sheet-stage settings-reference"><section className="settings-sheet" aria-label="Settings"><header><h1>Settings</h1>
      <label className="sheet-settings-scope" title="Which project these settings are for"><window.AHIcon name="folder" size={14}/><select aria-label="Which project" disabled={!s.settingsDestination || s.settingsScopePending || !(s.workspaces||[]).some(row=>!row.builtIn && row.available!==false)}
        value={s.settingsScope==='Workspace' ? s.settingsDestination?.workspace || '' : ''} onChange={event=>{
          const project=event.target.value, destination=s.settingsDestination;
          return act(async()=>{
            await api.setSettingsScope(project?'Workspace':'User',destination,project || undefined);
            if(project){setQuery('');setChangedOnly(false);await go('settings/Projects');}
          });
        }}><option value="">{window.UI.productLabel("All projects",s.settings)}</option>{(s.workspaces||[]).filter(row=>!row.builtIn && row.available!==false).map(row=><option key={row.id} value={row.id}>{row.name}</option>)}</select></label>
      <label className="sheet-settings-scope" title="Settings for one session"><window.AHIcon name="canvas" size={14}/><select aria-label="Which session" value="" disabled={!sessionChoices.length || s.settingsScopePending} onChange={event=>{
        const path=event.target.value;
        return act(async()=>{
          const opened=await u.openSavedSession(path);
          if(opened && !opened.cancelled && api.sessionPathKey(api.getSessionPath())===api.sessionPathKey(path))
            u.setHomeInspector({path:api.getSessionPath(),tab:'Session'});
        });
      }}><option value="">Every session</option>{sessionChoices.map(row=><option key={row.path} value={row.path}>{row.title}</option>)}</select></label>
      {sources.sessions?.error && sourceNotice('sessions','Reading sessions…')}<label className="sheet-find"><window.AHIcon name="search" size={15}/><input ref={searchInput} className="sheet-search" aria-label="Search settings" placeholder={window.UI.productLabel("Search, or ask where something is",s.settings)} value={query} onChange={event=>setQuery(event.target.value)} onKeyDown={event=>{if(event.key==='Enter'&&matched[0]){event.preventDefault();revealSetting(matched[0]);}if(event.key==='Escape')setQuery('');}} /><kbd>/</kbd></label><div className="sheet-view-filter" aria-label="Settings view"><button type="button" className="sheet-action secondary" aria-pressed={!changedOnly} onClick={event=>executeAction('projects.controls.activate',{handler:()=>{setChangedOnly(false);setQuery('');}},event)}>All</button><button type="button" className="sheet-action secondary" aria-pressed={changedOnly} onClick={event=>executeAction('projects.controls.activate',{handler:()=>{setChangedOnly(true);setQuery('');}},event)}>Changed {s.settings.filter(isChanged).length+changedKeys.length || ''}</button></div><button type="button" className="sheet-action" onClick={event=>executeAction('projects.controls.activate',{handler:()=>go(u.settingsOrigin||'home')},event)}>Back to task</button><details className="ah-disclosure ah-disclosure-menu sheet-tools-menu"><summary aria-label="Copy, paste or reset all settings" title="Copy, paste or reset all settings"><window.AHIcon name="more" size={16}/></summary><div>{typeof api.setSettingsScope==='function'&&<label className="sheet-settings-scope">Scope<select disabled={!s.settingsDestination||s.settingsScopePending} aria-busy={Boolean(s.settingsScopePending)} aria-label="Settings scope" value={s.settingsScope||'User'} onChange={event=>{const value=event.target.value,destination=s.settingsDestination;return act(()=>api.setSettingsScope(value,destination));}}><option value="User">Everywhere</option><option value="Workspace" disabled={!s.settingsScopes?.Workspace}>Current workspace</option><option value="Session" disabled={!s.settingsScopes?.Session}>Current session</option></select></label>}{!needle&&area.pages.length>1&&!changedOnly&&<nav className="sheet-subpages" aria-label={area.label+' pages'}>{area.pages.map(target=><Btn sm ghost key={target} aria-current={currentCategory===target?'page':undefined} onClick={event=>executeAction('projects.controls.activate',{handler:()=>go('settings/'+target)},event)}>{pageLabels[target]||target}</Btn>)}</nav>}<button type="button" className="sheet-action secondary" aria-expanded={advancedOpen} onClick={event=>executeAction('projects.controls.activate',{handler:()=>setAdvancedOpen(value=>!value)},event)}>{advancedOpen?'Hide advanced':'Show advanced'}</button><PreferencesTransfer /><LookTransfer paste/></div></details></header><div className="sheet-layout"><nav className="sheet-tabs" aria-label="Settings categories">{sheetAreas.map(item=><button type="button" className="settings-section" aria-label={window.UI.productLabel(item.label,s.settings)} aria-current={!needle&&!changedOnly&&area===item?'page':undefined} key={item.label} onClick={event=>executeAction('projects.controls.activate',{handler:()=>{setQuery('');setChangedOnly(false);go('settings/'+item.target);}},event)}><window.AHIcon name={item.icon} size={16}/><span><b>{window.UI.productLabel(item.label,s.settings)}</b><small>{item.description}</small>{formerPageLabels[item.label]&&<em className="sheet-nav-former">Was: {formerPageLabels[item.label]}</em>}</span>{changedForArea(item)>0&&<span className="sheet-change-count">{changedForArea(item)}</span>}</button>)}</nav><div className="sheet-content" ref={content}>{s.settingsScopePending&&<p role="status" aria-live="polite">Changing settings scope…</p>}{s.settingsScopeNotice&&<div role="alert">{s.settingsScopeNotice}<Btn sm ghost disabled={s.settingsScopePending} onClick={event=>executeAction('projects.controls.activate',{handler:()=>act(()=>api.refreshPreferences())},event)}>Refresh settings scope</Btn></div>}
      <window.UI.RegisteredActionStatus state={actionState} retry={retryAction}/>
      {load.status==='waiting'&&<span className="visually-hidden" role="status">Reading settings…</span>}
      {load.status==='error'&&<div role="alert">Some settings could not be read; the rest are shown. <Btn sm onClick={()=>runAction('settings.sheet.Refresh','')}>Retry all</Btn></div>}
      {load.status==='empty'&&<span className="visually-hidden" role="status">No settings reported.</span>}
      {load.status==='loaded'&&<span className="visually-hidden" role="status">Settings loaded.</span>}
      {needle&&<><p role="status">{matched.length ? 'Found '+matched.length+'. Enter goes to the first.' :
        /diag|health|wiring|router|status|log/.test(needle) ? 'No matching setting. Search for Diagnostics to find the log controls.' :
        'Nothing matches. Try a word for what it does: dark, panel, model, phone, approve.'}</p>
        <div className="sheet-results" role="listbox" aria-label="Settings results">{matched.map(row=><button type="button" role="option" className="sheet-result" key={row.id} onClick={event=>executeAction('projects.controls.activate',{handler:()=>revealSetting(row)},event)}><b>{row.label}</b><span>{settingValue(row.value)}</span><small>{row.area || sheetAreas.find(item=>item.pages.includes(row.page))?.label || row.page} › {row.group||row.page}{row.advanced?' · Advanced':''}</small></button>)}</div></>}
      {!needle&&currentCategory==='Updates & About'&&<PreviousVersion/>}
      {!needle&&<div className="sheet-page-heading"><span className="sheet-area-icon"><window.AHIcon name={area.icon} size={20}/></span><div><h2>{changedOnly?'Changed settings':currentCategory==='Projects' && s.settingsScope==='Workspace' && registerWorkspace && registerWorkspace.id===s.settingsDestination?.workspace ? 'Projects · '+registerWorkspace.name : window.UI.productLabel(currentCategory===area.target?area.label:currentCategory,s.settings)}</h2><p>{currentCategory==='Projects' ? (s.settingsScope==='Workspace' && registerWorkspace ? 'What differs for '+registerWorkspace.name+'. A value you change here is kept for this project only; the rest follow the office defaults.' : 'The office defaults every new project starts from. Pick a project at the top to change what differs for it.') : area.description}</p></div><div className="flex">{area.label==='Account'&&!changedOnly&&<a className="sheet-action secondary" href="https://archhub.io/account/" target="_blank" rel="noopener noreferrer">Open on archhub.io</a>}{putPage&&api.supportsAction?.('exposeSettingsPage')!==false?<button type="button" className="sheet-action secondary" onClick={event=>executeAction('projects.controls.activate',{handler:()=>act(()=>api.exposeSettingsPage(putPage)).then(node=>{if(node&&node.ok!==false)u.setToast?.('Settings › '+window.UI.productLabel(currentCategory===area.target?area.label:currentCategory,s.settings)+' is on the canvas. Drag from its sockets to wire it.');})},event)}>Put on Canvas</button>:<window.UI.Soon label="Put on Canvas"><span className="sheet-action secondary" aria-disabled="true">Put on Canvas</span></window.UI.Soon>}</div></div>}

      <div className="sheet-design-body"><div className="sheet-design-cards"><div className={"sheet-columns"+(isPcDesign?" sheet-pc-columns":"")} hidden={!!needle || changedOnly}>
      {currentCategory==='Account'&&<AccountDesignCards focused={focused} checking={s.profile.checking&&!checkExpired}/>}
      {currentCategory==='Connections'&&<ConnectionDesignCards focused={focused} programNotice={sourceNotice('programs','Reading programs…')}/>}
      {currentCategory==='Agents'&&<AreaDesignCards area="Agents" focused={focused} bodies={{approvals:<ApprovalsCard/>,agents:<><div className="sheet-agents" role="list"><p>One row per agent app. Connect opens its channel setup. A live reply verifies the connection.</p>{agentNames.map(name=>{
          const agent=reportedAgents.find(row=>row.name===name);
          const state=agent?.status_text||agent?.presence||'Status not reported';
          return <div key={name} className="sheet-agent-tile" role="listitem"><span className="sheet-agent-mark" aria-hidden="true">{name.slice(0,1)}</span><div><b>{name}</b><small>{agent?.model||'Model not reported'}</small><small>{state}</small></div>{!agent||['stopped','missing'].includes(agent.presence)?<AgentSetupButton name={name}/>:<span>{state}</span>}</div>;
        })}{sourceNotice('agents','Reading agents…')}{sources.agents?.ready&&!(s.agents||[]).some(agent=>agent.kind!=='observation')&&<p>No agents reported.</p>}</div><p className="sheet-session-summary" role="status">{s.agentSummary||status||'No agent sessions reported.'}</p><Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:()=>act(api.listAgentsWorking)},event)}>{s.agentSummary==='Agent status is incomplete.'?'Check again':'Refresh'}</Btn></>,tools:<LibraryTools/>}} live={{
        model:router?<select aria-label="Default model" value={router.default_model} onChange={event=>act(()=>api.setRouterSettings({default_model:event.target.value})).then(result=>{if(result)setRouter(result);})}>{[...new Set([router.default_model,...router.models,...router.fallback_models])].map(model=><option key={model}>{model}</option>)}</select>:sourceNotice('models','Reading models…'),
        // Longest reply, Creativity and Sampling breadth: the model router's generation values (router.json).
        ...Object.fromEntries([['maxTokens','max_tokens',1,32000,50],['temperature','temperature',0,2,0.1],['topP','top_p',0,1,0.05]].map(([id,key,min,max,step])=>[id,router?.generation?<input type="number" aria-label={{maxTokens:'Longest reply',temperature:'Creativity',topP:'Sampling breadth'}[id]} min={min} max={max} step={step} key={router.generation[key]} defaultValue={router.generation[key]} onBlur={event=>{const value=key==='max_tokens'?Math.round(event.target.valueAsNumber):event.target.valueAsNumber;if(event.target.value===''||!event.target.validity.valid||value===router.generation[key])return;act(()=>api.setRouterSettings({generation:{...router.generation,[key]:value}})).then(result=>{if(result)setRouter(result);});}} onKeyDown={event=>{if(event.key==='Enter')event.currentTarget.blur();}}/>:sourceNotice('models','Reading models…')])),
        // Composer model and His model: the router's per-agent profiles (router.json), read by composer_chat and BABOOM's turn.
        ...Object.fromEntries([['composerModel','Composer','Composer model'],['bbModel','BABOOM','His model']].map(([id,agent,label])=>[id,router?<select aria-label={label} value={router.agents?.[agent]?.model||router.default_model} onChange={event=>act(()=>api.setRouterSettings({agents:{...router.agents,[agent]:{...router.agents?.[agent],model:event.target.value}}})).then(result=>{if(result)setRouter(result);})}>{[...new Set([router.agents?.[agent]?.model||router.default_model,...router.models,...router.fallback_models])].map(model=><option key={model}>{model}</option>)}</select>:sourceNotice('models','Reading models…')])),
        // Status rows: skills are audited from their own files before enable or install (host_skill_owner.request);
        // BABOOM's instructions always say he is an AI assistant (baboom_persona.persona_instructions).
        scanSkills:<span>Always on</span>,bbDisclose:<span>Always on</span>,drift:<HookDrift/>,hostEffects:<HostEffects/>,
        // BaboomVoiceInput captures with Windows speech (SAPI dictation) in the language Windows is set to.
        sttEngine:<span>Windows speech</span>,sttLang:<span>Windows speech language</span>,
        // Planned (the Capture/Record work): plain status, no control, nothing saved.
        agentComputer:<span>Planned: agents get a sandboxed Windows of their own</span>,panes:<span>Planned: BABOOM docks as a pane inside Revit and AutoCAD</span>,
        gradMinRuns:<span>Planned: a step with the same result every time runs as a script</span>,
        // No price per model exists in the router: tokens from its own request record, never a made-up amount.
        budgetRun:router?<span>{(router.requests||[]).reduce((sum,row)=>sum+(Number.isFinite(row.tokens)?row.tokens:0),0).toLocaleString()} tokens in the last {(router.requests||[]).length} model requests. Set a price per model to see money</span>:sourceNotice('models','Reading models…'),
        budgetCurrency:<span>Set a price per model to see money</span>,
        // Approvals: only you decide an Approve card today (no agent may answer one), and away it waits for you.
        wsApprove:<span>Only you</span>,awayDelegate:<span>Effects wait for your Approve; agents keep doing other work</span>,
        preferFree:router?<D.Toggle label="Prefer free models" checked={router.free_first} onCheckedChange={value=>act(()=>api.setRouterSettings({free_first:value})).then(result=>{if(result)setRouter(result);})}/>:sourceNotice('models','Reading models…'),
        fallback:router?(router.fallback_models.join(' → ')||'None'):sourceNotice('models','Reading models…'),
        toolRules:focusSection==='What agents may do'?<Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:()=>content.current?.querySelector('[aria-label="Tool name or pattern"]')?.focus()},event)}>Edit tool rules</Btn>:<Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:()=>go('settings/Hooks')},event)}>Tool rules</Btn>,
        bbPinned:<D.Toggle variant="settings" label="Pin in place" checked={!!s.companion?.pinned} onCheckedChange={value=>act(()=>api.setCompanionState({pinned:value}))}/>,
        finishReport:preference('Finish and report')||undefined,wsRelease:preference('Stale claim after idle minutes')||undefined,wsArchive:preference('Archive after idle days')||undefined
      }} extras={{models:<div className="sheet-property-row" data-row="profiling"><span className="sheet-property-copy">Profiling<small>Model requests per agent, model and provider</small></span><div className="sheet-property-control"><Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.show('Profiling')},event)}>Profiling</Btn></div></div>,perm:<Permissions rulesOnly={focusSection!=='What agents may do'}/>,auto:<ScheduleRows/>}}/>}

      {isPcDesign&&<PcSettingsCards additional={additional} requested={requestedPage} page={currentCategory} advanced={advancedOpen} setAdvanced={setAdvancedOpen}/>}
      {currentCategory==='Projects'&&<AreaDesignCards area="Projects"
        bodies={{register:<ProjectRegister key={registerWorkspace?.id||'office'} workspace={registerWorkspace}/>}}
        live={{stdVersion:<SessionStandardControl/>,projTpl:s.settings.some(row=>row.page==='Projects'&&row.label==='New project folders')?undefined:<Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:openNewProject},event)}>Open New project</Btn>}}
/>}
      </div>{!needle&&(advancedOpen||changedOnly)&&<div className="sheet-owner-cards">{sources.controls?.error&&sourceNotice('controls','Reading controls…')}{sources.controls?.ready&&<span className="visually-hidden">Settings loaded.</span>}{rowGroups.map(title=><section className="sheet-owner-card" key={title}><h3>{title}</h3>{currentCategory==='Appearance'&&title!=='Keyboard'&&!visibleRows.some(row=>groupTitle(row)===title)&&<p>{sources.controls?.ready?'No settings reported for this group.':!sources.controls?.error&&'Reading settings…'}</p>}{visibleRows.filter(row=>groupTitle(row)===title).map(row=><SettingControl key={row.id} row={row} raw={advancedOpen} />)}</section>)}{changedOnly&&changedKeys.length>0&&<section className="sheet-owner-card"><h3>Look - Keyboard</h3><KeyboardSettings changedOnly /></section>}{changedOnly&&!visibleRows.length&&!changedKeys.length&&<p>No settings differ from their defaults.</p>}</div>}</div>{!needle&&!changedOnly&&(outline.length>0||currentCategory==='Appearance')&&<aside className="sheet-design-side">{currentCategory==='Appearance'&&<section className="sheet-live-preview" aria-label="Live preview"><h3>Live preview</h3>{s.graph?.nodes?.length && window.UI.Canvas ? <>
        <div className="sheet-preview-stage" inert>
          <window.UI.Ctx.Provider value={{...u, libraryOpen:false, selectedNodeId:null}}>
            <window.UI.Canvas key={s.graph.scopeKey||s.graph.id} preview={s.graph} embedded externalInspector docked />
          </window.UI.Ctx.Provider>
        </div>
        <p>Changes apply to this workflow preview immediately.</p>
      </> : <div className="sheet-preview-sample"><div className="sheet-preview-caption">Sample workflow</div><div className="sheet-preview-nodes" role="img" aria-label="Example workflow with Read details index wired to Split per file">
          <div className="sheet-preview-node"><b>Read details index</b><span>rows</span><span>count</span></div>
          <svg viewBox="0 0 36 30" aria-hidden="true"><path d="M0 6C18 6 18 24 36 24" fill="none" stroke="currentColor"/></svg>
          <div className="sheet-preview-node"><b>Split per file</b><span>rows</span></div></div>
          <p>Open a workflow to preview its real nodes here.</p></div>}</section>}<nav className="sheet-outline" aria-label="On this page"><b>On this page</b>{outline.map(row=><button type="button" key={row.id} aria-current={outlineAt===row.id?'true':undefined} onClick={event=>executeAction('projects.controls.activate',{handler:()=>jump(row.id)},event)}>{row.label}</button>)}</nav></aside>}</div></div></div></section></div></SearchCard.Provider>;
  }
  window.UI.Settings = Settings;
  window.UI.PasteSettings = PasteSettings;
  window.UI.KeyboardSettings = KeyboardSettings;
  window.UI.PreferencesTransfer = PreferencesTransfer;
  window.UI.budgetedRead = budgetedRead;
  window.UI.Account = Account;
  window.UI.Connections = Connections;
  window.UI.WorkspaceRows = WorkspaceRows;
  window.UI.ProfilingDialog = ProfilingDialog;
  window.UI.GroupsDialog = GroupsDialog;
  // Design "Connected devices" (Account › Plan & access): every device on the account; sign one or all others out.
  function DevicesDialog() {
    const u=useApp(),[load,setLoad]=React.useState({status:'waiting'}),[attempt,setAttempt]=React.useState(0);
    const shown=result=>({status:(result?.devices||[]).length?'loaded':'empty',devices:result?.devices||[]});
    React.useEffect(()=>{let live=true;setLoad({status:'waiting'});Promise.resolve().then(()=>api.readDevices()).then(result=>{if(live)setLoad(shown(result));},error=>{if(live)setLoad({status:'error',message:error.message});});return()=>{live=false;};},[attempt]);
    const signOut=id=>api.signOutDevice(id).then(result=>{setLoad(shown(result));return result;});
    const others=(load.devices||[]).filter(device=>!device.current);
    const sub=<p className="cov-dsub">Every PC, phone and browser signed in to your ArchHub account. Signing one out stops its agents and automations at once; unsaved work there is kept for when you sign in again.</p>;
    const foot=<footer className="cov-foot"><Btn disabled={!others.length} onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.act(()=>others.reduce((done,device)=>done.then(()=>signOut(device.id)),Promise.resolve()))},event)}>Sign out everywhere else</Btn>
      <Btn p onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.close()},event)}>Done</Btn></footer>;
    if(load.status==='waiting')return <div>{sub}<p role="status">Reading your devices…</p></div>;
    if(load.status==='error')return <div>{sub}<p role="alert">{load.message} <Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:()=>setAttempt(value=>value+1)},event)}>Retry</Btn></p></div>;
    if(load.status==='empty')return <div>{sub}<p className="cov-empty">Only this PC.</p>{foot}</div>;
    return load.status==='loaded'&&<div data-devices="">{sub}<div className="cov-list">{load.devices.map(device=><div className="cov-row" key={device.id} data-device={device.id}><span className="slt"><b>{device.name}</b><em>{device.status}</em></span>
      {device.current?<Chip>This PC</Chip>:<Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.act(()=>signOut(device.id))},event)}>Sign out</Btn>}</div>)}</div>{foot}</div>;
  }
  window.UI.DevicesDialog = DevicesDialog;
  // Design "Brain" (Account › Brain and cloud sync › Open Brain): one Brain for every agent, as a graph by topic,
  // with Export, Remember and Forget. The topic is the Brain folder each line lives in.
  function BrainDialog() {
    const s=useData(),u=useApp(),[load,setLoad]=React.useState({status:'waiting'}),[attempt,setAttempt]=React.useState(0);
    React.useEffect(()=>{let live=true;setLoad({status:'waiting'});Promise.resolve().then(()=>api.refreshBrain()).then(rows=>{if(live)setLoad({status:(rows||[]).length?'loaded':'empty'});},error=>{if(live)setLoad({status:'error',message:error.message});});return()=>{live=false;};},[s.profile.id,attempt]);
    const sub=<p className="cov-dsub">One Brain for every agent on this account. Each line came from your work; Forget removes it from every agent at once.</p>;
    const foot=<footer className="cov-foot"><Btn onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.download('Brain')},event)}>Export</Btn>
      <Btn onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.show('Remember')},event)}>Remember…</Btn>
      <Btn p onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.close()},event)}>Done</Btn></footer>;
    if(load.status==='waiting')return <div className="cov-wide">{sub}<p role="status">Reading your Brain…</p></div>;
    if(load.status==='error')return <div className="cov-wide">{sub}<p role="alert">{load.message} <Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:()=>setAttempt(value=>value+1)},event)}>Retry</Btn></p></div>;
    if(load.status==='empty')return <div className="cov-wide">{sub}<p className="cov-empty">Agents have not learned anything yet.</p>{foot}</div>;
    const rows=s.brain||[],topics=[...new Set(rows.map(row=>row.source||'Brain'))],cx=280,cy=110;
    const at=topics.map((topic,index)=>({topic,x:cx+Math.cos(index/topics.length*6.283)*150,y:cy+Math.sin(index/topics.length*6.283)*70}));
    const points=rows.map(row=>{const p=at.find(item=>item.topic===(row.source||'Brain')),k=rows.filter(item=>(item.source||'Brain')===p.topic).indexOf(row);return {row,p,x:p.x+(k-.5)*46,y:p.y+(p.y<cy?-34:34)};});
    return load.status==='loaded'&&<div className="cov-wide" data-brain="">{sub}
      <svg className="cov-graph" viewBox="0 0 560 220" role="img" aria-label={'Brain graph: '+rows.length+' memories in '+topics.length+' topics'}>
        <circle cx={cx} cy={cy} r="16" className="cg-core"/><text x={cx} y={cy+4} textAnchor="middle" className="cg-t">You</text>
        {at.map(p=><line key={'l'+p.topic} x1={cx} y1={cy} x2={p.x} y2={p.y} className="cg-l"/>)}
        {points.map(m=><g key={m.row.id}><line x1={m.p.x} y1={m.p.y} x2={m.x} y2={m.y} className="cg-l"/><circle cx={m.x} cy={m.y} r="5" className="cg-m"><title>{m.row.text}</title></circle></g>)}
        {at.map(p=><g key={'n'+p.topic}><rect x={p.x-38} y={p.y-11} width="76" height="22" rx="6" className="cg-n"/><text x={p.x} y={p.y+4} textAnchor="middle" className="cg-t">{p.topic.length>12?p.topic.slice(0,11)+'…':p.topic}</text></g>)}</svg>
      <div className="cov-list">{rows.map(row=><div className="cov-row" key={row.id}><span className="slt"><b dir="auto">{row.text}</b><em>{row.source||'Brain'}</em></span>
        <Btn sm ghost onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.act(()=>api.forgetMemory(row.id))},event)}>Forget</Btn></div>)}</div>{foot}</div>;
  }
  window.UI.BrainDialog = BrainDialog;
  // Design "Team" (Account › Plan & access › Team): people in this office, their role, invite. The design's
  // Admin and Guest are the office owner's Administrator and Viewer (settings_owner.setTeamAccess).
  const TEAM_ROLES={Administrator:'Admin',Member:'Member',Viewer:'Guest'},TEAM_ACCESS={Admin:'Administrator',Member:'Member',Guest:'Viewer'};
  function TeamDialog() {
    const s=useData(),u=useApp(),[load,setLoad]=React.useState({status:'waiting'}),[attempt,setAttempt]=React.useState(0),[email,setEmail]=React.useState(''),[role,setRole]=React.useState('Member');
    React.useEffect(()=>{let live=true;setLoad({status:'waiting'});Promise.resolve().then(()=>api.refreshSettingsControls()).then(()=>{if(live)setLoad({status:(api.getSnapshot().people||[]).length?'loaded':'empty'});},error=>{if(live)setLoad({status:'error',message:error.message});});return()=>{live=false;};},[attempt]);
    const sub=<p className="cov-dsub">Who works in this office. Admins manage people and lock settings; members use the office Library; guests see only what you share, until their end date.</p>;
    const you=<div className="cov-row"><span className="slt"><b>You</b><em>Owner</em></span><Chip>Owner</Chip></div>;
    // The invite's role is the Role for new invites setting (the same value as its Settings row).
    const invite=<div className="cov-add"><input type="email" aria-label="Email" placeholder="name@office.com" value={email} onChange={event=>setEmail(event.target.value)}/>
      <select aria-label="Role" value={role} onChange={event=>setRole(event.target.value)}>{['Admin','Member'].map(name=><option key={name}>{name}</option>)}<option disabled title="The cloud invites members and admins only">Guest</option></select>
      <Btn disabled={!email.includes('@')} onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.act(()=>api.setSetting('Account.Role for new invites',role).then(()=>api.invitePerson(email.trim()))).then(result=>{if(result)setEmail('');return result;})},event)}>Invite</Btn></div>;
    const foot=<footer className="cov-foot"><Btn p onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.close()},event)}>Done</Btn></footer>;
    if(load.status==='waiting')return <div className="cov-wide">{sub}<p role="status">Reading your team…</p></div>;
    if(load.status==='error')return <div className="cov-wide">{sub}<p role="alert">{load.message} <Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:()=>setAttempt(value=>value+1)},event)}>Retry</Btn></p></div>;
    if(load.status==='empty')return <div className="cov-wide" data-team="">{sub}<div className="cov-list">{you}</div>{invite}{foot}</div>;
    const people=(s.people||[]).filter(person=>person.accessRole!=='Owner');
    return load.status==='loaded'&&<div className="cov-wide" data-team="">{sub}<div className="cov-list">{you}{people.map(person=><div className="cov-row" key={person.id}><span className="slt"><b>{person.name||person.email}</b><em>{person.email||''}</em></span>
      <span className="cov-acts"><select aria-label={'Role for '+(person.name||person.email)} value={TEAM_ROLES[person.accessRole]||'Member'} onChange={event=>u.act(()=>api.setTeamAccess(person.id,{accessRole:TEAM_ACCESS[event.target.value]}))}>{['Admin','Member','Guest'].map(name=><option key={name}>{name}</option>)}</select>
        <window.UI.Soon label={'Remove '+(person.name||person.email)}><span className="sheet-action secondary" aria-disabled="true">Remove</span></window.UI.Soon></span></div>)}</div>{invite}{foot}</div>;
  }
  window.UI.TeamDialog = TeamDialog;
  // Design "Social inbox" (Account › Social media › Open inbox): messages from connected accounts by tab; a reply
  // is a draft, and Send hands it to the Social thread in the Workshop, where the Approve card sends it.
  // Done is a read message (social_surface.read_social_message); the tag is the triage priority.
  function SocialInboxDialog() {
    const s=useData(),u=useApp(),[load,setLoad]=React.useState({status:'waiting'}),[attempt,setAttempt]=React.useState(0),[tab,setTab]=React.useState('All'),[texts,setTexts]=React.useState({});
    React.useEffect(()=>{let live=true;setLoad({status:'waiting'});Promise.resolve().then(()=>api.refreshSocialState()).then(()=>{if(live)setLoad({status:(api.getSnapshot().social?.inbox||[]).length?'loaded':'empty'});},error=>{if(live)setLoad({status:'error',message:error.message});});return()=>{live=false;};},[attempt]);
    const sub=<p className="cov-dsub">Messages from your connected accounts. BABOOM tags leads and drafts replies; nothing is sent until you approve it.</p>;
    const foot=<footer className="cov-foot"><Btn onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.go('settings/Account')},event)}>Inbox settings</Btn>
      <Btn p onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.close()},event)}>Done</Btn></footer>;
    if(load.status==='waiting')return <div className="cov-wide">{sub}<p role="status">Reading your inbox…</p></div>;
    if(load.status==='error')return <div className="cov-wide">{sub}<p role="alert">{load.message} <Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:()=>setAttempt(value=>value+1)},event)}>Retry</Btn></p></div>;
    if(load.status==='empty')return <div className="cov-wide">{sub}<p className="cov-empty">Nothing waiting. New messages land here.</p>{foot}</div>;
    const social=s.social||{},inbox=social.inbox||[],drafts=(social.drafts||[]).filter(d=>d.status!=='Archived');
    const draftOf=m=>drafts.find(d=>d.messageId===m.id),done=m=>m.unread===false;
    const shown=inbox.filter(m=>tab==='All'?!done(m):tab==='Drafts'?Boolean(draftOf(m)):tab==='Done'?done(m):m.priority===tab&&!done(m));
    const send=(m,draft,text)=>u.confirm('Send to '+m.from+'?',()=>u.act(()=>(draft?api.saveSocialDraft({id:draft.id,platform:draft.platform,kind:'reply',title:'',text,schedule:'',messageId:m.id}):api.replySocialMessage(m.id,text))
      .then(saved=>api.proposeSocialDraft(saved.id)).then(card=>{if(card?.id){u.setTask(card.id);u.go('workshop');}return card;})),
      {detail:'On '+m.platform+': "'+text+'". It goes to the Social thread, where your Approve sends it as your account.',confirmLabel:'Approve and send'});
    return load.status==='loaded'&&<div className="cov-wide" data-inbox="">{sub}
      <div className="cov-tabs" role="tablist">{['All','Lead','Needs reply','Drafts','Done'].map(name=><button type="button" role="tab" key={name} aria-pressed={tab===name} onClick={event=>executeAction('projects.controls.activate',{handler:()=>setTab(name)},event)}>{name}{name==='All'&&<span className="ct"> {inbox.filter(m=>!done(m)).length}</span>}</button>)}</div>
      {shown.length?<div className="cov-list">{shown.map(m=>{const draft=draftOf(m),text=texts[m.id]??draft?.text;return <div className="cov-row cov-msg" key={m.id}><Chip>{m.platform}</Chip>
        <span className="slt"><b>{m.from}</b><em>{m.text}</em>{text!==undefined&&<textarea rows={2} aria-label={'Draft reply to '+m.from} value={text} onChange={event=>setTexts(state=>({...state,[m.id]:event.target.value}))}/>}</span>
        {!done(m)&&<span className="cov-acts">{text!==undefined?<Btn sm p disabled={!text.trim()} onClick={event=>executeAction('projects.controls.activate',{handler:()=>send(m,draft,text.trim())},event)}>Send…</Btn>
          :<Btn sm onClick={event=>executeAction('projects.controls.activate',{handler:()=>setTexts(state=>({...state,[m.id]:''}))},event)}>Draft reply</Btn>}
          <Btn sm ghost onClick={event=>executeAction('projects.controls.activate',{handler:()=>u.act(()=>api.readSocialMessage(m.id))},event)}>Done</Btn></span>}</div>;})}</div>
        :<p className="cov-empty">{tab==='Drafts'?'No drafts.':'Nothing waiting. New messages land here.'}</p>}{foot}</div>;
  }
  window.UI.SocialInboxDialog = SocialInboxDialog;
  window.UI.requestGroups = requestGroups;
  window.UI.Storage = Storage;
})();
