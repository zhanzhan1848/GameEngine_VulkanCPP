"""Replay the WLA1 wire format without requiring a GPU."""
import unittest

from Testing.DynamicGI.p4_audit import _decode, compare_audits


def block(uids, route, indices):
    count = len(uids)
    words = [0] * (272 + count + 16 * (9 + 2 * count))
    words[:5] = [0x574C4131, count, 1, count, count]
    words[5 + route] = words[14 + min(257, len(indices))] = 1
    words[272:272 + count] = uids
    start = 272 + count
    words[start:start + 6] = [1, 960, 540, 0, route, len(indices)]
    for i, index in enumerate(indices):
        offset = start + 9 + 2 * i
        words[offset:offset + 2] = [uids[index], index | (int(index == count - 1) << 31)]
    return words


class TestWorldLightAudit(unittest.TestCase):
    def test_late_contributor_and_full_scan_bins(self):
        uids = [*range(256), (1 << 22) | 7002]
        full = _decode(block(uids, 0, range(257)), uids)
        self.assertEqual(full["p95"], 257)
        for route, indices in [(1, [256]), (2, range(257)), (3, range(257))]:
            grid = _decode(block(uids, route, indices), uids)
            self.assertEqual(grid["p50"], len(indices))
            matches = compare_audits({"surface": full}, {"surface": grid})
            self.assertEqual(matches, dict(deferred=0, surface=1, bounce=0))
        grid["probes"][0]["world"] = (1, 2, 3)
        self.assertEqual(compare_audits({"surface": full}, {"surface": grid})["surface"], 0)
        truncated = _decode(block(uids, 1, range(256)), uids)
        with self.assertRaisesRegex(ValueError, "shaded UID"):
            compare_audits({"surface": full}, {"surface": truncated})

    def test_linear_probes(self):
        words = block([71], 0, [0])
        words[0] = 0x574C4132
        start = 273
        words[start+9:start+9] = [0x3f800000, 0, 0, 3]
        words.extend([0] * (15 * 4))
        probe = _decode(words, [71])
        self.assertEqual(probe["probes"][0]["level"], 3)
        words[start + 9] = 0x3f000000
        linear = {}
        compare_audits({"surface": probe}, {"surface": _decode(words, [71])},
                       allow_fallback=True, linear=linear)
        self.assertEqual(linear["surface"], {"matched": 1, "max_relative": .5})

    def test_wrong_order_duplicate_and_missing_observation(self):
        ids = [11, 32]
        with self.assertRaisesRegex(ValueError, "shader-visible"):
            _decode(block(ids[::-1], 0, [0, 1]), ids)
        with self.assertRaisesRegex(ValueError, "repeated candidate"):
            _decode(block(ids, 1, [0, 0]), ids)
        words = block(ids, 0, [0, 1])
        words[10], words[12] = 3, 1 << 8
        self.assertEqual(_decode(words, ids)["bvh_fallback"], 2**32 + 3)
        words[4] = 1
        with self.assertRaisesRegex(ValueError, "truncated"):
            _decode(words, ids)
        words[2:] = [0] * (len(words) - 2)
        no_query = _decode(words, ids)
        self.assertIsNone(no_query["p50"])
        self.assertIsNone(no_query["visible_count"])


if __name__ == "__main__":
    unittest.main()
