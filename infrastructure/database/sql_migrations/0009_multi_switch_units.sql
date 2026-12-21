-- Units containing several internal switches (multi-board OSX-150).
--
-- Design:
-- * One UNIT_SWITCH_ASSIGNMENTS row per installed physical switch.
-- * The run anchor is the unit's single "primary" assignment: either the
--   existing 'single' switch, or the 'main_selector' switch at CLI board b0
--   that every optical path passes through. IL_RUNS.assignment_id keeps
--   pointing at the primary, so run numbering, channel maps and assignment
--   scoped history are unchanged.
-- * 'channel_serving' assignments add per-switch ranges and boards.
--   IL_RUN_SWITCHES snapshots what was installed for a run, and measurements
--   name the switch that produced them.
-- Existing rows are backfilled as 'single'; no history is rewritten.
-- CHECK constraints pass on UNKNOWN, so every comparison below on a nullable
-- column is paired with an explicit IS NOT NULL.
SET XACT_ABORT ON;

-- Internal switches have no SCPI identity: model and SCPI count may be unknown.
ALTER TABLE dbo.SWITCHES ALTER COLUMN switch_model NVARCHAR(30) NULL;
ALTER TABLE dbo.SWITCHES
    DROP CONSTRAINT CK_SWITCHES_last_reported_scpi_channel_count;
GO
ALTER TABLE dbo.SWITCHES ALTER COLUMN last_reported_scpi_channel_count INT NULL;
GO
ALTER TABLE dbo.SWITCHES ADD CONSTRAINT
    CK_SWITCHES_last_reported_scpi_channel_count CHECK (
        last_reported_scpi_channel_count IS NULL
        OR last_reported_scpi_channel_count > 0
    );
GO

ALTER TABLE dbo.UNIT_SWITCH_ASSIGNMENTS ADD
    switch_role VARCHAR(20) NOT NULL
        CONSTRAINT DF_UNIT_SWITCH_ASSIGNMENTS_switch_role DEFAULT 'single',
    channel_start INT NULL,
    channel_end INT NULL,
    selector_output INT NULL,
    extra_port_count INT NULL,
    cli_board_number INT NULL,
    board_serial NVARCHAR(100) NULL,
    board_type NVARCHAR(30) NULL,
    board_firmware_json NVARCHAR(MAX) NULL,
    correction_history_json NVARCHAR(MAX) NULL;
GO

ALTER TABLE dbo.UNIT_SWITCH_ASSIGNMENTS ADD
    CONSTRAINT CK_UNIT_SWITCH_ASSIGNMENTS_switch_role CHECK (
        switch_role IN ('single', 'main_selector', 'channel_serving')
    ),
    CONSTRAINT CK_UNIT_SWITCH_ASSIGNMENTS_role_fields CHECK (
        (
            switch_role = 'single'
            AND channel_start IS NULL AND channel_end IS NULL
            AND selector_output IS NULL AND extra_port_count IS NULL
            AND cli_board_number IS NULL
        )
        OR (
            switch_role = 'main_selector'
            AND cli_board_number IS NOT NULL AND cli_board_number = 0
            AND channel_start IS NULL AND channel_end IS NULL
            AND selector_output IS NULL AND extra_port_count IS NULL
        )
        OR (
            switch_role = 'channel_serving'
            AND cli_board_number IS NOT NULL AND cli_board_number > 0
            AND channel_start IS NOT NULL AND channel_start > 0
            AND channel_end IS NOT NULL AND channel_end >= channel_start
            AND selector_output IS NOT NULL AND selector_output > 0
            AND (extra_port_count IS NULL OR extra_port_count >= 0)
        )
    ),
    CONSTRAINT CK_UNIT_SWITCH_ASSIGNMENTS_board_firmware_json CHECK (
        board_firmware_json IS NULL OR ISJSON(board_firmware_json) = 1
    ),
    CONSTRAINT CK_UNIT_SWITCH_ASSIGNMENTS_correction_history_json CHECK (
        correction_history_json IS NULL OR ISJSON(correction_history_json) = 1
    );
GO

-- One active run anchor per unit replaces the former one-active-assignment
-- rule. Channel-serving switches are unique per active board and selector
-- output. The one-active-assignment-per-switch index is unchanged.
DROP INDEX UX_UNIT_SWITCH_ASSIGNMENTS_active_unit ON dbo.UNIT_SWITCH_ASSIGNMENTS;
CREATE UNIQUE INDEX UX_UNIT_SWITCH_ASSIGNMENTS_active_primary
    ON dbo.UNIT_SWITCH_ASSIGNMENTS(unit_id)
    WHERE removed_at_utc IS NULL AND switch_role IN ('single', 'main_selector');
