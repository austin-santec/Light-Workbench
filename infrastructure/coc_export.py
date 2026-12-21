"""File-backed COC template lookup and XLSX export implementation."""

import os
import posixpath
import re
import shutil
import tempfile
import json
import math
from copy import copy, deepcopy
from datetime import date, datetime
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZIP_DEFLATED, ZipFile

from config.app_config import (
    COC_TEMPLATE_45_FILENAME,
    COC_TEMPLATE_48_FILENAME,
    COC_TEMPLATE_FILENAME,
    COC_TEMPLATE_PROFILE_FILENAMES,
    COC_SINGLE_WAVELENGTH_FILENAMES,
    DEFAULT_PART_LOOKUP_PARENT,
    DEFAULT_PART_LOOKUP_ROOT,
)
from domain.limit_profiles import normalize_switch_model, normalize_wavelength_mode
from domain.coc_report import report_wavelengths, report_scope_label

_INVALID_FILENAME_CHARACTERS = re.compile(r'[<>:"/\\|?*]')


@dataclass(frozen=True)
class CocTemplateProfile:
    """Validated identity of one COC workbook template."""

    model: str
    wavelength_mode: str
    wavelengths_nm: tuple[int, ...]
    capacity: int


_TEMPLATE_HEADER_PROFILES = {
    # Blank headers are accepted for compatibility with caller-supplied
    # legacy templates. Bundled templates always carry an identifying header.
    ("", "", "", ""): ("OSX-150", "SM"),
    ("< 0.8 db", "1310 nm", "1550 nm", "> 60 db"): ("OSX-100", "SM"),
    ("< 0.8 db", "850 nm", "1300 nm", "> 40 db"): ("OSX-100", "MM"),
    ("< 2.5 db", "1310 nm", "1550 nm", "> 50 db"): ("OSX-150", "SM"),
}


def _normalized_cell_text(value) -> str:
    """Normalize stable workbook labels for profile inspection."""
    return " ".join(str(value or "").split()).casefold()


def template_profile_for(model, wavelength_mode, channel_count, report_wavelengths_nm=None):
    """Return the approved bundled profile for a requested report."""
    normalized_model = normalize_switch_model(model)
    normalized_mode = normalize_wavelength_mode(wavelength_mode)
    count = int(channel_count)
    if count < 1:
        raise ValueError("Front-panel channel count must be positive.")
    wavelengths = report_wavelengths(normalized_model, normalized_mode, report_wavelengths_nm)
    capacity = 45 if count <= 45 or len(wavelengths) == 1 else 48
    if (normalized_model, normalized_mode, capacity) not in COC_TEMPLATE_PROFILE_FILENAMES:
        raise ValueError(
            "No bundled COC template is approved for %s %s (%d channels)."
            % (normalized_model or "unknown model", normalized_mode, count)
        )
    return CocTemplateProfile(
        normalized_model,
        normalized_mode,
        wavelengths,
        capacity,
    )


def normalise_serial(value: str) -> str:
    """Return a display/search serial without an optional SN prefix."""
    serial = str(value or "").strip()
    if serial[:2].upper() == "SN" and serial[2:]:
        return serial[2:]
    return serial


def part_lookup_roots(
    switch_model: str | None = None,
    lookup_parent: str | Path = DEFAULT_PART_LOOKUP_PARENT,
) -> tuple[Path, ...]:
    """Resolve read-only lookup directories without accessing the filesystem."""
    model = normalize_switch_model(switch_model)
    if model and model not in {"OSX-100", "OSX-150"}:
        raise ValueError("Unsupported part-number lookup model: %s" % model)
    models = (model,) if model else ("OSX-100", "OSX-150")
    return tuple(Path(lookup_parent) / item for item in models)


