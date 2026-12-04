-- Optional latest successful fw observation, attached to the physical switch.
-- Existing switch rows remain NULL; no historical observations are fabricated.
SET XACT_ABORT ON;

ALTER TABLE dbo.SWITCHES ADD cli_firmware_json NVARCHAR(MAX) NULL;
GO
ALTER TABLE dbo.SWITCHES ADD CONSTRAINT CK_SWITCHES_CliFirmwareJson
    CHECK (cli_firmware_json IS NULL OR ISJSON(cli_firmware_json) = 1);
