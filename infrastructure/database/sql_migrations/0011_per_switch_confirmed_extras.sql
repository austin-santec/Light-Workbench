-- Multi-switch replacements and spares (Stage 3b, user decisions D17-D19): an
-- extra port measured on a multi-switch run belongs to the channel-serving
-- switch that produced it, in that switch's local port numbers. Expose such
-- rows under the switch's assignment so replacement and spare validation sees
-- them; rows without a run switch keep the 0006 definition. View change only.
CREATE OR ALTER VIEW dbo.vw_ConfirmedExtraPorts
AS
    WITH RankedExtras AS (
        SELECT
            COALESCE(run_switch.assignment_id, run.assignment_id) AS assignment_id,
            measurement.run_id,
            measurement.measurement_id,
            measurement.measurement_uuid,
            measurement.physical_port,
            measurement.attempt_number,
            measurement.wavelength_1_nm,
            measurement.wavelength_1_il_db,
            measurement.wavelength_2_nm,
            measurement.wavelength_2_il_db,
            measurement.reference_snapshot_json,
            measurement.written_at_utc,
            measurement.written_by,
            run.analysis_status,
            run.front_panel_channel_count,
            ROW_NUMBER() OVER (
                PARTITION BY
                    COALESCE(run_switch.assignment_id, run.assignment_id),
                    measurement.physical_port
                ORDER BY
                    measurement.written_at_utc DESC,
                    measurement.attempt_number DESC,
                    measurement.measurement_id DESC
            ) AS current_rank
        FROM dbo.IL_MEASUREMENTS AS measurement
        INNER JOIN dbo.IL_RUNS AS run
            ON run.run_id = measurement.run_id
        LEFT JOIN dbo.IL_RUN_SWITCHES AS run_switch
            ON run_switch.run_switch_id = measurement.run_switch_id
        WHERE
            measurement.measurement_role = 'extra_candidate'
            AND run.analysis_status NOT IN ('excluded', 'superseded')
            AND run.front_panel_channel_count IS NOT NULL
            AND (
                (
                    measurement.run_switch_id IS NULL
                    AND measurement.physical_port > run.front_panel_channel_count
                )
                OR (
                    measurement.run_switch_id IS NOT NULL
                    AND measurement.local_port
                        > run_switch.channel_end - run_switch.channel_start + 1
                )
            )
    )
    SELECT
        assignment_id,
        run_id,
        measurement_id,
        measurement_uuid,
        physical_port,
        attempt_number,
        wavelength_1_nm,
        wavelength_1_il_db,
        wavelength_2_nm,
        wavelength_2_il_db,
        reference_snapshot_json,
        written_at_utc,
        written_by,
        analysis_status,
        front_panel_channel_count
    FROM RankedExtras
    WHERE current_rank = 1;
GO
