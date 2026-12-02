"""Single focused offline check of SOURCE -> Education placement and receipts.

No Minecraft client, SocketBE connection, or world modifications are made.
"""
import json
from pathlib import Path
import subprocess
import sys

import pytest

from app.core import StudioError
from app.education_build import SCHEMA, build_payload, bridge_path, run_education_build

LAYERS = ['B143_STONE','B143_CONCRETE','B143_METAL','B143_GLASS',
          'B143_WOOD','B143_GLOW','B143_ACCENT']


def payload():
    cells=[[x,0,z,0,0] for z in range(2) for x in range(3)]
    cells.append([4,1,0,4,0])
    scene={'sourceSha256':'a'*64,'geometrySha256':'b'*64,
           'stats':{'voxels':len(cells)},'layerNames':LAYERS,'primitives':cells}
    return build_payload(scene,(20,65,-30))


def test_node_plan_and_selftest_are_offline(tmp_path):
    data=payload()
    file=tmp_path/'plan.json'
    file.write_text(json.dumps(data))
    result=subprocess.run(['node',str(bridge_path()),'--plan',str(file)],
                          capture_output=True,text=True,check=True)
    summary=json.loads(result.stdout)
    assert summary=={'type':'plan','commands':2,'blocks':7,
                     'origin':{'x':20,'y':65,'z':-30}}
    result=subprocess.run(['node',str(bridge_path()),'--self-test'],
                          capture_output=True,text=True,check=True)
    assert json.loads(result.stdout)['result']=='PASS'


def fake_node(tmp_path, *, fail=False):
    file=tmp_path/'mock_node.py'
    content='''import json,sys
p=json.load(open(sys.argv[-1],encoding='utf-8'))
def line(typ,**kw):print(json.dumps({'type':typ,**kw}),flush=True)
line('listening')
line('started')
'''
    if fail:
        content+="line('progress',completed=1,commands=2,confirmedBlocks=6)\n"
        content+="line('error',message='COMMAND_REJECTED',completed=1,confirmedBlocks=6)\n"
        content+="sys.exit(2)\n"
    else:
        content+="line('progress',completed=2,commands=2,confirmedBlocks=7)\n"
        content+="line('result',completed=2,commands=2,confirmedBlocks=7,sourceSha256=p['sourceSha256'],geometrySha256=p['geometrySha256'])\n"
    file.write_text(content)
    return file


def test_receipt_success_and_partial_failed_are_not_conflated(tmp_path):
    data=payload()
    success=run_education_build(data,script=fake_node(tmp_path),node=sys.executable,
                                output_root=tmp_path/'receipts')
    assert success['status']=='COMMANDS_ACKNOWLEDGED'
    assert success['confirmedBlocks']==7
    assert not success['readbackVerified']
    assert Path(success['receiptPath']).is_file()
    with pytest.raises(StudioError,match='途中まで配置'):
        run_education_build(data,script=fake_node(tmp_path,fail=True),node=sys.executable,
                            output_root=tmp_path/'partial')
    saved=list((tmp_path/'partial').glob('EDUCATION_BUILD_*.json'))
    assert len(saved)==1
    receipt=json.loads(saved[0].read_text())
    assert receipt['status']=='PARTIAL_OR_FAILED'
    assert receipt['confirmedBlocks']==6


def test_studio_button_uses_persistent_game_session_without_chat(tmp_path):
    """Mock Node side only: once paired, two Studio clicks need no chat token."""
    from app.education_build import EducationBuildSession
    program=tmp_path/'persistent_node.py'
    program.write_text('''import json,sys
print(json.dumps({'type':'listening','port':8001}),flush=True)
for line in sys.stdin:
    req=json.loads(line)
    p=req['payload']
    print(json.dumps({'type':'started','commands':1,'origin':p['origin']}),flush=True)
    print(json.dumps({'type':'result','commands':1,'completed':1,
                      'confirmedBlocks':p['voxels'],
                      'sourceSha256':p['sourceSha256'],
                      'geometrySha256':p['geometrySha256']}),flush=True)
''')
    session=EducationBuildSession(script=program,node=sys.executable)
    try:
        for i in range(2):
            result=run_education_build(payload(),script=program,node=sys.executable,
                                       session=session,output_root=tmp_path/'logs')
            assert result['status']=='COMMANDS_ACKNOWLEDGED'
            assert result['confirmedBlocks']==7
        assert session.process.poll() is None
    finally:
        session.close()


def test_normalized_official_bridge_path_still_checks_pinned_hash_before_start(monkeypatch):
    from app import education_build as module
    from app.education_build import EducationBuildSession
    official = bridge_path().resolve()
    alias = official.parent / 'unused' / '..' / official.name
    assert alias != official and alias.resolve() == official
    monkeypatch.setattr(module, 'FORMAL_ART_ADOPTION_VERIFIED', True)
    monkeypatch.setattr(module, 'BUILD_BRIDGE_SHA256', '0' * 64)
    starts = []
    monkeypatch.setattr(module.subprocess, 'Popen', lambda *a, **kw: starts.append(a))
    session = EducationBuildSession(script=alias, node='unused-node')
    with pytest.raises(StudioError, match='整合性が一致しません'):
        session.ensure_started()
    assert starts == []

def test_large_fill_uses_best_slab_axis_without_changing_cells(tmp_path):
    cells = [[x,y,z,0,y//5] for x in range(128) for y in range(12) for z in range(100)]
    data = payload()
    data.update(primitives=cells, voxels=len(cells))
    file = tmp_path/'wide.json'
    file.write_text(json.dumps(data), encoding='utf-8')
    script = """import {plan} from './app/education_runtime/build.mjs';
import fs from 'node:fs';
console.log(JSON.stringify(plan(JSON.parse(fs.readFileSync(process.argv[1],'utf8')))));"""
    root = bridge_path().parents[2]
    result = subprocess.run(['node','--input-type=module','-e',script,str(file)],
                            cwd=root,capture_output=True,text=True,check=True)
    plan = json.loads(result.stdout)
    assert len(plan['commands']) == 5
    expected = {(x+20,y+65,z-30) for x,y,z,_,_ in cells}
    for entry in plan['commands']:
        command = entry['command'].split()
        assert command[0] == 'fill'
        assert command[-1] == 'minecraft:stone'
        lo,hi = [int(v) for v in command[1:4]], [int(v) for v in command[4:7]]
        placed = {(x,y,z) for x in range(lo[0],hi[0]+1)
                  for y in range(lo[1],hi[1]+1) for z in range(lo[2],hi[2]+1)}
        assert len(placed) == entry['blocks'] <= 32768
        assert placed <= expected
        expected -= placed
    assert not expected