CREATE UNIQUE INDEX UX_UNIT_SWITCH_ASSIGNMENTS_active_board
    ON dbo.UNIT_SWITCH_ASSIGNMENTS(unit_id, cli_board_number)
    WHERE removed_at_utc IS NULL AND cli_board_number IS NOT NULL;
CREATE UNIQUE INDEX UX_UNIT_SWITCH_ASSIGNMENTS_active_selector_output
    ON dbo.UNIT_SWITCH_ASSIGNMENTS(unit_id, selector_output)
    WHERE removed_at_utc IS NULL AND selector_output IS NOT NULL;
GO

CREATE TABLE dbo.IL_RUN_SWITCHES (
    run_switch_id BIGINT IDENTITY(1,1) NOT NULL,
    run_id BIGINT NOT NULL,
    assignment_id BIGINT NOT NULL,
    switch_role VARCHAR(20) NOT NULL,
    switch_serial NVARCHAR(100) NOT NULL,
    cli_board_number INT NOT NULL,
    board_serial NVARCHAR(100) NULL,
    board_type NVARCHAR(30) NULL,
    selector_output INT NULL,
    channel_start INT NULL,
    channel_end INT NULL,
    extra_port_count INT NULL,
    run_band VARCHAR(20) NULL,
    band_evidence_json NVARCHAR(MAX) NULL,
    firmware_json NVARCHAR(MAX) NULL,
    created_at_utc DATETIME2(3) NOT NULL
        CONSTRAINT DF_IL_RUN_SWITCHES_created_at_utc DEFAULT SYSUTCDATETIME(),
    CONSTRAINT PK_IL_RUN_SWITCHES PRIMARY KEY (run_switch_id),
    CONSTRAINT FK_IL_RUN_SWITCHES_run
        FOREIGN KEY (run_id) REFERENCES dbo.IL_RUNS(run_id),
    CONSTRAINT FK_IL_RUN_SWITCHES_assignment
        FOREIGN KEY (assignment_id)
        REFERENCES dbo.UNIT_SWITCH_ASSIGNMENTS(assignment_id),
    CONSTRAINT UQ_IL_RUN_SWITCHES_run_assignment UNIQUE (run_id, assignment_id),
    CONSTRAINT UQ_IL_RUN_SWITCHES_run_board UNIQUE (run_id, cli_board_number),
    CONSTRAINT CK_IL_RUN_SWITCHES_role_fields CHECK (
        (
            switch_role = 'main_selector'
            AND cli_board_number IS NOT NULL AND cli_board_number = 0
            AND channel_start IS NULL AND channel_end IS NULL
            AND selector_output IS NULL AND run_band IS NULL
        )
        OR (
            switch_role = 'channel_serving'
            AND cli_board_number IS NOT NULL AND cli_board_number > 0
            AND channel_start IS NOT NULL AND channel_start > 0
            AND channel_end IS NOT NULL AND channel_end >= channel_start
            AND selector_output IS NOT NULL AND selector_output > 0
            AND (extra_port_count IS NULL OR extra_port_count >= 0)
        )
    ),
    CONSTRAINT CK_IL_RUN_SWITCHES_run_band CHECK (
        run_band IS NULL OR run_band IN ('O band', 'C band')
    ),
    CONSTRAINT CK_IL_RUN_SWITCHES_band_evidence_json CHECK (
        band_evidence_json IS NULL OR ISJSON(band_evidence_json) = 1
    ),
    CONSTRAINT CK_IL_RUN_SWITCHES_firmware_json CHECK (
        firmware_json IS NULL OR ISJSON(firmware_json) = 1
    )
);
CREATE INDEX IX_IL_RUN_SWITCHES_assignment
    ON dbo.IL_RUN_SWITCHES(assignment_id, run_id);
GO

ALTER TABLE dbo.IL_MEASUREMENTS ADD
    run_switch_id BIGINT NULL,
    local_port INT NULL;
GO
ALTER TABLE dbo.IL_MEASUREMENTS ADD
    CONSTRAINT FK_IL_MEASUREMENTS_run_switch
        FOREIGN KEY (run_switch_id) REFERENCES dbo.IL_RUN_SWITCHES(run_switch_id),
    CONSTRAINT CK_IL_MEASUREMENTS_local_port CHECK (
        (run_switch_id IS NULL AND local_port IS NULL)
        OR (run_switch_id IS NOT NULL AND local_port IS NOT NULL AND local_port > 0)
    );
