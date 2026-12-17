"""Author a light in a disposable editor project and compare the exported GPU light table."""
import argparse
import json
import math
import os
from pathlib import Path
import subprocess
import time

from player_bounce_room import component, entity, guid, save, transform
from player_graph_lights import capture, HEADER, RECORD


def verify_saved_light(scene_file, uid):
    scene = json.loads(scene_file.read_text())
    light_entity, = [e for e in scene['Entities'] if e['EntityGuid'] == uid]
    light, = [c['Data'] for c in light_entity['Components'] if c['$type'] == 'light']
    if (light['LightType'] != 2 or not light['CastShadow'] or not light['Photometric'] or
            light['Intensity'] != 220 or light['ConeAngleUnit'] != 'radian-half-angle' or
            not math.isclose(light['UmbraAngle'],math.radians(18),rel_tol=1e-6) or
            not math.isclose(light['PenumbraAngle'],math.radians(30),rel_tol=1e-6)):
        raise ValueError(f'Unexpected saved light: {light}')
    return light


def run(editor, cli, player, out):
    out.mkdir(parents=True, exist_ok=False)
    project = out / 'project'
    (project / 'Scenes').mkdir(parents=True)
    scene = guid('editor-light-contract')
    save(project/'Lights.primal', dict(SchemaVersion=2, ProjectGuid=guid('editor-light-project'),
         Name='Lights', BuildConfig='Debug', DefaultScene=scene, Scenes=[scene]))
    camera = entity('camera', transform((0.,0.,-5.)), component(
        'camera', ProjectionType=0, FieldOfView=52, NearPlane=.1, FarPlane=80., IsMain=True))
    receiver = entity('receiver', transform((0.,0.,0.)), component('meshRenderer', BuiltinMesh=2))
    save(project/'Scenes'/f'{scene}.scene', {'SchemaVersion':2,'$id':scene,'Name':'Light contract',
         'Environment':{'MainCameraEntityGuid':guid('camera')},'Entities':[camera,receiver]})
    env = dict(os.environ, PRIMAL_OPEN_PROJECT=str(project/'Lights.primal'))
    with (out / 'editor.log').open('w') as stream:
        proc = subprocess.Popen([editor], env=env, stdout=stream, stderr=subprocess.STDOUT)
    socket = Path.home() / '.primal' / f'editor-{proc.pid}.sock'

    def call(command, **values):
        output = subprocess.run([cli, '--socket', socket, command, json.dumps(values)],
                                capture_output=True, text=True, timeout=30)
        if output.returncode:
            raise RuntimeError(f'{command}: {output.stderr} {output.stdout}')
        return json.loads(output.stdout)['data']

    def export(stage):
        package = Path(call('run.export', portable=True)['path'])
        raw = capture(player, package, False, out / stage)
        (out / (stage + '.primalrun')).write_bytes(package.read_bytes())
        return list(RECORD.iter_unpack(raw[HEADER.size:]))

    try:
        deadline = time.monotonic() + 75
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise RuntimeError(f'Editor exited before loading the fixture. See {out / "editor.log"}')
            if socket.exists():
                try:
                    call('scene.tree')
                    break
                except RuntimeError:
                    pass
            time.sleep(.25)
        else:
            raise TimeoutError(f'Editor did not load the fixture on its own socket {socket}')

        created = call('entity.create', kind='Light', name='World GI contract', position=[0, 1, -2.5])
        uid = created['entityGuid']
        original = export('original')
        if len(original) != 1:
            raise ValueError('The source project must contain geometry and a camera, with no lights.')
        call('light.set', entityGuid=uid, lightType='Spot', intensity=220, color=[.2, 1., .3],
             range=7, innerHalfAngleDegrees=18, outerHalfAngleDegrees=30, castShadow=True)
        authored = export('authored')
        call('editor.undo')
        if export('undone') != original:
            raise ValueError('Undo did not restore the original GPU light table')
        call('editor.redo')
        call('scene.save')
        saved = verify_saved_light(project/'Scenes'/f'{scene}.scene', uid)
        if export('saved') != authored:
            raise ValueError('Redo or save altered the authored GPU light table')
        if len(authored) != 1:
            raise ValueError(f'Expected one spot light, found {len(authored)}')
        row = authored[0]
        angles = [math.cos(math.radians(x)) for x in (18, 30)]
        peak = 220 / (math.pi * (2 - sum(angles)))
        for actual, expected in zip([*row[:8], row[11], row[12]],
                                    [0,1,-2.5,7,.2,1,.3,peak,angles[1],angles[0]]):
            if not math.isclose(actual,expected,rel_tol=2e-5,abs_tol=1e-6):
                raise ValueError(f'Authored GPU light field {actual} differs from {expected}')
        if row[17:20] != (2,1,1):
            raise ValueError(f'Unexpected GPU type, shadow, or photometry flags {row[17:20]}')
        call('light.set', entityGuid=uid, isEnabled=False)
        if export('disabled'):
            raise ValueError('Disabled editor light still appears in the GPU table')
        (out/'measurements.json').write_text(json.dumps(dict(
            entity=uid,original=original,authored=authored,saved_light=saved,peak_candela=peak,
            undo_restored=True,redo_and_save_restored=True,disabled_count=0),indent=2)+'\n')
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('editor', 'cli', 'player', 'output'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    run(*(p.resolve() for p in (args.editor,args.cli,args.player,args.output)))