def find_unit_folders(
    main_board_serial: str,
    lookup_root: str | Path | None = None,
    *,
    switch_model: str | None = None,
    lookup_parent: str | Path = DEFAULT_PART_LOOKUP_PARENT,
) -> tuple[Path, ...]:
    """Read directory names only; never create, open, or modify lookup files.

    An explicit root preserves the legacy single-directory API. Otherwise a
    known model selects its own directory, and an unknown model searches both.
    Every required directory must be available before a match can be accepted.
    """
    serial = normalise_serial(main_board_serial)
    if not serial:
        raise ValueError("Enter a Main Board serial number first.")

    roots = part_lookup_roots(switch_model, lookup_parent)
    if lookup_root is not None:
        roots = (Path(lookup_root),)
    prefix = "SN%s_" % serial
    matches = []
    for root in roots:
        if not root.is_dir():
            raise FileNotFoundError(
                "The part-number lookup folder is not available:\n%s\n"
                "Lookup is incomplete. Restore access and try again."
                % root
            )
        matches.extend(
            directory
            for directory in root.iterdir()
            if directory.name.casefold().startswith(prefix.casefold())
            and directory.is_dir()
        )
    matches.sort()
    searched = "\n".join(str(root) for root in roots)
    if not matches:
        raise LookupError(
            "No matching folder was found for Main Board serial %s in:\n%s"
            % (serial, searched)
        )
    expected_model = normalize_switch_model(switch_model)
    for folder in matches:
        part_number = folder.name[len(prefix):]
        if not part_number:
            raise LookupError("The matching folder does not contain a part number.")
        folder_model = normalize_switch_model(folder.parent.name)
        actual_model = normalize_switch_model(part_number)
        if (
            actual_model not in {"OSX-100", "OSX-150"}
            or (expected_model and actual_model != expected_model)
            or (folder_model in {"OSX-100", "OSX-150"} and actual_model != folder_model)
        ):
            raise LookupError(
                "Part-number model mismatch: %s does not match %s in %s."
                % (part_number, expected_model or folder_model, folder.parent)
            )
    return tuple(matches)


def find_part_number(
    main_board_serial: str,
    lookup_root: str | Path | None = None,
    *,
    switch_model: str | None = None,
    lookup_parent: str | Path = DEFAULT_PART_LOOKUP_PARENT,
) -> str:
    """Return the part number from one unambiguous, read-only folder match."""
    matches = find_unit_folders(
        main_board_serial, lookup_root,
        switch_model=switch_model, lookup_parent=lookup_parent,
    )
    if len(matches) > 1:
        raise LookupError(
            "More than one folder was found for Main Board serial %s:\n%s\n"
            "Confirm the model and part number before continuing."
            % (normalise_serial(main_board_serial), "\n".join(str(path) for path in matches))
        )
    return matches[0].name[len("SN%s_" % normalise_serial(main_board_serial)):]


def _safe_filename_component(value):
    component = _INVALID_FILENAME_CHARACTERS.sub("-", str(value).strip())
    component = component.rstrip(" .")
    return component or "Unknown"


def _next_output_path(directory, serial, export_timestamp=None, switch_model="OSX-150", report_wavelengths_nm=None):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    timestamp = (export_timestamp or datetime.now()).strftime("%y%m%d-%H%M%S")
    serial_component = _safe_filename_component(serial)
    model = normalize_switch_model(switch_model) or "OSX-150"
    if report_wavelengths_nm and len(report_wavelengths_nm) == 1:
        serial_component += "_%donly" % report_wavelengths_nm[0]
    base_name = "COC %s %s_%s.xlsx" % (model, serial_component, timestamp)
    output_path = directory / base_name
    suffix = 2
    while output_path.exists():
        output_path = directory / (
            "COC %s %s_%s (%d).xlsx"
            % (model, serial_component, timestamp, suffix)
        )
        suffix += 1
    return output_path


