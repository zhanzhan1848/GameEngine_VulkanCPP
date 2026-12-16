import json
from pathlib import Path
import tempfile
import unittest

from .check_p3 import check_candidate, check_lifetime, graph_cpu_window, layout, read_gbuffer_pressure, read_graphs


class Evidence(unittest.TestCase):
    @staticmethod
    def graph():
        trace = dict(id=1, name="LumenSSAO_Trace", flags=4, first=1, last=2, handle=12, shape=[127, 127])
        filt = dict(id=2, name="LumenSSAO_Filter", flags=1, first=2, last=2, handle=13, shape=[254, 254])
        normal, depth = dict(id=3, name="Normal", handle=21), dict(id=4, name="Depth", handle=22)
        common = [[3, 9], [4, 9]]
        return dict(event="graph", schema=1, seq=1, slot=2, map_mask=7, resources=[trace, filt, normal, depth], passes=[
            dict(name=trace["name"], write=[[1, 13]], read=common),
            dict(name=filt["name"], read=common + [[1, 9]], write=[[2, 13]], pre_barriers=[[12, 13, 9]]),
        ], bindings=[
            dict(stage="trace", texture=12, binding=2, slot=2, groups=[16, 16], normal=21, depth=22,
                 globals=50, params=51, set=60, **{"pass": 1}),
            dict(stage="filter", texture=13, source=12, binding=3, slot=2, groups=[32, 32], normal=21, depth=22,
                 globals=50, params=52, set=61, **{"pass": 2}),
        ], copies=[])

    def test_missing_read_and_wrong_descriptor_are_rejected(self):
        graph = self.graph()
        self.assertEqual(check_candidate(graph)["handle"], 12)
        graph["passes"][1]["read"] = []
        with self.assertRaisesRegex(ValueError, "missing, repeated or incorrect Trace read"):
            check_candidate(graph)
        graph = self.graph()
        graph["bindings"][1]["source"] = 99
        with self.assertRaisesRegex(ValueError, "descriptor or slot mismatch"):
            check_candidate(graph)

    def test_different_shared_constants_and_wrong_uav_transition_are_rejected(self):
        graph = self.graph()
        graph["bindings"][1]["globals"] = 123
        with self.assertRaisesRegex(ValueError, "stale or missing SSAO constants"):
            check_candidate(graph)
        graph = self.graph()
        graph["passes"][1]["pre_barriers"] = [[12, 13, 13]]
        with self.assertRaisesRegex(ValueError, "missing Trace transition"):
            check_candidate(graph)

    def test_missing_submit_and_wrong_slot_are_rejected(self):
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch) / "graph.jsonl"
            graph = json.dumps(self.graph()) + "\n"
            path.write_text(graph)
            with self.assertRaisesRegex(ValueError, "receipts do not match"):
                read_graphs(path)
            path.write_text(graph + json.dumps(dict(event="submit", seq=1, slot=0, submitted=True)))
            with self.assertRaisesRegex(ValueError, "missing confirmed submission"):
                read_graphs(path)

    def test_completion_and_release_require_real_slot_proof(self):
        rows = [
            "event=submit graph=g object=12 ticket=1 slot=0 slot_serial=1 pending=1",
            "event=submit graph=g object=13 ticket=2 slot=1 slot_serial=1 pending=2",
            "event=retire graph=g object=13 last_ticket=2",
            "event=complete graph=g ticket=1 slot=0 slot_serial=2 source=slot_fence",
            "event=complete graph=g ticket=2 source=confirmed_wait",
            "event=release graph=g object=13 last_ticket=2 completed_ticket=2",
        ]
        expected = [(0, 1, 12), (1, 1, 13)]
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch) / "run.log"

            def write(events):
                path.write_text("".join("[P3RG] " + event + "\n" for event in events))

            write(rows)
            self.assertEqual(check_lifetime(path, expected)["max_pending_at_retirement"], 2)
            for events, reason in (
                (rows[:4], "missing confirmed completion"),
                (rows[:3] + [rows[3].replace("slot=0", "slot=1")] + rows[4:], "no newer fence witness"),
                (rows[:3] + [rows[3].replace("slot_serial=2", "slot_serial=1")] + rows[4:], "no newer fence witness"),
                (rows[:4] + rows[5:] + rows[4:5], "release before confirmed completion"),
                ([rows[0], rows[1].replace("object=13", "object=12")] + rows[2:], "object reused before completion"),
                ([rows[0], rows[1].replace("slot=1", "slot=0")] + rows[2:], "descriptor slot reused before completion"),
            ):
                with self.subTest(reason=reason, events=events):
                    write(events)
                    with self.assertRaisesRegex(ValueError, reason):
                        check_lifetime(path, expected)
            write(rows)
            with self.assertRaisesRegex(ValueError, "does not match the graph"):
                check_lifetime(path, [(0, 1, 12), (1, 1, 99)])

    def test_production_gbuffer_switch_needs_two_native_unfinished_slots(self):
        lines = []
        for frame in range(8):
            slot = frame % 3
            if frame in (3, 6):
                lines.append(f"event=switch frame={frame} slot={slot} pending_mask=6 native_pending_mask=6"
                             " width=1440 height=810 normal=253 depth=254")
            lines.append(f"event=submit frame={frame} slot={slot} serial={frame // 3 + 1} fence={slot * 2}")
        lines.append("event=drained last_switch=6")
        log = "\n".join("[P3GBuffer] " + line for line in lines)
        _, switches = read_gbuffer_pressure(log)
        self.assertEqual(set(switches), {3, 6})
        with self.assertRaisesRegex(ValueError, "invalid production submit"):
            read_gbuffer_pressure(log.replace("fence=0", "fence=18446744073709551615", 1))
        with self.assertRaisesRegex(ValueError, "without two native pending"):
            read_gbuffer_pressure(log.replace("native_pending_mask=6", "native_pending_mask=2", 1))
        with self.assertRaisesRegex(ValueError, "without two native pending"):
            read_gbuffer_pressure(log.replace("pending_mask=6 native_pending_mask=6",
                                             "pending_mask=7 native_pending_mask=6", 1))
        with self.assertRaisesRegex(ValueError, "missing shrink, restore or final drain"):
            read_gbuffer_pressure(log.replace("[P3GBuffer] event=drained last_switch=6", ""))

    def test_cpu_window_uses_one_complete_graph_and_same_frame_totals(self):
        log = "\n".join(
            f"[RG_CPU_TIMING] frame={i} compile_count=1 encode_count=1 "
            f"compile_ns={compile_ns} encode_ns={encode_ns} compile_thread_ns=-1 encode_thread_ns=-1"
            for i, compile_ns, encode_ns in ((120, 10_000, 30_000), (121, 20_000, 10_000)))
        self.assertEqual(graph_cpu_window(log, 120, 2)["p95"], 0.04)
        with self.assertRaisesRegex(ValueError, "1/2 frames"):
            graph_cpu_window(log, 121, 2)
        with self.assertRaisesRegex(ValueError, "invalid compile or encode"):
            graph_cpu_window(log + "\n" + log, 120, 2)
        with self.assertRaisesRegex(ValueError, "invalid compile or encode"):
            graph_cpu_window(log.replace("compile_count=1", "compile_count=2"), 120, 2)

    def test_intervals_overlap_at_the_same_pass(self):
        def item(index, first, last):
            return dict(id=index, first=first, last=last, native=dict(requirements_bytes=32, alignment=64))
        by_id = {r["id"]: r for r in layout([item(1, 1, 2), item(2, 2, 3), item(3, 4, 4)])}
        self.assertEqual(by_id[1]["offset"], 0)
        self.assertEqual(by_id[2]["offset"], 64)
        self.assertEqual(by_id[3]["offset"], 0)


if __name__ == "__main__":
    unittest.main()
