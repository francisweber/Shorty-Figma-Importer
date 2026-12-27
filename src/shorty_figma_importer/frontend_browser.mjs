const metrics=()=>{
 const box=e=>{const r=e.getBoundingClientRect();return{x:r.x,y:r.y,width:r.width,height:r.height,right:r.right,bottom:r.bottom};};
 const identity=e=>e.getAttribute('data-layout-key')||e.getAttribute('data-figma-node')||e.getAttribute('data-frontend-group')||e.className||e.tagName;
 const scopeOf=e=>e.closest('[data-layout-scope]')?.dataset.layoutScope??null;
 const clipping=e=>{const chain=[];for(let p=e.parentElement;p;p=p.parentElement){const s=getComputedStyle(p);if(['hidden','clip','scroll','auto'].includes(s.overflowX)||['hidden','clip','scroll','auto'].includes(s.overflowY))chain.push({element:p,box:box(p),x:['hidden','clip','scroll','auto'].includes(s.overflowX),y:['hidden','clip','scroll','auto'].includes(s.overflowY),scrollInline:p.dataset.fluidScroll==='inline'&&s.overflowX==='auto'&&p.scrollWidth>p.clientWidth});}return chain;};
 const visible=(r,clips)=>{let left=r.x,right=r.right,top=r.y,bottom=r.bottom;for(const c of clips){if(c.x){left=Math.max(left,c.box.x);right=Math.min(right,c.box.right);}if(c.y){top=Math.max(top,c.box.y);bottom=Math.min(bottom,c.box.bottom);}}return{left,right,top,bottom};};
 const outliers=[],contentClips=[],textClips=[],textOverflow=[],collisions=[];
 for(const e of document.body.querySelectorAll('*')){
  const r=box(e),s=getComputedStyle(e),clips=clipping(e),v=visible(r,clips);
  if(r.width&&r.height&&(r.x<-.5||r.right>document.documentElement.clientWidth+.5))outliers.push({scope:scopeOf(e),element:identity(e),tag:e.tagName,box:r,cssWidth:s.width,position:s.position,display:s.display,overflowX:s.overflowX,effectiveOverflow:v.right>document.documentElement.clientWidth+.5||v.left<-.5,clippers:clips.map(c=>identity(c.element))});
  const isContent=(e.tagName==='IMG'&&e.alt)||['INPUT','TEXTAREA','BUTTON'].includes(e.tagName);
  if(isContent&&clips.some(c=>c.x&&!c.scrollInline&&(r.x<c.box.x-1||r.right>c.box.right+1)||c.y&&(r.y<c.box.y-1||r.bottom>c.box.bottom+1)))contentClips.push({scope:scopeOf(e),element:identity(e),box:r});
  for(const t of e.childNodes){if(t.nodeType!==3||!t.textContent.trim())continue;const range=document.createRange();range.selectNodeContents(t);for(const rect of range.getClientRects()){
    const tr={x:rect.x,y:rect.y,right:rect.right,bottom:rect.bottom};const tv=visible(tr,clips);if(tv.left<-.5||tv.right>document.documentElement.clientWidth+.5)textOverflow.push({scope:scopeOf(e),element:identity(e),text:t.textContent.trim().slice(0,80)});if(clips.some(c=>c.x&&!c.scrollInline&&(tr.x<c.box.x-1||tr.right>c.box.right+1)||c.y&&(tr.y<c.box.y-1||tr.bottom>c.box.bottom+1)))textClips.push({scope:scopeOf(e),element:identity(e),text:t.textContent.trim().slice(0,80)});
  }}
  if(s.display==='flex'||s.display==='grid'){
   const children=[...e.children].filter(c=>{const t=getComputedStyle(c);return !['absolute','fixed'].includes(t.position)&&![t.marginLeft,t.marginTop,t.marginRight,t.marginBottom].some(v=>parseFloat(v)<0);});
   for(let i=0;i<children.length;i++)for(let j=i+1;j<children.length;j++){const a=box(children[i]),b=box(children[j]);if(Math.min(a.right,b.right)-Math.max(a.x,b.x)>1.1&&Math.min(a.bottom,b.bottom)-Math.max(a.y,b.y)>1.1)collisions.push({scope:scopeOf(e),scopes:[scopeOf(children[i]),scopeOf(children[j])].filter(Boolean),parent:identity(e),a:identity(children[i]),b:identity(children[j])});}
  }
 }
 // Real glyph rectangles across independent content owners. No class-name exemptions.
 const glyphs=[],textOverlaps=[];
 const walker=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT);
 while(walker.nextNode()){
  const text=walker.currentNode,e=text.parentElement;
  if(!text.textContent.trim()||['STYLE','SCRIPT'].includes(e.tagName)||e.closest('[data-layout-role="decoration"],[data-import-role="decoration"]'))continue;
  const style=getComputedStyle(e);if(style.display==='none'||style.visibility==='hidden')continue;
  const range=document.createRange();range.selectNodeContents(text);
  for(const r of range.getClientRects()){
   const v=visible({x:r.x,right:r.right,y:r.y,bottom:r.bottom},clipping(e));
   if(v.right>v.left&&v.bottom>v.top)glyphs.push({e,r:v,text:text.textContent.trim().slice(0,80)});
  }
 }
 const reported=new Set();
 for(let i=0;i<glyphs.length;i++)for(let j=i+1;j<glyphs.length;j++){
  const a=glyphs[i],b=glyphs[j];
  if(a.e===b.e||a.e.contains(b.e)||b.e.contains(a.e))continue;
  if(Math.min(a.r.right,b.r.right)-Math.max(a.r.left,b.r.left)<=1.1||Math.min(a.r.bottom,b.r.bottom)-Math.max(a.r.top,b.r.top)<=1.1)continue;
  const ai=identity(a.e.closest('[data-figma-node]')??a.e),bi=identity(b.e.closest('[data-figma-node]')??b.e),key=ai+'|'+bi;
  if(reported.has(key))continue;reported.add(key);
  textOverlaps.push({scope:scopeOf(a.e)===scopeOf(b.e)?scopeOf(a.e):null,scopes:[...new Set([scopeOf(a.e),scopeOf(b.e)].filter(Boolean))],a:ai,b:bi,aText:a.text,bText:b.text,aRect:a.r,bRect:b.r});
 }
 const layoutMetrics=[...document.querySelectorAll('[data-figma-node],[data-layout-key],[data-frontend-group]')].map(e=>{
  const s=getComputedStyle(e);return{element:identity(e),nodeId:e.dataset.figmaNode??null,scope:scopeOf(e),parent:identity(e.parentElement),box:box(e),parentBox:box(e.parentElement),display:s.display,position:s.position,flex:s.flex,flexDirection:s.flexDirection,flexWrap:s.flexWrap,gap:s.gap,padding:s.padding,minWidth:s.minWidth,maxWidth:s.maxWidth,overflow:s.overflow,clippers:clipping(e).map(c=>identity(c.element))};
 });
 const textMetrics=[...document.querySelectorAll('p,h1,h2,h3,h4,h5,h6')].filter(e=>e.textContent.trim()).map(e=>{
  const s=getComputedStyle(e),r=box(e),owner=e.closest('[data-figma-node]'),range=document.createRange();range.selectNodeContents(e);
  const lineCount=new Set([...range.getClientRects()].filter(r=>r.width>0&&r.height>0).map(r=>Math.round(r.top*4)/4)).size;
  return {nodeId:owner?.dataset.figmaNode??null,lineCount,whiteSpace:s.whiteSpace,containerBox:owner?box(owner):null,text:e.textContent,fontSize:s.fontSize,fontFamily:s.fontFamily,
   fontWeight:s.fontWeight,lineHeight:s.lineHeight,opticalSizing:s.fontOpticalSizing,
   fontLoaded:document.fonts.check(s.fontSize+' '+s.fontFamily),box:r};
 });
 const collapsedMedia=[...document.images].filter(e=>{
  if(!e.complete||!e.naturalWidth)return false;
  for(let p=e;p;p=p.parentElement){const s=getComputedStyle(p);if(s.display==='none'||s.visibility==='hidden'||s.opacity==='0')return false;}
  const r=box(e);return r.width<.5||r.height<.5;
 }).map(e=>({element:identity(e),scope:scopeOf(e),src:e.getAttribute('src'),box:box(e)}));
 const mediaMetrics=[...document.images].map(e=>{const s=getComputedStyle(e);return{src:e.getAttribute('src'),nodeId:e.closest('[data-figma-node]')?.dataset.figmaNode??null,box:box(e),parentBox:box(e.parentElement),naturalWidth:e.naturalWidth,naturalHeight:e.naturalHeight,objectFit:s.objectFit,objectPosition:s.objectPosition};});
 const componentRoots=[...document.querySelectorAll('[data-fluid-role="content"]')].map(owner=>({
  owner:identity(owner),parentBox:box(owner),roots:[...owner.children].map(e=>({tag:e.tagName,box:box(e),
   scrollWidth:e.scrollWidth,clientWidth:e.clientWidth,scrollHeight:e.scrollHeight,clientHeight:e.clientHeight}))
 }));
 return{mediaMetrics,collapsedMedia,...(componentRoots.length?{componentRoots}:{}),textOverlaps,layoutMetrics,textMetrics,width:innerWidth,clientWidth:document.documentElement.clientWidth,viewportHeight:innerHeight,scrollWidth:document.documentElement.scrollWidth,height:document.documentElement.scrollHeight,brokenImages:[...document.images].filter(i=>!i.complete||!i.naturalWidth).map(i=>i.getAttribute('src')),geometry:[...document.querySelectorAll('[data-figma-node]')].map(e=>({node:e.dataset.figmaNode,box:Object.values(box(e)).slice(0,4)})),outliers,contentClips,textClips,textOverflow,collisions};
};

