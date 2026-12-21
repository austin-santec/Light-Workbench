"""Build identity and file integrity records for the standalone Windows updater."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config.app_info import APP_NAME, APP_VERSION


BUILD_METADATA = "release-build.json"


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _payload_files(distribution: Path) -> dict[str, Path]:
    """Inventory files without traversing symbolic links or Windows junctions."""
    files = {}
    for directory, folders, names in os.walk(distribution, followlinks=False):
        for name in folders + names:
            path = Path(directory) / name
            attributes = getattr(path.lstat(), "st_file_attributes", 0)
            if path.is_symlink() or attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError("Release payload must not contain links or junctions")
            if name in names and path != distribution / BUILD_METADATA:
                files[path.relative_to(distribution).as_posix()] = path
    return dict(sorted(files.items()))


def write_build_metadata(distribution: Path) -> dict:
    """Bind an identity to this distribution, including all its payload files."""
    if not (distribution / "LightWorkbench.exe").is_file():
        raise ValueError("Distribution has no LightWorkbench.exe")
    files = [
        {
            "path": relative,
            "size_bytes": path.stat().st_size,
            "sha256": sha256(path),
        }
        for relative, path in _payload_files(distribution).items()
    ]
    try:
        revision = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=Path(__file__).resolve().parents[1],
            encoding="utf-8",
            stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        revision = "unknown"
    migration_ids = [
        int(path.name.split("_", 1)[0])
        for path in (distribution / "_internal/infrastructure/database/sql_migrations").glob("*.sql")
    ]
    if not migration_ids:
        raise ValueError("Distribution has no packaged SQL migrations")
    record = {
        "schema_version": 1,
        "application": APP_NAME,
        "version": APP_VERSION,
        "build_id": uuid.uuid4().hex,
        "built_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_revision": revision,
        "required_schema_version": max(migration_ids),
        "files": files,
    }
    (distribution / BUILD_METADATA).write_text(
        json.dumps(record, indent=2) + "\n", encoding="utf-8"
    )
    return record


def verify_build_metadata(distribution: Path) -> dict:
    """Reject stale identity records or payloads modified since the build."""
    record = json.loads((distribution / BUILD_METADATA).read_text(encoding="utf-8"))
    if record["schema_version"] != 1 or record["application"] != APP_NAME:
        raise ValueError("Unsupported build metadata")
    if record["version"] != APP_VERSION:
        raise ValueError("Source version differs from built version; rebuild first")
    expected = {}
    for item in record["files"]:
        relative = item["path"]
        path = distribution / relative
        if (
            not path.resolve().is_relative_to(distribution.resolve())
            or relative in expected or path.is_symlink()
        ):
            raise ValueError("Invalid or duplicate build manifest path")
        expected[relative] = item
    actual = _payload_files(distribution)
    if actual.keys() != expected.keys():
        raise ValueError("Built file set changed; rebuild before packaging")
    for relative, path in actual.items():
        item = expected[relative]
        if path.stat().st_size != item["size_bytes"] or sha256(path) != item["sha256"]:
            raise ValueError(f"Built file changed: {relative}; rebuild before packaging")
    return record


def write_release_metadata(
    distribution: Path, archive: Path, output: Path, database_notice: str = ""
) -> dict:
    """Describe an already verified archive for publication under the fixed name."""
    build = verify_build_metadata(distribution)
    record = {
        key: build[key] for key in (
            "schema_version", "application", "version", "build_id", "required_schema_version"
        )
    }
    record.update(
        released_at_utc=datetime.now(timezone.utc).isoformat(),
        archive_name="LightWorkbench.zip",
        archive_size_bytes=archive.stat().st_size,
        archive_sha256=sha256(archive),
        database_notice=database_notice,
    )
    output.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return record


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("build", "verify", "release"))
    parser.add_argument("--distribution", required=True, type=Path)
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--database-notice", default="")
    args = parser.parse_args()
    if args.mode == "build":
        record = write_build_metadata(args.distribution)
    elif args.mode == "verify":
        record = verify_build_metadata(args.distribution)
    else:
        if args.archive is None or args.output is None:
            parser.error("release requires --archive and --output")
        record = write_release_metadata(
            args.distribution, args.archive, args.output, args.database_notice
        )
    print(f"Release identity verified: {record['version']} / {record['build_id']}")


if __name__ == "__main__":
    main()
