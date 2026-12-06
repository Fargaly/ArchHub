import fs from 'node:fs';
import path from 'node:path';
import net from 'node:net';
import crypto from 'node:crypto';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import {fileURLToPath} from 'node:url';
import {stateDir,workshopPython} from './paths.mjs';
import {validateModel,sendSelectedOpenCode} from './opencode-model.mjs';
const root=stateDir();
const execute=promisify(execFile);
let cachedAt=0,cached=[],pendingProcesses;
// Antigravity language servers, their CSRF token and loopback ports, listed with psutil under pythonw:
// a powershell poll here flashed a console every 5 s under a parent that ignores windowsHide.
const AG_SCRIPT=String.raw`import json,re,psutil
rows=[]
for p in psutil.process_iter(['pid','name','exe','cmdline']):
    if (p.info['name'] or '').lower() not in ('language_server.exe','language_server_windows_x64.exe'):continue
    exe=p.info['exe'] or ''
    if not re.search(r'\\Programs\\Antigravity(?: IDE)?\\',exe,re.I):continue
    m=re.search(r'--csrf_token[= ]+([^ ]+)',' '.join(p.info['cmdline'] or []))
    if not m:continue
    try:ports=[c.laddr.port for c in p.net_connections('tcp') if c.status==psutil.CONN_LISTEN and c.laddr.ip=='127.0.0.1']
    except psutil.Error:ports=[]
    rows.append({'pid':p.info['pid'],'app':'antigravity-ide' if re.search('Antigravity IDE',exe,re.I) else 'antigravity','token':m.group(1),'ports':ports})
print(json.dumps(rows))`;
const ANTIGRAVITY_LIST_NODE={id:'workshop.antigravity_list',params:{list_ms:15000}};
export async function antigravityProcesses(){
 if(Date.now()-cachedAt<5000)return cached;
 if(pendingProcesses)return pendingProcesses;
 // Authentication travels only through this child-process capture into memory.
 pendingProcesses=execute(workshopPython(path.dirname(fileURLToPath(import.meta.url))),['-I','-c',AG_SCRIPT],{windowsHide:true,timeout:ANTIGRAVITY_LIST_NODE.params.list_ms,encoding:'utf8'})
  .then(({stdout})=>{cached=JSON.parse(stdout);cachedAt=Date.now();return cached;});
 try{return await pendingProcesses;}finally{pendingProcesses=undefined;}
}
export async function agCall(endpoint,method,body={}){
 const processInfo=(await antigravityProcesses()).find(p=>p.pid===endpoint.pid&&p.app===endpoint.app&&p.ports.includes(endpoint.port));
 if(!processInfo)throw new Error('Antigravity process or endpoint changed; reconnect');
 const res=await fetch(`http://127.0.0.1:${endpoint.port}/exa.language_server_pb.LanguageServerService/${method}`,{method:'POST',headers:{'Content-Type':'application/json','Connect-Protocol-Version':'1','x-codeium-csrf-token':processInfo.token},body:JSON.stringify(body),signal:AbortSignal.timeout(15000)});
 if(!res.ok)throw new Error(`${endpoint.app} ${method}: HTTP ${res.status}; no automatic retry`);
 return await res.json();
}
// A running OpenCode registers where the plugin it loaded at start says: this Workshop folder, or
// (an OpenCode started before the Workshop plugin was written) the older Session Link folder beside it.
const runtimeDirs=()=>[path.join(root,'opencode-runtimes'),path.join(path.dirname(root),'session-link','opencode-runtimes')];
const runtimeFile=id=>runtimeDirs().map(d=>path.join(d,id+'.json')).find(f=>fs.existsSync(f));
const processAlive=pid=>{try{process.kill(pid,0);return true;}catch(e){return e.code==='EPERM';}};
export async function pluginRpc(request,runtimeId){
 if(!Number.isInteger(runtimeId)||!runtimeFile(runtimeId))throw new Error('Exact OpenCode runtime required');
 const cfg=JSON.parse(fs.readFileSync(runtimeFile(runtimeId),'utf8'));
 const token=JSON.parse(fs.readFileSync(cfg.keyPath,'utf8')).peerToken;
 return new Promise((resolve,reject)=>{const s=net.connect(cfg.control);let data='';s.setEncoding('utf8');const timer=setTimeout(()=>{s.destroy();reject(new Error('OpenCode timeout; delivery may be uncertain'));},180000);s.on('error',e=>{clearTimeout(timer);reject(e);});s.on('connect',()=>s.write(JSON.stringify({...request,token})+'\n'));s.on('data',c=>{data+=c;if(data.length>2000000){s.destroy();clearTimeout(timer);reject(new Error('Oversized OpenCode response'));return;}if(data.includes('\n')){clearTimeout(timer);s.destroy();try{const r=JSON.parse(data);r.ok?resolve(r.result):reject(new Error(r.error));}catch(e){reject(e);}}});});
}
export async function discoverExtra({apps=['opencode','antigravity','antigravity-ide'],onProgress=()=>{}}={}){
 const result={opencode:[],antigravity:[],'antigravity-ide':[],adapterStatus:{}};
 result.adapterStatus.opencode='plugin not active; reload OpenCode and open a workspace';
 if(apps.includes('opencode')){
  const ids=new Set();
  for(const dir of runtimeDirs()){try{for(const n of fs.readdirSync(dir))if(/^\d+\.json$/.test(n))ids.add(Number(n.slice(0,-5)));}catch(e){if(e.code!=='ENOENT')process.stderr.write('workshop: '+dir+' unreadable: '+e.message+'\n');}}
  for(const id of [...ids].filter(processAlive)){try{result.opencode.push(...await pluginRpc({operation:'list'},id));result.adapterStatus.opencode='live';onProgress(result);}catch(e){process.stderr.write('workshop: OpenCode '+id+' did not list sessions: '+e.message+'\n');}}
 }
 if(apps.some(app=>['antigravity','antigravity-ide'].includes(app)))try{for(const p of (await antigravityProcesses()).filter(p=>apps.includes(p.app))){
   let found=false;
   for(const port of p.ports){try{const e={app:p.app,pid:p.pid,port};let r=await agCall(e,'GetAllCascadeTrajectories');
     if(!Object.keys(r.trajectorySummaries||{}).length){
       // GetAll lists loaded trajectories only (Antigravity 2.28's hub server loads none at start).
       // Hydrate the most recent saved conversation through a native read; never create or rewrite a chat.
       const savedDir=path.join(process.env.USERPROFILE,'.gemini',p.app,'conversations');
       const saved=fs.readdirSync(savedDir).filter(n=>/^[0-9a-f-]{36}\.db$/.test(n)).sort((a,b)=>fs.statSync(path.join(savedDir,b)).mtimeMs-fs.statSync(path.join(savedDir,a)).mtimeMs)[0];
       if(saved){await agCall(e,'GetCascadeTrajectory',{cascadeId:saved.slice(0,-3)});r=await agCall(e,'GetAllCascadeTrajectories');}
     }
     if(!r.trajectorySummaries)continue;
     for(const [id,v] of Object.entries(r.trajectorySummaries))result[p.app].push({...e,id,selector:id+'@'+p.pid,title:v.summary||id,status:v.status});found=true;break;
   }catch{}}
   result.adapterStatus[p.app]=found?'live discovery':'no sessions returned';
   onProgress(result);
 }}catch{result.adapterStatus.antigravity='discovery unavailable';}
 return result;
}
export async function sendExtra(endpoint,text,{onDispatch=()=>{},model}={}){
 validateModel(model);
 if(model!==undefined && endpoint.app!=='opencode')throw new Error('Explicit model selection is OpenCode-only; not sent');
 const lockDir=path.join(root,'dispatch-locks');fs.mkdirSync(lockDir,{recursive:true});
 const lock=path.join(lockDir,crypto.createHash('sha256').update(endpoint.app+'|'+endpoint.id).digest('hex')+'.json');
 let fd;try{fd=fs.openSync(lock,'wx');}catch(e){if(e.code==='EEXIST')throw new Error('Another request owns this session dispatch lock; message not sent. If its process exited, inspect the stale lock before recovery.');throw e;}
 fs.writeFileSync(fd,JSON.stringify({pid:process.pid,app:endpoint.app,session:endpoint.id,started:new Date().toISOString()}));fs.closeSync(fd);
 const cleanup=()=>{try{fs.rmSync(lock,{force:true});}catch{}};process.once('exit',cleanup);
 try{return await sendExtraLocked(endpoint,text,onDispatch,model);}finally{cleanup();process.removeListener('exit',cleanup);}
}
async function sendExtraLocked(endpoint,text,onDispatch,model){
 if(endpoint.app==='opencode')return await sendSelectedOpenCode(r=>pluginRpc(r,endpoint.runtimeId),{operation:'send',id:endpoint.id,directory:endpoint.cwd,text},model,onDispatch);
 const all=await agCall(endpoint,'GetAllCascadeTrajectories');
 if(!all.trajectorySummaries?.[endpoint.id])throw new Error('Exact Antigravity conversation unavailable');
 const baseline=all.trajectorySummaries[endpoint.id].stepCount||0;
 if(all.trajectorySummaries[endpoint.id].status!=='CASCADE_RUN_STATUS_IDLE')throw new Error('Antigravity session is busy; message not sent');
 // The native API does not inherit configuration when omitted. Reuse the
 // latest native user configuration verbatim, in memory only, including gates.
 const trajectory=await agCall(endpoint,'GetCascadeTrajectory',{cascadeId:endpoint.id});
 const inputs=(trajectory.trajectory?.steps||[]).filter(s=>s.userInput).reverse();
 const config=inputs.map(s=>s.userInput.userConfig||s.userInput.lastUserConfig).find(c=>c?.plannerConfig?.requestedModel||c?.plannerConfig?.planModel);
 if(!config)throw new Error('No established native model/configuration; message not sent');
 onDispatch();await agCall(endpoint,'SendUserCascadeMessage',{cascadeId:endpoint.id,items:[{text}],cascadeConfig:config});
 for(let n=0;n<90;n++){
  await new Promise(r=>setTimeout(r,2000));
  const current=await agCall(endpoint,'GetAllCascadeTrajectories');
  const summary=current.trajectorySummaries?.[endpoint.id];
  if(!summary)throw new Error('Conversation disappeared after submission; delivery uncertain');
  if(summary.status!=='CASCADE_RUN_STATUS_IDLE'||summary.stepCount<=baseline)continue;
  const r=await agCall(endpoint,'GetCascadeTrajectorySteps',{cascadeId:endpoint.id,stepOffset:baseline});
  const replies=(r.steps||[]).filter(s=>s.type==='CORTEX_STEP_TYPE_PLANNER_RESPONSE').map(s=>s.plannerResponse?.modifiedResponse||s.plannerResponse?.response||s.plannerResponse?.content||'').filter(Boolean);
  if(replies.length)return {id:endpoint.id+':'+summary.stepCount,text:replies.join('\n')};
  const error=(r.steps||[]).find(s=>s.type==='CORTEX_STEP_TYPE_ERROR_MESSAGE');
  if(error)throw new Error('Antigravity: '+(error.errorMessage?.error?.shortError||'native agent error'));
 }
 throw new Error('Reply not confirmed in 180 seconds; do not repeat the submitted prompt');
}
