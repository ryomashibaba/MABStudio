/**
 * MAB Studio -> Minecraft Education placement bridge.
 * Converts an already B143-verified scene to compact, deterministic fill/setblock
 * commands. B143 remains a design-only compiler; it is never patched.
 *
 * Usage: node build.mjs --self-test | --plan PAYLOAD.json | --listen PAYLOAD.json
 * A listener only writes to the world after the active Education player sends
 * the exact !mab-build chat message in the connected world.
 */
import fs from 'node:fs';
import {pathToFileURL} from 'node:url';

export const PORT=8001;
export const BUILD_TOKEN='!mab-build';
export const SCHEMA='mab-studio-education-placement-v1';
// Studio currently has no verified source for formal ART adoption. Keep every
// world-write route closed until an external, trusted approval source exists.
const FORMAL_ART_ADOPTION_VERIFIED=false;
export const MATERIALS=Object.freeze([
  'minecraft:stone','minecraft:white_concrete','minecraft:iron_block',
  'minecraft:glass','minecraft:oak_planks','minecraft:glowstone',
  'minecraft:orange_concrete'
]);
const LAYERS=Object.freeze(['B143_STONE','B143_CONCRETE','B143_METAL',
  'B143_GLASS','B143_WOOD','B143_GLOW','B143_ACCENT']);
const MAX_VOXELS=160000;
const MAX_FILL=32768;
const MAX_COMMANDS=MAX_VOXELS;
const fail=(reason)=>{throw new Error('EDUCATION_BUILD_'+reason);};
function requireFormalArtAdoption(){
  if(!FORMAL_ART_ADOPTION_VERIFIED)fail('FORMAL_ART_ADOPTION_REQUIRED');
}
const integer=(n)=>Number.isSafeInteger(n);
const hex64=(s)=>typeof s==='string'&&/^[a-f0-9]{64}$/.test(s);

export function validatePayload(p) {
  if(!p || typeof p!=='object' || Array.isArray(p) || p.schema!==SCHEMA ||
      !hex64(p.sourceSha256) || !hex64(p.geometrySha256) ||
      !Array.isArray(p.layerNames) || p.layerNames.length!==LAYERS.length ||
      p.layerNames.some((n,i)=>n!==LAYERS[i]))fail('SOURCE_FORMAT');
  if(p.placementMode!==undefined && !['player','manual'].includes(p.placementMode))fail('PLACEMENT_MODE');
  const o=p.origin;
  if(!o || !integer(o.x)||!integer(o.y)||!integer(o.z)||
      Math.abs(o.x)>29999871||Math.abs(o.z)>29999871||o.y< -64||o.y>319)
    fail('ORIGIN');
  if(!Array.isArray(p.primitives) || p.primitives.length<1 ||
      p.primitives.length>MAX_VOXELS || p.voxels!==p.primitives.length)
    fail('VOXEL_COUNT');
  const seen=new Set();
  for(const c of p.primitives) {
    if(!Array.isArray(c) || c.length!==5 || c.some(x=>!integer(x)) ||
        c[0]<0||c[0]>=128||c[1]<0||c[1]>=96||c[2]<0||c[2]>=128||
        c[3]<0||c[3]>=LAYERS.length || c[4]!==Math.floor(c[1]/5))fail('CELL');
    const k=`${c[0]},${c[1]},${c[2]}`;
    if(seen.has(k))fail('DUPLICATE_CELL');
    seen.add(k);
    if(o.y+c[1]>319 || Math.abs(o.x+c[0])>30000000 ||
       Math.abs(o.z+c[2])>30000000)fail('WORLD_HEIGHT_OR_POSITION');
  }
  return p;
}

