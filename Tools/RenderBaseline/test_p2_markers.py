"""CPU stubs for P2.2 log markers. No GPU host required."""

from __future__ import annotations

import re
import unittest

BATCH_RE = re.compile(
    r"\[P2GeometryBatch\] status=(published|rolled_back|fallback_sync)\b.*\b"
    r"batched=(\d+)\b.*\bfallback=(\d+)\b.*\bsubmits=(\d+)\b.*\bticket=(\d+)\b"
)
STREAM_RE = re.compile(
    r"\[P2StreamDraw\] first_use=(\d+) ticket=(\d+) generation=(\d+) offset=(\d+) "
    r"sentinel=(\d+) frame=(\d+) consumer=(\S+)"
)
UPLOAD_RE = re.compile(
    r"\[P2Upload\] g_requested=(\d) g_effective=(\d) u_requested=(\d) u_effective=(\d)"
)
UBO_RE = re.compile(
    r"\[P2DynamicUbo\] status=(adopted|fallback|cache_hit)\b.*\breason=(\S+)\b.*\b"
    r"stride=(\d+)\b.*\boffset=(\d+)\b.*\bpage=(\d+)\b.*\bsnapshot=(\d+)\b.*\b"
    r"cache_hits=(\d+)\b.*\bpage_switches=(\d+)\b.*\bdescriptor_updates=(\d+)\b.*\b"
    r"binding_misses=(\d+)\b.*\bbudget=(\d+)"
)


def parse_batch(line: str) -> dict:
    match = BATCH_RE.search(line)
    if not match:
        raise AssertionError(f"not a geometry batch status line: {line}")
    return {
        "status": match.group(1),
        "batched": int(match.group(2)),
        "fallback": int(match.group(3)),
        "submits": int(match.group(4)),
        "ticket": int(match.group(5)),
    }


def parse_stream(line: str) -> dict:
    if "DrawIndirect" in line:
        raise AssertionError(f"stream consumer must not be DrawIndirect: {line}")
    match = STREAM_RE.search(line)
    if not match:
        raise AssertionError(f"not a stream draw line: {line}")
    consumer = match.group(7)
    if consumer != "RenderMesh::Draw":
        raise AssertionError(f"consumer={consumer}")
    return {
        "first_use": int(match.group(1)),
        "ticket": int(match.group(2)),
        "generation": int(match.group(3)),
        "offset": int(match.group(4)),
        "sentinel": int(match.group(5)),
        "frame": int(match.group(6)),
        "consumer": consumer,
    }


def last_upload_effective(text: str) -> int:
    found = UPLOAD_RE.findall(text)
    if not found:
        raise AssertionError("no [P2Upload] line")
    return int(found[-1][1])


def parse_ubo(line: str) -> dict:
    match = UBO_RE.search(line)
    if not match:
        raise AssertionError(f"not a dynamic ubo status line: {line}")
    return {
        "status": match.group(1),
        "reason": match.group(2),
        "stride": int(match.group(3)),
        "offset": int(match.group(4)),
        "page": int(match.group(5)),
        "snapshot": int(match.group(6)),
        "cache_hits": int(match.group(7)),
        "page_switches": int(match.group(8)),
        "descriptor_updates": int(match.group(9)),
        "binding_misses": int(match.group(10)),
        "budget": int(match.group(11)),
    }


