"""Train and export a small PINN for the fixed SI plane-channel fixture."""

import argparse
import hashlib
import json
import struct
import time
from pathlib import Path

import torch
from torch import nn


H, L, MU, DELTA_P, RHO = 0.01, 0.1, 0.001, 0.1, 1000.0
SPEED = DELTA_P * H**2 / (8 * MU * L)
ASPECT = L / H
CONVECTION = RHO * SPEED**2 / DELTA_P
VISCOSITY_X = MU * SPEED / (DELTA_P * L)
VISCOSITY_Y = VISCOSITY_X * ASPECT**2
DTYPE = torch.float64
WIDTHS = (2, 32, 32, 32, 3)
CASE_ID = "plane-channel-si-v1"


def grid(nx, ny, shift_x, shift_y):
    x = (torch.arange(nx, dtype=DTYPE) + shift_x) / nx
    y = (torch.arange(ny, dtype=DTYPE) + shift_y) / ny
    return torch.cartesian_prod(x, y)


def gradient(field, points):
    return torch.autograd.grad(field.sum(), points, create_graph=True)[0]


def residuals(model, locations):
    xy = locations.detach().requires_grad_()
    u, v, p = model(xy).unbind(1)
    du, dv, dp = (gradient(f, xy) for f in (u, v, p))
    ux, uy = du.unbind(1)
    vx, vy = dv.unbind(1)
    px, py = dp.unbind(1)
    # Divide momentum by pressure gradient / density and continuity by Umax / L.
    continuity = ux + ASPECT * vy
    momentum_x = (CONVECTION * (u * ux + ASPECT * v * uy) + px
                  - VISCOSITY_X * gradient(ux, xy)[:, 0]
                  - VISCOSITY_Y * gradient(uy, xy)[:, 1])
    momentum_y = (CONVECTION * (u * vx + ASPECT * v * vy) + ASPECT * py
                  - VISCOSITY_X * gradient(vx, xy)[:, 0]
                  - VISCOSITY_Y * gradient(vy, xy)[:, 1])
    # Fully developed flow has no streamwise variation in velocity.
    return continuity, momentum_x, momentum_y, ux, vx


def boundary_points():
    t = torch.linspace(0, 1, 33, dtype=DTYPE)
    zeros, ones = torch.zeros_like(t), torch.ones_like(t)
    walls = torch.cat((torch.stack((t, zeros), 1), torch.stack((t, ones), 1)))
    inlet = torch.stack((zeros, t), 1)
    outlet = torch.stack((ones, t), 1)
    inlet_u = 4 * t * (1 - t)
    return walls, inlet, outlet, torch.stack((inlet_u, zeros), 1)


