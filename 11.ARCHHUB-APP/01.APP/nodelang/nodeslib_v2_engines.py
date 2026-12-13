"""Pass-2 engines for the F19 must-have node gaps.

These are ordinary pipeline effect engines: pure data/file nodes do their work
locally, while BIM and Workshop/Brain nodes cross only the existing narrow
adapters. Courts replace those adapters with fakes; production code never
pretends to have a live host.
"""
from __future__ import annotations

import ast
import csv
import hashlib
import html
import json
import math
import operator
import re
import time
import zipfile
from collections.abc import Mapping
from pathlib import Path

_REVIT_BROKER = None
_WORKSHOP_DELEGATE = None
_WRITE_GRANT_VERIFIER = None
_FILE_WRITE_BROKER = None


def _text(params: Mapping[str, object], name: str, default: str = "") -> str:
    value = params.get(name)
    if value in (None, ""):
        return default
    return str(value)


def _wired(feeds: Mapping[str, object], *names: str) -> object:
    for name in names:
        if name in feeds and feeds[name] is not None:
            return feeds[name]
    return None


def _rows(value: object) -> list:
    if value is None:
        return []
    if isinstance(value, list):
        return list(value)
    if isinstance(value, Mapping):
        return [dict(value)]
    text = str(value).strip()
    if not text:
        return []
    if text[0] in "[{":
        try:
            parsed = json.loads(text)
        except ValueError:
            return [text]
        return parsed if isinstance(parsed, list) else [parsed]
    return [text]


def _field(row: object, name: str) -> object:
    return row.get(name) if isinstance(row, Mapping) else getattr(row, name, None)


def _local_output_path(path: object, *, label: str) -> Path:
    text = str(path or "").strip()
    if not text:
        raise ValueError("set %s" % label)
    upper = text.upper()
    if text.startswith(("\\\\", "//")) or upper.startswith(("\\\\?\\UNC", "SMB:", "FILE:")):
        raise ValueError("%s must be a local file, not a network share" % label)
    return Path(text)


def _revit(operation: str, arguments: Mapping[str, object]) -> dict:
    if _REVIT_BROKER is not None:
        return _REVIT_BROKER(operation, dict(arguments))
    from .clean_revit_adapter import invoke
    return invoke(operation, arguments)