class TestP2Markers(unittest.TestCase):
    def test_batch_status_lines(self):
        published = (
            "[P2GeometryBatch] status=published reason=batch meshes=2 batched=2 "
            "fallback=0 submits=1 ticket=9 pool_ticket=1 page=1 page_generation=1 bytes=64"
        )
        rolled = (
            "[P2GeometryBatch] status=rolled_back reason=submit meshes=2 batched=0 "
            "fallback=0 submits=0 ticket=0 pool_ticket=0 page=0 page_generation=0 bytes=0"
        )
        fallback = (
            "[P2GeometryBatch] status=fallback_sync reason=budget meshes=3 batched=0 "
            "fallback=3 submits=0 ticket=0 pool_ticket=0 page=0 page_generation=0 bytes=0"
        )
        self.assertEqual(parse_batch(published)["status"], "published")
        self.assertEqual(parse_batch(published)["ticket"], 9)
        self.assertEqual(parse_batch(rolled)["status"], "rolled_back")
        self.assertEqual(parse_batch(fallback)["fallback"], 3)

    def test_stream_consumer_is_render_mesh_draw(self):
        line = (
            "[P2StreamDraw] first_use=1 ticket=4 generation=2 offset=0 sentinel=109 "
            "frame=45 consumer=RenderMesh::Draw camera=v5 page=1 page_generation=1 "
            "pool_ticket=1 guard=0xA5 layout=sponza32"
        )
        parsed = parse_stream(line)
        self.assertEqual(parsed["consumer"], "RenderMesh::Draw")
        self.assertEqual(parsed["frame"], 45)
        self.assertEqual(parsed["sentinel"], 109)
        with self.assertRaises(AssertionError):
            parse_stream(line.replace("consumer=RenderMesh::Draw", "consumer=DrawIndirect"))

    def test_dense_window_has_twelve_first_use_capable_frames(self):
        frames = list(range(45, 600, 45))
        lines = []
        for index, frame in enumerate(frames):
            lines.append(
                "[P2StreamDraw] first_use=%d ticket=%d generation=1 offset=0 sentinel=%d "
                "frame=%d consumer=RenderMesh::Draw camera=v5 page=1 page_generation=1 "
                "pool_ticket=%d guard=0xA5 layout=sponza32"
                % (1 if index == 0 else 0, index + 1, 64 + (frame % 191), frame, index + 1)
            )
        parsed = [parse_stream(line) for line in lines]
        self.assertGreaterEqual(len(parsed), 12)
        self.assertEqual(parsed[0]["first_use"], 1)
        self.assertEqual(sum(item["first_use"] for item in parsed), 1)
        self.assertTrue(all(item["consumer"] == "RenderMesh::Draw" for item in parsed))

    def test_last_upload_line_wins(self):
        text = "\n".join(
            [
                "[P2Upload] g_requested=1 g_effective=1 u_requested=0 u_effective=0 dense=0 interval=45",
                "[P2Upload] g_requested=1 g_effective=0 u_requested=0 u_effective=0 dense=0 interval=45",
                "[P2Upload] g_requested=1 g_effective=1 u_requested=0 u_effective=0 dense=1 interval=45",
            ]
        )
        self.assertEqual(last_upload_effective(text), 1)

    def test_dynamic_ubo_counters_are_separate(self):
        line = (
            "[P2DynamicUbo] status=adopted reason=stage3 stride=512 offset=512 "
            "page=1 snapshot=2 cache_hits=4 page_switches=2 descriptor_updates=3 "
            "binding_misses=1 budget=1048576"
        )
        parsed = parse_ubo(line)
        self.assertEqual(parsed["status"], "adopted")
        self.assertEqual(parsed["stride"], 512)
        self.assertEqual(parsed["offset"], 512)
        self.assertNotEqual(parsed["cache_hits"], parsed["page_switches"])
        self.assertNotEqual(parsed["page_switches"], parsed["binding_misses"])
        self.assertEqual(parsed["budget"], 1048576)
        cache_hit = line.replace("status=adopted", "status=cache_hit").replace(
            "reason=stage3", "reason=bindings_unchanged"
        )
        self.assertEqual(parse_ubo(cache_hit)["status"], "cache_hit")
        self.assertEqual(parse_ubo(cache_hit)["reason"], "bindings_unchanged")

    def test_dynamic_ubo_d3d12_fallback_keeps_offset_zero(self):
        line = (
            "[P2DynamicUbo] status=fallback reason=d3d12 stride=0 offset=0 "
            "page=0 snapshot=0 cache_hits=0 page_switches=0 descriptor_updates=0 "
            "binding_misses=0 budget=1048576"
        )
        parsed = parse_ubo(line)
        self.assertEqual(parsed["status"], "fallback")
        self.assertEqual(parsed["reason"], "d3d12")
        self.assertEqual(parsed["offset"], 0)
        self.assertEqual(parsed["budget"], 1048576)

    def test_last_upload_line_reports_u_effective(self):
        text = "\n".join(
            [
                "[P2Upload] g_requested=0 g_effective=0 u_requested=1 u_effective=1 dense=0 interval=45",
                "[P2Upload] g_requested=0 g_effective=0 u_requested=1 u_effective=0 dense=0 interval=45",
            ]
        )
        found = UPLOAD_RE.findall(text)
        self.assertEqual(int(found[-1][2]), 1)
        self.assertEqual(int(found[-1][3]), 0)


if __name__ == "__main__":
    unittest.main()
