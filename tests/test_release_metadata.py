import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from config.app_info import APP_VERSION
from tools.release_metadata import (
    BUILD_METADATA,
    sha256,
    verify_build_metadata,
    write_build_metadata,
    write_release_metadata,
)


class ReleaseMetadataTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.distribution = self.root / "LightWorkbench"
        migrations = self.distribution / "_internal/infrastructure/database/sql_migrations"
        migrations.mkdir(parents=True)
        (migrations / "0008_firmware.sql").write_text("SELECT 1;", encoding="utf-8")
        (self.distribution / "LightWorkbench.exe").write_bytes(b"synthetic executable")

    def test_build_manifest_records_exact_files_hashes_and_schema(self):
        build = write_build_metadata(self.distribution)
        self.assertEqual(build["version"], APP_VERSION)
        self.assertEqual(build["required_schema_version"], 8)
        self.assertEqual(len(build["files"]), 2)
        self.assertEqual(verify_build_metadata(self.distribution), build)

    def test_rebuilding_same_version_has_unique_identity(self):
        first = write_build_metadata(self.distribution)
        second = write_build_metadata(self.distribution)
        self.assertNotEqual(first["build_id"], second["build_id"])
        self.assertEqual(len(second["files"]), 2)

    def test_modified_payload_cannot_be_packaged_with_old_build_identity(self):
        write_build_metadata(self.distribution)
        (self.distribution / "LightWorkbench.exe").write_bytes(b"different payload")
        with self.assertRaisesRegex(ValueError, "Built file changed"):
            verify_build_metadata(self.distribution)

    def test_added_and_removed_files_fail_verification(self):
        write_build_metadata(self.distribution)
        extra = self.distribution / "extra.dll"
        extra.write_bytes(b"unexpected")
        with self.assertRaisesRegex(ValueError, "file set changed"):
            verify_build_metadata(self.distribution)
        extra.unlink()
        (self.distribution / "LightWorkbench.exe").unlink()
        with self.assertRaisesRegex(ValueError, "file set changed"):
            verify_build_metadata(self.distribution)

    def test_manifest_outside_paths_and_duplicates_are_rejected(self):
        build = write_build_metadata(self.distribution)
        manifest = self.distribution / BUILD_METADATA
        original = json.loads(manifest.read_text(encoding="utf-8"))
        for files in [build["files"] * 2, [dict(build["files"][0], path="../outside")]]:
            with self.subTest(files=files):
                changed = dict(original, files=files)
                manifest.write_text(json.dumps(changed), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "Invalid or duplicate"):
                    verify_build_metadata(self.distribution)

    def test_source_version_cannot_relabel_existing_distribution(self):
        build = write_build_metadata(self.distribution)
        build["version"] = "0.0.1"
        (self.distribution / BUILD_METADATA).write_text(json.dumps(build), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "rebuild first"):
            verify_build_metadata(self.distribution)

    def test_release_metadata_describes_actual_archive_and_build(self):
        build = write_build_metadata(self.distribution)
        archive = self.root / "versioned-release.zip"
        with zipfile.ZipFile(archive, "w") as output:
            for path in self.distribution.rglob("*"):
                if path.is_file():
                    output.write(path, "LightWorkbench/" + path.relative_to(self.distribution).as_posix())
        release = write_release_metadata(
            self.distribution, archive, self.root / "LightWorkbench-release.json",
            "Administrator must apply the required schema separately.",
        )
        self.assertEqual(release["build_id"], build["build_id"])
        self.assertEqual(release["archive_name"], "LightWorkbench.zip")
        self.assertEqual(release["archive_sha256"], sha256(archive))
        self.assertEqual(release["archive_size_bytes"], archive.stat().st_size)
        self.assertIn("separately", release["database_notice"])

    def test_build_requires_executable_and_migrations(self):
        (self.distribution / "LightWorkbench.exe").unlink()
        with self.assertRaisesRegex(ValueError, "LightWorkbench.exe"):
            write_build_metadata(self.distribution)
        (self.distribution / "LightWorkbench.exe").write_bytes(b"fake")
        for path in self.distribution.rglob("*.sql"):
            path.unlink()
        with self.assertRaisesRegex(ValueError, "SQL migrations"):
            write_build_metadata(self.distribution)


if __name__ == "__main__":
    unittest.main()
