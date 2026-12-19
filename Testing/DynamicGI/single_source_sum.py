"""Compare linear all-on panel samples to a Vulkan sweep in authored input order."""
import argparse
import json
from pathlib import Path
import re

from check_receivers import Frame
from light_scale import FIRST, MARKER, SEEDS, lamps, relative_error, run_capture, sample


def check(args, count, layout, seed):
    name = f"{layout}-{count}-{seed}"
    source = args.output / (name + ".txt")
    source.write_text(lamps(count, layout, seed))
    lines = source.read_text().splitlines()[1:]
    run = run_capture(args, name, source, args.light_grid == "on", sweep=count)
    log = next(run.glob("final/*/render.log")).read_text()
    submitted = [tuple(map(int, m)) for m in re.findall(r"\[WorldLightFixture\] single_source=(\d+) entity=(\d+)", log)]
    if submitted != [(i, int(line.split()[0])) for i, line in enumerate(lines)]:
        raise ValueError("did not render every specified input individually")

    # All-on records are sorted by full ID, but single-source selection indexes
    # the file. Verify both against the actual per-frame upload, including UID.
    all_on = sample(Frame(run, FIRST), lines)
    if all_on["table"]["marker_index"] != count-1:
        raise ValueError("marker is not last in the canonical table")
    singles = [sample(Frame(run, FIRST+1+i), [line]) for i, line in enumerate(lines)]
    results = {}
    for group, key in (("DeferredLighting", "screen"), ("SurfaceCache.LightEval", "card")):
        combined = all_on[key]
        single = [v[key] for v in singles]
        summed = [sum(channel) for channel in zip(*single)]
        error = relative_error(summed, combined)
        if error > .02:
            raise ValueError((group, summed, combined, error))
        emitting = [eid for (_, eid), colour in zip(submitted, single) if max(colour) > .001]
        if layout != "dense" and (emitting != [MARKER] or combined[0] <= .001):
            raise ValueError((group, emitting, combined))
        results[group] = dict(combined=combined, sum_individual=summed, error=error, emitting_ids=emitting)
    return dict(count=count, layout=layout, seed=seed, observed_sources=len(submitted), probes=results,
                table=all_on["table"], light_grid_requested=args.light_grid)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("scene", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--binary", type=Path, required=True)
    p.add_argument("--counts", nargs="+", type=int, default=[1, 8, 64, 65, 256])
    p.add_argument("--light-grid", choices=("off", "on"), default="on")
    p.add_argument("--shadow-pages", type=int, choices=(0, 6, 16), default=0)
    args = p.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    rows = []
    for count in args.counts:
        groups = [(layout, 0) for layout in ("sparse", "dense")]
        if count == 65:
            groups.extend(("overlapping-marker", seed) for seed in SEEDS)
        for layout, seed in groups:
            rows.append(check(args, count, layout, seed))
            (args.output / "results.json").write_text(json.dumps(rows, indent=2) + "\n")
            print(count, layout, seed, rows[-1]["probes"]["DeferredLighting"]["error"], flush=True)


if __name__ == "__main__":
    main()
