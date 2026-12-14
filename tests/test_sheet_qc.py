"""Regression tests for the assembler's exit status and public QC report."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from PIL import Image


ASSEMBLE = Path(__file__).resolve().parents[1] / "tools" / "assemble_sheet.py"


def action_strip(empty=(), head_dx=0, torso_dx=0):
    strip = Image.new("RGBA", (4 * 64, 64))
    for frame in range(4):
        if frame in empty:
            continue
        x = frame * 64
        head = x + (head_dx if frame == 2 else 0)
        torso = x + (torso_dx if frame == 2 else 0)
        strip.paste("blue", (head + 24, 6, head + 40, 25))
        strip.paste("red", (torso + 25, 25, torso + 39, 58))
    return strip


class SheetQualityTest(unittest.TestCase):
    def assemble(self, strip, expected_status, *options):
        with tempfile.TemporaryDirectory() as tmp:
            strip.save(Path(tmp) / "SE.png")
            proc = subprocess.run(
                [sys.executable, str(ASSEMBLE), "--perspective", "action2",
                 "--archetype", "studio_64", "--input-dir", tmp,
                 "--output", "action.png", "--emit-meta", *options],
                cwd=tmp, text=True, capture_output=True,
            )
            self.assertEqual(proc.returncode, expected_status, proc.stderr)
            qc = json.loads(proc.stdout)["qc"]
            meta = json.loads((Path(tmp) / "action.meta.json").read_text(encoding="utf-8"))
            self.assertEqual(qc, meta["qc"])
            return qc

    def test_empty_frames_fail_qc_without_corrupting_visible_frame_metrics(self):
        for empty in [(0,), (1,), (3,), (0, 1, 2, 3)]:
            with self.subTest(empty=empty):
                qc = self.assemble(action_strip(empty), 2)
                self.assertFalse(qc["pass"])
                self.assertEqual(qc["totalEmptyFrames"], len(empty) * 2)  # SE + mirrored SW
                for row in qc["perRow"]:
                    self.assertEqual(row["frames"], 4)
                    self.assertEqual(row["emptyFrames"], len(empty))
                    self.assertEqual(row["headPixelBoilPct"], 0.0)
                    self.assertEqual(row["y0PerFrame"], [None if i in empty else 6 for i in range(4)])
                    self.assertEqual(row["y1PerFrame"], [None if i in empty else 57 for i in range(4)])

    def test_head_lock_does_not_fill_an_empty_cell_with_a_floating_head(self):
        qc = self.assemble(action_strip(empty=(1,)), 2, "--lock-head")
        self.assertEqual(qc["totalEmptyFrames"], 2)

    def test_standalone_head_lock_preserves_missing_cells_and_visible_heads(self):
        with tempfile.TemporaryDirectory() as tmp:
            for missing in (0, 1):
                with self.subTest(missing=missing):
                    strip = action_strip(empty=(missing,))
                    strip.save(Path(tmp) / "in.png")
                    result = subprocess.run(
                        [sys.executable, str(ASSEMBLE.with_name("stabilize_strip.py")),
                         "--input", "in.png", "--output", "out.png", "--lock-head"],
                        cwd=tmp, text=True, capture_output=True,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(json.loads(result.stdout)["afterQC"]["emptyFrames"], 1)
                    with Image.open(Path(tmp) / "out.png") as image:
                        self.assertEqual(image.tobytes(), strip.tobytes())

    def test_head_and_torso_are_measured_separately_with_the_existing_torso_gate(self):
        for head, torso, status in [(3, 0, 0), (0, 3, 2)]:
            with self.subTest(head=head, torso=torso):
                qc = self.assemble(action_strip(head_dx=head, torso_dx=torso), status)
                self.assertEqual(qc["maxHeadCxWobblePx"], head)
                self.assertEqual(qc["maxTorsoCxWobblePx"], torso)
                for row in qc["perRow"]:
                    self.assertEqual(row["headCxWobblePx"], head)
                    self.assertEqual(row["torsoCxWobblePx"], torso)

    def test_incomplete_walk_has_no_heel_strike_measurements(self):
        with tempfile.TemporaryDirectory() as tmp:
            strip = Image.new("RGBA", (8 * 64, 64))
            strip.paste(action_strip(), (0, 0))
            strip.paste(action_strip(empty=(0,)), (256, 0))
            for direction in ("S", "E", "N"):
                strip.save(Path(tmp) / f"{direction}_2x4.png")
            result = subprocess.run(
                [sys.executable, str(ASSEMBLE), "--perspective", "topdown4",
                 "--archetype", "studio_64", "--input-dir", tmp, "--output", "walk.png"],
                cwd=tmp, text=True, capture_output=True,
            )
            self.assertEqual(result.returncode, 2, result.stderr)
            qc = json.loads(result.stdout)["qc"]
            self.assertEqual(qc["totalEmptyFrames"], 4)
            for row in qc["perRow"]:
                self.assertIsNone(row["footPlantF4toF5Px"])
                self.assertIsNone(row["footPlantF8toF1Px"])
                self.assertIsNone(row["y1PerFrame"][4])
