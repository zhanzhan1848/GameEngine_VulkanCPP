"""Exercise the real storage-filter grammar independently of the GPU."""
import unittest

from Tools.RenderBaseline import run_p1_native as native

HEADER = "[D3D12:init] stage 1.2 debug layer enabled\n[D3D12:init] FL=c100 adapter=hw)\n"


def queue_log(n=0):
    counts = f"denied={n} discarded=0 stored=8"
    common = "allow categories=- severities=- ids=- deny categories=- severities="
    severity = "3" if n else "-"
    return (f"[P1StorageFilter] initial depth=1 {common}{severity} ids=- {counts}\n"
            f"[P1InfoQueue] before_filters {counts}\n"
            f"[P1StorageFilter] installed depth=2 {common}- ids=- {counts}\n"
            f"[P1ValidationEnd] checks=6 denied={n} discarded=0 unreadable=0 warnings=2 errors=0")


class TestQueueCoverage(unittest.TestCase):
    def test_initial_info_only(self):
        for n in (0, 1, 8, 9, 32):
            for prefix in ("", "79: ", "[PRIMAL:INFO][RHI.D3D12] "):
                text = HEADER + "\n".join(prefix + row for row in queue_log(n).splitlines())
                result = native.d3d12_validation(text)
                self.assertTrue(result["error_coverage"])
                self.assertEqual(result["initial_denied"], n)
                self.assertEqual(result["all_messages_retained"], n == 0)
                self.assertEqual(result["warnings"], 2)

    def test_warning_receipt(self):
        example = "[D3D12:validation] pre-execute id=819 severity=WARNING: example\n"
        row = "79: [P1WarningCount] id=819 count=2\n"
        log = HEADER + queue_log(9).replace("[P1ValidationEnd]", example + row + "[P1ValidationEnd]")
        self.assertEqual(native.d3d12_validation(log)["warning_ids"], {"819": 2})
        for mutation in (log.replace(example, ""), log + "\n" + row, log.replace(row, row.replace("=2", "=1")),
                         log.replace(row, row.replace("819", "818")), log.replace(row, row.rstrip() + " extra\n")):
            with self.assertRaises(ValueError):
                native.d3d12_validation(mutation)

    def test_unproven_loss(self):
        log = HEADER + queue_log(9)
        for old, new in (("depth=1", "depth=2"), ("depth=2", "depth=3"), ("categories=-", "categories=7"),
                         ("ids=-", "ids=13"), ("severities=3", "severities=2"), ("severities=3", "severities=-"),
                         ("severities=3", "severities=3,1"), ("allow categories=-", "allow categories=4"),
                         ("discarded=0", "discarded=1"), ("before_filters denied=9", "before_filters denied=8"),
                         ("stored=8", "stored=7"), ("checks=6 denied=9", "checks=6 denied=10"),
                         ("checks=6", "checks=1"), ("unreadable=0", "unreadable=1"), ("errors=0", "errors=1"),
                         ("[P1ValidationEnd]", "missing"), ("[P1StorageFilter]", "missing")):
            with self.subTest(old=old, new=new), self.assertRaises(ValueError):
                native.d3d12_validation(log.replace(old, new, 1))
        for text in (log + "\n" + queue_log(9), log + "\nInfoQueue validation failed at shutdown",
                     log + "\nseverity=CORRUPTION", log + "\nstorage filter denied"):
            with self.assertRaises(ValueError):
                native.d3d12_validation(text)
