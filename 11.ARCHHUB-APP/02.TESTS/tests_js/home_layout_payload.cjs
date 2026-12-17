// Capture the actual settings-action body from Studio's adapter, without a server.
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const storage={getItem:()=>null,setItem(){}};
const window={ARCHHUB_BOOT:{nograph:true,token:'test',csrf:'test'},ARCHHUB_NATIVE_APPROVAL:true,structuredClone:globalThis.structuredClone,crypto:require('node:crypto').webcrypto,localStorage:storage,sessionStorage:storage,addEventListener(){},dispatchEvent(){}};
let body;
vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../../01.APP/nodelang/studio/api.js'),'utf8'),{window,document:{hidden:true,addEventListener(){}},console,URLSearchParams,TextEncoder,AbortSignal,setTimeout,clearTimeout,CustomEvent:class{},sessionStorage:storage,fetch:async(_url,options)=>{body=JSON.parse(options.body);return {ok:true,json:async()=>({ok:true,result:{homeLayout:body.args[0]}})};}});
const board={v:3,blocks:[{id:'b1',type:'sessions',w:2,h:4,p:{}}]};
window.ArchHubAPI.setHomeLayout({board}).then(()=>process.stdout.write(JSON.stringify(body))).catch(e=>{console.error(e);process.exitCode=1;});