/** Merge contiguous cells in one axis order, then map cuboids back to XYZ. */
function mergeCuboids(primitives, axes) {
  const [a,b,c]=axes;
  const rows=new Map();
  for(const p of primitives){
    const k=p[c]*128+p[b];
    if(!rows.has(k))rows.set(k,[]);
    rows.get(k).push([p[a],p[3]]);
  }
  const runs=[];
  for(const [key,row] of rows){
    const c0=Math.floor(key/128),b0=key%128;
    row.sort((u,v)=>u[0]-v[0]);
    let start=row[0][0],end=start,m=row[0][1];
    for(let i=1;i<row.length;i++){
      const [x,mat]=row[i];
      if(x===end+1&&mat===m){end=x;continue;}
      runs.push({a1:start,a2:end,b1:b0,b2:b0,c1:c0,c2:c0,m});
      start=end=x;m=mat;
    }
    runs.push({a1:start,a2:end,b1:b0,b2:b0,c1:c0,c2:c0,m});
  }
  runs.sort((u,v)=>u.c1-v.c1||u.b1-v.b1||u.a1-v.a1||u.m-v.m);
  const rects=[], bActive=new Map();
  for(const r of runs){
    const key=`${r.c1}|${r.a1}|${r.a2}|${r.m}`,prev=bActive.get(key);
    if(prev&&prev.b2+1===r.b1)prev.b2=r.b2;
    else{const fresh={...r};rects.push(fresh);bActive.set(key,fresh);}
  }
  rects.sort((u,v)=>u.c1-v.c1||u.b1-v.b1||u.a1-v.a1);
  const boxes=[],cActive=new Map();
  for(const r of rects){
    const key=`${r.a1}|${r.a2}|${r.b1}|${r.b2}|${r.m}`,prev=cActive.get(key);
    if(prev&&prev.c2+1===r.c1)prev.c2=r.c2;
    else{const fresh={...r};boxes.push(fresh);cActive.set(key,fresh);}
  }
  return boxes.map(r=>{
    const lo=[],hi=[];
    lo[a]=r.a1;hi[a]=r.a2;lo[b]=r.b1;hi[b]=r.b2;lo[c]=r.c1;hi[c]=r.c2;
    return {lo,hi,m:r.m};
  });
}
const AXIS_ORDERS=[[0,2,1],[0,1,2],[2,0,1],[2,1,0],[1,0,2],[1,2,0]];
function slabPartition(s){
  const dims=s.hi.map((v,i)=>v-s.lo[i]+1);
  const volume=dims[0]*dims[1]*dims[2];
  // Preserve the original Y-first tie-break. Any orthogonal slab must fit
  // the command volume limit; prefer the axis that needs the fewest slabs.
  let best=null;
  for(const axis of [1,0,2]){
    const area=volume/dims[axis];
    const step=Math.floor(MAX_FILL/area);
    if(step<1)continue;
    const count=Math.ceil(dims[axis]/step);
    if(best===null||count<best.count)best={axis,area,step,count};
    if(count===Math.ceil(volume/MAX_FILL))break;
  }
  if(best===null)fail('FILL_PARTITION');
  return best;
}
function commandCount(boxes){
  return boxes.reduce((n,s)=>n+slabPartition(s).count,0);
}

/** Select the fewest exact fill/setblock commands from six greedy axis orders.
 * The original X/Z/Y candidate wins ties. No holes or foreign cells are filled.
 */
export function plan(p) {
  validatePayload(p);
  const materialCounts=new Array(LAYERS.length).fill(0);
  for(const cell of p.primitives)materialCounts[cell[3]]++;
  const lowerBound=materialCounts.reduce((n,count)=>n+Math.ceil(count/MAX_FILL),0);
  let best=mergeCuboids(p.primitives,AXIS_ORDERS[0]);
  let bestCount=commandCount(best);
  for(let i=1;i<AXIS_ORDERS.length&&bestCount>lowerBound;i++){
    const candidate=mergeCuboids(p.primitives,AXIS_ORDERS[i]);
    const count=commandCount(candidate);
    if(count<bestCount){best=candidate;bestCount=count;}
  }
  const commands=[],origin=p.origin;
  let blocks=0;
  for(const s of best){
    const {axis,area,step}=slabPartition(s);
    const offset=[origin.x,origin.y,origin.z];
    for(let start=s.lo[axis];start<=s.hi[axis];start+=step){
      const end=Math.min(s.hi[axis],start+step-1),n=area*(end-start+1);
      const a=s.lo.map((v,i)=>offset[i]+(i===axis?start:v));
      const b=s.hi.map((v,i)=>offset[i]+(i===axis?end:v));
      if(n<1||n>MAX_FILL)fail('FILL_VOLUME');
      const block=MATERIALS[s.m];
      const command=n===1 ? `setblock ${a.join(' ')} ${block}` :
        `fill ${a.join(' ')} ${b.join(' ')} ${block}`;
      commands.push({command,blocks:n});blocks+=n;
      if(commands.length>MAX_COMMANDS)fail('COMMAND_BUDGET');
    }
  }
  if(blocks!==p.voxels||commands.length!==bestCount)fail('CELL_ACCOUNTING');
  return {commands,blocks,origin,sourceSha256:p.sourceSha256,
    geometrySha256:p.geometrySha256};
}

