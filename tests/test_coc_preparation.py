import math
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path

from domain.coc_preparation import (
    CocSourceRun,
    infer_front_panel_channel_count,
    prepare_coc,
)
from domain.models import MeasurementRecord


CRITERIA = {
    "model": "OSX-150",
    "profile_name": "OSX-150 standard",
    "revision": "1",
    "too_good_below_db": 0.5,
    "warning_enabled": True,
    "warning_above_db": 2.25,
    "fail_above_db": 2.5,
}


def source(run_number, measurements, criteria=None, **metadata):
    values = {
        "Main board serial": "18901",
        "Part number": "OSX-150-1A-036-09-FA-00B-2FD",
        "Switch serial": "20263547099",
        "Operating band": "O band",
        "Run number": str(run_number),
    }
    values.update(metadata)
    return CocSourceRun(
        run_number,
        Path("Run-%d.csv" % run_number),
        tuple(measurements),
        values,
        dict(criteria or CRITERIA),
    )


class CocPreparationTests(unittest.TestCase):
    def test_admin_limit_override_is_export_only(self):
        base = source(1, [MeasurementRecord(1, 2.8, 2.9, 1)])
        self.assertFalse(prepare_coc(base, 1).eligible)
        result = prepare_coc(base, 1, fail_limit_override_db=3.25, admin_authorized=True)
        self.assertTrue(result.eligible)
        self.assertEqual(result.fail_limit_db, 3.25)
        self.assertEqual(result.original_fail_limit_db, 2.5)
        self.assertEqual(result.fail_limit_override_db, 3.25)
        self.assertEqual(base.criteria["fail_above_db"], 2.5)
        self.assertFalse(prepare_coc(base, 1).eligible)

    def test_non_admin_cannot_override_coc_limit(self):
        with self.assertRaises(PermissionError):
            prepare_coc(source(1, []), 1, fail_limit_override_db=3.25)

    def test_admin_limit_must_be_finite_and_positive(self):
        for value in (0, -1, float("nan"), float("inf"), "invalid"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                prepare_coc(source(1, []), 1, fail_limit_override_db=value, admin_authorized=True)

    def test_admin_limit_is_not_constrained_by_replacement_analysis_limits(self):
        base = source(1, [MeasurementRecord(1, .4, .4, 1)])
        for value in (.5, 3.25, 101.0):
            with self.subTest(value=value):
                result = prepare_coc(base, 1, fail_limit_override_db=value, admin_authorized=True)
                self.assertTrue(result.eligible)
                self.assertEqual(result.fail_limit_db, value)
                self.assertEqual(result.optimization_recommendations, ())

    def test_admin_limit_preserves_missing_invalid_and_newest_failure_checks(self):
        base = source(1, [MeasurementRecord(1, .7, .8, 1)])
        newer = source(2, [MeasurementRecord(1, 3.5, .8, 1)])
        result = prepare_coc(newer, 2, source_runs=(base,),
                             fail_limit_override_db=3.25, admin_authorized=True)
        self.assertFalse(result.eligible)
        self.assertEqual(result.missing_channels, (2,))
        self.assertEqual(result.failures[0].source_run_number, 2)
        invalid = prepare_coc(source(1, [MeasurementRecord(1, -.2, .8, 1)]), 1,
                              fail_limit_override_db=3.25, admin_authorized=True)
        self.assertFalse(invalid.eligible)
        self.assertTrue(invalid.invalid_readings)

    def test_channel_49_is_required_and_can_pass_or_block_coc(self):
        readings = [MeasurementRecord(channel, 1.0, 1.1, channel) for channel in range(1, 50)]
        base = source(1, readings, **{"Part number": "OSX-150-1A-049-09-FA-00B-2H"})
        complete = prepare_coc(base, 49)
        self.assertTrue(complete.eligible)
        self.assertEqual(len(complete.channels), 49)
        self.assertEqual(complete.template_capacity, 48)

        missing = prepare_coc(source(1, readings[:-1]), 49)
        self.assertFalse(missing.eligible)
        self.assertEqual(missing.missing_channels, (49,))

        failed = prepare_coc(
            source(1, readings[:-1] + [MeasurementRecord(49, 2.6, 1.1, 49)]),
            49,
        )
        self.assertFalse(failed.eligible)
        self.assertEqual(failed.failures[0].channel, 49)

    def test_three_or_more_compatible_runs_contribute_without_manual_selection(self):
        result = prepare_coc(
            source(1, [MeasurementRecord(1, 1.0, 1.1, 1)]),
            3,
            source_runs=(
                source(2, [MeasurementRecord(2, 1.2, 1.3, 2)]),
                source(3, [MeasurementRecord(3, 1.4, 1.5, 3)]),
            ),
        )

        self.assertTrue(result.eligible)
        self.assertEqual(result.considered_run_numbers, (1, 2, 3))
        self.assertEqual(result.source_run_numbers, (1, 2, 3))
        self.assertEqual(
            [channel.source_run_number for channel in result.channels],
            [1, 2, 3],
        )

    def test_newer_failing_measurement_supersedes_older_passing_measurement(self):
        start = datetime(2026, 10, 23, 12, 0, tzinfo=timezone.utc)
        older = MeasurementRecord(
            1,
            1.0,
            1.1,
            1,
            written_at_utc=start,
            attempt_number=1,
            measurement_id=10,
        )
        newer_failure = MeasurementRecord(
            1,
            2.6,
            1.1,
            1,
            written_at_utc=start + timedelta(minutes=1),
            attempt_number=1,
            measurement_id=11,
        )

        failed = prepare_coc(
            source(1, [older]),
            1,
            source_runs=(source(2, [newer_failure]),),
        )

        self.assertFalse(failed.eligible)
        self.assertEqual(failed.channels[0].source_run_number, 2)
        self.assertEqual(failed.failures[0].source_run_number, 2)

        newest_pass = MeasurementRecord(
            1,
            1.7,
            1.1,
            1,
            written_at_utc=start + timedelta(minutes=2),
            attempt_number=1,
            measurement_id=12,
        )
        recovered = prepare_coc(
            source(1, [older]),
            1,
            source_runs=(
                source(2, [newer_failure]),
                source(3, [newest_pass]),
            ),
        )

        self.assertTrue(recovered.eligible)
        self.assertEqual(recovered.channels[0].source_run_number, 3)

    def test_base_run_only_preserves_logical_order_and_criteria(self):
        result = prepare_coc(
            source(
                1,
                [
                    MeasurementRecord(3, 1.3, 1.4, 3),
                    MeasurementRecord(1, 1.0, 1.1, 1),
                    MeasurementRecord(2, 1.1, 1.2, 2),
                ],
            ),
            3,
        )

        self.assertTrue(result.eligible)
        self.assertEqual([item.record.channel for item in result.channels], [1, 2, 3])
        self.assertEqual(result.supplemental_run_number, None)
        self.assertEqual(result.effective_criteria, CRITERIA)

    def test_run_purpose_does_not_block_eligible_coc_data(self):
        engineering = source(
            1,
            [MeasurementRecord(1, 1.0, 1.1, 1)],
            run_purpose="engineering",
        )
        result = prepare_coc(engineering, 1)
        self.assertTrue(result.eligible)

        for purpose in ("production", "training", "calibration"):
            candidate = source(
                10,
                [MeasurementRecord(1, 1.0, 1.1, 1)],
                run_purpose=purpose,
            )
            self.assertTrue(prepare_coc(candidate, 1).eligible)

        legacy = source(2, [MeasurementRecord(1, 1.0, 1.1, 1)])
        legacy = CocSourceRun(
            legacy.run_number,
            legacy.source_path,
            legacy.measurements,
            dict(legacy.metadata),
            legacy.criteria,
            legacy.source_identifier,
        )
        self.assertTrue(prepare_coc(legacy, 1).eligible)

    def test_mixed_purpose_base_and_supplemental_runs_are_allowed(self):
        base = source(
            1,
            [MeasurementRecord(1, 1.0, 1.1, 1)],
            run_purpose="engineering",
        )
        supplemental = source(
            2,
            [MeasurementRecord(1, 1.0, 1.1, 1)],
            run_purpose="calibration",
        )
        result = prepare_coc(base, 1, supplemental_run=supplemental)
        self.assertTrue(result.eligible)
        self.assertEqual(result.base_run_number, 1)
        self.assertEqual(result.supplemental_run_number, 2)

    def test_unit_18901_style_replacements_create_complete_passing_report(self):
        baseline = [
            MeasurementRecord(channel, 1.0, 1.1, channel)
            for channel in range(1, 45)
        ]
        baseline[8] = MeasurementRecord(9, 2.4535, 2.0716, 9)
        baseline[19] = MeasurementRecord(20, 2.6424, 2.6015, 20)
        supplemental = [
            MeasurementRecord(9, 1.1379, 1.7147, 43),
            MeasurementRecord(20, 0.8637, 1.6157, 41),
        ]

        result = prepare_coc(
            source(1, baseline),
            36,
            supplemental_run=source(2, supplemental),
            completed_replacements=(
                {"current_port": 9, "replacement_port": 43},
                {"current_port": 20, "replacement_port": 41},
            ),
        )

        self.assertTrue(result.eligible)
        self.assertEqual([item.record.channel for item in result.channels], list(range(1, 37)))
        self.assertEqual(
            [
                (item.record.channel, item.source_run_number, item.physical_port)
                for item in result.overridden_channels
            ],
            [(9, 2, 43), (20, 2, 41)],
        )
        self.assertEqual(result.failures, ())
        self.assertEqual(result.optimization_channels, ())

    def test_complete_wavelength_pair_comes_from_supplemental_run(self):
        base = source(1, [MeasurementRecord(1, 2.4, 2.4, 1)])
        supplemental = source(2, [MeasurementRecord(1, 1.0, 1.1, 1)])
        result = prepare_coc(base, 1, supplemental_run=supplemental)
        self.assertEqual(result.measurements[0].loss_1310, 1.0)
        self.assertEqual(result.measurements[0].loss_1550, 1.1)

    def test_supplemental_replaces_only_matching_logical_channels(self):
        result = prepare_coc(
            source(
                1,
                [
                    MeasurementRecord(1, 1.0, 1.1, 1),
                    MeasurementRecord(2, 2.0, 2.1, 2),
                ],
            ),
            2,
            supplemental_run=source(
                2,
                [MeasurementRecord(2, 0.8, 0.9, 2)],
            ),
        )

        self.assertEqual(
            [(item.record.channel, item.source_run_number) for item in result.channels],
            [(1, 1), (2, 2)],
        )
        self.assertEqual([item.record.channel for item in result.overridden_channels], [2])

    def test_missing_negative_nonfinite_and_strict_limit_are_blocked(self):
        result = prepare_coc(
            source(
                1,
                [
                    MeasurementRecord(1, -0.0001, 1.0, 1),
                    MeasurementRecord(2, 2.5, math.inf, 2),
                ],
            ),
            3,
        )
        self.assertFalse(result.eligible)
        self.assertEqual(result.missing_channels, (3,))
        self.assertTrue(any(item.code == "negative_reading" for item in result.invalid_readings))
        self.assertTrue(any(item.code == "non_finite_reading" for item in result.invalid_readings))
        self.assertTrue(any(item.channel == 2 and item.value_db == 2.5 for item in result.failures))

    def test_formal_limit_uses_four_decimal_strict_less_than_comparison(self):
        below = prepare_coc(
            source(1, [MeasurementRecord(1, 2.4999, 2.4999, 1)]),
            1,
        )
        equal = prepare_coc(
            source(1, [MeasurementRecord(1, 2.5, 1.0, 1)]),
            1,
        )
        rounds_to_equal = prepare_coc(
            source(1, [MeasurementRecord(1, 2.49996, 1.0, 1)]),
            1,
        )
        above = prepare_coc(
            source(1, [MeasurementRecord(1, 2.5001, 1.0, 1)]),
            1,
        )

        self.assertTrue(below.eligible)
        self.assertFalse(equal.eligible)
        self.assertFalse(rounds_to_equal.eligible)
        self.assertFalse(above.eligible)

    def test_same_physical_port_retest_is_valid(self):
        result = prepare_coc(
            source(1, [MeasurementRecord(1, 1.2, 1.3, 1)]),
            1,
            supplemental_run=source(2, [MeasurementRecord(1, 1.0, 1.1, 1)]),
        )

        self.assertTrue(result.eligible)
        self.assertEqual(result.channels[0].source_run_number, 2)

    def test_different_reference_snapshots_are_allowed(self):
        result = prepare_coc(
            source(
                1,
                [MeasurementRecord(1, 1.2, 1.3, 1, {"snapshot_id": "base"})],
            ),
            1,
            supplemental_run=source(
                2,
                [MeasurementRecord(1, 1.0, 1.1, 1, {"snapshot_id": "retest"})],
            ),
        )

        self.assertTrue(result.eligible)
        self.assertEqual(
            result.channels[0].record.reference_snapshot["snapshot_id"],
            "retest",
        )

    def test_unrecorded_physical_port_change_is_blocked(self):
        result = prepare_coc(
            source(1, [MeasurementRecord(1, 1.0, 1.1, 1)]),
            1,
            supplemental_run=source(2, [MeasurementRecord(1, 0.9, 1.0, 43)]),
        )
        self.assertFalse(result.eligible)
        self.assertTrue(
            any(item.code == "unrecorded_physical_port_change" for item in result.validation_issues)
        )

    def test_incompatible_switch_serial_is_blocked(self):
        result = prepare_coc(
            source(1, [MeasurementRecord(1, 1.0, 1.1, 1)]),
            1,
            supplemental_run=source(
                2,
                [MeasurementRecord(1, 0.9, 1.0, 1)],
                **{"Switch serial": "different"},
            ),
        )
        self.assertFalse(result.eligible)
        self.assertTrue(
            any(item.code == "incompatible_switch_serial" for item in result.validation_issues)
        )

    def test_incompatible_unit_part_and_band_are_reported(self):
        supplemental = source(
            2,
            [MeasurementRecord(1, 0.9, 1.0, 1)],
            criteria={**CRITERIA, "fail_above_db": 2.4},
            **{
                "Main board serial": "different-unit",
                "Part number": "different-part",
                "Operating band": "C band",
            },
        )
        result = prepare_coc(
            source(1, [MeasurementRecord(1, 1.0, 1.1, 1)]),
            1,
            supplemental_run=supplemental,
        )
        codes = {item.code for item in result.validation_issues}

        self.assertFalse(result.eligible)
        self.assertIn("incompatible_main_board_serial", codes)
        self.assertIn("incompatible_part_number", codes)
        self.assertIn("incompatible_operating_band", codes)
        self.assertNotIn("incompatible_criteria", codes)

    def test_changed_limits_keep_full_coverage_and_use_report_context_criteria(self):
        full = source(4, [MeasurementRecord(1, .7, .8, 1), MeasurementRecord(2, 2.7, 2.8, 2)])
        current = source(9, [MeasurementRecord(1, .6, .7, 1)], criteria={
            **CRITERIA, "fail_above_db": 3.0, "warning_above_db": 2.5,
            "too_good_below_db": .2, "revision": "2",
        })
        result = prepare_coc(current, 2, source_runs=(full,))
        self.assertTrue(result.eligible)
        self.assertEqual(result.missing_channels, ())
        self.assertEqual(result.excluded_runs, ())
        self.assertEqual(result.fail_limit_db, 3.0)
        self.assertEqual(result.source_run_numbers, (4, 9))

    def test_changed_limits_never_hide_a_newer_failing_measurement(self):
        older = source(1, [MeasurementRecord(1, .7, .8, 1)])
        current = source(2, [MeasurementRecord(1, 3.1, .8, 1)], criteria={
            **CRITERIA, "fail_above_db": 3.0, "warning_above_db": 2.5,
        })
        result = prepare_coc(current, 1, source_runs=(older,))
        self.assertFalse(result.eligible)
        self.assertEqual(result.missing_channels, ())
        self.assertEqual(result.failures[0].source_run_number, 2)
        # A newer retest with different numeric limits must not be excluded
        # even when an older report context is used by the status workflow.
        older_context = prepare_coc(older, 1, source_runs=(current,))
        self.assertFalse(older_context.eligible)
        self.assertEqual(older_context.failures[0].source_run_number, 2)

    def test_osx100_model_is_supported_with_its_own_fail_limit(self):
        result = prepare_coc(
            source(
                1,
                [MeasurementRecord(1, 1.0, 1.1, 1)],
                criteria={**CRITERIA, "model": "OSX-100"},
            ),
            1,
        )

        self.assertTrue(result.eligible)
        self.assertEqual(result.failures, ())

    def test_unknown_model_is_blocked(self):
        result = prepare_coc(
            source(
                1,
                [MeasurementRecord(1, 1.0, 1.1, 1)],
                criteria={**CRITERIA, "model": "OSX-200"},
            ),
            1,
        )

        self.assertFalse(result.eligible)
        self.assertTrue(
            any(item.code == "unsupported_coc_model" for item in result.validation_issues)
        )

    def test_osx100_mm_uses_850_1300_values_and_limit(self):
        criteria = {
            "model": "OSX-100",
            "profile_name": "OSX-100 MM standard",
            "revision": "1",
            "too_good_below_db": 0.2,
            "warning_enabled": False,
            "warning_above_db": None,
            "fail_above_db": 0.8,
        }
        result = prepare_coc(
            source(
                1,
                [
                    MeasurementRecord.from_wavelengths(
                        1,
                        {850: 0.6, 1300: 0.7},
                        physical_port=1,
                        wavelength_mode="MM",
                        source_wavelengths_nm=(850, 1300),
                    )
                ],
                criteria=criteria,
                **{"Wavelength mode": "MM"},
            ),
            1,
        )

        self.assertTrue(result.eligible)
        self.assertEqual(result.measurements[0].ordered_losses, (0.6, 0.7))
        self.assertEqual(result.measurements[0].opm_wavelengths_nm, (850, 1300))

    def test_osx150_mm_remains_unsupported(self):
        result = prepare_coc(
            source(
                1,
                [
                    MeasurementRecord.from_wavelengths(
                        1,
                        {850: 0.6, 1300: 0.7},
                        physical_port=1,
                        wavelength_mode="MM",
                    )
                ],
                **{"Wavelength mode": "MM"},
            ),
            1,
        )

        self.assertFalse(result.eligible)
        self.assertTrue(
            any(item.code == "unsupported_wavelength_mode" for item in result.validation_issues)
        )

    def test_optimization_recommendation_excludes_active_ports(self):
        result = prepare_coc(
            source(
                1,
                [
                    MeasurementRecord(1, 2.3, 2.2, 1),
                    MeasurementRecord(2, 1.0, 1.0, 2),
                    MeasurementRecord(3, 0.8, 0.9, 3),
                ],
            ),
            2,
        )
        self.assertTrue(result.eligible)
        self.assertEqual(result.optimization_channels, (1,))
        self.assertEqual(len(result.optimization_recommendations), 1)
        self.assertEqual(
            result.optimization_recommendations[0]["candidate_physical_port"],
            3,
        )

    def test_optimization_band_without_viable_candidate_has_no_recommendation(self):
        result = prepare_coc(
            source(1, [MeasurementRecord(1, 2.3, 2.2, 1)]),
            1,
        )

        self.assertTrue(result.eligible)
        self.assertEqual(result.optimization_channels, (1,))
        self.assertEqual(result.optimization_recommendations, ())

    def test_formal_failures_can_have_measured_recovery_recommendations(self):
        result = prepare_coc(
            source(
                1,
                [
                    MeasurementRecord(1, 2.7, 2.6, 1),
                    MeasurementRecord(2, 1.0, 1.1, 2),
                    MeasurementRecord(3, 0.9, 1.0, 3),
                ],
            ),
            2,
        )

        self.assertFalse(result.eligible)
        self.assertEqual({failure.channel for failure in result.failures}, {1})
        self.assertEqual(
            {item["logical_channel"] for item in result.optimization_recommendations},
            {1},
        )
        self.assertEqual(
            result.optimization_recommendations[0]["candidate_physical_port"],
            3,
        )

    def test_recovery_recommendations_use_saved_minimum_improvement(self):
        criteria = dict(CRITERIA)
        criteria["minimum_replacement_improvement_db"] = 0.7
        result = prepare_coc(
            source(
                1,
                [
                    MeasurementRecord(1, 2.7, 2.6, 1),
                    MeasurementRecord(2, 2.1, 2.0, 2),
                ],
                criteria=criteria,
            ),
            1,
        )

        self.assertFalse(result.eligible)
        self.assertEqual(result.optimization_recommendations, ())

    def test_channels_above_front_panel_count_are_excluded(self):
        result = prepare_coc(
            source(
                1,
                [
                    MeasurementRecord(1, 1.0, 1.1, 1),
                    MeasurementRecord(2, 1.1, 1.2, 2),
                    MeasurementRecord(3, 0.5, 0.6, 3),
                ],
            ),
            2,
        )

        self.assertEqual([item.record.channel for item in result.channels], [1, 2])

    def test_source_measurements_are_not_mutated(self):
        records = [MeasurementRecord(1, 1.0, 1.1, 1)]
        base = source(1, records)
        before = base.measurements
        prepare_coc(base, 1)
        self.assertEqual(base.measurements, before)

    def test_part_number_count_is_inferred_only_from_known_shape(self):
        self.assertEqual(
            infer_front_panel_channel_count("OSX-150-1A-036-09-FA-00B-2FD"),
            36,
        )
        self.assertIsNone(infer_front_panel_channel_count("OSX-150-UNKNOWN-36"))


if __name__ == "__main__":
    unittest.main()
