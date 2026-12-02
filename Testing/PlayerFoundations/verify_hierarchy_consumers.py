"""Verify inherited transforms at the Player's Sequence, navigation, Jolt and particle consumers."""
import argparse
import ctypes as C
import json
from pathlib import Path
import re
import subprocess
import wave


def package(directory):
    def entity(name, rows):
        return f'entity\nname "{name}"\n{rows}\nend\n'

    scene = '# primal-runtime-scene v2\nscene "Hierarchy consumers"\n'
    scene += entity("FloorRoot", "identity root\npos 40 0 20\nrot 0 1.57079633 0")
    scene += entity("Floor", "transform_parent root\npos 0 -0.5 0\ncollider 0 9 0.5 3 0 0 0 0 0")
    scene += entity("Walker", 'pos 40 0 14\nnavagent 0.3 1.5 12\nscript "walker.lua"')
    scene += entity("Character", 'transform_parent root\npos 0 2 0\ncharacter 0.25 1.5 4 80\nscript "char.lua"')
    scene += entity("TrackRoot", "identity track\npos 8 0 5")
    scene += entity("Track", 'transform_parent track\npos 1 0 0\nscript "track.lua"\npfx "spark.pfx_emitter"')
    scene += 'seqmeta 60 61\nseqpos "Track"\n'
    scene += 'seqposkey 0 1 0 0 0 0 0 1 1 1 0\nseqposkey 60 3 0 0 0 0 0 1 1 1 0\n'
    (directory / "scene.primalrun").write_text(scene)
    (directory / "walker.lua").write_text('''local M={}
function M:update()
    if state.engine.frame == 1 then nav.move_to(40,0,26,12) end
    if state.engine.frame == 180 then
        local x,y,z = entity.position()
        print(string.format("VERIFY walk %.6f %.6f %.6f %s",x,y,z,nav.state()))
    end
end
return M''')
    for role, tick in (("track", 100), ("char", 100)):
        (directory / (role + ".lua")).write_text(f'''local M={{}}
function M:update()
    if state.engine.frame == {tick} then
        local x,y,z = entity.position()
        print(string.format("VERIFY {role} %.6f %.6f %.6f",x,y,z))
    end
end
return M''')
    spark = {"name": "Spark", "capacity": 16, "stages": {
        "spawn": [{"module": "SpawnRate", "rate": 60}],
        "init": [{"module": "SetLifetime", "min": 1, "max": 1}]}}
    (directory / "spark.pfx_emitter").write_text(json.dumps(spark))


def run_player(player, work):
    result = subprocess.run([player, "--headless", "--logic-steps", "180", "--scene", "scene.primalrun"],
                            cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=30)
    (work / "player.log").write_text(result.stdout)
    result.check_returncode()
    positions = {}
    for role in ("track", "char", "walk"):
        found = re.search(rf"^VERIFY {role} (.+)$", result.stdout, re.MULTILINE)
        if not found:
            raise ValueError(f"Missing {role} observation")
        fields = found[1].split()
        xyz = list(map(float, fields[:3]))
        positions[role] = xyz
        if role == "track":
            assert xyz == [11, 0, 5], xyz
        elif role == "char":
            assert abs(xyz[0]-40) < .01 and abs(xyz[2]-20) < .01 and -0.1 < xyz[1] < 1.9, xyz
        else:
            assert fields[3] == "completed" and abs(xyz[0]-40) < .5 and abs(xyz[2]-26) < .5, fields
    return positions


def particles(engine, work):
    dll = C.CDLL(str(engine))
    u32, f32, floats = C.c_uint32, C.c_float, C.POINTER(C.c_float)
    def api(name, result, *parameters):
        fn = getattr(dll, name)
        fn.restype = result
        fn.argtypes = parameters
        return fn

    create = api("CreateEntity", u32, f32, f32, f32)
    destroy = api("DestroyEntity", None, u32)
    set_transform = api("SetEntityTransform", None, u32, floats, floats, floats)
    attach = api("SetEntityTransformParent", u32, u32, u32, u32)
    bind = api("PfxBindEmitterEntity", u32, u32, u32)
    tick = api("PipelineTick", None, f32)
    snapshot = api("PfxGetParticleSnapshot", u32, u32, floats, floats, u32)
    parent, child = create(10,0,0), create(1,0,0)
    assert attach(child, parent, 0)
    assert api("PfxSystemEnsure", u32)()
    emitter = api("PfxEmitterCreateFromAsset", u32, C.c_char_p)(str(work / "spark.pfx_emitter").encode())
    assert emitter and bind(emitter, child)
    points, colors = (f32*64)(), (f32*64)()
    tick(1/60)
    set_transform(parent, (f32*3)(20,0,0), None, None)
    tick(1/60)
    n = snapshot(emitter, points, colors, 16)
    # Existing particles keep their world position; only the new birth follows its owner.
    x = sorted(float(points[i*4]) for i in range(n))
    assert x == [11,21], x
    assert api("PfxEmitterRemove", u32, u32)(emitter)
    destroy(child)
    destroy(parent)
    return x


def spatial_audio(player, work):
    # Silent PCM exercises the real audio voice and its gain/pan update without audible output.
    with wave.open(str(work / "silent.wav"), "w") as wav:
        wav.setparams((1, 2, 8000, 0, "NONE", ""))
        wav.writeframes(bytes(16000))
    scene = '''# primal-runtime-scene v2
scene "Moving listener and sound"
entity
name "CameraRig"
identity cam
pos 10 0 0
end
entity
name "Camera"
transform_parent cam
pos 0 0 0
camera 0 60 0.1 100 1
end
entity
name "SoundRig"
identity sound
pos 20 0 0
end
entity
name "Source"
transform_parent sound
pos -2 0 0
audio "silent.wav" 1 1 1 1
end
seqmeta 60 31
seqpos "CameraRig"
seqposkey 0 10 0 0 0 0 0 1 1 1 0
seqposkey 30 11 0 0 0 1.57079633 0 1 1 1 0
seqpos "SoundRig"
seqposkey 0 20 0 0 0 0 0 1 1 1 0
seqposkey 30 14 0 0 0 0 0 1 1 1 0
'''
    package = work / "sound.primalrun"
    package.write_text(scene)
    log = work / "audio.log"
    with log.open("w") as output:
        subprocess.run([player, "--offscreen", "--dryrun", "46", "--scene", package,
                        "--width", "128", "--height", "72", "--mode", "0"], cwd=work,
                       stdout=output, stderr=subprocess.STDOUT, check=True, timeout=90)
    samples = [tuple(map(float, match)) for match in re.findall(
        r"audio spatial gain=([\d.]+) pan=([-\d.]+)", log.read_text(errors="replace"))]
    assert len(samples) == 4 and samples[0] == (.125, 1) and samples[-1] == (1, 0), samples
    return samples


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--player", required=True, type=Path)
    parser.add_argument("--engine", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--spatial-audio", action="store_true", help="Also run the Metal/AVAudioPlayer host")
    args = parser.parse_args()
    work = args.output.resolve()
    work.mkdir(parents=True, exist_ok=False)
    package(work)
    result = run_player(args.player.resolve(), work)
    result["particle_birth_world_x"] = particles(args.engine.resolve(), work)
    if args.spatial_audio:
        result["spatial_gain_pan"] = spatial_audio(args.player.resolve(), work)
    (work / "summary.json").write_text(json.dumps(result, indent=2)+"\n")
    print(result)


if __name__ == "__main__":
    main()
