"""Independent cloth fixture math for SoftBody SB0 (no engine / Jolt)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Sequence, Tuple


Vec3 = Tuple[float, float, float]


@dataclass(frozen=True)
class ClothGrid:
    fixture_id: str
    nx: int
    ny: int
    width_m: float
    height_m: float
    area_density_kg_m2: float = 0.3

    @property
    def vertex_count(self) -> int:
        return self.nx * self.ny

    @property
    def triangle_count(self) -> int:
        return (self.nx - 1) * (self.ny - 1) * 2

    @property
    def cell_w(self) -> float:
        return self.width_m / (self.nx - 1)

    @property
    def cell_h(self) -> float:
        return self.height_m / (self.ny - 1)

    @property
    def rest_area_m2(self) -> float:
        return self.width_m * self.height_m

    @property
    def rest_mass_kg(self) -> float:
        return self.area_density_kg_m2 * self.rest_area_m2


# Plan §8.2 / K01
F0 = ClothGrid("F0", nx=3, ny=3, width_m=0.2, height_m=0.2)
F1 = ClothGrid("F1", nx=33, ny=25, width_m=1.6, height_m=1.2)
F2 = ClothGrid("F2", nx=33, ny=33, width_m=1.6, height_m=1.6)

FIXED_DT = 1.0 / 60.0
SEED = 42
GRAVITY = (0.0, -9.81, 0.0)
DEFAULT_ITERATIONS = 5


def diagonal_split_triangles(nx: int, ny: int) -> List[int]:
    """Row-major grid, fixed diagonal split (plan §8.2)."""
    tris: List[int] = []
    for y in range(ny - 1):
        for x in range(nx - 1):
            i00 = y * nx + x
            i10 = i00 + 1
            i01 = i00 + nx
            i11 = i01 + 1
            # Diagonal from i00 to i11
            tris.extend([i00, i10, i11, i00, i11, i01])
    return tris


def hanging_sheet_positions(grid: ClothGrid = F1, top_y: float = 2.0) -> List[float]:
    """F1: XY plane sheet, top edge at y=top_y, centered on X, Z=0 rest."""
    out: List[float] = []
    origin_x = -0.5 * grid.width_m
    origin_y = top_y - grid.height_m
    for j in range(grid.ny):
        for i in range(grid.nx):
            out.extend([origin_x + i * grid.cell_w, origin_y + j * grid.cell_h, 0.0])
    return out


def net_positions(grid: ClothGrid = F2, center: Vec3 = (0.0, 1.0, 0.0)) -> List[float]:
    """F2: horizontal XZ net centered at `center`."""
    out: List[float] = []
    ox = center[0] - 0.5 * grid.width_m
    oz = center[2] - 0.5 * grid.height_m
    y = center[1]
    for j in range(grid.ny):
        for i in range(grid.nx):
            out.extend([ox + i * grid.cell_w, y, oz + j * grid.cell_h])
    return out


def free_sheet_positions(grid: ClothGrid = F0, height_m: float = 8.0) -> List[float]:
    """F0: horizontal free sheet at constant height."""
    out: List[float] = []
    ox = -0.5 * grid.width_m
    oz = -0.5 * grid.height_m
    for j in range(grid.ny):
        for i in range(grid.nx):
            out.extend([ox + i * grid.cell_w, height_m, oz + j * grid.cell_h])
    return out


def vertex_masses_from_triangles(
    positions: Sequence[float],
    triangles: Sequence[int],
    density: float,
) -> List[float]:
    """m_i = density * sum(adjacent area) / 3."""
    n = len(positions) // 3
    masses = [0.0] * n
    for t in range(0, len(triangles), 3):
        i0, i1, i2 = triangles[t], triangles[t + 1], triangles[t + 2]
        p0 = positions[3 * i0 : 3 * i0 + 3]
        p1 = positions[3 * i1 : 3 * i1 + 3]
        p2 = positions[3 * i2 : 3 * i2 + 3]
        ax, ay, az = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
        bx, by, bz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
        cx = ay * bz - az * by
        cy = az * bx - ax * bz
        cz = ax * by - ay * bx
        area = 0.5 * (cx * cx + cy * cy + cz * cz) ** 0.5
        share = density * area / 3.0
        masses[i0] += share
        masses[i1] += share
        masses[i2] += share
    return masses


def k01_expected() -> dict:
    return {
        "F1": {
            "vertex_count": F1.vertex_count,
            "triangle_count": F1.triangle_count,
            "rest_mass_kg": F1.rest_mass_kg,
        },
        "F2": {
            "vertex_count": F2.vertex_count,
            "triangle_count": F2.triangle_count,
            "rest_mass_kg": F2.rest_mass_kg,
        },
    }
