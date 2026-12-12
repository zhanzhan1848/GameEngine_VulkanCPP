import unittest

from Tools.RenderBaseline import d3d12_page_audit as page


def sample():
    names = sorted(set(page.SEQUENCE))
    lines = [f"[P1DXIL] stage=CS bytes={n} fnv64={n}" for n in range(1, len(names)+1)]
    for j, name in enumerate(page.SEQUENCE):
        p = names.index(name)+1
        gen = j+1 if j < 5 else 6 if j < 11 else 7
        lines.append(f"[P1PageCS] cs pso={p} bytes={p} fnv64={p} generation={gen} samplers={2 if j >= 11 else 0} "
                     f"views={page.LAYOUT[name]} fence={max(10, j-1)}")
    lines += ["[P1PageCS] end dispatches=28",
              "[P1Twin] end version=1 stages=0 rows=0 missing=0 observed=0 accesses=0 submitted=0 invalid=0"]
    return "\n".join(lines)


def resolve(stage, size, fingerprint):
    name = sorted(set(page.SEQUENCE))[size-1]
    entries = []
    for token in page.LAYOUT[name].split(",") + (["s0", "s1"] if name == page.RESOLVE else []):
        letter = token[0]
        entries.append(dict(letter="cb" if letter == "b" else letter.lower(), first=int(token[1:]),
                            space=0, count=1, format="byte", dim={"t": "r/o", "u": "r/w"}.get(letter, "2d")))
    return name, entries


class PageAudit(unittest.TestCase):
    def test_complete_trace(self):
        rows = page.inspect(sample(), resolve)
        self.assertEqual(len(rows), 28)
        self.assertEqual(len({r["fence"] for r in rows}), 17)
        self.assertNotIn(page.CULL[2], page.SEQUENCE)
        self.assertNotIn(page.CULL[3], page.SEQUENCE)

    def test_rejects_missing_shifted_or_unsubmitted_rows(self):
        log = sample()
        for old, new in (("t4,U2", "u4,U2"), ("T0,U1", "T0,U1,t1"), ("samplers=2", "samplers=1"),
                         ("generation=2", "generation=1"), ("fence=26", "fence=25"),
                         ("invalid=0", "invalid=1"), ("missing=0", "missing=1"), ("pso=1", "pso=0"),
                         ("[P1PageCS] cs pso=2", "lost"), ("stage=CS bytes=1 ", "stage=VS bytes=1 ")):
            self.assertIn(old, log)
            with self.subTest(old), self.assertRaises(ValueError):
                page.inspect(log.replace(old, new, 1), resolve)

    def test_rejects_wrong_dxil(self):
        index = sorted(set(page.SEQUENCE)).index(page.CULL[0])+1
        name, entries = resolve("CS", index, index)
        for change in (dict(letter="u"), dict(space=2), dict(count=2), dict(first=20), dict(dim="2d")):
            with self.subTest(change), self.assertRaises(ValueError):
                page.check_views(name, [entries[1] | change])
        with self.assertRaises(ValueError):
            page.check_views(name, entries + entries)
