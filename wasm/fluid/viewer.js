import {FluidRenderer} from './render.js';

const get = id => document.getElementById(id);
const samples = [
  {name: '水滴撞击', end: 3.2, recording: './water-reference.mp4'},
  {name: '爆炸烟云', end: 4.2, recording: './explosion-reference.mp4'},
  {name: '水与浮球', end: Infinity},
  {name: '循环喷泉', end: Infinity},
  {name: '风浪海面', end: Infinity},
  {name: '溃坝冲流', end: 3.2}
];
const speeds = samples.map(() => 1);
let selected = 0, generation = 0, renderer, worker;
let playing = true, busy = true, atEnd = false, time = 0;
let debt = 0, previous = 0, callback = 0, lastFrame = null, pendingFrame = null;
const canvas = get('view'), stepSeconds = 1/30;
const fmt = (n, precision) => Number.isFinite(n) ? n.toFixed(precision) : '—';

function parentReady() {
  if (window.parent !== window) {
    window.parent.postMessage({type: 'fluid-loaded'}, location.origin);
  }
}
function status(state, text = '') {
  document.body.dataset.state = state;
  get('message').textContent = text;
  get('message').hidden = state === 'ready';
  const disabled = state !== 'ready';
  for (const id of ['play','push','speed']) get(id).disabled = disabled;
  get('restart').disabled = state === 'loading' || !worker;
  get('quality').disabled = !worker;
  parentReady();
}
function showError(reason) {
  playing=false;busy=false;
  status('error', '实时模拟未能启动。' + (reason || '') + (samples[selected].recording ? ' 可打开原生 Player 实录。' : ''));
}
function schedule() {
  if (!callback && !document.hidden && !busy && playing && document.body.dataset.state==='ready')
    callback=requestAnimationFrame(tick);
}
function tick(now) {
  callback=0;
  if (!playing || document.hidden || busy) return;
  if (previous) debt=Math.min(.25,debt+Math.min(.12,(now-previous)/1000)*speeds[selected]);
  previous=now;
  let steps=Math.min(3,Math.floor((debt+1.e-8)/stepSeconds));
  if (Number.isFinite(samples[selected].end)) {
    steps=Math.min(steps,Math.max(0,Math.round((samples[selected].end-time)/stepSeconds)));
  }
  if (steps>0) {
    busy=true;debt=Math.max(0,debt-steps*stepSeconds);
    worker.postMessage({type:'advance',generation,steps});
  } else schedule();
}
function transport() {
  get('play').textContent=atEnd?'重播':(playing?'暂停':'继续');
  get('play').setAttribute('aria-label',atEnd?'重播示例':(playing?'暂停模拟':'继续模拟'));
}
function setScene(index, resetCamera=true) {
  generation++;selected=index;lastFrame=null;pendingFrame=null;
  playing=true;busy=true;atEnd=false;time=0;debt=0;previous=0;
  cancelAnimationFrame(callback);callback=0;
  document.body.dataset.case=String(index);
  for(const button of document.querySelectorAll('[data-case]')) {
    if(button.tagName==='BUTTON')button.setAttribute('aria-pressed',String(Number(button.dataset.case)===index));
  }
  get('speed').value=String(speeds[index]);
  get('push').hidden=index!==2;
  for(const field of document.querySelectorAll('.ball-metric')) field.hidden=index!==2;
  get('triangles').closest('div').hidden=index===1;
  get('grid').closest('div').hidden=index!==1;
  get('particles').closest('div').hidden=index===1 || index===4;
  for(const id of ['time','triangles','grid','particles','lift','reaction','level','submersion'])get(id).textContent='—';
  const recording=get('recording');
  recording.hidden=!samples[index].recording;
  if(samples[index].recording)recording.href=samples[index].recording;
  else recording.removeAttribute('href');
  transport();
  if(!worker)return;
  if(resetCamera)renderer.setCase(index);
  status('loading','正在初始化'+samples[index].name+'…');
  worker.postMessage({type:'reset',kind:index,highQuality:get('quality').value==='high',generation});
}
function acceptFrame(frame) {
  if(frame.generation!==generation)return;
  if(frame.type==='error'){showError(frame.message);return;}
  busy=false;
  if(renderer.gl.isContextLost()){
    lastFrame=frame;
    return;
  }
  if (!playing && !atEnd && document.body.dataset.state==='ready') {
    pendingFrame=frame;
    return;
  }
  lastFrame=frame;time=frame.time;
  try {
    renderer.update(frame);renderer.draw();
  } catch(error) {showError(error.message);return;}
  get('time').textContent=fmt(time,2);
  if(selected===1)get('grid').textContent=frame.dimensions.join(' × ');
  else get('triangles').textContent=(frame.indices.length/3).toLocaleString();
  if(frame.particles>0)get('particles').textContent=frame.particles.toLocaleString();
  if(selected===2){
    const s=frame.stats;
    get('lift').textContent=fmt(s[4],2);get('reaction').textContent=fmt(s[5],2);
    get('level').textContent=fmt(s[6],3);get('submersion').textContent=fmt(s[7]*100,0);
  }
  if(document.body.dataset.state!=='ready')status('ready');
  if(time>=samples[selected].end-1.e-5){atEnd=true;playing=false;transport();}
  schedule();
}
for(const button of document.querySelectorAll('nav [data-case]')){
  button.addEventListener('click',()=> {
    const index=Number(button.dataset.case);
    if(index===selected)return;
    setScene(index);
    if(!worker)showError('浏览器未能创建 WebGL 2 画面。');
  });
}
get('play').addEventListener('click',()=>{
  if(atEnd){setScene(selected,false);return;}
  playing=!playing;previous=0;debt=0;transport();
  if(playing && pendingFrame){
    const next=pendingFrame;pendingFrame=null;acceptFrame(next);
  }
  schedule();
});
get('restart').addEventListener('click',()=>setScene(selected,false));
get('push').addEventListener('click',()=>{
  if(selected!==2 || !worker || document.body.dataset.state!=='ready')return;
  // Start a new sequence so an already queued pre-impulse frame cannot reopen the step queue.
  generation++;pendingFrame=null;busy=true;playing=true;previous=0;debt=0;transport();
  worker.postMessage({type:'push',generation});
});
get('quality').addEventListener('change',()=>setScene(selected,false));
get('speed').addEventListener('change',()=>{speeds[selected]=Number(get('speed').value);previous=0;debt=0;});
get('camera').addEventListener('click',()=>{if(renderer){renderer.resetCamera();renderer.draw();}});