def export(model, output):
    layers = [layer for layer in model if isinstance(layer, nn.Linear)]
    blob = bytearray(struct.pack("<8I", 0x31574E50, 3, len(layers), 0, 2, 3, 0, 0))
    for index, layer in enumerate(layers):
        activation = 3 if index + 1 < len(layers) else 0
        blob.extend(struct.pack("<IIIBBBBII", 0, layer.in_features, layer.out_features,
                                activation, 0, 0, 0, 0, 0))
    for layer in layers:
        coefficients = torch.cat((layer.weight.detach().flatten(), layer.bias.detach())).tolist()
        blob.extend(struct.pack(f"<{len(coefficients)}f", *coefficients))
    output.write_bytes(blob)
    return hashlib.sha256(blob).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="output directory for model and evaluation provenance")
    parser.add_argument("--seed", default=37, type=int)
    parser.add_argument("--adam-steps", default=700, type=int)
    parser.add_argument("--lbfgs-steps", default=900, type=int)
    parser.add_argument("--save-adam-checkpoint", action="store_true",
                        help="save optimizer and model state in output/checkpoint.pt")
    parser.add_argument("--resume-adam", type=Path, help="resume from an Adam checkpoint of this case")
    args = parser.parse_args()
    if args.adam_steps < 0 or args.lbfgs_steps < 0:
        parser.error("optimizer step counts must be nonnegative")
    torch.set_num_threads(1)
    torch.manual_seed(args.seed)
    torch.use_deterministic_algorithms(True)

    modules = []
    for index, (inputs, outputs) in enumerate(zip(WIDTHS, WIDTHS[1:])):
        modules.append(nn.Linear(inputs, outputs, dtype=DTYPE))
        if index + 2 < len(WIDTHS):
            modules.append(nn.Tanh())
    model = nn.Sequential(*modules)
    training = grid(17, 13, 0.5, 0.5)
    validation = grid(19, 15, 0.25, 0.25)
    walls, inlet, outlet, target = boundary_points()
    boundary_weights = (25, 10, 10)

    def losses():
        eq = residuals(model, training)
        interior_loss = sum((r**2).mean() for r in eq)
        wall_loss = model(walls)[:, :2].square().mean()
        inlet_loss = (model(inlet)[:, :2] - target).square().mean()
        outlet_loss = model(outlet)[:, 2].square().mean()
        return interior_loss + sum(w * v for w, v in
                                   zip(boundary_weights, (wall_loss, inlet_loss, outlet_loss)))

    started = time.perf_counter()
    adam = torch.optim.Adam(model.parameters(), lr=0.005)
    first_step = 0
    if args.resume_adam:
        state = torch.load(args.resume_adam, map_location="cpu", weights_only=True)
        if (state["case"] != CASE_ID or state["seed"] != args.seed or
                not 0 <= state["adam_steps"] <= args.adam_steps):
            parser.error("checkpoint must match the case, seed and requested Adam step budget")
        first_step = state["adam_steps"]
        model.load_state_dict(state["model"])
        adam.load_state_dict(state["optimizer"])

    args.output.mkdir(parents=True, exist_ok=True)

    def save_checkpoint(completed_steps):
        staging = args.output / ".checkpoint.tmp"
        torch.save({"case": CASE_ID, "seed": args.seed, "adam_steps": completed_steps,
                    "model": model.state_dict(), "optimizer": adam.state_dict()}, staging)
        staging.replace(args.output / "checkpoint.pt")

    for step in range(first_step, args.adam_steps):
        adam.zero_grad()
        value = losses()
        value.backward()
        adam.step()
        if args.save_adam_checkpoint and (step + 1) % 100 == 0:
            save_checkpoint(step + 1)
    if args.save_adam_checkpoint:
        save_checkpoint(args.adam_steps)
    if args.lbfgs_steps:
        lbfgs = torch.optim.LBFGS(model.parameters(), max_iter=args.lbfgs_steps, history_size=35,
                                 line_search_fn="strong_wolfe", tolerance_grad=1e-10,
                                 tolerance_change=1e-12)

        def closure():
            lbfgs.zero_grad()
            value = losses()
            value.backward()
            return value

        lbfgs.step(closure)
    training_seconds = time.perf_counter() - started
    names = ("continuity", "momentum_x", "momentum_y", "streamwise_u", "streamwise_v")
    measured = {name: float(r.detach().square().mean().sqrt())
                for name, r in zip(names, residuals(model, validation))}

    model_file = args.output / "plane_channel.pnn"
    digest = export(model, model_file)
    probe = grid(7, 5, 0.37, 0.63).float()
    with torch.no_grad():
        expected = model.float()(probe)
    report = {
        "case": {"height_m": H, "length_m": L, "viscosity_Pa_s": MU,
                 "pressure_drop_Pa": DELTA_P, "density_kg_m3": RHO, "outlet_gauge_Pa": 0},
        "seed": args.seed,
        "torch": torch.__version__,
        "training_device": "CPU",
        "training_seconds": training_seconds,
        "layers": WIDTHS,
        "training_grid": [17, 13, 0.5, 0.5],
        "validation_grid": [19, 15, 0.25, 0.25],
        "boundary_samples_per_edge": 33,
        "boundary_weights": boundary_weights,
        "adam_steps": args.adam_steps,
        "lbfgs_steps_limit": args.lbfgs_steps,
        "validation_rms": measured,
        "bytes": model_file.stat().st_size,
        "sha256": digest,
        "torch_probe_normalized": [probe.tolist(), expected.tolist()],
    }
    (args.output / "plane_channel.json").write_text(json.dumps(report, indent=2) + "\n")
    print(f"{model_file.stat().st_size} bytes, sha256={digest}, train={training_seconds:.2f}s")
    print(json.dumps(measured))


if __name__ == "__main__":
    main()
