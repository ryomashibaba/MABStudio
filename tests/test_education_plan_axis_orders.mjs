import assert from 'node:assert/strict';
import test from 'node:test';
import {plan, perform, MATERIALS, SCHEMA} from '../app/education_runtime/build.mjs';

const LAYERS=['B143_STONE','B143_CONCRETE','B143_METAL','B143_GLASS','B143_WOOD','B143_GLOW','B143_ACCENT'];
function payload(cells){
  return {schema:SCHEMA,sourceSha256:'a'.repeat(64),geometrySha256:'b'.repeat(64),
    origin:{x:-20,y:64,z:100},layerNames:LAYERS,voxels:cells.length,primitives:cells};
}
function shape(dim,fn){
  const cells=[];
  for(let x=0;x<dim[0];x++)for(let y=0;y<dim[1];y++)for(let z=0;z<dim[2];z++){
    const m=fn(x,y,z);
    if(m>=0)cells.push([x,y,z,m,Math.floor(y/5)]);
  }
  return cells;
}
function verify(p,result){
  const o=p.origin;
  const expected=new Map(p.primitives.map(([x,y,z,m])=>[[x+o.x,y+o.y,z+o.z].join(','),MATERIALS[m]]));
  let seen=0;
  for(const {command,blocks} of result.commands){
    const t=command.split(' ');
    assert.ok(['setblock','fill'].includes(t[0]));
    assert.equal(t.length,t[0]==='fill'?8:5);
    const a=t.slice(1,4).map(Number),b=t[0]==='fill'?t.slice(4,7).map(Number):a;
    let n=0;
    for(let x=a[0];x<=b[0];x++)for(let y=a[1];y<=b[1];y++)for(let z=a[2];z<=b[2];z++){
      const k=[x,y,z].join(',');
      assert.equal(expected.get(k),t.at(-1),'unexpected, duplicate or wrong material at '+k);
      expected.delete(k);n++;
    }
    assert.equal(n,blocks);assert.ok(n>0&&n<=32768);seen+=n;
  }
  assert.equal(expected.size,0);assert.equal(seen,p.voxels);assert.equal(result.blocks,p.voxels);
  assert.equal(result.sourceSha256,p.sourceSha256);assert.equal(result.geometrySha256,p.geometrySha256);
}
const fixtures=[
  ['directional-fins',[12,16,12],(x,y,z)=>x===0||y%2===0?0:-1,9],
  ['cave',[32,24,32],(x,y,z)=>((x-15)**2+(y-11)**2+(z-15)**2<144&&(x-15)**2+(y-11)**2+(z-15)**2>36)?0:-1,282],
  ['spacecraft',[35,12,25],(x,y,z)=>((y-5)**2+(z-12)**2<25&&x>1&&x<33)||y===5&&Math.abs(z-12)<x/2?2:-1,16],
  ['sculpture',[28,20,28],(x,y,z)=>(Math.hypot(x-13,z-13)-9)**2+(y-10)**2<10?6:-1,136],
  ['forest',[32,20,32],(x,y,z)=>(x%8===4&&z%8===4&&y<14)?4:((x%8-4)**2+(z%8-4)**2+(y-14)**2<12?6:-1),288],
  ['building',[32,24,32],(x,y,z)=>x===0||z===0||x===31||z===31||y===0||y===23?((y%5===2&&(x+z)%4===0)?3:0):-1,337],
  ['large',[128,12,96],(x,y,z)=>x<64?0:2,6]
];
for(const [name,dim,fn,max] of fixtures)test(name,()=>{
  const cells=shape(dim,fn),p=payload(cells),result=plan(p);
  verify(p,result);assert.ok(result.commands.length<=max);
  assert.deepEqual(plan(payload([...cells].reverse())),result);
});
test('20 seeded sparse multi-material arrangements',()=>{
  let seed=12345;
  const rnd=()=>((seed=Math.imul(seed,1664525)+1013904223>>>0)/4294967296);
  for(let j=0;j<20;j++){
    const cells=shape([9,7,8],()=>rnd()<.4?Math.floor(rnd()*7):-1),p=payload(cells);
    const result=plan(p);verify(p,result);assert.deepEqual(plan(payload([...cells].reverse())),result);
  }
});
test('duplicate source cell rejected',()=>{
  assert.throws(()=>plan(payload([[0,0,0,0,0],[0,0,0,1,0]])),/DUPLICATE_CELL/);
});
test('formal ART gate blocks every command',async()=>{
  let writes=0;
  await assert.rejects(perform({runCommand(){writes++;}},plan(payload([[0,0,0,0,0]]))),/FORMAL_ART_ADOPTION_REQUIRED/);
  assert.equal(writes,0);
});