def _digest_payload(payload: Mapping[str, object]) -> str:
    data = json.dumps(payload, sort_keys=True, default=str, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def _verified_write_grant(
    params: Mapping[str, object], *, operation: str, scope: str,
    input_digest: str, path: Path | None = None,
) -> Mapping[str, object]:
    grant = params.get("grant") or params.get("approval") or params.get("permit")
    if not isinstance(grant, Mapping):
        raise ValueError("host write requires an approval grant")
    if grant.get("revoked") or grant.get("invalid") or grant.get("current") is False:
        raise ValueError("approval grant is not current")
    expires_at = grant.get("expires_at")
    if expires_at is not None and float(expires_at) <= time.time():
        raise ValueError("approval grant expired")
    approved_scope = grant.get("approval_scope")
    if approved_scope is None and scope != "file.write":
        approved_scope = grant.get("scope")
    if approved_scope and approved_scope != scope:
        raise ValueError("approval grant scope does not cover %s" % scope)
    operations = grant.get("operations")
    if isinstance(operations, str):
        operations = [operations]
    elif operations is None and grant.get("operation"):
        operations = [grant.get("operation")]
    if operation != "*" and operations is not None and operation not in operations:
        raise ValueError("approval grant does not cover %s" % operation)
    if not grant.get("digest"):
        raise ValueError("approval grant is not signed")
    required = ("caller", "session", "work", "input_digest", "action")
    if path is not None:
        required = required + ("path",)
    if any(not grant.get(name) for name in required):
        raise ValueError("approval grant missing verified binding")
    if str(grant.get("action")) not in (operation, "*"):
        raise ValueError("approval grant action does not cover %s" % operation)
    if str(grant.get("input_digest")) != input_digest:
        raise ValueError("approval grant input digest does not match")
    if path is not None and Path(str(grant.get("path"))).resolve() != path.resolve():
        raise ValueError("approval grant path does not match")
    verifier = _WRITE_GRANT_VERIFIER
    if verifier is None:
        from .hook_decision import CANVAS_CARD_EFFECTS, verify_canvas_ifc_grant
        if operation in CANVAS_CARD_EFFECTS:
            verifier = verify_canvas_ifc_grant
    if verifier is None:
        raise ValueError("verified approval grant verifier is not bound")
    answer = verifier({
        "grant": dict(grant),
        "operation": operation,
        "scope": scope,
        "path": str(path) if path is not None else "",
        "input_digest": input_digest,
    })
    if not isinstance(answer, Mapping) or answer.get("ok") is not True:
        raise ValueError(str((answer or {}).get("error") if isinstance(answer, Mapping) else "approval grant refused"))
    return dict(grant)


def _require_grant(
    params: Mapping[str, object], *, operation: str, scope: str,
    input_digest: str,
) -> Mapping[str, object]:
    return _verified_write_grant(params, operation=operation, scope=scope, input_digest=input_digest)


def _params_with_wired_grant(params: Mapping[str, object], feeds: Mapping[str, object]) -> dict:
    held = dict(params)
    grant = _wired(feeds, "grant", "approval", "permit")
    if grant is not None and "grant" not in held:
        held["grant"] = grant
    return held


def _confirmed_write(answer: Mapping[str, object], operation: str) -> Mapping[str, object]:
    if answer.get("ok") is not True:
        raise ValueError(str(answer.get("error") or "%s was not confirmed by the broker" % operation))
    if not answer.get("receipt"):
        raise ValueError("%s needs a confirmed broker receipt" % operation)
    return answer


def _require_file_grant(
    params: Mapping[str, object], *, operation: str, input_digest: str,
) -> Mapping[str, object]:
    grant = params.get("file_grant") or params.get("grant") or params.get("permit")
    if not isinstance(grant, Mapping):
        raise ValueError("file write requires a governed file grant")
    expires_at = grant.get("expires_at")
    if expires_at is not None and float(expires_at) <= time.time():
        raise ValueError("file grant expired")
    operations = grant.get("operations")
    if isinstance(operations, str):
        operations = [operations]
    elif operations is None and grant.get("operation"):
        operations = [grant.get("operation")]
    if operations is not None and operation not in operations:
        raise ValueError("file grant does not cover %s" % operation)
    root = Path(str(grant.get("path") or "")).resolve()
    requested = params.get("path")
    if requested not in (None, "") and Path(str(requested)).resolve() != root:
        raise ValueError("file write path is governed by the grant")
    wanted = root
    scope = str(grant.get("scope") or "exact")
    if scope == "exact":
        allowed = wanted == root
    elif scope in ("descendants", "tree", "under"):
        allowed = wanted == root or root in wanted.parents
    else:
        raise ValueError("file grant scope is invalid")
    if not allowed:
        raise ValueError("file grant scope does not cover %s" % wanted)
    return _verified_write_grant(
        {"grant": grant}, operation=operation, scope="file.write",
        input_digest=input_digest, path=wanted,
    )


def revit_elements_of_category(params: Mapping[str, object], feeds: Mapping[str, object]):
    category = _text(params, "category")
    if not category:
        raise ValueError("set category")
    answer = _revit("revit.elements_of_category", {
        "category": category,
        "scope": _text(params, "scope", "document"),
        "session": _text(params, "session"),
    })
    rows = answer.get("result") or answer.get("elements") or []
    return {"elements": rows, "out": rows}, "%d %s element(s)" % (len(rows), category)


def revit_get_parameter(params: Mapping[str, object], feeds: Mapping[str, object]):
    name = (
        _text(params, "parameter")
        or _text(params, "name")
        or str(_wired(feeds, "parameter") or "").strip()
        or str(_wired(feeds, "name") or "").strip()
    )
    if not name:
        raise ValueError("set parameter name")
    elements = _rows(_wired(feeds, "elements", "els", "in"))
    answer = _revit("revit.get_parameter", {
        "elements": elements, "name": name, "session": _text(params, "session"),
    })
    values = answer.get("result") or answer.get("values") or []
    return {"values": values, "out": values}, "%d value(s) for %s" % (len(values), name)


def parameter_request(params: Mapping[str, object], feeds: Mapping[str, object]) -> dict:
    name = (
        _text(params, "parameter")
        or _text(params, "name")
        or str(_wired(feeds, "parameter") or "").strip()
        or str(_wired(feeds, "name") or "").strip()
    )
    if not name:
        raise ValueError("set parameter name")
    value = params.get("value")
    if value in (None, ""):
        value = _wired(feeds, "value")
    return {"elements": _rows(_wired(feeds, "elements", "els", "in")), "name": name, "value": value}


def parameter_effect(params: Mapping[str, object], feeds: Mapping[str, object], target: Mapping[str, object]) -> dict:
    """The exact write a Canvas Approve card shows and binds (same shape as sheet_effect).

    ``target`` is the reviewed Revit session and model (clean_revit_adapter.sheet_target); the
    adapter refuses the write unless the active document is still that model."""
    content = {**parameter_request(params, feeds), "model_target": dict(target)}
    pending = {"kind": "parameter-set", "operation": "revit.set_parameter_by_name", "intent": "PARAMSET",
               "author": "archhub/canvas", "why": "Write the reviewed parameter value in the Revit model.",
               "target": "revit://parameter-set/" + str(target.get("project_id", "")), "content": content}
    return {**content, "pending_write": pending}


def revit_set_parameter(params: Mapping[str, object], feeds: Mapping[str, object]):
    params = _params_with_wired_grant(params, feeds)
    operation = "revit.set_parameter_by_name"
    request = parameter_request(params, feeds)
    name = request["name"]
    if "_param_effect" in params:
        # Released by its own Canvas Approve card: the grant binds exactly the reviewed call.
        from .hook_decision import canvas_revit_grant
        reviewed = params["_param_effect"] if isinstance(params["_param_effect"], Mapping) else {}
        request = parameter_effect(params, feeds, reviewed.get("model_target") or {})
        grant = canvas_revit_grant(operation, request)
    else:
        grant = _require_grant(
            params, operation=operation, scope="revit.write",
            input_digest=_digest_payload(request),
        )
    answer = _confirmed_write(_revit(operation, {"grant": grant, "mods_store": params.get("mods_store"), **request}), operation)
    rows = answer.get("result") or answer.get("elements") or []
    return {"elements": rows, "out": rows}, "set %s on %d element(s)" % (name, len(rows))


def sheet_title_block(params, feeds, document=None):
    from .clean_host_catalogue_source import PROJECT_TITLE_BLOCK_SOURCE
    return resolve_sheet_title_block(feeds.get("title_block", params.get("title_block", PROJECT_TITLE_BLOCK_SOURCE)), document)


def resolve_sheet_title_block(value, document=None):
    from .clean_host_catalogue_source import PROJECT_TITLE_BLOCK_SOURCE
    if value == PROJECT_TITLE_BLOCK_SOURCE:
        from .session_files import resolve_setting
        value = resolve_setting(document or {}, "Projects.Title block")["value"]
    if not isinstance(value, str) or any(ord(c) < 32 for c in value):
        raise ValueError("Choose one title block family and type.")
    return "" if value == "Not set" else value.strip()


def sheet_request(params, feeds, document=None):
    rows = _rows(feeds.get("rows", feeds.get("in", params.get("rows"))))
    if any(not isinstance(row, Mapping) or not (row.get("number") or row.get("name")) for row in rows):
        raise ValueError("Each sheet row needs a number or a name.")
    selected = sheet_title_block(params, feeds, document)
    return {"rows": rows, **({"title_block": selected} if selected else {})}


def sheet_effect(request, target):
    content = {**request, "sheet_target": target}
    pending = {"kind": "sheet-create", "operation": "revit.create_sheets", "intent": "SHEETCREATE",
               "author": "archhub/canvas", "why": "Create the reviewed sheets in the selected Revit model.",
               "target": "revit://sheet-create/" + target["project_id"], "content": content}
    return {**content, "pending_write": pending}


def revit_create_sheets(params: Mapping[str, object], feeds: Mapping[str, object]):
    params = _params_with_wired_grant(params, feeds)
    operation = "revit.create_sheets"
    request = sheet_request(params, feeds)
    if "_sheet_effect" in params:
        from .hook_decision import canvas_revit_grant
        request = sheet_effect(request, params["_sheet_effect"]["sheet_target"])
        grant = canvas_revit_grant(operation, request)
    else:
        grant = _require_grant(params, operation=operation, scope="revit.write", input_digest=_digest_payload(request))
    answer = _confirmed_write(_revit(operation, {"grant": grant, "mods_store": params.get("mods_store"),
                                                 "title_block": "", **request}), operation)
    made = answer.get("result", answer.get("sheets"))
    if not isinstance(made, list) or len(made) != len(request["rows"]):
        raise ValueError("Revit did not confirm every requested sheet.")
    for row, actual in zip(request["rows"], made):
        if (not isinstance(actual, Mapping) or actual.get("id") is None
                or any(row.get(k) and actual.get(k) != row[k] for k in ("number", "name"))
                or (request.get("title_block") and actual.get("title_block_type_id") in (None, -1))):
            raise ValueError("Revit sheet readback differs from the request.")
    return {"sheets": made, "out": made, "receipt": answer["receipt"]}, "created %d sheet(s)" % len(made)


# The one reviewed index format (clean_revit_adapter applyIndexFormat): literal text plus {index},
# {index:d} or {index:0Nd}; anything else in braces never reaches Revit.
_INDEX_FORMAT = re.compile(r"(?:[^{}\x00-\x1f\x7f]|\{index(?::(?:d|0[1-9]d))?\})*")


def index_format(pattern: str, number: int) -> str:
    """The exact value Revit's applyIndexFormat writes for one element (shown on the Approve card)."""
    def one(match):
        spec = match.group(1) or "d"
        return str(number) if spec == "d" else str(number).zfill(int(spec[1:-1]))
    return re.sub(r"\{index(?::(d|0[1-9]d))?\}", one, pattern)


def renumber_request(params: Mapping[str, object], feeds: Mapping[str, object]) -> dict:
    elements = _rows(_wired(feeds, "elements", "els", "in"))
    number_pattern = (
        _text(params, "number_format")
        or _text(params, "number_pattern")
        or str(_wired(feeds, "number_format") or "").strip()
        or str(_wired(feeds, "number_pattern") or "").strip()
    )
    name_pattern = (
        _text(params, "name_format")
        or _text(params, "name_pattern")
        or str(_wired(feeds, "name_format") or "").strip()
        or str(_wired(feeds, "name_pattern") or "").strip()
    )
    return {
        "elements": elements, "number_pattern": number_pattern,
        "name_pattern": name_pattern,
    }


def renumber_effect(params: Mapping[str, object], feeds: Mapping[str, object], target: Mapping[str, object]) -> dict:
    """The exact renumber/rename a Canvas Approve card shows and binds (same shape as parameter_effect)."""
    request = renumber_request(params, feeds)
    for pattern in (request["number_pattern"], request["name_pattern"]):
        if len(pattern) > 128 or not _INDEX_FORMAT.fullmatch(pattern):
            raise ValueError("Use text with {index}, {index:d} or {index:03d} only.")
    if not (request["number_pattern"] or request["name_pattern"]):
        raise ValueError("Set a number format or a name format.")
    content = {**request, "model_target": dict(target)}
    pending = {"kind": "renumber-rename", "operation": "revit.renumber_rename", "intent": "RENUMBER",
               "author": "archhub/canvas", "why": "Renumber or rename the reviewed elements in the Revit model.",
               "target": "revit://renumber-rename/" + str(target.get("project_id", "")), "content": content}
    return {**content, "pending_write": pending}


def revit_renumber_rename(params: Mapping[str, object], feeds: Mapping[str, object]):
    params = _params_with_wired_grant(params, feeds)
    operation = "revit.renumber_rename"
    request = renumber_request(params, feeds)
    if "_renumber_effect" in params:
        # Released by its own Canvas Approve card: the grant binds exactly the reviewed call.
        from .hook_decision import canvas_revit_grant
        reviewed = params["_renumber_effect"] if isinstance(params["_renumber_effect"], Mapping) else {}
        request = renumber_effect(params, feeds, reviewed.get("model_target") or {})
        grant = canvas_revit_grant(operation, request)
    else:
        grant = _require_grant(
            params, operation=operation, scope="revit.write",
            input_digest=_digest_payload(request),
        )
    answer = _confirmed_write(_revit(operation, {"grant": grant, "mods_store": params.get("mods_store"), **request}), operation)
    rows = answer.get("result") or answer.get("elements") or []
    return {"elements": rows, "out": rows}, "renumbered/renamed %d element(s)" % len(rows)


def revit_override_color(params: Mapping[str, object], feeds: Mapping[str, object]):
    operation = "revit.override_color_in_view"
    elements = _rows(_wired(feeds, "els", "in", "elements"))
    colour = _text(params, "colour") or _text(params, "color")
    if not colour:
        raise ValueError("set colour")
    request = {
        "elements": elements, "colour": colour, "view": _text(params, "view", "active"),
        "session": _text(params, "session"),
    }
    grant = _require_grant(
        params, operation=operation, scope="revit.write",
        input_digest=_digest_payload(request),
    )
    answer = _confirmed_write(_revit(operation, {"grant": grant, "mods_store": params.get("mods_store"), **request}), operation)
    rows = answer.get("result") or answer.get("elements") or []
    return {"els": rows, "out": rows}, "overrode %d element(s) in %s" % (len(rows), _text(params, "view", "active"))


def _columns(rows: list) -> list[str]:
    found: list[str] = []
    for row in rows:
        if isinstance(row, Mapping):
            for key in row:
                if str(key) not in found:
                    found.append(str(key))
    return found or ["value"]


def _write_csv(rows: list, path: Path) -> None:
    columns = _columns(rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(columns)
        for row in rows:
            writer.writerow([_field(row, col) if isinstance(row, Mapping) else row for col in columns])


def _write_xlsx(rows: list, path: Path) -> None:
    columns = _columns(rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    sheet_rows = [columns]
    for row in rows:
        sheet_rows.append([_field(row, col) if isinstance(row, Mapping) else row for col in columns])
    cells = []
    for r_index, row in enumerate(sheet_rows, 1):
        cell_xml = []
        for c_index, value in enumerate(row, 1):
            col = ""
            n = c_index
            while n:
                n, rem = divmod(n - 1, 26)
                col = chr(65 + rem) + col
            ref = "%s%d" % (col, r_index)
            cell_xml.append('<c r="%s" t="inlineStr"><is><t>%s</t></is></c>' % (
                ref, html.escape("" if value is None else str(value))))
        cells.append('<row r="%d">%s</row>' % (r_index, "".join(cell_xml)))
    sheet = '<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>%s</sheetData></worksheet>' % "".join(cells)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>')
        zf.writestr("_rels/.rels", '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        zf.writestr("xl/workbook.xml", '<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>')
        zf.writestr("xl/_rels/workbook.xml.rels", '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
        zf.writestr("xl/worksheets/sheet1.xml", sheet)


def write_table_file(params: Mapping[str, object], feeds: Mapping[str, object]):
    params = _params_with_wired_grant(params, feeds)
    rows = _rows(_wired(feeds, "rows", "in"))
    grant = params.get("file_grant") or params.get("grant") or params.get("permit")
    if not isinstance(grant, Mapping):
        raise ValueError("file write requires a governed file grant")
    path = _local_output_path(grant.get("path"), label="grant path")
    kind = (_text(params, "format") or path.suffix.lstrip(".") or "xlsx").casefold()
    if kind not in ("csv", "xlsx"):
        raise ValueError("format must be xlsx or csv")
    request = {"rows": rows, "path": str(path), "format": kind}
    grant = _require_file_grant(
        {**params, "grant": grant, "path": params.get("path")},
        operation="write_file",
        input_digest=_digest_payload(request),
    )
    if _FILE_WRITE_BROKER is None:
        raise ValueError("governed file writer is not bound")
    answer = _confirmed_write(_FILE_WRITE_BROKER({
        "operation": "write_file", "path": str(path), "format": kind,
        "rows": rows, "grant": grant, "input_digest": _digest_payload(request),
    }), "write_file")
    return {"file": str(path), "out": str(path)}, "%s written (%d row(s))" % (path.name, len(rows))


def schedule_to_excel(params: Mapping[str, object], feeds: Mapping[str, object]):
    schedule = _text(params, "schedule")
    if not schedule:
        raise ValueError("set schedule")
    grant = params.get("file_grant") or params.get("grant") or params.get("permit")
    if not isinstance(grant, Mapping):
        raise ValueError("file write requires a governed file grant")
    path = _local_output_path(grant.get("path"), label="grant path")
    request = {"schedule": schedule, "path": str(path), "format": "xlsx", "session": _text(params, "session")}
    _require_file_grant(
        {**params, "grant": grant, "path": params.get("path")},
        operation="write_file",
        input_digest=_digest_payload(request),
    )
    if _FILE_WRITE_BROKER is None:
        raise ValueError("governed file writer is not bound")
    answer = _revit("revit.schedule_rows", {"schedule": schedule, "session": _text(params, "session")})
    rows = answer.get("result") or answer.get("rows") or []
    return write_table_file({"path": str(path), "format": "xlsx", "grant": params.get("grant")}, {"rows": rows})


def _package_request(params):
    """The reviewed file set, read lazily; no files or thumbnails are invented."""
    path = _local_output_path(params.get("path"), label="package path")
    if path.is_symlink():
        raise ValueError("package destination cannot be a symbolic link")
    path = path.resolve()
    if path.parent.name != "03.PUBLISHED":
        raise ValueError("package path must be directly inside 03.PUBLISHED")
    raw = params.get("sheets")
    try:
        sheets = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError as exc:
        raise ValueError("package sheets must be a JSON list") from exc
    if not isinstance(sheets, list) or not 1 <= len(sheets) <= 256:
        raise ValueError("package requires 1 to 256 reviewed sheets")
    checked, names = [], set()
    for sheet in sheets:
        if not isinstance(sheet, Mapping):
            raise ValueError("package sheet must name a real file and digest")
        name = sheet.get("name")
        if (not isinstance(name, str) or not name or name in (".", "..")
                or any(char in name for char in '/\\:') or name.casefold() in names):
            raise ValueError("package sheet filename is invalid or duplicated")
        names.add(name.casefold())
        source = _local_output_path(sheet.get("path"), label="sheet source")
        if source.is_symlink():
            raise ValueError("package sheet source cannot be a symbolic link")
        source = source.resolve()
        digest = sheet.get("digest")
        if not source.is_file():
            raise ValueError("package sheet source is unavailable")
        with source.open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
        if digest != actual:
            raise ValueError("package sheet changed since review")
        checked.append({"id": str(sheet.get("id") or name), "name": name,
                        "path": str(source), "digest": digest})
    return {"path": str(path), "sheets": checked}


def package_preview(params):
    """Project only a currently readable reviewed package from graph parameters."""
    try:
        request = _package_request(params)
    except (ValueError, OSError):
        return None
    raw = params.get("sheets")
    raw = json.loads(raw) if isinstance(raw, str) else raw
    for sheet, source in zip(request["sheets"], raw):
        # Thumbnail URLs belong to the producer; absence stays visibly unavailable.
        thumbnail = source.get("thumbnail_url")
        if isinstance(thumbnail, str) and thumbnail.startswith(("/", "data:image/")):
            sheet["thumbnail_url"] = thumbnail
    return {"destination": request["path"], "sheets": request["sheets"], "available": True}


def publish_package(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Issue reviewed files through the SAME signed-grant verifier and file broker."""
    params = _params_with_wired_grant(params, feeds)
    request = _package_request(params)
    path = Path(request["path"])
    if path.exists():
        raise ValueError("package is already published; issued files cannot be overwritten")
    grant = params.get("file_grant") or params.get("grant") or params.get("permit")
    if isinstance(grant, str):
        try:
            grant = json.loads(grant)
        except ValueError as exc:
            raise ValueError("package file grant must be JSON") from exc
    verified = _require_file_grant({**params, "file_grant": grant},
        operation="write_file", input_digest=_digest_payload(request))
    if _FILE_WRITE_BROKER is None:
        raise ValueError("governed file writer is not bound")
    answer = _confirmed_write(_FILE_WRITE_BROKER({**request, "operation": "write_file",
        "format": "package", "grant": verified, "input_digest": _digest_payload(request)}), "write_file")
    files = []
    for sheet in request["sheets"]:
        published = path / sheet["name"]
        if published.is_symlink() or not published.is_file():
            raise ValueError("published sheet is unavailable; reconcile the broker receipt")
        with published.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != sheet["digest"]:
                raise ValueError("published sheet digest differs; reconcile the broker receipt")
        files.append(str(published))
    return {"out": files, "folder": str(path), "receipt": answer["receipt"]}, "%d sheets published" % len(files)


IFC_PROJECT_VERSIONS = ('IFC4', 'IFC2x3', 'IFC4.3')
_IFC_DEFAULT_VERSIONS = {'IFC4': 'IFC4RV', 'IFC2x3': 'IFC2x3CV2', 'IFC4.3': 'IFC4x3RV'}


def _ifc_setup(params, feeds, document):
    from .session_files import resolve_setting
    # Existing names, including a wired empty string for Revit's default, are always explicit.
    if 'setup' in feeds or 'setup' in params:
        name = feeds.get('setup', params.get('setup'))
    else:
        source = feeds.get('setup_source', params.get('setup_source', 'Revit default'))
        if source == 'From Projects':
            name = resolve_setting(document, 'Projects.IFC export setup')['value']
        elif source == 'Named setup':
            name = feeds.get('setup_name', params.get('setup_name'))
            if not name:
                raise ValueError('Enter the exact Revit IFC setup name.')
        elif source == 'Revit default':
            name = ''
        else:
            raise ValueError('Choose an IFC setup source.')
    if not isinstance(name, str) or any(ord(c) < 32 for c in name):
        raise ValueError('Use one IFC setup name, or leave it empty for the Revit default.')
    return name


def ifc_export_request(params, feeds, document):
    from .session_files import resolve_setting
    from .clean_revit_adapter import _ifc_scoped_paths, _IFC_SCHEMAS
    values = {**params, **{k: v for k, v in feeds.items() if k in ('project_id', 'session', 'document', 'path', 'version', 'setup', 'views')}}
    version = values.get('version', 'From Projects')
    if version in ('', None, 'From Projects'):
        version = resolve_setting(document or {}, 'Projects.IFC version')['value']
    version = _IFC_DEFAULT_VERSIONS.get(version, version)
    if version not in _IFC_SCHEMAS:
        raise ValueError('Choose a supported IFC version.')
    request = {k: values.get(k, [] if k == 'views' else '') for k in ('project_id', 'session', 'document', 'path', 'setup', 'views')}
    request['setup'] = _ifc_setup(params, feeds, document)
    request['version'] = version
    _source, _destination, target, registration = _ifc_scoped_paths(request)
    pending = {'kind': 'ifc-export', 'operation': 'revit.export_ifc', 'target': target, 'content': request,
               'intent': 'IFCEXPORT', 'author': 'archhub/canvas',
               'why': 'Canvas IFC export for document %s; registered workspace %s.' % ((document or {}).get('id', ''), registration)}
    return {**request, 'pending_write': pending}


DWG_VERSIONS = ("2018", "2013")
DWG_PROJECT_SETUPS = ("Office DWG export", "Revit default")
# Settings › Projects › CAD › Layer standard -> Revit's DWG layer mapping standard.
DWG_LAYER_STANDARDS = {"Office layers (AIA based)": "AIA", "ISO 13567": "ISO13567"}


def validate_dwg_options(request):
    from .clean_revit_adapter import BROKER_PORTS
    if request.get("version") not in DWG_VERSIONS:
        raise ValueError("Choose DWG 2018 or 2013.")
    setup = request.get("setup")
    if not isinstance(setup, str) or any(ord(char) < 32 for char in setup):
        raise ValueError("Use the exact DWG setup name.")
    views = request.get("views")
    if (not isinstance(views, list) or not views or any(type(v) is not int or not 0 < v < 2**63 for v in views)
            or len(set(views)) != len(views)):
        raise ValueError("Choose distinct positive Revit view IDs.")
    if request.get("session") not in {str(port) for port in BROKER_PORTS}:
        raise ValueError("Choose the registered Revit session port.")
    if request.get("layers", "") not in ("", *DWG_LAYER_STANDARDS.values()) or type(request.get("shared_coords", False)) is not bool:
        raise ValueError("Choose the Office or ISO 13567 layer standard and the coordinates.")


def dwg_export_request(params, feeds, document):
    from .session_files import resolve_setting
    from .clean_revit_adapter import _export_scoped_paths
    values = {**params, **feeds}
    request = {key: values.get(key, "") for key in ("project_id", "session", "document", "path")}
    request["views"] = feeds.get("views", feeds.get("in", params.get("views", [])))
    version = values.get("version", "From Projects")
    request["version"] = resolve_setting(document, "Projects.DWG version")["value"] if version == "From Projects" else version
    if "setup" in values:
        setup = values["setup"]
    else:
        source = values.get("setup_source", "Revit default")
        if source == "From Projects":
            name = resolve_setting(document, "Projects.DWG export setup")["value"]
            setup = "" if name == "Revit default" else name
        elif source == "Named setup" and values.get("setup_name"):
            setup = values["setup_name"]
        elif source == "Revit default":
            setup = ""
        else:
            raise ValueError("Choose a DWG setup source or enter its name.")
    request["setup"] = setup
    # Settings › Projects › CAD › Layer standard and Templates › Coordinates, part of the reviewed request.
    request["layers"] = DWG_LAYER_STANDARDS.get(resolve_setting(document, "Projects.Layer standard")["value"], "AIA")
    request["shared_coords"] = resolve_setting(document, "Projects.Coordinates")["value"] == "Shared coordinates"
    if isinstance(request["views"], list):
        ids = []
        for row in request["views"]:
            value = row.get("id") if isinstance(row, Mapping) else row
            if (isinstance(value, str) and len(value) <= 19 and value.isascii()
                    and value.isdecimal() and not value.startswith("0")):
                value = int(value)
            ids.append(value)
        request["views"] = ids
    validate_dwg_options(request)
    if not request["project_id"]:
        from .session_files import _project_of, _registered_roots
        request["project_id"] = _project_of(document.get("properties", {}), _registered_roots())["id"]
    if not request["document"]:
        from .clean_revit_adapter import sheet_target
        request["document"] = sheet_target(request["session"])["path"]
    _, _, target, registration = _export_scoped_paths(request, "")
    return {**request, "pending_write": {"kind": "dwg-export", "operation": "revit.export_dwg", "target": target,
            "content": request, "intent": "DWGEXPORT", "author": "archhub/canvas",
            "why": "Export reviewed DWG view set in registered workspace " + str(registration)}}


def revit_export(params: Mapping[str, object], feeds: Mapping[str, object]):
    if "_dwg_effect" in params:
        from .hook_decision import canvas_revit_grant
        effect = params["_dwg_effect"]
        grant = canvas_revit_grant("revit.export_dwg", effect)
        answer = _confirmed_write(_revit("revit.export_dwg", {**effect, "grant": grant,
                                  "mods_store": params.get("mods_store")}), "revit.export_dwg")
        files = answer.get("result")
        manifest = answer["receipt"].get("dwg_manifest")
        if not manifest or files != [str(Path(effect["path"]) / name) for name in sorted(manifest)]:
            raise ValueError("The DWG broker did not confirm the complete approved export set.")
        return {"out": files, "files": files, "receipt": answer["receipt"]}, "Exported DWG set"
    if params.get('_ifc_effect') is not None or params.get('format') == 'ifc':
        from .hook_decision import canvas_ifc_grant
        effect = params.get('_ifc_effect')
        if not isinstance(effect, dict):
            raise ValueError('Run IFC export through its Canvas approval.')
        request = {'project_id': params.get('project_id'), 'session': params.get('session'),
                   'document': params.get('document'), 'path': params.get('path'),
                   'version': params.get('version'), 'setup': _ifc_setup(params, feeds, {}), 'views': params.get('views')}
        if {**request, 'pending_write': effect.get('pending_write')} != effect:
            raise ValueError('IFC node parameters differ from the reviewed request.')
        grant = canvas_ifc_grant(effect)
        answer = _confirmed_write(_revit('revit.export_ifc', {**effect, 'grant': grant,
                                  'mods_store': params.get('mods_store')}), 'revit.export_ifc')
        files = answer.get('result')
        if not isinstance(files, list) or len(files) != 1 or files[0] != effect['path'] or not answer['receipt'].get('ifc_sha256'):
            raise ValueError('IFC export did not confirm its exact output and digest.')
        return {'files': files, 'receipt': answer['receipt'], 'out': files}, 'Exported IFC'
    raise ValueError("Run the export through its reviewed Canvas action.")


def text_ops(params: Mapping[str, object], feeds: Mapping[str, object]):
    op = _text(params, "operation", "replace").casefold()
    value = str(_wired(feeds, "text", "in", "value") if _wired(feeds, "text", "in", "value") is not None else params.get("text") or "")
    if op == "replace":
        out = value.replace(_text(params, "pattern"), _text(params, "replacement"))
    elif op == "split":
        out = value.split(_text(params, "separator", ","))
    elif op == "join":
        out = _text(params, "separator", ",").join(str(item) for item in _rows(_wired(feeds, "items", "in") or value))
    elif op == "format":
        out = _text(params, "template", "{value}").format(value=value, **{str(k): v for k, v in params.items()})
    elif op == "pad":
        out = value.rjust(int(params.get("width") or 0), _text(params, "fill", " ")[:1] or " ")
    else:
        raise ValueError("operation must be replace, split, join, format or pad")
    return {"text": out, "out": out}, "%s text" % op


_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_FUNCS = {"abs": abs, "min": min, "max": max, "round": round, "sqrt": math.sqrt, "floor": math.floor, "ceil": math.ceil}


def _compute(node: ast.AST, names: Mapping[str, object]) -> object:
    if isinstance(node, ast.Expression):
        return _compute(node.body, names)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return node.value
        raise ValueError("expression constants must be numbers")
    if isinstance(node, ast.Name):
        if node.id not in names:
            raise ValueError("unknown name %s" % node.id)
        return names[node.id]
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN:
        return _BIN[type(node.op)](_compute(node.left, names), _compute(node.right, names))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
        return _UNARY[type(node.op)](_compute(node.operand, names))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS:
        return _FUNCS[node.func.id](*[_compute(arg, names) for arg in node.args])
    raise ValueError("expression contains unsupported syntax")


def expression(params: Mapping[str, object], feeds: Mapping[str, object]):
    expr = _text(params, "expr") or _text(params, "expression")
    if not expr:
        raise ValueError("set expression")
    names = {str(k): v for k, v in params.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
    names.update({str(k): v for k, v in feeds.items() if isinstance(v, (int, float)) and not isinstance(v, bool)})
    for key in ("a", "b", "c", "x", "y"):
        try:
            names.setdefault(key, float(params[key]))
        except (KeyError, TypeError, ValueError):
            pass
    tree = ast.parse(expr, mode="eval")
    value = _compute(tree, names)
    return {"value": value, "out": value}, "%s = %s" % (expr, value)


def series(params: Mapping[str, object], feeds: Mapping[str, object]):
    start = float(params.get("start") or 0)
    step = float(params.get("step") or 1)
    count = int(params.get("count") or 10)
    if count < 0 or count > 100000:
        raise ValueError("count must be between 0 and 100000")
    values = [start + step * i for i in range(count)]
    return {"values": values, "out": values}, "%d value(s)" % len(values)


def slider(params: Mapping[str, object], feeds: Mapping[str, object]):
    low = float(params.get("min") or 0)
    high = float(params.get("max") or 1)
    step = float(params.get("step") or 0.1)
    value = float(params.get("value") if params.get("value") not in (None, "") else low)
    if high < low or step <= 0:
        raise ValueError("slider range is invalid")
    value = max(low, min(high, value))
    return {"value": value, "out": value}, "slider %s" % value


def approval_gate(params: Mapping[str, object], feeds: Mapping[str, object]):
    params = _params_with_wired_grant(params, feeds)
    value = _wired(feeds, "in", "value")
    operation = _text(params, "operation", "*")
    scope = _text(params, "scope", "revit.write")
    grant = params.get("grant") or params.get("approval") or params.get("permit")
    if not isinstance(grant, Mapping) or not grant.get("digest"):
        raise ValueError("approval required")
    operations = grant.get("operations")
    if isinstance(operations, str):
        operations = [operations]
    elif operations is None and grant.get("operation"):
        operations = [grant.get("operation")]
    if operation != "*" and operations is not None and operation not in operations:
        raise ValueError("approval grant does not cover %s" % operation)
    approved_scope = grant.get("approval_scope") or grant.get("scope")
    if approved_scope and approved_scope != scope:
        raise ValueError("approval grant scope does not cover %s" % scope)
    return {"out": value, "grant": dict(grant)}, "awaiting approved grant"


def remember(params: Mapping[str, object], feeds: Mapping[str, object]):
    text = _text(params, "text") or str(_wired(feeds, "in", "value") or "")
    if not text:
        raise ValueError("nothing to remember")
    from .pipeline_engines import _brain_call
    answer = _brain_call("brain.remember", {"text": text, "source": _text(params, "source", "nodeslib")})
    return {"out": answer}, "remembered"


def delegate_and_await(params: Mapping[str, object], feeds: Mapping[str, object]):
    if _WORKSHOP_DELEGATE is None:
        raise ValueError("Workshop delegate adapter is not bound")
    task = _text(params, "task") or str(_wired(feeds, "in", "value") or "")
    if not task:
        raise ValueError("set task")
    answer = _WORKSHOP_DELEGATE({"agent": _text(params, "agent"), "task": task, "timeout_s": params.get("timeout_s")})
    return {"out": answer}, "delegate answered"


def dry_run_diff(params: Mapping[str, object], feeds: Mapping[str, object]):
    before = _rows(_wired(feeds, "before", "in"))
    after = _rows(_wired(feeds, "after", "proposed")) or _rows(params.get("changes"))
    diff = {"before_count": len(before), "after_count": len(after), "changes": after}
    return {"diff": diff, "out": diff}, "%d proposed change(s), not applied" % len(after)


def host_health(params: Mapping[str, object], feeds: Mapping[str, object]):
    from .pipeline_engines import probe_connectors
    wanted = _text(params, "host").casefold()
    rows = [row for row in probe_connectors() if not wanted or wanted in (row.get("id", "") + " " + row.get("name", "")).casefold()]
    return {"out": rows}, "%d host row(s)" % len(rows)


def evidence_attach(params: Mapping[str, object], feeds: Mapping[str, object]):
    files = _rows(_wired(feeds, "files", "in") or params.get("files") or params.get("path"))
    records = []
    for item in files:
        path = Path(str(item))
        if not path.is_file():
            raise ValueError("evidence file does not exist: %s" % path)
        records.append({"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "bytes": path.stat().st_size})
    return {"evidence": records, "out": records}, "%d evidence file(s)" % len(records)


ENGINES = {
    "revit.export_dwg": revit_export,
    "revit.export_ifc": revit_export,
    "revit.elements_of_category": revit_elements_of_category,
    "revit.get_parameter": revit_get_parameter,
    "revit.set_parameter_by_name": revit_set_parameter,
    "revit.create_sheets": revit_create_sheets,
    "revit.renumber_rename": revit_renumber_rename,
    "text.ops": text_ops,
    "math.expression": expression,
    "math.series": series,
    "input.slider": slider,
    "approval.gate": approval_gate,
    "brain.remember": remember,
    "archhub.dry_run_diff": dry_run_diff,
    "host.health": host_health,
    "evidence.attach": evidence_attach,
}
