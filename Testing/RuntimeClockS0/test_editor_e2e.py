"""CPU fault-injection tests for the verifier. The native surface gate runs independently."""

import csv
import json
from pathlib import Path
import tempfile
import unittest

from editor_e2e import BASELINES, COMPLETE, KINDS, TASK_STATES, probe, rows, verify


def write_csv(path, header, contents):
    with path.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(header.split(","))
        writer.writerows(contents)


class SurfacePlayVerifierTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.work = Path(self.temp.name)
        self.capture = self.work / "capture"
        self.capture.mkdir()

        # Re-encode the checked-in Player door rows into the production observer
        # formats. These in-memory inputs exercise the reader only.
        baseline = json.loads((BASELINES / "door.json").read_text())
        native, presents, lua = [], [], []
        codes = {v: k for k, v in TASK_STATES.items()}
        for row in rows(BASELINES / "door.steps.csv"):
            tick = row["tick"]
            native.append([tick, tick, 1 / 60, row["native_entity"], row["native_machine"], row["task_id"],
                           codes[row["native_task_state"]], *(row["subject_" + a] for a in "xyz"),
                           *(row["player_before_sequence_" + a] for a in "xyz")])
            presents.append([tick, 1, 1, *(row["player_after_blit_" + a] for a in "xyz")])
            for prop in ("machine", "opened"):
                lua.append("\t".join([probe.PREFIX, tick, "Door", "late_update", prop, row["lua_late_" + prop]]))
            for event in baseline["lua_events"]:
                if event["tick"] == int(tick):
                    lua.append("\t".join([probe.PREFIX, tick, *(event[k] for k in ("actor", "phase", "name", "value"))]))
        write_csv(self.capture / "steps.csv", "host_step,gameplay_frame,dt_s,entity,state,task_id,task_state,x,y,z,player_x,player_y,player_z", native)
        write_csv(self.capture / "presents.csv", "host_step,render_ok,blit_ok,player_x,player_y,player_z", presents)
        write_csv(self.capture / "events.csv", "host_step,trace_index,trace_frame,kind,detail",
                  ([e["tick"], i, e["tick"] - 1, KINDS.index(e["kind"]), e["detail"]]
                   for i, e in enumerate(baseline["native_trace"])))
        (self.capture / "complete").write_text(str(baseline["ticks"]))
        self.log = self.work / "editor.log"
        self.log.write_text("\n".join([*lua, COMPLETE, ""]))

    def test_full_recorded_window(self):
        self.assertEqual(verify("door", self.work, 0)["ticks"], 150)

    def test_missing_last_present(self):
        path = self.capture / "presents.csv"
        path.write_text("\n".join(path.read_text().splitlines()[:-1]) + "\n")
        with self.assertRaisesRegex(ValueError, "present ticks"):
            verify("door", self.work, 0)

    def test_shifted_committed_tick(self):
        path = self.capture / "steps.csv"
        path.write_text(path.read_text().replace("76,76,", "76,75,", 1))
        with self.assertRaisesRegex(ValueError, "committed ticks"):
            verify("door", self.work, 0)

    def test_early_stdout_marker_cannot_use_later_lua(self):
        lines = self.log.read_text().splitlines()
        lines.remove(COMPLETE)
        lines.insert(5, COMPLETE)
        self.log.write_text("\n".join(lines) + "\n")
        with self.assertRaisesRegex(ValueError, "one actor sample per tick"):
            verify("door", self.work, 0)

    def test_premature_file_marker(self):
        (self.capture / "complete").write_text("149")
        with self.assertRaisesRegex(ValueError, "end-of-capture marker"):
            verify("door", self.work, 0)

    def test_missing_lua_handler(self):
        self.log.write_text("\n".join(l for l in self.log.read_text().splitlines() if "\thandler\tbutton.near\t" not in l))
        with self.assertRaisesRegex(ValueError, "Lua callbacks"):
            verify("door", self.work, 0)


if __name__ == "__main__":
    unittest.main()
