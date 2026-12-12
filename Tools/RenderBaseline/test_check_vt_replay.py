"""CPU-only receipt tests. All counters, hashes, timestamps and handles are synthetic."""
import json
import unittest

from Tools.RenderBaseline import check_vt_replay as audit


GPU = "Mock GPU"
TERMINAL = "[P0VTLimit] known_alias_observed=1 full_correctness=0"
DWELL = 12
MAIN = ((2, 0, 1), (2, 0, 2), (2, 2, 2), (0, 2, 2), (2, 2, 2),
        (2, 0, 2), (0, 2, 2), (2, 2, 2), (2, 0, 1))
ALIAS = ((0, 0, 1), (3, 3, 1))


def route(name, poses, policy):
    # Slot 8 stays physically occupied by the root, including after page 0
    # overwrites its table entry. Only slots 0..7 participate in eviction.
    atlas, touched = {}, {}
    free = list(range(8))
    pending = 0

    def allocation(point):
        used = 0 if point == "released" else len(atlas) + 1
        return dict(kind="allocation", route=name, point=point, image="123" if name == "main" else "456",
                    block="345", format=80, side=512, memory_type=0, offset=0, requirements=262144,
                    alignment=256, allocation_bytes=262144, block_bytes=4194304, capacity=9,
                    resident=used, used=used, registered=int(used > 0))

    yield allocation("root")
    for visit, (x, y, side) in enumerate(poses):
        pages = [(y+j)*4 + x+i for j in range(side) for i in range(side)]
        demand = sum(1 << p for p in pages)
        for step in range(DWELL):
            frame = visit * DWELL + step
            slots = [8] + [-1] * 15
            for page, slot in atlas.items():
                slots[page] = slot
            hits = [p for p in pages if p in atlas]
            missing = [p for p in pages if p not in atlas]
            correct = sum(1 << p for p in hits)
            alias = 0 in atlas
            # Equal leaf bytes at equal resolution get equal stand-in hashes.
            # The alias must reproduce page 0's payload until page 15 arrives.
            hashes = [str(100 * side + (p if p in atlas else 0 if alias else 99)) for p in pages]
            row = dict(kind="sample", route=name, frame=frame, x=x, y=y, pages=side,
                       start_ns=100*frame, readback_completed_ns=100*frame+12,
                       resident=len(atlas)+1, used=len(atlas)+1, capacity=9, pending_counter=pending,
                       slots=slots, feedback_hash=str(demand), sample_hashes=hashes, demand=demand,
                       correct=correct, root_pattern=0 if alias else demand ^ correct,
                       wrong_page_zero=demand ^ correct if alias else 0,
                       feedback_processed=len(pages), hits=len(hits), uploads=0, evictions=0)
            # Model three possible replacement orders. Readback observes the
            # current table, while this update's uploads appear next frame.
            if policy == "lru":
                for p in hits:
                    touched[atlas[p]] = frame
            elif policy == "pool-index" and hits and 0 in touched:
                touched[0] = frame
            pending = len(missing)
            if step:
                for p in reversed(missing):
                    if free:
                        slot = free.pop()
                    else:
                        slot = min(touched, key=lambda s: (touched[s], s))
                        victim = next(q for q, s in atlas.items() if s == slot)
                        del atlas[victim]
                        row["evictions"] += 1
                    atlas[p] = slot
                    touched[slot] = frame
                    row["uploads"] += 1
                    pending -= 1
            yield row
        if visit == 0:
            yield allocation("low")
        if visit == 2:
            yield allocation("high")
    yield allocation("end")
    yield allocation("released")


def fixture(policy="pool-index"):
    source = dict(kind="input", rgba_hash="13418476893006734117", vtex_hash="123",
                  vendor_id=3, device_id=4, driver_version=2, device_type=1)
    return [source, *route("main", MAIN, policy), *route("alias", ALIAS, policy)]


