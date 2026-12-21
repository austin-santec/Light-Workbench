import hashlib
import json
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zipfile import ZipFile
from xml.etree import ElementTree

from openpyxl import load_workbook

from domain.coc_preparation import prepare_coc
from domain.models import MeasurementRecord
from infrastructure.coc_export import export_coc, inspect_coc_template_profile, measurement_rows, template_filename_for_profile
from tests.test_coc_preparation import source


class CocReportModeTests(unittest.TestCase):
    def test_large_provenance_is_lossless_chunked_and_hidden(self):
        template = Path(__file__).resolve().parents[1] / "Templates" / template_filename_for_profile(
            "OSX-150", "SM", 288, (1310,))
        provenance = {
            "channels": [{"channel": channel, "measurement_id": 1000 + channel,
                          "run_id": 61, "run_number": 4, "attempt": 1}
                         for channel in range(1, 289)],
            "report_wavelengths_nm": [1310],
            "notes": "\U0001f4cb" * 7000,
        }
        with tempfile.TemporaryDirectory() as directory:
            output = export_coc(
                template, directory,
                [MeasurementRecord(channel, .7, .8, channel) for channel in range(1, 289)],
                "OSX-150-1A-288-09-FA-00B-2H", "SAMPLE-288",
                front_panel_channel_count=288, report_wavelengths_nm=(1310,),
                fail_limit_db=3.0, provenance=provenance,
            )
            workbook = load_workbook(output)
            self.addCleanup(workbook.close)
            self.assertLessEqual(len(workbook.properties.description), 255)
            self.assertIn("COC Provenance", workbook.properties.description)
            audit = workbook["COC Provenance"]
            self.assertEqual(audit.sheet_state, "hidden")
            chunks = [audit.cell(row, 2).value for row in range(4, audit.max_row + 1)]
            self.assertGreater(len(chunks), 1)
            self.assertTrue(all(len(chunk) <= 30000 for chunk in chunks))
            self.assertTrue(all(audit.cell(row, 2).data_type == "s"
                                for row in range(4, audit.max_row + 1)))
            payload = json.loads("".join(chunks))
            self.assertEqual(payload["format_version"], 1)
            self.assertEqual(payload["provenance"], provenance)
            source_workbook = load_workbook(template)
            try:
                self.assertEqual(payload["template_description"], source_workbook.properties.description or "")
            finally:
                source_workbook.close()
            self.assertEqual(len(workbook["OSX Template"].row_breaks.brk), 6)

    def test_selected_wavelength_controls_eligibility_without_mutating_pair(self):
        base = source(1, [MeasurementRecord(1, 0.7, 2.6, 1)])
        self.assertFalse(prepare_coc(base, 1).eligible)
        single = prepare_coc(base, 1, report_wavelengths_nm=(1310,))
        self.assertTrue(single.eligible)
        self.assertEqual(single.measurements[0].ordered_losses, (0.7, 2.6))
        self.assertFalse(prepare_coc(base, 1, report_wavelengths_nm=(1550,)).eligible)

    def test_single_wavelength_does_not_rescue_newer_failure_or_mix_attempts(self):
        now = datetime(2026, 12, 18, tzinfo=timezone.utc)
        older = source(5, [MeasurementRecord.from_wavelengths(1, {1310: 0.7, 1550: 0.8}, physical_port=1, written_at_utc=now)])
        newer = source(1, [MeasurementRecord.from_wavelengths(1, {1310: 2.6, 1550: 0.6}, physical_port=1, written_at_utc=now + timedelta(seconds=1))])
        for wavelengths, eligible in [((1310,), False), ((1550,), True), ((1310, 1550), False)]:
            with self.subTest(wavelengths=wavelengths):
                result = prepare_coc(older, 1, source_runs=(newer,), report_wavelengths_nm=wavelengths)
                self.assertEqual(result.eligible, eligible)
                self.assertEqual(result.channels[0].source_run_number, 1)
                self.assertEqual(result.measurements[0].ordered_losses, (2.6, 0.6))

    def test_single_scope_rejects_wrong_model_and_mm(self):
        for model, mode in [("OSX-100", "SM"), ("OSX-150", "MM")]:
            with self.subTest(model=model, mode=mode), self.assertRaises(ValueError):
                template_filename_for_profile(model, mode, 288, (1310,))

    def test_selected_missing_value_blocks_instead_of_falling_back(self):
        record = MeasurementRecord(1, 0.7, 0.8, 1)
        # Simulate corrupted legacy input that bypassed the normal constructor.
        record.losses_by_wavelength.pop(1310)
        result = prepare_coc(source(1, [record]), 1, report_wavelengths_nm=(1310,))
        self.assertFalse(result.eligible)
        self.assertEqual(result.invalid_readings[0].code, "missing_selected_wavelength")

    def test_replacement_requires_newer_matching_logical_measurement(self):
        now = datetime(2026, 12, 18, tzinfo=timezone.utc)
        base = source(1, [MeasurementRecord.from_wavelengths(1, {1310: .7, 1550: .8}, physical_port=3, written_at_utc=now)])
        replacement = [{"current_port": 1, "replacement_port": 3, "logical_channel": 1,
                        "recorded_at_utc": (now + timedelta(seconds=1)).isoformat()}]
        result = prepare_coc(base, 1, completed_replacements=replacement, report_wavelengths_nm=(1310,))
        self.assertFalse(result.eligible)
        self.assertIn("replacement_retest_required", [item.code for item in result.validation_issues])

    def test_real_templates_export_boundaries_and_288_in_all_scopes(self):
        templates = Path(__file__).resolve().parents[1] / "Templates"
        for wavelengths in [(1310, 1550), (1310,), (1550,)]:
            for count in (36, 45, 46, 48, 49, 288):
                with self.subTest(wavelengths=wavelengths, count=count), tempfile.TemporaryDirectory() as directory:
                    template = templates / template_filename_for_profile("OSX-150", "SM", count, wavelengths)
                    original = hashlib.sha256(template.read_bytes()).hexdigest()
                    self.assertEqual(inspect_coc_template_profile(template).wavelengths_nm, wavelengths)
                    records = [MeasurementRecord(channel, .5 + channel / 10000, .7 + channel / 10000, channel) for channel in range(1, count + 1)]
                    output = export_coc(template, directory, records, "OSX-150-1A-%03d-09-FA-00B-2H" % count,
                                        "19259", front_panel_channel_count=count,
                                        report_wavelengths_nm=wavelengths, fail_limit_db=3.0,
                                        provenance={"scope": wavelengths, "source_runs": [1, 2, 3]})
                    workbook = load_workbook(output)
                    sheet = workbook["OSX Template"]
                    rows = measurement_rows(45 if len(wavelengths) == 1 or count <= 45 else 48, count)[:count]
                    self.assertEqual([sheet.cell(row, 2).value for row in rows], list(range(1, count + 1)))
                    self.assertEqual(len(sheet.row_breaks.brk) + 1, (count + 44) // 45)
                    self.assertFalse(sheet.sheet_properties.pageSetUpPr.fitToPage)
                    self.assertIn("Page &P of &N", sheet.oddFooter.right.text)
                    self.assertEqual(sheet["D9"].value, "< 3 dB")
                    for channel, row in enumerate(rows, 1):
                        self.assertAlmostEqual(sheet.cell(row, 4).value, records[channel - 1].loss_for(wavelengths[0]))
                        if len(wavelengths) == 2:
                            self.assertAlmostEqual(sheet.cell(row, 5).value, records[channel - 1].loss_for(1550))
                        else:
                            self.assertIn("D%d:E%d" % (row, row), sheet.merged_cells)
                            self.assertIsNone(sheet.cell(row, 5).value)
                    if len(wavelengths) == 1:
                        self.assertIn("%donly" % wavelengths[0], output.name)
                    self.assertLessEqual(len(workbook.properties.description), 255)
                    audit = workbook["COC Provenance"]
                    self.assertEqual(audit.sheet_state, "hidden")
                    payload = json.loads("".join(audit.cell(row, 2).value
                                                 for row in range(4, audit.max_row + 1)))
                    self.assertEqual(payload["provenance"]["source_runs"], [1, 2, 3])
                    # Every continuation has its own header and specification merge.
                    for offset in range(45, count, 45):
                        first = rows[offset]
                        last = rows[min(count, offset + 45) - 1]
                        self.assertEqual(sheet.cell(first - 3, 2).value, "Channels")
                        self.assertEqual(sheet.cell(first - 1, 4).value, "%d nm" % wavelengths[0])
                        self.assertEqual(sheet.cell(first - 2, 4).value, "< 3 dB")
                        self.assertIn("F%d:%s%d" % (first, "G" if len(wavelengths) == 1 else "F", last), sheet.merged_cells)
                    self.assertEqual(sheet.max_row, rows[-1])
                    workbook.close()
                    with ZipFile(template) as before, ZipFile(output) as after:
                        for name in before.namelist():
                            if name.startswith("xl/drawings/") and name.endswith(".xml"):
                                original_drawing = ElementTree.fromstring(before.read(name))
                                expanded = ElementTree.fromstring(after.read(name))
                                for old, new in zip(original_drawing, expanded):
                                    self.assertEqual(ElementTree.tostring(old), ElementTree.tostring(new))
                                self.assertEqual(len(expanded), (count + 44) // 45)
                            elif name.startswith(("xl/drawings/", "xl/media/")):
                                self.assertEqual(before.read(name), after.read(name))
                    self.assertEqual(hashlib.sha256(template.read_bytes()).hexdigest(), original)

    def test_wrong_wavelength_template_is_rejected(self):
        template = Path(__file__).resolve().parents[1] / "Templates" / template_filename_for_profile("OSX-150", "SM", 1, (1550,))
        with tempfile.TemporaryDirectory() as directory, self.assertRaisesRegex(ValueError, "report wavelengths"):
            export_coc(template, directory, [MeasurementRecord(1, .7, .8, 1)], "PART", "19259",
                       front_panel_channel_count=1, report_wavelengths_nm=(1310,))
