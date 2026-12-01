"""Bake gallery inputs from the same .fluid files accepted by the native workbench."""
import json
import math
from pathlib import Path
import sys

root = Path(__file__).resolve().parents[2]
cases = root / 'Testing/Fluid/cases'
water = json.loads((cases / 'water-release.fluid').read_text())
smoke = json.loads((cases / 'explosion.fluid').read_text())
if (water['preset'], water['liquidSeedLayout'], water.get('obstacle', False)) != ('pour', 'drop-impact', False):
    raise ValueError('The water gallery expects the native drop-impact case with an unobstructed basin')
if smoke['preset'] != 'explosion' or smoke.get('solverBackend', 'cpu') != 'cpu':
    raise ValueError('The explosion gallery expects the native CPU volume case')
for case in (water,smoke):
    if case['schemaVersion'] != 1 or case['fps'] != 30 or case.get('upAxis','Y') != 'Y' or case.get('metersPerUnit',1) != 1:
        raise ValueError('Gallery source must be a 30 Hz, Y-up SI version 1 case')
fields = {key: water[key] for key in (
    'liquidBasinHalfWidthMeters', 'liquidPoolRadiusMeters', 'liquidPoolDepthMeters',
    'liquidDropRadiusMeters', 'liquidInitialVelocityMetersPerSecond', 'liquidImpactSpeedMetersPerSecond',
    'liquidParticleSpacingMeters', 'liquidSurfaceCellSizeMeters', 'liquidSurfaceSupportRadiusMeters',
    'liquidSurfaceIsoValue')}
fields['smokeExtinctionM2PerKg'] = smoke['smokeExtinctionM2PerKg']
lines = ['#pragma once', 'namespace reference_case {']
for key,value in fields.items():
    if not isinstance(value,(int,float)) or not math.isfinite(value):
        raise ValueError(f'{key} must be finite')
    lines.append(f'inline constexpr float {key} = {float(value)!r}f;')
if 'smokeSeed' in smoke:
    seed = smoke['smokeSeed']
    if type(seed) is not int or not 0 <= seed <= 0xffffffff:
        raise ValueError('smokeSeed must be a uint32')
    lines.append(f'inline constexpr unsigned smokeSeed = {seed}u;')
else:
    lines.append('inline constexpr unsigned smokeSeed = primal::fluid::SmokeVolumeField::Config{}.seed;')
lines.append('}')
Path(sys.argv[1]).write_text('\n'.join(lines)+'\n')
