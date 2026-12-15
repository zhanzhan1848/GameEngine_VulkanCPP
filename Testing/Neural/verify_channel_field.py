"""Generate an independent FP64 plane-channel field and exercise the C++ importer."""

import csv
import subprocess
import sys
import tempfile
from pathlib import Path


def write_field(path, variant):
    height, length, mu, delta_p, rho = 0.01, 0.1, 0.001, 0.1, 1000.0
    gradient = delta_p / length
    with path.open("w", newline="", encoding="ascii") as handle:
        writer = csv.writer(handle)
        writer.writerow(("plane-channel-steady-v1", "H_m", "L_m", "mu_Pa_s",
                         "deltaP_Pa", "rho_kg_m3", "outletGauge_Pa"))
        writer.writerow((height, length, mu, delta_p, rho, 0))
        writer.writerow(("x_m", "y_mm" if variant == "units" else "y_m",
                         "u_m_s", "v_m_s", "p_Pa"))
        for x in (0.0, length / 2, length):
            for i in range(65):
                y = i * height / 64
                u = gradient * y * (height - y) / (2 * mu)
                p = gradient * (length - x)
                if variant == "axis":
                    writer.writerow((y, x, u, 0, p))
                elif variant == "units":
                    writer.writerow((x, y * 1000, u, 0, p))
                else:
                    writer.writerow((x, y, u * (100 if variant == "velocity" else 1),
                                     0, p + (0.02 if variant == "gauge" else 0)))


def main(executable):
    cases = {"reference": 0, "axis": 1, "units": 1, "velocity": 1, "gauge": 1}
    with tempfile.TemporaryDirectory(prefix="primal-channel-") as tmp:
        for variant, expected in cases.items():
            field = Path(tmp) / f"{variant}.csv"
            write_field(field, variant)
            result = subprocess.run([executable, "check-field", field], capture_output=True,
                                    text=True, check=False)
            print(f"{variant}: {result.stdout.strip() or result.stderr.strip()}", flush=True)
            if result.returncode != expected or (expected == 0 and "samples=195" not in result.stdout):
                return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