def log_for(rows):
    return "\n".join([
        f"[VulkanDevice] Picked physical device: {GPU}",
        "[VulkanDevice] Driver: driver_id=14 api_version=1 driver_version=2 vendor_id=3 device_id=4",
        "[VulkanDevice] Debug messenger initialized.",
        "[VulkanDevice] Initialized with validation layers enabled.",
        "运行测试: P0FixedAtlasReplay...",
        *("[PRIMAL:INFO][VT] [P0VT] " + json.dumps(row) for row in rows),
        "[PRIMAL:INFO][VT] " + TERMINAL,
        "通过: 1 (100%)", "所有测试都通过了!",
    ])


class TestCheckVTReplay(unittest.TestCase):
    def assert_rejected(self, log, reason, *, code=0, adapter=GPU):
        with self.assertRaisesRegex(ValueError, reason):
            audit.check(log, code, adapter)

    def mutate(self, route_name, point, changes, reason):
        # Select by replay frame or allocation checkpoint, independently of
        # where the input header and interleaved allocation events appear.
        with self.subTest(route=route_name, point=point, changes=changes):
            rows = fixture()
            record = next(r for r in rows if r.get("route") == route_name
                          and r.get("frame", r.get("point")) == point)
            record.update(changes)
            self.assert_rejected(log_for(rows), reason)

    def test_replay_orders_and_scope(self):
        for policy, misses in (("fifo", 20), ("lru", 25), ("pool-index", 24)):
            with self.subTest(policy=policy):
                report = audit.check(log_for(fixture(policy)), 0, GPU)
                self.assertEqual(report["status"], "known_alias_observed")
                self.assertIs(report["full_correctness"], False)
                self.assertIs(report["p6_signed_off"], False)
                main, alias = report["main"], report["alias_control"]
                self.assertEqual(main["deduplicated_requests"], 360)
                self.assertEqual(main["feedback_words"], 108 * 256**2)
                self.assertEqual(main["wrong_page_zero_frames"], 0)
                self.assertEqual(main["miss_frames"], dict(count=misses, p50=2, p95=2, p99=2))
                self.assertEqual(main["miss_serial_ns"]["p95"], 212)
                self.assertEqual(main["revisit_frames"]["count"], 17)
                self.assertEqual({r["visit"] for r in main["revisits"]}, {4, 5, 6, 7, 8})
                self.assertTrue(any(2 in p["reloaded"] for p in main["publications"]))
                self.assertEqual(main["occupancy"]["high"], dict(used=9, free_slots=0))
                self.assertEqual(main["occupancy"]["released"], dict(used=0, free_slots=9))
                self.assertEqual(alias["deduplicated_requests"], 24)
                self.assertEqual(alias["occupancy"]["end"]["used"], 3)
                self.assertEqual(alias["wrong_page_zero_frames"], 2)
                self.assertEqual(alias["root_pattern_frames"], 2)
                self.assertEqual(alias["misses"][-1], dict(page=15, request_frame=12,
                                 first_correct_frame=14, frames=2, serial_ns=212))

    def test_alias_requires_collision_then_real_page(self):
        self.mutate("alias", 12, dict(wrong_page_zero=0), "GPU sampled wrong page")
        self.mutate("alias", 12, dict(sample_hashes=["999"]), "alias payload or recovery")
        self.mutate("alias", 13, dict(slots=[8] + [-1]*15), "CPU/GPU residency")
        self.mutate("alias", 14, dict(sample_hashes=["100"]), "alias payload or recovery")
        self.mutate("alias", 14, dict(wrong_page_zero=1 << 15), "GPU sampled wrong page")
        self.mutate("main", 0, dict(root_pattern=0, wrong_page_zero=4), "GPU sampled wrong page")

    def test_only_one_exact_terminal_after_replay(self):
        log = log_for(fixture())
        for replacement in ("", TERMINAL + "0", TERMINAL + "\n" + TERMINAL,
                            TERMINAL + "\n[P0VTLimit] known_alias_observed=0 full_correctness=1",
                            TERMINAL.replace("full_correctness=0", "full_correctness=1")):
            with self.subTest(replacement=replacement):
                self.assert_rejected(log.replace(TERMINAL, replacement), "alias control terminal")
        self.assert_rejected(TERMINAL + "\n" + log.replace(TERMINAL, ""), "alias control terminal")

    def test_allocation_lifetime(self):
        for key, value in (("side", 256), ("format", 61), ("offset", 1), ("block_bytes", 1)):
            self.mutate("main", "root", {key: value}, "VMA allocation")
        self.mutate("main", "root", dict(image="0"), "invalid object or FNV64")
        self.mutate("main", "high", dict(used=8, resident=8), "low/high/release occupancy")
        self.mutate("main", "released", dict(image="999"), "atlas storage changed")
        self.mutate("main", "released", dict(used=1), "atlas counts")
        self.mutate("alias", "released", dict(registered=1), "atlas counts")

    def test_visibility_and_publication(self):
        self.mutate("main", 0, dict(frame=90), "trajectory")
        self.mutate("main", 0, dict(slots=[8, 0] + [-1]*14), "CPU/GPU residency")
        self.mutate("main", 1, dict(correct=4), "GPU sampled wrong page")
        self.mutate("main", 1, dict(uploads=0), "unexplained PT change")
        self.mutate("main", 2, dict(slots=[8, -1, 8] + [-1]*13), "root or reused slot")
        self.mutate("main", 5, dict(sample_hashes=["999"]), "payload changed on revisit")
        self.mutate("main", 10, dict(pending_counter=1), "unresolved visit")
        self.mutate("main", 12, dict(start_ns=0), "timestamp order")
        self.mutate("main", 39, dict(evictions=29), "feedback counters")
        self.mutate("main", 41, dict(hits=42), "feedback counters")
        self.mutate("main", 107, dict(uploads=1), "unresolved visit")

    def test_input_and_feedback(self):
        for key, value, reason in (("rgba_hash", "1", "input or record count"),
                                   ("device_type", 4, "device changed"),
                                   ("driver_version", 6, "device changed")):
            with self.subTest(key=key):
                rows = fixture()
                rows[0][key] = value
                self.assert_rejected(log_for(rows), reason)
        self.mutate("main", 0, dict(feedback_processed=True), "invalid counter")
        self.mutate("main", 0, dict(sample_hashes=[]), "feedback or samples")
        self.mutate("main", 0, dict(sample_hashes="1"), "feedback or samples")
        self.mutate("main", 0, dict(sample_hashes=[str(1 << 64)]), "invalid object or FNV64")
        self.mutate("main", 2, dict(feedback_hash="223"), "feedback or samples")

    def test_log_integrity_and_device(self):
        rows = fixture()
        log = log_for(rows)
        self.assert_rejected(log_for(rows[:-1]), "input or record count")
        self.assert_rejected(log_for(rows + [rows[6]]), "input or record count")
        self.assert_rejected(log.replace('"kind": "input"', '"kind": "input", "kind": "input"'),
                             "duplicate JSON key")
        self.assert_rejected(log, "hardware identity or validation", adapter="wrong")
        self.assert_rejected(log.replace(GPU, "llvmpipe"), "hardware identity or validation", adapter="llvmpipe")
        self.assert_rejected(log.replace("Debug messenger initialized.", ""), "hardware identity or validation")
        self.assert_rejected(log, "test, validation or GPU failure", code=1)
        for error in ("VUID-00000", "VK_ERROR_DEVICE_LOST", "validation error", "GPU fault", "TIMEOUT"):
            with self.subTest(error=error):
                self.assert_rejected(log + "\n" + error, "test, validation or GPU failure")


if __name__ == "__main__":
    unittest.main()