// Read-only native Chrome/CDP probe. No npm packages or external network access.
import {spawn} from 'node:child_process';
import {appendFile, mkdtemp, mkdir, rm, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {setTimeout as delay} from 'node:timers/promises';
const [target,widthsJson,captures,pageId,extraJson='[]',home='',progress]=process.argv.slice(2);
const {origin,hostname,protocol,port}=new URL(target);
if(protocol!=='http:'||hostname!=='127.0.0.1'||!port||!target.startsWith(origin+'/'))throw Error('Invalid production origin');
if(!/^[a-z][a-z0-9-]*$/.test(pageId)) throw Error('Invalid capture identity');
const widths=JSON.parse(widthsJson);
const profile=await mkdtemp(join(tmpdir(),'shorty-frontend-chrome-'));
const chrome=spawn(process.env.SHORTY_CHROME??'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',[
 '--headless','--run-all-compositor-stages-before-draw','--hide-scrollbars','--remote-debugging-pipe','--no-first-run',
 '--no-default-browser-check','--disable-background-networking','--force-color-profile=srgb','--user-data-dir='+profile,
 '--proxy-server=http://blocked.invalid:80','--proxy-bypass-list=<-loopback>;'+origin,
 '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1','--force-webrtc-ip-handling-policy=disable_non_proxied_udp',
],{stdio:['ignore','ignore','ignore','pipe','pipe']});
let launchError;
chrome.on('error',error=>{launchError=error;});
for(const signal of ['SIGINT','SIGTERM'])process.once(signal,()=>chrome.kill());
const closed=new Promise(resolve=>chrome.once('close',resolve));
let buffer=Buffer.alloc(0),id=0,sessionId;const pending=new Map();
function disconnected(){
 launchError??=Error('Chrome debugging pipe closed');
 for(const request of pending.values()){clearTimeout(request.timer);request.reject(launchError);}
 pending.clear();
}
chrome.stdio[3].on('error',disconnected);
chrome.stdio[4].on('end',disconnected);
chrome.stdio[4].on('data',chunk=>{
 buffer=Buffer.concat([buffer,chunk]);let end;
 while((end=buffer.indexOf(0))>=0){const message=JSON.parse(buffer.subarray(0,end).toString());buffer=buffer.subarray(end+1);
  if(message.method&&message.sessionId===sessionId){observe(message.method,message.params);continue;}
  const request=pending.get(message.id);if(!request)continue;clearTimeout(request.timer);pending.delete(message.id);
  message.error?request.reject(Error(JSON.stringify(message.error))):request.resolve(message.result);
 }
});
function call(method,params={},session=sessionId){return new Promise((resolve,reject)=>{
 if(launchError)return reject(launchError);
 const number=++id;const timer=setTimeout(()=>{pending.delete(number);reject(Error(method+': timeout'));},7000);
 pending.set(number,{resolve,reject,timer});chrome.stdio[3].write(JSON.stringify({id:number,method,params,sessionId:session})+'\0');
});}
async function evaluate(expression){const r=await call('Runtime.evaluate',{expression,awaitPromise:true,returnByValue:true});if(r.exceptionDetails)throw Error('Browser evaluation failed');return r.result.value;}
// Fetch gates every request, including redirects. The dead proxy also covers
// background targets outside this CDP session. Never persist the ephemeral port.
// Resizing can start requests in the outgoing document before the new one commits.
// Keep only IDs across navigations, never the previous viewport's evidence.
let network,navigation=0;
const loaderOwners=new Map(),requestOwners=new Map(),frameLoaders=new Map();
const clean=text=>String(text).replaceAll(origin+'/','/').replaceAll(origin,'<origin>');
const sorted=rows=>rows.sort((a,b)=>JSON.stringify(a).localeCompare(JSON.stringify(b)));
function observe(method,p){
 // Network events can precede the Page.navigate reply. Subframes have their
 // own loaders. Completion events and network logs may carry only a request ID.
 if(method==='Page.frameNavigated')frameLoaders.set(p.frame.id,p.frame.loaderId);
 if(method==='Network.requestWillBeSent'){
  if(p.loaderId&&!loaderOwners.has(p.loaderId))loaderOwners.set(p.loaderId,navigation);
  requestOwners.set(p.requestId,loaderOwners.get(p.loaderId)??navigation);
 }
 if(method==='Fetch.requestPaused'){
  // Always enforce isolation, even for an old or not yet attributed request.
  // A cancelled resize fetch may never get a requestWillBeSent event.
  // Until the frame commits, such subresources belong to the outgoing loader.
  const owner=requestOwners.get(p.networkId)??(p.resourceType==='Document'?undefined:loaderOwners.get(frameLoaders.get(p.frameId)));
  const evidence=(owner===undefined||owner===navigation)?network:null;
  const url=p.request.url;
  const allow=url.startsWith(origin+'/')||/^(data:|blob:)/.test(url);
  if(!allow)evidence?.blocked.add(clean(url));
  call(allow?'Fetch.continueRequest':'Fetch.failRequest',{requestId:p.requestId,...(allow?{}:{errorReason:'BlockedByClient'})})
   .catch(()=>evidence?.errors.add('Request interception failed'));
  return;
 }
 if(!network)return;
 const requestId=method==='Log.entryAdded'?p.entry.networkRequestId:p.requestId;
 const owner=requestOwners.get(requestId)??loaderOwners.get(p.loaderId);
 if(owner!==undefined&&owner!==navigation)return;
 const {requests,inflight,errors,blocked}=network;
 if(method==='Network.requestWillBeSent'&&!/^(data:|blob:)/.test(p.request.url)){
  requests.set(p.requestId,{url:clean(p.request.url),type:p.type});
  inflight.add(p.requestId);
 }
 const row=requests.get(p.requestId);
 if(method==='Network.responseReceived'&&row)row.status=p.response.status;
 if((method==='Network.loadingFinished'||method==='Network.loadingFailed')&&row){
  inflight.delete(p.requestId);
  if(p.errorText)row.failure=p.errorText;
  if(p.blockedReason)blocked.add(row.url);
  network.last=Date.now();
 }
 if(method==='Runtime.exceptionThrown'){
  const d=p.exceptionDetails;
  errors.add(clean(d.exception?.description??d.text));
 }
 if(method==='Runtime.consoleAPICalled'&&p.type==='error')errors.add(clean(p.args.map(a=>a.value??a.description).join(' ')));
 if(method==='Log.entryAdded'&&p.entry.level==='error'){
  // Network failures are evaluated by request ID and expected status below.
  if(p.entry.source==='network'&&requests.has(p.entry.networkRequestId))return;
  if(p.entry.source==='security')blocked.add(clean(p.entry.text));
  errors.add(clean(p.entry.text));
 }
}
async function navigate(path){
 const url=origin+path;
 navigation++;
 network={requests:new Map(),inflight:new Set(),errors:new Set(),blocked:new Set(),last:Date.now()};
 const response=await call('Page.navigate',{url});
 if(response.loaderId)loaderOwners.set(response.loaderId,navigation);
 if(response.errorText)throw Error(response.errorText);
 let ready=false;
 for(let attempt=0;attempt<200;attempt++){
  if(await evaluate("location.href==="+JSON.stringify(url)+"&&document.readyState==='complete'")){
   ready=true;break;
  }
  await delay(25);
 }
 if(!ready)throw Error('Page did not load');
 await evaluate("Promise.all([...document.images].map(i=>{i.loading='eager';return i.decode().catch(()=>null)})).then(()=>true)");
 for(let pass=0;pass<3;pass++){
  const end=Date.now()+5000;
  while(network.inflight.size||Date.now()-network.last<100){
   if(Date.now()>end)throw Error('Network did not settle');
   await delay(25);
  }
  await evaluate('document.fonts.ready.then(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))).then(()=>true)');
  if(!network.inflight.size&&Date.now()-network.last>=100)return;
 }
 throw Error('Unstable page');
}
async function evidence(path,expected){
 const state=await evaluate(`({
  path:location.pathname,
  icon:!!document.querySelector('link[rel~=icon]'),
  noindex:[...document.querySelectorAll('meta[name=robots i]')].some(m=>m.content.toLowerCase().split(/[, ]+/).includes('noindex')),
  links:[...document.links].filter(a=>a.origin===location.origin).map(a=>a.pathname),
  stylesMissing:[...document.querySelectorAll('link[rel~=stylesheet]')].filter(l=>!l.disabled&&!l.sheet).map(l=>l.getAttribute('href'))
 })`);
 return networkEvidence(path,expected,state);
}
function networkEvidence(path,expected,state){
 const {errors,blocked,requests}=network;
 const actual=[...requests.values()].find(r=>r.type==='Document'&&r.url===path)?.status??null;
 if(network.inflight.size)errors.add('Unfinished network requests');
 const resources=[];
 for(const row of requests.values()){
  if(row.type==='Other'&&row.url==='/favicon.ico'&&!state?.icon&&row.status===404)continue;
  if(row.type==='Document'&&row.url===path&&!row.failure)continue;
  resources.push(row);
 }
 const failures=resources.filter(r=>r.failure||!(r.status>=200&&r.status<300));
 if(state&&(actual!==expected||state.path!==path))errors.add('Unexpected document URL or HTTP status');
 for(const href of state?.stylesMissing??[])errors.add('Stylesheet not loaded: '+clean(href));
 return {path,expected,actual,resources:sorted(resources),failures:sorted(failures),blocked:[...blocked].sort(),
         errors:[...errors].sort(),noindex:state?.noindex,homeLinks:state&&home?state.links.filter(p=>p===home).length:null};
}
async function screenshot(width,height){
 const options={format:'png',fromSurface:true,captureBeyondViewport:true,clip:{x:0,y:0,width,height,scale:1}};
 const result={status:'unstable',attempts:0,saved:false};
 let last;
 try{
  while(result.attempts<4){
   if(last)await evaluate('new Promise(r=>requestAnimationFrame(()=>r(true)))');
   result.attempts++;
   const {data}=await call('Page.captureScreenshot',options);
   if(!data)throw Error('Empty screenshot');
   if(data===last){result.status='stable';break;}
   last=data;
  }
 }catch(error){
  result.status='failed';
  result.error=clean(error.message);
 }
 if(last){
  try{
   await mkdir(captures,{recursive:true});
   await writeFile(join(captures,pageId+'-'+width+'.png'),Buffer.from(last,'base64'));
   result.saved=true;
  }catch(error){
   result.status='failed';
   result.error='PNG write failed: '+error.code;
  }
 }
 return result;
}
// Retain completed viewports even if the outer process timeout fires.
const results=[],probes=[],path=new URL(target).pathname;
let version,interrupted;
try{
 await delay(50);if(launchError)throw launchError;
 version=await call('Browser.getVersion');const {targetId}=await call('Target.createTarget',{url:'about:blank'});
 ({sessionId}=await call('Target.attachToTarget',{targetId,flatten:true}));await call('Page.enable');await call('DOM.enable');await call('CSS.enable');
 await call('Network.enable');await call('Network.setCacheDisabled',{cacheDisabled:true});
 await call('Runtime.enable');await call('Log.enable');await call('Fetch.enable',{patterns:[{urlPattern:'*'}]});
 for(const width of widths){
  const result={width};
  network=null;
  try{
   await call('Emulation.setDeviceMetricsOverride',{width,height:1100,deviceScaleFactor:1,mobile:false});
   await navigate(path);
   Object.assign(result,await evaluate("("+metrics.toString()+")()"));
   // CSS requests and document.fonts.check() alone do not prove which face
   // supplied the glyphs. Query Chrome's platform fonts for representative runs.
   const documentNode=(await call('DOM.getDocument',{depth:0})).root.nodeId;
   const candidates=(await call('DOM.querySelectorAll',{nodeId:documentNode,selector:'p > span,h1 > span,h2 > span,h3 > span,h4 > span,h5 > span,h6 > span,label,input,button'})).nodeIds;
   const fontSamples=[],sampled=new Set();
   for(const nodeId of candidates){
    const computed=(await call('CSS.getComputedStyleForNode',{nodeId})).computedStyle;
    const style=Object.fromEntries(computed.map(p=>[p.name,p.value]));
    const requested={family:style['font-family'],weight:style['font-weight'],variations:style['font-variation-settings']};
    const key=JSON.stringify(requested);if(sampled.has(key)||style.display==='none')continue;
    const actual=(await call('CSS.getPlatformFontsForNode',{nodeId})).fonts.filter(f=>f.glyphCount>0);
    if(!actual.length)continue;sampled.add(key);
    const first=requested.family.split(',')[0].replace(/["']/g,'').trim();
    const normalized=t=>t.toLowerCase().replace(/[^a-z0-9]/g,'').replace(/variable$/,'');
    const generic=['serif','sans-serif','monospace','system-ui','cursive','fantasy'].includes(first);
    const fallbackSuspected=!generic&&!actual.some(f=>normalized(f.familyName)===normalized(first)||normalized((f.postScriptName??'').split('-')[0])===normalized(first));
    fontSamples.push({requested,actual,fallbackSuspected});
   }
   result.fontSamples=fontSamples;
   result.fontFaces=await evaluate('[...document.fonts].map(f=>({family:f.family,weight:f.weight,style:f.style,status:f.status}))');
   result.screenshot=await screenshot(width,result.height);
   // Finish network accounting *after* capture, including late console errors.
   result.http=await evidence(path,200);
   result.status='verified';
  }catch(error){
   result.status='not-checked';
   result.error=clean(error.message);
   if(network)result.http=networkEvidence(path,200);
  }
  results.push(result);
  if(progress)await appendFile(progress,JSON.stringify(result)+'\n');
  if(launchError)throw launchError;
 }
 for(const {path,expected} of JSON.parse(extraJson)){
  await navigate(path);
  probes.push(await evidence(path,expected));
 }
}catch(error){
 interrupted=error.code||clean(error.message);
}finally{
 for(const width of widths.slice(results.length))results.push({width,status:'not-checked',error:interrupted});
 const complete=!interrupted&&results.every(v=>v.status==='verified');
 process.stdout.write(JSON.stringify({probes,status:complete?'verified':'not-verified',browser:version?.product,
                                     viewports:results,error:interrupted})+'\n');
 for(const request of pending.values())clearTimeout(request.timer);pending.clear();
 chrome.kill();const force=setTimeout(()=>chrome.kill('SIGKILL'),1500);await closed;clearTimeout(force);await rm(profile,{recursive:true,force:true,maxRetries:3});
}
