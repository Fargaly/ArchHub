const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
function adapter(){
 const storage={getItem:()=>null,setItem(){}};
 const window={ARCHHUB_BOOT:{},ARCHHUB_NATIVE_APPROVAL:true,structuredClone:globalThis.structuredClone,crypto:require('node:crypto').webcrypto,localStorage:storage,sessionStorage:storage,addEventListener(){},dispatchEvent(){}};
 vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../../01.APP/nodelang/studio/api.js'),'utf8'),{window,document:{hidden:true,addEventListener(){}},console,URLSearchParams,TextEncoder,AbortSignal,setTimeout,clearTimeout,CustomEvent:class{},sessionStorage:storage,fetch:async()=>({ok:true,json:async()=>({ok:true})})});
 return window.ArchHubAPI;
}
test('task names retain work and Arabic words while hiding session identities and priority prefixes',()=>{
 const api=adapter();
 assert.equal(api.taskTitle('P0: Review approval cards ba49bd018a12 [agent:session:ffe199]'),'Review approval cards');
 assert.equal(api.taskTitle('Coordinate doors\nPrinciple: details'),'Coordinate doors');
 assert.equal(api.taskTitle('مراجعة المخططات'),'مراجعة المخططات');
 assert.equal(api.agentName('Goose / ArchHub / session-b4cf56158a7a'),'Goose');
});
test('four requests closed since confirmation produce one plain result without failed edit dumps',async()=>{
 const api=adapter(),result=await api.approveAll(Array.from({length:4},(_,i)=>({id:'closed-'+i,input_digest:'old'})));
 assert.equal(result.approved,0);assert.equal(result.closed,4);
 assert.equal(result.message,'4 requests had already closed; nothing to approve.');
});
test('approval context uses the nearest registered root and classified action without inventing missing reasons',()=>{
 const api=adapter(),s=api.getSnapshot();
 s.workspaces.push({id:'office',name:'Office',folder:'C:/Work'},{id:'project',name:'Drawing project',folder:'C:/Work/Drawings'});
 const card={id:'context',cwd:'C:\\Work\\Drawings\\Checks',who:'Codex / ArchHub / session-12345678',taskTitle:'Review drawing index',title:'(name not supplied)',payload:{what:'Run run heavy and the remaining requested steps',command:'run-heavy.ps1',classification:{effect:'Check the drawing index',steps:['Read the index','Check the sheet references']}}};
 const context=api.approvalContext(card);
 assert.equal(context.project,'Drawing project');assert.equal(context.requester,'Codex · Review drawing index');
 assert.equal(context.effect,'Check the drawing index');assert.equal(context.steps.join(';'),'Read the index;Check the sheet references');
 assert.equal(api.approvalSummary(card),'Check the drawing index');
 assert.equal(api.approvalContext({payload:{}}).why,'Not supplied');
});