function report(type,body={}){process.stdout.write(JSON.stringify({type,...body})+'\n');}
function exitSoon(code){setTimeout(()=>process.exit(code),75).unref();}
function readPayload(file){
  if(typeof file!=='string' || !file || !fs.statSync(file).isFile() ||
      fs.statSync(file).size>9*1024*1024)fail('PAYLOAD_FILE');
  return JSON.parse(fs.readFileSync(file,'utf8'));
}
export function commandSucceeded(result){
  // SocketBE CommandResult supplies statusCode, not a guaranteed successCount.
  // The same nonnegative status contract is used by its World.fillBlocks API.
  return result && result.transportError!==true &&
    Number.isInteger(result.statusCode) && result.statusCode>=0;
}
export async function perform(world,compiled,onProgress=()=>{}){
  requireFormalArtAdoption();
  if(!world || typeof world.runCommand!=='function')fail('WORLD');
  let completed=0,confirmedBlocks=0;
  for(const entry of compiled.commands){
    let response;
    try{response=await world.runCommand(entry.command,{timeout:12000,noResponse:false});}
    catch(error){
      const e=new Error('COMMAND_TRANSPORT_'+String(error?.message??'unknown').slice(0,160));
      e.completed=completed;e.confirmedBlocks=confirmedBlocks;throw e;
    }
    if(!commandSucceeded(response)){
      const e=new Error('COMMAND_REJECTED_'+String(response?.statusMessage??'unknown').slice(0,160));
      e.completed=completed;e.confirmedBlocks=confirmedBlocks;throw e;
    }
    completed++;confirmedBlocks+=entry.blocks;
    if(completed===compiled.commands.length || completed%20===0)
      onProgress({completed,commands:compiled.commands.length,confirmedBlocks});
  }
  return {completed,commands:compiled.commands.length,confirmedBlocks};
}
async function listen(payload){
  requireFormalArtAdoption();
  const compiled=plan(payload); // parse, validate, and build all commands before opening the port
  const {Server,ServerEvent}=await import('socket-be');
  const server=new Server({port:PORT,webSocketOptions:{host:'127.0.0.1',maxPayload:65536}});
  let started=false;
  const timer=setTimeout(()=>{
    if(!started){report('timeout',{message:'NO_GAME_CONNECTION_OR_CHAT',completed:0});exitSoon(3);}
  },180000);
  server.on(ServerEvent.Open,()=>report('listening',{
    host:'127.0.0.1',port:PORT,token:BUILD_TOKEN,
    commands:compiled.commands.length,blocks:compiled.blocks,
    origin:compiled.origin
  }));
  server.on(ServerEvent.PlayerChat,async ev=>{
    if(started || ev?.message!==BUILD_TOKEN || !ev?.world)return;
    started=true;clearTimeout(timer);
    report('started',{commands:compiled.commands.length,blocks:compiled.blocks});
    try{
      const result=await perform(ev.world,compiled,progress=>report('progress',progress));
      report('result',{
        ...result,sourceSha256:compiled.sourceSha256,
        geometrySha256:compiled.geometrySha256,
        note:'Minecraft command replies confirmed; independent in-world readback not performed'
      });
      exitSoon(0);
    }catch(error){
      report('error',{message:String(error?.message??'error').slice(0,240),
        completed:error?.completed??0,confirmedBlocks:error?.confirmedBlocks??0,
        partialWorldMayRemain:true});
      exitSoon(2);
    }
  });
}
/** Always-on bridge. Education connects once with /wsserver localhost:8001.
 * Subsequent Studio button clicks use stdin, never an in-game chat token.
 */