def measurement_rows(template_capacity=48, channel_count=None):
    """Return report rows in 45-channel pages, with legacy initial coordinates."""
    if channel_count is not None and int(channel_count) > 45:
        count = int(channel_count)
        rows = list(range(11, 56))
        for offset in range(45, count, 45):
            start = 67 + ((offset - 45) // 45) * 56
            rows.extend(range(start, start + min(45, count - offset)))
        return rows
    if int(template_capacity) == 45:
        return list(range(11, 56))
    if int(template_capacity) == 48:
        rows = list(range(11, 56)) + list(range(67, 70))
        if channel_count is not None and int(channel_count) > 48:
            rows.extend(range(70, 70 + int(channel_count) - 48))
        return rows
    raise ValueError("COC template capacity must be 45 or 48 channels.")


def template_filename_for_channel_count(channel_count):
    """Return the legacy OSX-150 SM template name for a channel count."""
    return template_filename_for_profile("OSX-150", "SM", channel_count)


def template_filename_for_profile(model, wavelength_mode, channel_count, report_wavelengths_nm=None):
    """Return the approved filename for a model, mode, and channel count."""
    profile = template_profile_for(model, wavelength_mode, channel_count, report_wavelengths_nm)
    if len(profile.wavelengths_nm) == 1:
        return COC_SINGLE_WAVELENGTH_FILENAMES[profile.wavelengths_nm[0]]
    return COC_TEMPLATE_PROFILE_FILENAMES[
        (profile.model, profile.wavelength_mode, profile.capacity)
    ]


def inspect_coc_template_capacity(template_path):
    """Validate the expected sheet/channel map and return capacity 45 or 48."""
    try:
        from openpyxl import load_workbook
    except ImportError as error:
        raise RuntimeError(
            "The XLSX COC exporter requires the openpyxl package."
        ) from error

    path = Path(template_path)
    if not path.is_file():
        raise FileNotFoundError("The COC template was not found:\n%s" % path)
    workbook = load_workbook(path, read_only=False, data_only=False)
    try:
        profile = inspect_coc_template_profile(template_path, workbook=workbook)
        return profile.capacity
    finally:
        workbook.close()


def inspect_coc_template_profile(template_path, *, workbook=None):
    """Validate and identify a COC template by model, mode, and capacity."""
    close_workbook = workbook is None
    if workbook is None:
        try:
            from openpyxl import load_workbook
        except ImportError as error:
            raise RuntimeError(
                "The XLSX COC exporter requires the openpyxl package."
            ) from error
        path = Path(template_path)
        if not path.is_file():
            raise FileNotFoundError("The COC template was not found:\n%s" % path)
        workbook = load_workbook(path, read_only=False, data_only=False)
    try:
        if "OSX Template" not in workbook.sheetnames:
            raise ValueError("The COC template does not contain an 'OSX Template' sheet.")
        sheet = workbook["OSX Template"]
        for channel, row in enumerate(range(11, 56), start=1):
            if sheet["B%d" % row].value != channel:
                raise ValueError(
                    "The COC template has an invalid channel map at channel %d."
                    % channel
                )
        second_section = [sheet["B%d" % row].value for row in range(67, 70)]
        if second_section == [46, 47, 48]:
            capacity = 48
        elif all(value in (None, "") for value in second_section):
            capacity = 45
        else:
            raise ValueError(
                "The COC template must support either channels 1-45 or channels 1-48."
            )
        signature = (
            _normalized_cell_text(sheet["D9"].value),
            _normalized_cell_text(sheet["D10"].value),
            _normalized_cell_text(sheet["E10"].value),
            _normalized_cell_text(sheet["F9"].value),
        )
        identity = _TEMPLATE_HEADER_PROFILES.get(signature)
        single = (
            signature[0] == "< 2.5 db" and signature[1] in {"1310 nm", "1550 nm"}
            and not signature[2] and signature[3] == "> 50 db"
            and _normalized_cell_text(sheet["F10"].value) == signature[1]
            and "D10:E10" in sheet.merged_cells and "D11:E11" in sheet.merged_cells
        )
        if single:
            return CocTemplateProfile("OSX-150", "SM", (int(signature[1].split()[0]),), capacity)
        if identity is None:
            raise ValueError(
                "The COC template has an unsupported model, mode, or limit header."
            )
        model, wavelength_mode = identity
        wavelengths = (850, 1300) if wavelength_mode == "MM" else (1310, 1550)
        return CocTemplateProfile(model, wavelength_mode, wavelengths, capacity)
    finally:
        if close_workbook:
            workbook.close()


def _trim_report_rows(sheet, channel_count, template_capacity):
    """Remove unused report rows while explicitly repairing merged ranges."""
    if template_capacity == 45:
        last_row = 10 + channel_count
    else:
        last_row = measurement_rows(template_capacity, channel_count)[channel_count - 1]
    if channel_count > 45:
        last_row = measurement_rows(template_capacity, channel_count)[channel_count - 1]

    for merged_range in list(sheet.merged_cells.ranges):
        if merged_range.min_row > last_row:
            sheet.unmerge_cells(str(merged_range))
            continue
        if merged_range.max_row > last_row:
            min_col = merged_range.min_col
            max_col = merged_range.max_col
            min_row = merged_range.min_row
            sheet.unmerge_cells(str(merged_range))
            if min_row < last_row or min_col < max_col:
                sheet.merge_cells(
                    start_row=min_row,
                    start_column=min_col,
                    end_row=last_row,
                    end_column=max_col,
                )

    if sheet.max_row > last_row:
        sheet.delete_rows(last_row + 1, sheet.max_row - last_row)
    sheet.print_area = "$B$1:$H$%d" % last_row


def _extend_report_rows(sheet, channel_count):
    """Repeat the continuation table, splitting specification merges per page."""
    from openpyxl.worksheet.pagebreak import Break, RowBreak

    if channel_count <= 45:
        return
    single = "D11:E11" in sheet.merged_cells
    source_rows = (67, 68, 69) if sheet["B67"].value == 46 else (11, 12, 55)
    data = {kind: {c: copy(sheet.cell(row, c)._style) for c in range(2, 8)}
            for kind, row in zip(("first", "middle", "last"), source_rows)}
    dimensions = {kind: copy(sheet.row_dimensions[row])
                  for kind, row in zip(("first", "middle", "last"), source_rows)}
    headers = {(r, c): (sheet.cell(r, c).value, copy(sheet.cell(r, c)._style))
               for r in range(6, 11) for c in range(2, 8)}
    header_dimensions = {r: copy(sheet.row_dimensions[r]) for r in range(6, 11)}
    header_merges = [copy(m) for m in sheet.merged_cells.ranges if 6 <= m.min_row <= m.max_row <= 10]
    specs = {c: sheet.cell(11, c).value for c in (6, 7)}
    for merged in list(sheet.merged_cells.ranges):
        if merged.min_row >= 61:
            sheet.unmerge_cells(str(merged))
    if sheet.max_row >= 61:
        sheet.delete_rows(61, sheet.max_row - 60)
    sheet.row_breaks = RowBreak()
    for offset in range(45, channel_count, 45):
        first = 67 + ((offset - 45) // 45) * 56
        last = first + min(45, channel_count - offset) - 1
        # Rows 56-61 contain the continuation logo/spacing in the 48-row
        # template. Keep them with the following page's table, not page one.
        sheet.row_breaks.append(Break(id=first - 12))
        for (r, c), (value, style) in headers.items():
            target = sheet.cell(first - 11 + r, c)
            target.value, target._style = value, copy(style)
        for r, dimension in header_dimensions.items():
            target_row = first - 11 + r
            sheet.row_dimensions[target_row] = copy(dimension)
            sheet.row_dimensions[target_row].index = target_row
        for merged in header_merges:
            sheet.merge_cells(start_row=first - 11 + merged.min_row,
                              end_row=first - 11 + merged.max_row,
                              start_column=merged.min_col, end_column=merged.max_col)
        for row in range(first, last + 1):
            kind = "last" if row == last else "first" if row == first else "middle"
            sheet.row_dimensions[row] = copy(dimensions[kind])
            sheet.row_dimensions[row].index = row
            for c, style in data[kind].items():
                sheet.cell(row, c)._style = copy(style)
            sheet.cell(row, 2).value = offset + row - first + 1
            sheet.merge_cells(start_row=row, end_row=row, start_column=2, end_column=3)
            if single:
                sheet.merge_cells(start_row=row, end_row=row, start_column=4, end_column=5)
        if single:
            sheet.merge_cells(start_row=first, end_row=last, start_column=6, end_column=7)
            sheet.cell(first, 6).value = specs[6]
        else:
            for c in (6, 7):
                sheet.merge_cells(start_row=first, end_row=last, start_column=c, end_column=c)
                sheet.cell(first, c).value = specs[c]
    sheet.print_title_rows = None  # Each page has its own physical header block.


def _configure_printing(sheet, channel_count, serial, wavelengths):
    """Use manual breaks with percentage scaling, not Excel's conflicting Fit To."""
    sheet.sheet_properties.pageSetUpPr.fitToPage = False
    sheet.page_setup.orientation = "portrait"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_LETTER
    sheet.page_setup.fitToWidth = None
    sheet.page_setup.fitToHeight = None
    end = measurement_rows(48, channel_count)[channel_count - 1]
    starts = [1] + [brk.id + 1 for brk in sheet.row_breaks.brk]
    ends = [brk.id for brk in sheet.row_breaks.brk] + [end]
    heights = [sum(sheet.row_dimensions[r].height or sheet.sheet_format.defaultRowHeight or 15
                   for r in range(start, stop + 1)) for start, stop in zip(starts, ends)]
    printable_height = 792 - (sheet.page_margins.top + sheet.page_margins.bottom) * 72
    width_points = sum(((sheet.column_dimensions[c].width or 13) * 7 + 5) * 0.75 for c in "BCDEFGH")
    printable_width = 612 - (sheet.page_margins.left + sheet.page_margins.right) * 72
    sheet.page_setup.scale = max(10, min(100, int(100 * printable_height / max(heights)) - 2,
                                        int(100 * printable_width / width_points) - 2))
    sheet.oddHeader.center.text = "Main board: %s | %s" % (serial, report_scope_label(wavelengths))
    sheet.oddFooter.right.text = "Page &P of &N"


def _repeat_continuation_logos(output_path, channel_count, row_heights):
    """Reuse the template picture relationship, preserving existing anchors/media."""
    from uuid import uuid4

    pages = (channel_count + 44) // 45
    if pages < 2:
        return
    xdr = "{http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing}"
    drawing = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
    updates = {}
    with ZipFile(output_path) as archive:
        for name in archive.namelist():
            if not name.startswith("xl/drawings/") or not name.endswith(".xml"):
                continue
            root = ElementTree.fromstring(archive.read(name))
            pictures = [anchor for anchor in root if anchor.find(xdr + "pic") is not None
                        and anchor.find(xdr + "from") is not None and anchor.find(xdr + "to") is not None]
            original = next((anchor for anchor in pictures if anchor.find(xdr + "from/" + xdr + "row").text == "0"), None)
            if original is None:
                continue
            continuation = next((anchor for anchor in pictures if anchor.find(xdr + "from/" + xdr + "row").text == "56"), None)
            exemplar = continuation if continuation is not None else original
            ids = [int(node.attrib["id"]) for node in root.iter(xdr + "cNvPr")]
            next_id = max(ids, default=0) + 1
            changed = False
            for page in range(2 if continuation is None else 3, pages + 1):
                clone = deepcopy(exemplar)
                source_from = clone.find(xdr + "from")
                source_to = clone.find(xdr + "to")
                start = 56 + (page - 2) * 56
                source_from.find(xdr + "row").text = str(start)
                start_offset = int(source_from.find(xdr + "rowOff").text)
                transform = clone.find(".//" + drawing + "xfrm")
                extent = transform.find(drawing + "ext") if transform is not None else None
                height = int(extent.attrib["cy"]) if extent is not None else 558165
                end = start
                remaining = start_offset + height
                while remaining >= int(row_heights.get(end + 1, 15) * 12700):
                    remaining -= int(row_heights.get(end + 1, 15) * 12700)
                    end += 1
                source_to.find(xdr + "row").text = str(end)
                source_to.find(xdr + "rowOff").text = str(remaining)
                if transform is not None:
                    position = transform.find(drawing + "off")
                    if position is not None:
                        position.set("y", str(int(sum(row_heights.get(row, 15) for row in range(1, start + 1)) * 12700 + start_offset)))
                for node in clone.iter(xdr + "cNvPr"):
                    node.set("id", str(next_id))
                    node.set("name", "Continuation logo page %d" % page)
                    next_id += 1
                for node in clone.iter():
                    if node.tag.endswith("}creationId"):
                        node.set("id", "{" + str(uuid4()).upper() + "}")
                root.append(clone)
                changed = True
            if changed:
                updates[name] = ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)
        if not updates:
            return
        entries = [(item, archive.read(item.filename)) for item in archive.infolist()]
    temporary = Path(str(output_path) + ".drawings")
    try:
        with ZipFile(temporary, "w", ZIP_DEFLATED) as archive:
            for info, data in entries:
                archive.writestr(info, updates.get(info.filename, data))
        os.replace(temporary, output_path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _restore_template_drawings(template_path, output_path):
    """Restore template drawings that openpyxl cannot round-trip reliably."""
    relationships_namespace = "http://schemas.openxmlformats.org/package/2006/relationships"
    office_relationships_namespace = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    content_types_namespace = "http://schemas.openxmlformats.org/package/2006/content-types"
    drawing_relationship_type = (
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/drawing"
    )

    with ZipFile(template_path, "r") as template_zip:
        template_names = set(template_zip.namelist())
        drawing_parts = {
            name
            for name in template_names
            if name.startswith("xl/drawings/") or name.startswith("xl/media/")
        }
        if not drawing_parts:
            return

        worksheet_drawings = []
        for relationship_name in template_names:
            if not relationship_name.startswith("xl/worksheets/_rels/"):
                continue
            if not relationship_name.endswith(".rels"):
                continue
            relationship_root = ElementTree.fromstring(
                template_zip.read(relationship_name)
            )
            for relationship in relationship_root:
                if relationship.get("Type") != drawing_relationship_type:
                    continue
                worksheet_filename = relationship_name.rsplit("/", 1)[1][:-5]
                worksheet_name = "xl/worksheets/%s" % worksheet_filename
                worksheet_drawings.append(
                    (worksheet_name, relationship_name, relationship.get("Target"))
                )

        with ZipFile(output_path, "r") as output_zip:
            output_names = set(output_zip.namelist())
            replacement_names = set(drawing_parts)
            replacement_names.add("[Content_Types].xml")
            replacement_names.update(
                relationship_name
                for _, relationship_name, _ in worksheet_drawings
            )
            replacement_names.update(
                worksheet_name for worksheet_name, _, _ in worksheet_drawings
            )

            output_content_types = ElementTree.fromstring(
                output_zip.read("[Content_Types].xml")
            )
            template_content_types = ElementTree.fromstring(
                template_zip.read("[Content_Types].xml")
            )
            existing_defaults = {
                child.get("Extension")
                for child in output_content_types
                if child.tag.endswith("Default")
            }
            existing_overrides = {
                child.get("PartName")
                for child in output_content_types
                if child.tag.endswith("Override")
            }
            for child in template_content_types:
                if child.tag.endswith("Default"):
                    if (
                        child.get("Extension") not in existing_defaults
                        and child.get("Extension") == "png"
                    ):
                        output_content_types.append(deepcopy(child))
                        existing_defaults.add(child.get("Extension"))
                elif child.tag.endswith("Override"):
                    part_name = child.get("PartName", "")
                    if (
                        part_name.startswith("/xl/drawings/")
                        and part_name not in existing_overrides
                    ):
                        output_content_types.append(deepcopy(child))
                        existing_overrides.add(part_name)
            ElementTree.register_namespace("", content_types_namespace)
            content_types_bytes = ElementTree.tostring(
                output_content_types,
                encoding="utf-8",
                xml_declaration=True,
            )

            modified_worksheets = {}
            modified_relationships = {}
            for worksheet_name, relationship_name, target in worksheet_drawings:
                worksheet_bytes = output_zip.read(worksheet_name)
                relationship_bytes = (
                    output_zip.read(relationship_name)
                    if relationship_name in output_names
                    else None
                )
                if relationship_bytes:
                    relationship_root = ElementTree.fromstring(relationship_bytes)
                else:
                    relationship_root = ElementTree.Element(
                        "{%s}Relationships" % relationships_namespace
                    )

                drawing_relationship = next(
                    (
                        relationship
                        for relationship in relationship_root
                        if relationship.get("Type") == drawing_relationship_type
                    ),
                    None,
                )
                if drawing_relationship is None:
                    used_ids = {
                        relationship.get("Id")
                        for relationship in relationship_root
                    }
                    relationship_id = "rId1"
                    index = 1
                    while relationship_id in used_ids:
                        index += 1
                        relationship_id = "rId%d" % index
                    drawing_relationship = ElementTree.SubElement(
                        relationship_root,
                        "{%s}Relationship" % relationships_namespace,
                        {
                            "Id": relationship_id,
                            "Type": drawing_relationship_type,
                            "Target": target,
                        },
                    )
                relationship_id = drawing_relationship.get("Id")
                worksheet_text = worksheet_bytes.decode("utf-8")
                if "<drawing " not in worksheet_text:
                    if "xmlns:r=" not in worksheet_text:
                        worksheet_text = worksheet_text.replace(
                            "<worksheet ",
                            '<worksheet xmlns:r="%s" ' % office_relationships_namespace,
                            1,
                        )
                    worksheet_text = worksheet_text.replace(
                        "</worksheet>",
                        '<drawing r:id="%s"/></worksheet>' % relationship_id,
                    )
                modified_worksheets[worksheet_name] = worksheet_text.encode("utf-8")
                ElementTree.register_namespace("", relationships_namespace)
                modified_relationships[relationship_name] = ElementTree.tostring(
                    relationship_root,
                    encoding="utf-8",
                    xml_declaration=True,
                )

            merge_tempfile = tempfile.NamedTemporaryFile(
                prefix=".coc-merge-",
                suffix=".xlsx",
                dir=str(Path(output_path).parent),
                delete=False,
            )
            merge_path = Path(merge_tempfile.name)
            merge_tempfile.close()
            try:
                with ZipFile(merge_path, "w", ZIP_DEFLATED) as merged_zip:
                    for item in output_zip.infolist():
                        if item.filename in replacement_names:
                            continue
                        merged_zip.writestr(item, output_zip.read(item.filename))
                    merged_zip.writestr("[Content_Types].xml", content_types_bytes)
                    for name in drawing_parts:
                        merged_zip.writestr(name, template_zip.read(name))
                    for name, value in modified_worksheets.items():
                        merged_zip.writestr(name, value)
                    for name, value in modified_relationships.items():
                        merged_zip.writestr(name, value)
                # Windows cannot replace the original XLSX while the source
                # ZipFile handle is still open.
                output_zip.close()
                os.replace(merge_path, output_path)
            finally:
                if merge_path.exists():
                    merge_path.unlink()


def _store_export_provenance(workbook, provenance) -> None:
    """Keep large audit data out of Excel's small document-property fields."""
    payload = json.dumps(
        {"format_version": 1,
         "template_description": workbook.properties.description or "",
         "provenance": provenance},
        sort_keys=True,
        ensure_ascii=True,
        default=str,
    )
    audit = workbook.create_sheet("COC Provenance")
    audit.sheet_state = "hidden"
    audit.append(["Light Workbench COC provenance", "JSON format version 1"])
    audit.append(["Read order", "Concatenate column B from row 4 in part order."])
    audit.append(["Part", "JSON text"])
    # ASCII JSON avoids splitting UTF-16 surrogate pairs. Stay below Excel's
    # 32,767-character cell limit, without dropping any measurement source IDs.
    for part, offset in enumerate(range(0, len(payload), 30000), 1):
        audit.cell(part + 3, 1, part)
        cell = audit.cell(part + 3, 2, payload[offset:offset + 30000])
        cell.data_type = "s"  # A chunk beginning '=' is data, never a formula.
    audit.column_dimensions["A"].width = 20
    audit.column_dimensions["B"].width = 80
    audit.freeze_panes = "B4"
    workbook.properties.description = (
        "Light Workbench COC export. Full source measurements, criteria and "
        "export provenance are stored in the hidden '%s' worksheet." % audit.title
    )


def export_coc(
    template_path,
    output_directory,
    measurements,
    part_number,
    main_board_serial,
    export_date=None,
    tested_by="",
    front_panel_channel_count=48,
    export_timestamp=None,
    switch_model="OSX-150",
    wavelength_mode="SM",
    report_wavelengths_nm=None,
    provenance=None,
    fail_limit_db: float | None = None,
):
    """Create a COC XLSX copy while preserving non-output template cells."""
    try:
        from openpyxl import load_workbook
    except ImportError as error:
        raise RuntimeError(
            "The XLSX COC exporter requires the openpyxl package."
        ) from error

    template = Path(template_path)
    if not template.is_file():
        raise FileNotFoundError("The COC template was not found:\n%s" % template)
    part_number = str(part_number or "").strip()
    serial = normalise_serial(main_board_serial)
    if not part_number:
        raise ValueError("Enter or look up a Part Number before writing the COC.")
    if not serial:
        raise ValueError("Enter a Main Board serial number before writing the COC.")
    channel_count = int(front_panel_channel_count)
    if channel_count < 1:
        raise ValueError("Front-panel channel count must be positive.")
    if fail_limit_db is not None:
        fail_limit_db = float(fail_limit_db)
        if not math.isfinite(fail_limit_db) or fail_limit_db <= 0:
            raise ValueError("The COC failure limit must be finite and positive.")
    expected_profile = template_profile_for(
        switch_model, wavelength_mode, channel_count, report_wavelengths_nm
    )
    actual_profile = inspect_coc_template_profile(template)
    if actual_profile.wavelengths_nm != expected_profile.wavelengths_nm:
        raise ValueError("The selected COC template does not match the report wavelengths.")
    if actual_profile.capacity != expected_profile.capacity:
        raise ValueError(
            "The selected COC template supports only %d channels; "
            "%d channels are required."
            % (actual_profile.capacity, expected_profile.capacity)
        )
    if actual_profile != expected_profile:
        raise ValueError(
            "The selected COC template is %s %s capacity %d, but %s %s capacity %d "
            "is required."
            % (
                actual_profile.model,
                actual_profile.wavelength_mode,
                actual_profile.capacity,
                expected_profile.model,
                expected_profile.wavelength_mode,
                expected_profile.capacity,
            )
        )

    output_path = _next_output_path(
        output_directory,
        serial,
        export_timestamp=export_timestamp,
        switch_model=expected_profile.model,
        report_wavelengths_nm=expected_profile.wavelengths_nm,
    )
    temporary_file = tempfile.NamedTemporaryFile(
        prefix=".coc-",
        suffix=".xlsx",
        dir=str(output_path.parent),
        delete=False,
    )
    temporary_path = Path(temporary_file.name)
    temporary_file.close()

    workbook = None
    try:
        shutil.copy2(template, temporary_path)
        workbook = load_workbook(temporary_path)
        if "OSX Template" not in workbook.sheetnames:
            raise ValueError("The COC template does not contain an 'OSX Template' sheet.")
        sheet = workbook["OSX Template"]

        # These are the top-left cells of the merged template ranges.
        sheet["B4"] = part_number
        sheet["D4"] = serial
        sheet["F4"] = export_date or date.today()
        sheet["G4"] = str(tested_by or "").strip()

        if fail_limit_db is not None:
            # Only the output copy changes. Continuation headers copy this value.
            sheet["D9"] = "< %g dB" % fail_limit_db

        _extend_report_rows(sheet, channel_count)

        records_by_channel = {
            record.channel: record
            for record in measurements
            if 1 <= record.channel <= channel_count
        }
        for channel, row in enumerate(
            measurement_rows(expected_profile.capacity, channel_count), start=1
        ):
            if channel > channel_count:
                break
            record = records_by_channel.get(channel)
            sheet["D%d" % row] = (
                record.loss_for(expected_profile.wavelengths_nm[0]) if record else None
            )
            if len(expected_profile.wavelengths_nm) == 2:
                sheet["E%d" % row] = (
                    record.loss_for(expected_profile.wavelengths_nm[1]) if record else None
                )

        _trim_report_rows(sheet, channel_count, expected_profile.capacity)
        _configure_printing(sheet, channel_count, serial, expected_profile.wavelengths_nm)
        row_heights = {row: sheet.row_dimensions[row].height or sheet.sheet_format.defaultRowHeight or 15
                       for row in range(1, sheet.max_row + 1)}
        if provenance is not None:
            _store_export_provenance(workbook, provenance)

        workbook.save(temporary_path)
        workbook.close()
        workbook = None
        _restore_template_drawings(template, temporary_path)
        _repeat_continuation_logos(temporary_path, channel_count, row_heights)
        os.replace(temporary_path, output_path)
    finally:
        if workbook is not None:
            workbook.close()
        if temporary_path.exists():
            temporary_path.unlink()

    return output_path


__all__ = [
    "COC_TEMPLATE_45_FILENAME",
    "COC_TEMPLATE_48_FILENAME",
    "COC_TEMPLATE_FILENAME",
    "COC_TEMPLATE_PROFILE_FILENAMES",
    "CocTemplateProfile",
    "DEFAULT_PART_LOOKUP_ROOT",
    "export_coc",
    "find_part_number",
    "find_unit_folders",
    "inspect_coc_template_capacity",
    "inspect_coc_template_profile",
    "measurement_rows",
    "normalise_serial",
    "template_filename_for_channel_count",
    "template_filename_for_profile",
    "template_profile_for",
]