CREATE INDEX IX_IL_MEASUREMENTS_run_switch
    ON dbo.IL_MEASUREMENTS(run_switch_id)
    WHERE run_switch_id IS NOT NULL;
GO

-- Expose the producing switch. Customer channels stay keyed by logical
-- channel; extra candidates are additionally keyed by their run switch, so
-- equal port numbers on different internal switches never supersede each other.
-- CREATE OR ALTER keeps the existing grants.
CREATE OR ALTER VIEW dbo.vw_CurrentILMeasurements
AS
    WITH RankedMeasurements AS (
        SELECT
            measurement_id,
            measurement_uuid,
            run_id,
            logical_channel,
            physical_port,
            measurement_role,
            attempt_number,
            wavelength_1_nm,
            wavelength_1_il_db,
            wavelength_2_nm,
            wavelength_2_il_db,
            reference_snapshot_json,
            written_at_utc,
            written_by,
            run_switch_id,
            local_port,
            ROW_NUMBER() OVER (
                PARTITION BY
                    run_id,
                    measurement_role,
                    CASE
                        WHEN measurement_role = 'logical_channel' THEN 0
                        ELSE COALESCE(run_switch_id, 0)
                    END,
                    CASE
                        WHEN measurement_role = 'logical_channel'
                            THEN logical_channel
                        ELSE COALESCE(local_port, physical_port)
                    END
                ORDER BY attempt_number DESC, measurement_id DESC
            ) AS current_rank
        FROM dbo.IL_MEASUREMENTS
    )
    SELECT
        measurement_id,
        measurement_uuid,
        run_id,
        logical_channel,
        physical_port,
        measurement_role,
        attempt_number,
        wavelength_1_nm,
        wavelength_1_il_db,
        wavelength_2_nm,
        wavelength_2_il_db,
        reference_snapshot_json,
        written_at_utc,
        written_by,
        run_switch_id,
        local_port
    FROM RankedMeasurements
    WHERE current_rank = 1;
GO

-- Operator attestation that hardware recorded under an assembly-level
-- placeholder assignment matches one switch of the new per-switch setup for
-- the stated customer channels. It never rewrites the original runs.
CREATE TABLE dbo.ASSIGNMENT_ATTESTATIONS (
    attestation_id BIGINT IDENTITY(1,1) NOT NULL,
    placeholder_assignment_id BIGINT NOT NULL,
    attested_assignment_id BIGINT NOT NULL,
    channel_start INT NOT NULL,
    channel_end INT NOT NULL,
    attested_by NVARCHAR(100) NOT NULL,
    attested_at_utc DATETIME2(3) NOT NULL,
    reason NVARCHAR(1000) NOT NULL,
    CONSTRAINT PK_ASSIGNMENT_ATTESTATIONS PRIMARY KEY (attestation_id),
    CONSTRAINT FK_ASSIGNMENT_ATTESTATIONS_placeholder
        FOREIGN KEY (placeholder_assignment_id)
        REFERENCES dbo.UNIT_SWITCH_ASSIGNMENTS(assignment_id),
    CONSTRAINT FK_ASSIGNMENT_ATTESTATIONS_attested
        FOREIGN KEY (attested_assignment_id)
        REFERENCES dbo.UNIT_SWITCH_ASSIGNMENTS(assignment_id),
    CONSTRAINT UQ_ASSIGNMENT_ATTESTATIONS_pair
        UNIQUE (placeholder_assignment_id, attested_assignment_id),
    CONSTRAINT CK_ASSIGNMENT_ATTESTATIONS_range CHECK (
        channel_start > 0 AND channel_end >= channel_start
    ),
    CONSTRAINT CK_ASSIGNMENT_ATTESTATIONS_distinct CHECK (
        placeholder_assignment_id <> attested_assignment_id
    ),
    CONSTRAINT CK_ASSIGNMENT_ATTESTATIONS_text CHECK (
        NULLIF(LTRIM(RTRIM(attested_by)), N'') IS NOT NULL
        AND NULLIF(LTRIM(RTRIM(reason)), N'') IS NOT NULL
    )
);
GO

GRANT SELECT, INSERT ON dbo.IL_RUN_SWITCHES TO lwb_app_writer;
GRANT SELECT, INSERT ON dbo.ASSIGNMENT_ATTESTATIONS TO lwb_app_writer;