async function serve(){
  requireFormalArtAdoption();
  const {Server,ServerEvent}=await import('socket-be');
  const {createInterface}=await import('node:readline');
  const server=new Server({port:PORT,webSocketOptions:{host:'127.0.0.1',maxPayload:65536}});
  let busy=false;
  server.on(ServerEvent.Open,()=>report('listening',{port:PORT,
    connectCommand:`/wsserver 127.0.0.1:${PORT}`}));
  const reader=createInterface({input:process.stdin,crlfDelay:Infinity});
  reader.on('line',async line=>{
    if(line.length>9*1024*1024){report('error',{message:'PAYLOAD_TOO_LARGE'});return;}
    if(busy){report('error',{message:'BUILD_ALREADY_RUNNING'});return;}
    busy=true;
    let compiled;
    try {
      const request=JSON.parse(line);
      if(request?.action!=='build')fail('UNKNOWN_ACTION');
      const worlds=server.getWorlds();
      if(worlds.length!==1){
        report('error',{message:worlds.length===0 ?
          'MINECRAFT_NOT_CONNECTED: /wsserver 127.0.0.1:8001' :
          'MULTIPLE_WORLDS_CONNECTED',completed:0,confirmedBlocks:0});
        return;
      }
      let payload=request.payload;
      if(payload?.placementMode==='player'){
        const player=await worlds[0].getLocalPlayer();
        const position=await player.getLocation();
        if(!position || !['x','y','z'].every(a=>Number.isFinite(position[a])))fail('PLAYER_POSITION_UNAVAILABLE');
        payload={...payload,origin:{x:Math.floor(position.x)+8,
          y:Math.floor(position.y)-1,z:Math.floor(position.z)+8}};
      }
      compiled=plan(payload);
      report('started',{commands:compiled.commands.length,blocks:compiled.blocks,origin:compiled.origin});
      const result=await perform(worlds[0],compiled,p=>report('progress',p));
      report('result',{...result,sourceSha256:compiled.sourceSha256,
        geometrySha256:compiled.geometrySha256,origin:compiled.origin,readbackVerified:false});
    }catch(error){
      report('error',{message:String(error?.message??'error').slice(0,240),
        completed:error?.completed??0,confirmedBlocks:error?.confirmedBlocks??0,
        partialWorldMayRemain:true});
    }finally{busy=false;}
  });
  reader.on('close',async()=>{await server.stop();process.exit(0);});
}
async function selfTest(){
  const sha='a'.repeat(64);
  const payload={schema:SCHEMA,sourceSha256:sha,geometrySha256:sha,
    origin:{x:100,y:63,z:-10},layerNames:[...LAYERS],voxels:5,
    primitives:[[0,0,0,0,0],[1,0,0,0,0],[0,0,1,0,0],[1,0,1,0,0],[3,1,0,4,0]]};
  const compiled=plan(payload);
  if(compiled.blocks!==5||compiled.commands.length!==2||FORMAL_ART_ADOPTION_VERIFIED)
    fail('SELF_TEST');
  report('test',{result:'PASS',commands:2,blocks:5,worldWrites:0,
    formalArtAdoptionVerified:FORMAL_ART_ADOPTION_VERIFIED});
}
const main=process.argv[1] && import.meta.url===pathToFileURL(process.argv[1]).href;
if(main){
  const [action,filename,...extra]=process.argv.slice(2);
  try{
    if(extra.length || (!['--self-test','--serve'].includes(action)&&!filename))fail('ARGS');
    if(action==='--self-test')await selfTest();
    else if(action==='--serve')await serve();
    else if(action==='--plan'){
      const compiled=plan(readPayload(filename));
      report('plan',{commands:compiled.commands.length,blocks:compiled.blocks,origin:compiled.origin});
    }else if(action==='--listen')await listen(readPayload(filename));
    else fail('ARGS');
  }catch(error){
    report('error',{message:String(error?.message??'unknown').slice(0,240)});
    process.exitCode=2;
  }
}
