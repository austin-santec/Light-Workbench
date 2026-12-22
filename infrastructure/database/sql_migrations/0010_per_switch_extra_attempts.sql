-- Multi-switch extra-port candidates (Stage 3, proposal section 7.5): an extra
-- reading on a multi-switch run stores physical_port = local_port = the probed
-- local port and names its switch in run_switch_id, so two switches may each
-- have local port 37. Attempt uniqueness for those rows is per switch; rows
-- without a switch keep the 0006 rule. Index changes only: no data is altered.
SET XACT_ABORT ON;

DROP INDEX UX_IL_MEASUREMENTS_extra_attempt ON dbo.IL_MEASUREMENTS;
GO
CREATE UNIQUE INDEX UX_IL_MEASUREMENTS_extra_attempt
    ON dbo.IL_MEASUREMENTS(run_id, physical_port, attempt_number)
    WHERE measurement_role = 'extra_candidate' AND run_switch_id IS NULL;
GO
CREATE UNIQUE INDEX UX_IL_MEASUREMENTS_switch_extra_attempt
    ON dbo.IL_MEASUREMENTS(run_id, run_switch_id, local_port, attempt_number)
    WHERE measurement_role = 'extra_candidate' AND run_switch_id IS NOT NULL;
GO
ALTER TABLE dbo.IL_MEASUREMENTS ADD CONSTRAINT CK_IL_MEASUREMENTS_switch_extra_port
    CHECK (
        run_switch_id IS NULL
        OR measurement_role <> 'extra_candidate'
        OR (local_port IS NOT NULL AND physical_port = local_port)
    );
