"""Run with hython export_reference.py OUTPUT.abc to export two Y-up point frames."""
import sys
from pathlib import Path

import hou

output = Path(sys.argv[1]).resolve()
if output.exists():
    raise SystemExit("Choose a new output file")
hou.setFps(24)
obj = hou.node("/obj").createNode("geo", "fluid_reference")
source = obj.createNode("python", "three_points")
source.parm("python").set("""import hou
geo = hou.pwd().geometry()
frame = hou.frame()
for x, y, z in [(0, 0, 0), (1, .5, -.25), (-.5, 1, .75)]:
    geo.createPoint().setPosition((x, y + (frame - 1) * .125, z))
""")
rop = hou.node("/out").createNode("alembic", "points")
rop.parm("filename").set(str(output))
rop.parm("usesoppath").set(1)
rop.parm("sop_path").set(source.path())
rop.parm("trange").set(1)
rop.render(frame_range=(1, 2))
print(hou.applicationVersionString(), output)