const pointers=new Map();
function pointerSpan() {
  const [a,b]=pointers.values();
  return Math.hypot(a.x-b.x,a.y-b.y);
}
canvas.addEventListener('pointerdown',e=>{
  if(!renderer || pointers.size>=2)return;
  pointers.set(e.pointerId,{x:e.clientX,y:e.clientY});
  canvas.setPointerCapture(e.pointerId);
});
canvas.addEventListener('pointermove',e=>{
  const last=pointers.get(e.pointerId);
  if(!last)return;
  const before=pointers.size===2?pointerSpan():0;
  pointers.set(e.pointerId,{x:e.clientX,y:e.clientY});
  if(pointers.size===2){
    const after=pointerSpan();
    if(before>2 && after>2)renderer.zoom(before/after);
  }else{
    renderer.rotate((last.x-e.clientX)*.007,(e.clientY-last.y)*.006);
  }
  renderer.draw();
});
canvas.addEventListener('lostpointercapture',e=>pointers.delete(e.pointerId));
canvas.addEventListener('wheel',e=>{
  if(!renderer)return;e.preventDefault();
  renderer.zoom(Math.exp(Math.max(-150,Math.min(150,e.deltaY))*.002));renderer.draw();
},{passive:false});
canvas.addEventListener('keydown',e=>{
  if(!renderer)return;
  switch(e.key){
    case 'ArrowLeft':renderer.rotate(-.1,0);break;
    case 'ArrowRight':renderer.rotate(.1,0);break;
    case 'ArrowDown':renderer.rotate(0,-.08);break;
    case 'ArrowUp':renderer.rotate(0,.08);break;
    case '+':case '=':renderer.zoom(.90);break;
    case '-':renderer.zoom(1.10);break;
    default:return;
  }
  e.preventDefault();renderer.draw();
});
document.addEventListener('visibilitychange',()=>{previous=0;debt=0;schedule();});
canvas.addEventListener('webglcontextlost',e=>{
  e.preventDefault();playing=false;transport();status('loading','正在恢复图形设备…');
});
canvas.addEventListener('webglcontextrestored',()=>{
  try{
    renderer=new FluidRenderer(canvas);renderer.setCase(selected);
    if(lastFrame)acceptFrame(lastFrame);else setScene(selected);
  }catch(e){showError(e.message);}
});
new ResizeObserver(()=>renderer?.draw()).observe(canvas);
window.addEventListener('pagehide',e=>{if(!e.persisted)worker?.terminate();});
try {
  renderer=new FluidRenderer(canvas);
  worker=new Worker(new URL('./viewer-worker.js',import.meta.url),{type:'module'});
  worker.onmessage=e=>acceptFrame(e.data);
  worker.onerror=e=>showError(e.message || '请检查 WebAssembly 文件是否加载成功。');
  setScene(0);
} catch(error) {setScene(0);showError(error.message);}
