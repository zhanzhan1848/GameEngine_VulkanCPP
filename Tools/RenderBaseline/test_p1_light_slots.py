"""CPU tests for the opt-in Surface Cache light/dispatch slot observer."""

from contextlib import redirect_stderr
import io
import json
from pathlib import Path
import tempfile
import unittest

from Tools.RenderBaseline import run_p1_native as native


def fixture(eval_inputs=True):
    lines, ledger = [], []
    for i in range(121):
        slot = i % 3
        fields = f"frame={i} slot={slot} serial={1 + i // 3}"
        # Resource zero is legal. The two tables must use six unique handles.
        inputs = f"{fields} lights={slot} dispatch={slot + 3} light_count=1 cards={436 if i == 0 else 1}"
        lines.append(f"[P1.LightUpload] {inputs}")
        if eval_inputs:
            lines.append(f"[P1.LightEval] {inputs}")
        lines.append(f"[P1.LightSubmit] {fields} ticket={i + 1}")
        completed = max(0, i - 2)
        if completed:
            ledger.append(dict(event="completed", frame=i + 1, ticket=i, completed_ticket=completed))
        ledger.append(dict(event="submitted", frame=i + 1, ticket=i + 1, completed_ticket=completed))
    ledger.append(dict(event="completed", frame=121, ticket=121, completed_ticket=121))
    return lines, ledger


class LightSlotTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.trace = Path(tmp.name) / "p1.jsonl"

    def inspect(self, lines, ledger, backend="vulkan", v5=False):
        self.trace.write_text("".join(json.dumps(r) + "\n" for r in ledger), encoding="utf-8")
        return native.light_slot_observation("\n".join(lines), self.trace, backend, v5)

    def test_host_serial_and_graphics_completion(self):
        for backend in ("metal", "vulkan"):
            for v5 in (False, True):
                active = not (v5 and backend == "vulkan")
                lines, ledger = fixture(active)
                observed = self.inspect(lines, ledger, backend, v5)
                self.assertEqual(observed["host_submissions"], 121)
                self.assertEqual(observed["light_eval_inputs"], "observed" if active else "absent")
                self.assertEqual(observed["gpu_consumption"], "unmeasured")
                self.assertEqual([s["slot"] for s in observed["samples"]], [i % 3 for i in range(121)])
                self.assertEqual([s["completed_ticket"] for s in observed["samples"]],
                                 [max(0, i - 2) for i in range(121)])
                with self.assertRaises(ValueError):
                    self.inspect(fixture(not active)[0], ledger, backend, v5)

    def test_closed_on_missing_reordered_or_forged_input(self):
        for change in (
            lambda x: x.pop(0), lambda x: x.pop(-2), lambda x: x.pop(-3),
            lambda x: x.insert(0, x[0]), lambda x: x.insert(1, x.pop(2)),
            lambda x: x.pop(31), lambda x: x.append(x[-1]),
        ):
            lines, ledger = fixture()
            change(lines)
            with self.assertRaises(ValueError):
                self.inspect(lines, ledger)

        for indices, old, new in (
            ((0,), "lights=0", "lights=-1"),
            ((0, 1), "lights=0", f"lights={2**64 - 1}"),
            ((3, 4), "dispatch=4", "dispatch=2"),
            ((1,), "dispatch=3", "dispatch=11"),
            ((9, 10), "lights=0", "lights=21"),
            ((183, 184), "dispatch=4", "dispatch=21"),
            ((0, 1), "light_count=1", "light_count=0"),
            ((0, 1), "light_count=1", "light_count=65"),
            ((0, 1), "cards=436", "cards=4097"),
            ((0, 1), "cards=436", "cards=0"),
            ((3, 4, 5), "slot=1", "slot=0"),
            ((9, 10, 11), "serial=2", "serial=1"),
            ((-3, -2), "serial=41", "serial=42"),
            ((-1,), "ticket=121", "ticket=122"),
            ((-1,), "frame=120", "frame=x"),
        ):
            lines, ledger = fixture()
            for index in indices:
                self.assertIn(old, lines[index])
                lines[index] = lines[index].replace(old, new)
            with self.subTest(indices=indices, new=new), self.assertRaises(ValueError):
                self.inspect(lines, ledger)

    def test_completed_event_must_cover_prior_use_before_submission(self):
        for mutate in (
            lambda x: x.pop(-1),
            lambda x: x[3].update(completed_ticket=0),
            lambda x: x[4].update(completed_ticket=0),
            lambda x: x[4].update(ticket=5),
            lambda x: x[4].update(frame=5),
            lambda x: x.insert(4, x.pop(3)),
            lambda x: x[-2].update(completed_ticket=117),
        ):
            lines, ledger = fixture()
            mutate(ledger)
            with self.assertRaises(ValueError):
                self.inspect(lines, ledger)

    def test_shortened_cli_run_rejected(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as cm:
            native.main(["--backend", "vulkan", "--out", str(self.trace.parent / "unused"),
                         "--binary", "absent", "--light-slots", "--frames", "120"])
        self.assertEqual(cm.exception.code, 2)
