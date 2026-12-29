"""Engines for the node library cards that had none.

The library offered fifty-three cards and only twenty-two carried an
engine. Dropping any of the other thirty-one put a card in local React
state alone: Run never saw it, the graph never held it, and a reload threw
it away. A library that offers what it cannot run is a library that lies,
so the gap is closed here, from the engine side.

Every engine has the shape the pipeline already speaks: it takes
(parameters, feeds) and answers (outputs, display). A wire delivers into
the feed named "in" and is read from the output named "out"
(universal_pipeline binds exactly those two), so that is what these use.

Two laws hold across all of them.

Nothing is invented. An engine with no wired input answers empty and says
so on its card; it never manufactures rows to look busy. An engine that
changes only the stream says "stream only" on its card, because a founder
who reads "moved 40 walls" has the right to know whether Revit moved.

One meaning per operation. Where the stem evaluator already decides what
"where", "sort by", "group by", "if", "switch" and "loop" mean, these call
into it rather than keeping a second copy that will drift.
"""
from __future__ import annotations

from pathlib import Path
from typing import Mapping
import copy
import html
import json
import logging
import math
import os
import re

from .stem_graph_evaluation import (
    as_list,
    coerce_parameter,
    item_field,
    run_stem_operation,
)

_OPERATORS = (">=", "<=", "!=", "==", ">", "<")

_EMPTY_LIST = "nothing is wired in"

ENGINE_INTERFACE_ALIASES = {
    "shape.sort": {
        "source": {"out": "items_out"},
        "target": {"in": "items"},
    },
    "revit.elements_of_category": {
        "source": {"els": "elements"},
    },
    "revit.get_parameter": {
        "target": {"els": "elements", "name": "parameter"},
        "param": {"name": "parameter"},
    },
    "revit.set_parameter_by_name": {
        "target": {"els": "elements", "name": "parameter"},
        "param": {"name": "parameter"},
    },
    "revit.renumber_rename": {
        "source": {"els": "elements"},
        "target": {
            "els": "elements",
            "number_pattern": "number_format",
            "name_pattern": "name_format",
        },
        "param": {
            "number_pattern": "number_format",
            "name_pattern": "name_format",
        },
    },
}


def canonical_engine_interface(engine: object, side: str, name: object) -> object:
    """Map saved old interface names onto the current engine contract."""
    held = ENGINE_INTERFACE_ALIASES.get(str(engine or "").strip()) or {}
    aliases = held.get(side) or {}
    return aliases.get(name, name)


def canonical_engine_parameters(engine: object, params: Mapping[str, object]) -> dict:
    held = dict(params or {})
    aliases = (ENGINE_INTERFACE_ALIASES.get(str(engine or "").strip()) or {}).get("param") or {}
    for old, new in aliases.items():
        if old in held and new not in held:
            held[new] = held[old]
    return held


def _wired(feeds: Mapping[str, object], *names: str) -> object:
    """The first wired feed among the names the graph might have used."""
    for name in names or ("in",):
        if name in feeds and feeds[name] is not None:
            return feeds[name]
    return None


def _rows(feeds: Mapping[str, object]) -> list:
    """The wired stream as a list, or an empty list when nothing is wired."""
    held = _wired(feeds, "in", "items", "value")
    return [] if held is None else as_list(held)


def _text(params: Mapping[str, object], name: str, fallback: str = "") -> str:
    value = params.get(name)
    return fallback if value is None else str(value).strip()


def _number(params: Mapping[str, object], name: str, fallback: float) -> float:
    value = coerce_parameter(params.get(name))
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return fallback
    return float(value)


def _plain(text: str, label: str) -> str:
    """A field or value that cannot smuggle a comparison into a rule."""
    for operator in _OPERATORS:
        if operator in text:
            raise ValueError(
                "%s may not contain %r; use where parameter instead"
                % (label, operator)
            )
    return text


def _filter_by_rule(rows: list, rule: str, mode: str) -> tuple:
    produced, _shown = run_stem_operation(
        "shape.filter", {"predicate": rule, "mode": mode}, {"items": rows}
    )
    kept = produced["items_out"]
    return kept, "%d of %d rows - %s" % (len(kept), len(rows), rule)


# ------------------------------------------------------------- filter --

def filter_field(params: Mapping[str, object], feeds: Mapping[str, object]):
    """where type / where category / where level: rows whose field matches."""
    rows = _rows(feeds)
    if not rows:
        return {"out": []}, _EMPTY_LIST
    field = _plain(_text(params, "field"), "field")
    wanted = _plain(_text(params, "value"), "value")
    if not field:
        raise ValueError("set the field parameter to the field to match on")
    if not wanted:
        # No value yet is not a filter that keeps nothing: it is a filter
        # nobody has finished writing, and the card must say which.
        return {"out": list(rows)}, "%d rows - no %s value set yet" % (
            len(rows), field)
    mode = _text(params, "mode", "keep") or "keep"
    kept, shown = _filter_by_rule(rows, "item.%s == %s" % (field, wanted), mode)
    return {"out": kept}, shown


def filter_compare(params: Mapping[str, object], feeds: Mapping[str, object]):
    """where parameter: a declared comparison on one field."""
    rows = _rows(feeds)
    if not rows:
        return {"out": []}, _EMPTY_LIST
    field = _plain(_text(params, "field"), "field")
    operator = _text(params, "operator", "==") or "=="
    wanted = _plain(_text(params, "value"), "value")
    if operator not in _OPERATORS:
        raise ValueError("operator must be one of %s" % ", ".join(_OPERATORS))
    if not field:
        raise ValueError("set the field parameter to the parameter to test")
    mode = _text(params, "mode", "keep") or "keep"
    kept, shown = _filter_by_rule(
        rows, "item.%s %s %s" % (field, operator, wanted), mode
    )
    return {"out": kept}, shown


def filter_rule(params: Mapping[str, object], feeds: Mapping[str, object]):
    """where custom: the rule text the founder wrote, evaluated as declared.

    The card once promised an arbitrary JS predicate. This version does not
    run founder text as code, so a rule outside the declared comparisons is
    refused by name instead of being half-honoured.
    """
    rows = _rows(feeds)
    if not rows:
        return {"out": []}, _EMPTY_LIST
    rule = _text(params, "rule") or _text(params, "predicate")
    if not rule:
        raise ValueError(
            "set the rule parameter, for example: item.height > 3000")
    mode = _text(params, "mode", "keep") or "keep"
    kept, shown = _filter_by_rule(rows, rule, mode)
    return {"out": kept}, shown


def rule_check(params: Mapping[str, object], feeds: Mapping[str, object]):
    rows = _rows(feeds)
    if not rows:
        return {"out": []}, _EMPTY_LIST
    rule = _text(params, "rule") or _text(params, "predicate")
    if not rule:
        field = _plain(_text(params, "parameter") or _text(params, "field"), "parameter")
        operator = _text(params, "operator", "==") or "=="
        wanted = _plain(_text(params, "value"), "value")
        if operator not in _OPERATORS:
            raise ValueError("operator must be one of %s" % ", ".join(_OPERATORS))
        if not field:
            raise ValueError("set parameter, operator, and value")
        rule = "item.%s %s %s" % (field, operator, wanted)
    passed, _ = _filter_by_rule(rows, rule, "keep")
    failed, _ = _filter_by_rule(rows, rule, "drop")
    report = {
        "rule": rule,
        "passed": len(passed),
        "failed": len(failed),
        "total": len(rows),
    }
    return {"pass": passed, "fail": failed, "report": report, "out": report}, (
        "%d pass, %d fail" % (len(passed), len(failed)))


# ---------------------------------------------------------- transform --

def set_field(params: Mapping[str, object], feeds: Mapping[str, object]):
    """set parameter: write a value onto every row flowing through.

    This changes the stream, not the host. A downstream host engine is what
    puts a value into Revit, and the card says so rather than letting the
    founder read "set 40 walls" and believe the model changed.
    """
    rows = _rows(feeds)
    if not rows:
        return {"out": []}, _EMPTY_LIST
    field = _text(params, "field") or _text(params, "name")
    if not field:
        raise ValueError("set the field parameter to the parameter to write")
    value = coerce_parameter(params.get("value"))
    written = []
    for row in rows:
        if isinstance(row, Mapping):
            held = dict(row)
            held[field] = value
            written.append(held)
        else:
            written.append({"value": row, field: value})
    return {"out": written}, "%s set on %d rows - stream only" % (
        field, len(written))


def _coordinates(row: object):
    """The numbers this row carries as geometry, or None when it carries none.

    Two carried shapes reach here: a line as [x1, y1, x2, y2] in millimetres,
    and a point-bearing row with x / y (and optionally z).
    """
    if isinstance(row, (list, tuple)):
        numbers = [n for n in row if isinstance(n, (int, float))
                   and not isinstance(n, bool)]
        if len(numbers) >= 2 and len(numbers) == len(row):
            return [float(n) for n in row]
        return None
    if isinstance(row, Mapping):
        held = [row.get(axis) for axis in ("x", "y", "z")]
        present = [n for n in held if isinstance(n, (int, float))
                   and not isinstance(n, bool)]
        return [float(n) for n in present] if len(present) >= 2 else None
    return None


def _points_of(numbers: list) -> list:
    """Coordinates split into points: pairs for a line, one point otherwise."""
    if len(numbers) >= 4 and len(numbers) % 2 == 0:
        return [numbers[index:index + 2] for index in range(0, len(numbers), 2)]
    return [list(numbers)]


def _rewrite(row: object, points: list) -> object:
    """The row again, carrying the moved points in the shape it arrived in."""
    if isinstance(row, (list, tuple)):
        flat = [value for point in points for value in point]
        return list(flat[:len(row)])
    held = dict(row)
    axes = [axis for axis in ("x", "y", "z")
            if isinstance(row.get(axis), (int, float))
            and not isinstance(row.get(axis), bool)]
    point = points[0]
    for index, axis in enumerate(axes):
        if index < len(point):
            held[axis] = point[index]
    return held


def _mapped(rows: list, move_point) -> tuple:
    """Every row with its geometry moved; rows carrying none pass untouched."""
    out, touched = [], 0
    for row in rows:
        numbers = _coordinates(row)
        if numbers is None:
            out.append(row)
            continue
        moved = [move_point(point) for point in _points_of(numbers)]
        out.append(_rewrite(row, moved))
        touched += 1
    return out, touched


def _geometry_display(verb: str, touched: int, total: int) -> str:
    missed = total - touched
    tail = " - %d carry no coordinates" % missed if missed else ""
    return "%s %d of %d rows%s - stream only" % (verb, touched, total, tail)


def move(params: Mapping[str, object], feeds: Mapping[str, object]):
    """move: translate every wired coordinate by dx / dy / dz millimetres."""
    rows = _rows(feeds)
    if not rows:
        return {"out": []}, _EMPTY_LIST
    deltas = [_number(params, name, 0.0) for name in ("dx", "dy", "dz")]

    def shifted(point):
        return [value + deltas[index] if index < len(deltas) else value
                for index, value in enumerate(point)]

    out, touched = _mapped(rows, shifted)
    return {"out": out}, _geometry_display("moved", touched, len(rows))


def rotate(params: Mapping[str, object], feeds: Mapping[str, object]):
    """rotate: turn every wired coordinate about a centre, in degrees."""
    import math

    rows = _rows(feeds)
    if not rows:
        return {"out": []}, _EMPTY_LIST
    degrees = _number(params, "degrees", _number(params, "angle", 0.0))
    angle = math.radians(degrees)
    cx = _number(params, "cx", 0.0)
    cy = _number(params, "cy", 0.0)
    cosine, sine = math.cos(angle), math.sin(angle)

    def turned(point):
        x, y = point[0] - cx, point[1] - cy
        return [cx + x * cosine - y * sine,
                cy + x * sine + y * cosine] + list(point[2:])

    out, touched = _mapped(rows, turned)
    return {"out": out}, _geometry_display(
        "rotated %.4gdeg" % degrees, touched, len(rows))


def scale(params: Mapping[str, object], feeds: Mapping[str, object]):
    """scale: uniform or per-axis, about a centre."""
    rows = _rows(feeds)
    if not rows:
        return {"out": []}, _EMPTY_LIST
    uniform = _number(params, "factor", 1.0)
    factors = [_number(params, name, uniform) for name in ("sx", "sy", "sz")]
    centre = [_number(params, "cx", 0.0), _number(params, "cy", 0.0), 0.0]

    def stretched(point):
        return [centre[index] + (value - centre[index]) * factors[index]
                if index < 3 else value
                for index, value in enumerate(point)]

    out, touched = _mapped(rows, stretched)
    return {"out": out}, _geometry_display("scaled", touched, len(rows))


def group_by(params: Mapping[str, object], feeds: Mapping[str, object]):
    """group by: key to list, using the grouping the evaluator already holds."""
    rows = _rows(feeds)
    if not rows:
        return {"out": []}, _EMPTY_LIST
    field = _text(params, "by") or _text(params, "field")
    produced, shown = run_stem_operation(
        "shape.group", {"by": field}, {"items": rows})
    return {"out": produced["groups"]}, shown


def sort_by(params: Mapping[str, object], feeds: Mapping[str, object]):
    """sort by: ascending or descending on a key."""
    rows = _rows(feeds)
    if not rows:
        return {"out": []}, _EMPTY_LIST
    produced, shown = run_stem_operation(
        "shape.sort",
        {"by": _text(params, "by") or _text(params, "field"),
         "direction": _text(params, "direction", "asc") or "asc"},
        {"items": rows},
    )
    return {"out": produced["items_out"]}, shown


# ------------------------------------------------------------- logic --

def branch_if(params: Mapping[str, object], feeds: Mapping[str, object]):
    """if: the wired value leaves on ``out`` when the predicate holds and on
    ``false`` when it does not -- one side only, never both.

    A wired ``condition`` decides before the card's own rule does.
    """
    value = _wired(feeds, "in", "value")
    if value is None:
        return {}, _EMPTY_LIST
    condition = feeds.get("condition")
    if condition is None:
        rule = _text(params, "rule") or _text(params, "predicate")
        if rule:
            candidates = value if isinstance(value, list) else [value]
            passed, _shown = _filter_by_rule(candidates, rule, "keep")
            condition = bool(passed)
        else:
            condition = bool(value)
    produced, _shown = run_stem_operation(
        "control.if", {}, {"value": value, "condition": condition})
    if "true" in produced:
        return {"out": produced["true"]}, "true"
    return {"false": produced["false"]}, "false - value left on the false branch"


def branch_switch(params: Mapping[str, object], feeds: Mapping[str, object]):
    """switch: name the branch a key selects and pass the value along it."""
    value = _wired(feeds, "in", "value")
    if value is None:
        return {}, _EMPTY_LIST
    key = feeds.get("key")
    if key is None:
        key = _text(params, "key", "a") or "a"
    produced, shown = run_stem_operation(
        "control.switch", {"cases": _text(params, "cases", "a, b, c") or "a, b, c"},
        {"value": value, "key": key})
    taken = next(iter(produced))
    # ``out`` always carries the routed value; the named branch carries it
    # too, so a wire from a, b or c fires only when that case is taken.
    return {"out": produced[taken], taken: produced[taken]}, "branch %s" % (shown or taken)


def loop(params: Mapping[str, object], feeds: Mapping[str, object]):
    """loop: iterate a wired list, one item at a time, downstream."""
    rows = _rows(feeds)
    if not rows:
        return {"out": []}, _EMPTY_LIST
    produced, shown = run_stem_operation("control.foreach", {}, {"items": rows})
    return {"out": produced["results"], "each": produced["each"]}, shown


def merge(params: Mapping[str, object], feeds: Mapping[str, object]):
    """merge: concat the streams wired to ``in`` and ``b``; dedupe when asked."""
    rows = _rows(feeds)
    second = feeds.get("b")
    rows = rows + ([] if second is None else as_list(second))
    if not rows:
        return {"out": []}, _EMPTY_LIST
    joined = []
    for row in rows:
        joined.extend(row if isinstance(row, list) else [row])
    if _text(params, "mode", "concat") != "dedupe":
        return {"out": joined}, "%d items concatenated" % len(joined)
    produced, shown = run_stem_operation("shape.unique", {}, {"items": joined})
    return {"out": produced["items_out"]}, "%s of %d" % (shown, len(joined))


# ---------------------------------------------------------- annotate --

def add_text(params: Mapping[str, object], feeds: Mapping[str, object]):
    """add_text: one positioned text note, appended to the stream.

    A host engine downstream is what places it in a view. This produces the
    note; it does not claim to have drawn it.
    """
    text = _text(params, "text")
    if not text:
        return {"out": []}, "set the text parameter to the note to add"
    note = {
        "kind": "text", "text": text,
        "x": _number(params, "x", 0.0), "y": _number(params, "y", 0.0),
    }
    rows = _rows(feeds)
    return {"out": rows + [note]}, "1 note on %d rows - stream only" % len(rows)


def dimensions(params: Mapping[str, object], feeds: Mapping[str, object]):
    """create_dimensions: one measured dimension per wired line.

    The length is computed from the coordinates that arrived, in the
    millimetres the pipeline carries. Rows without two points produce no
    dimension, and the card counts them rather than padding the answer.
    """
    import math

    rows = _rows(feeds)
    if not rows:
        return {"out": []}, _EMPTY_LIST
    style = _text(params, "style", "aligned") or "aligned"
    if style not in ("aligned", "parallel", "baseline"):
        raise ValueError("style must be aligned, parallel or baseline")
    offset = _number(params, "offset", 0.0)
    measured = []
    for row in rows:
        numbers = _coordinates(row)
        if numbers is None or len(numbers) < 4:
            continue
        x1, y1, x2, y2 = numbers[:4]
        measured.append({
            "kind": "dimension", "style": style, "offset": offset,
            "x1": x1, "y1": y1, "x2": x2, "y2": y2,
            "length_mm": math.hypot(x2 - x1, y2 - y1),
        })
    missed = len(rows) - len(measured)
    tail = " - %d rows are not lines" % missed if missed else ""
    return {"out": measured}, "%d %s dimensions%s - stream only" % (
        len(measured), style, tail)


# ----------------------------------------------------------- compose --

def _columns_of(rows: list, declared: str) -> list:
    if declared:
        return [part.strip() for part in declared.split(",") if part.strip()]
    found: list = []
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        for key in row:
            if str(key) not in found:
                found.append(str(key))
    return found


def build_schedule(params: Mapping[str, object], feeds: Mapping[str, object]):
    """build_schedule: a table from the stream, columns read not invented."""
    rows = _rows(feeds)
    columns = _columns_of(rows, _text(params, "columns"))
    if not rows:
        return {"out": {"columns": columns, "rows": []}}, _EMPTY_LIST
    if not columns:
        return (
            {"out": {"columns": ["value"], "rows": [[row] for row in rows]}},
            "%d rows - 1 column (the stream carries no fields)" % len(rows),
        )
    table = [[item_field(row, column) for column in columns] for row in rows]
    return (
        {"out": {"columns": columns, "rows": table}},
        "%d rows x %d columns" % (len(table), len(columns)),
    )


def make_legend(params: Mapping[str, object], feeds: Mapping[str, object]):
    """make_legend: one entry per distinct symbol in the stream, with counts."""
    rows = _rows(feeds)
    if not rows:
        return {"out": []}, _EMPTY_LIST
    field = _text(params, "by") or _text(params, "field") or "type"
    produced, _shown = run_stem_operation(
        "shape.group", {"by": field}, {"items": rows})
    entries = [
        {"symbol": group["key"], "count": len(group["items"])}
        for group in produced["groups"]
    ]
    entries.sort(key=lambda entry: (-entry["count"], str(entry["symbol"])))
    return {"out": entries}, "%d legend entries by %s" % (len(entries), field)


# ------------------------------------------------------------ output --

def _local_output_path(path: str):
    """A destination the graph names must be a local file, never a share.

    Same law as the pipeline input guard: a graph is data anyone can hand
    you, and a UNC destination makes this process authenticate to a remote
    SMB host and write whatever it is told there.
    """
    from pathlib import Path

    text = str(path or "").strip()
    if not text:
        raise ValueError("set the path parameter to where the skill is saved")
    upper = text.upper()
    if text.startswith(("\\\\", "//")) or upper.startswith(
        ("\\\\?\\UNC", "SMB:", "FILE:")
    ):
        raise ValueError("path must be a local file, not a network share")
    return Path(text)


def save_skill(params: Mapping[str, object], feeds: Mapping[str, object]):
    """save_skill: template this run as a skill file the agents already read.

    The front matter matches what skills_catalogue parses, so a skill saved
    here is found by the same node that lists every other one.
    """
    held = _wired(feeds, "in", "value")
    destination = _local_output_path(_text(params, "path"))
    if held is None:
        # Writing an empty skill would put a lie on disk that every agent
        # afterwards reads back as if it were work.
        return {"out": ""}, "nothing is wired in - nothing saved"
    name = _text(params, "name") or destination.parent.name or "saved-run"
    description = _text(params, "description") or "Saved from an ArchHub run."
    body = held if isinstance(held, str) else repr(held)
    document = chr(10).join([
        "---", "name: %s" % name, "description: %s" % description, "---", "",
        "# %s" % name, "", body, "",
    ])
    overwrite = str(params.get("overwrite") or "").strip().lower() == "true"
    if destination.exists() and not overwrite:
        raise ValueError(
            "%s already exists; set overwrite to true to replace it"
            % destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(document, encoding="utf-8")
    return {"out": str(destination)}, "%s - %d chars" % (name, len(document))


VALUATION_METHODS = ('TOPSIS', 'Weighted sum')


def weighted_valuation(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Weighted min/max normalization of actual wired rows, with typed criteria."""
    rows = _rows(feeds)
    if not rows:
        return {'out': []}, _EMPTY_LIST
    criteria = feeds.get('criteria', params.get('criteria', []))
    if isinstance(criteria, str):
        criteria = json.loads(criteria)
    if type(criteria) is not list or not criteria:
        raise ValueError('Criteria must be a nonempty list of field, weight and direction records')
    for criterion in criteria:
        if (type(criterion) is not dict or set(criterion) != {'field','weight','direction'}
                or type(criterion['field']) is not str or not criterion['field'].strip()
                or type(criterion['weight']) not in (int,float)
                or not math.isfinite(criterion['weight']) or criterion['weight'] < 0
                or criterion['direction'] not in ('minimize','maximize')):
            raise ValueError('Each criterion needs a field, finite nonnegative weight and minimize/maximize direction')
    method = str(feeds.get('method') or params.get('method') or 'Weighted sum')
    if method not in VALUATION_METHODS:
        raise ValueError('Choose one of: ' + ', '.join(VALUATION_METHODS))
    topsis = method == 'TOPSIS'
    total = sum(c['weight'] for c in criteria)
    if not math.isfinite(total) or total <= 0 or len({c['field'] for c in criteria}) != len(criteria):
        raise ValueError('Criteria must be unique and have a positive finite total weight')
    columns = []
    for criterion in criteria:
        values = [row.get(criterion['field']) if type(row) is dict else None for row in rows]
        if any(type(value) not in (int,float) or not math.isfinite(value) for value in values):
            raise ValueError('Every selected row must contain finite numeric criterion values')
        low, high = min(values), max(values)
        width = high - low
        if not math.isfinite(width):
            raise ValueError('Criterion range exceeds finite numeric limits')
        if topsis:
            norm = math.sqrt(sum(value * value for value in values))
            weighted = [value / norm * (criterion['weight']/total) if norm else 0.0 for value in values]
            best, worst = (min, max) if criterion['direction'] == 'minimize' else (max, min)
            columns.append((weighted, best(weighted), worst(weighted)))
            continue
        normalized = [(value-low)/width if width else 1.0 for value in values]
        if criterion['direction'] == 'minimize' and width:
            normalized = [1-value for value in normalized]
        columns.append([value * (criterion['weight']/total) for value in normalized])
    if topsis:
        # TOPSIS (Hwang and Yoon): closeness to the ideal option and distance from the worst, 0..1.
        def closeness(index):
            near = math.sqrt(sum((v[index] - b) ** 2 for v, b, _w in columns))
            far = math.sqrt(sum((v[index] - w) ** 2 for v, _b, w in columns))
            return far / (near + far) if near + far else 1.0
        scored = [{**row,'score':closeness(index)} for index,row in enumerate(rows)]
    else:
        scored = [{**row,'score':sum(column[index] for column in columns)} for index,row in enumerate(rows)]
    scored.sort(key=lambda row:row['score'], reverse=True)
    return {'out':[{**row,'rank':index+1} for index,row in enumerate(scored)]}, 'Scored %d linked rows' % len(rows)


LIBRARY_ENGINES = {
    'research.weighted': weighted_valuation,
    "library.filter_field": filter_field,
    "library.filter_compare": filter_compare,
    "library.filter_rule": filter_rule,
    "library.rule_check": rule_check,
    "library.set_field": set_field,
    "library.move": move,
    "library.rotate": rotate,
    "library.scale": scale,
    "library.group_by": group_by,
    "library.sort_by": sort_by,
    "library.if": branch_if,
    "library.switch": branch_switch,
    "library.loop": loop,
    "library.merge": merge,
    "library.add_text": add_text,
    "library.dimensions": dimensions,
    "library.build_schedule": build_schedule,
    "library.make_legend": make_legend,
    "library.save_skill": save_skill,
}

STEM_RUN_ENGINES = frozenset({
    "data.constant", "data.list", "input.parameter", "output.parameter",
    "watch.preview", "trigger.emit", "control.if", "control.foreach",
    "control.switch", "control.merge", "shape.filter", "shape.map",
    "shape.sort", "shape.group", "shape.unique", "shape.pluck",
    "shape.count", "shape.slice", "shape.flatten", "shape.concat",
    "note", "reroute", "ai.master", "skill.wrap",
})


def engine_runs(engine: str, pipeline_engines=None) -> bool:
    """True when a listed card is executable by the stem, effect, skill or thing runner."""
    name = str(engine or "").strip()
    if name in STEM_RUN_ENGINES or name in {"skill", "param.value", "data.dataset", "data.field"}:
        return True
    if pipeline_engines is not None and name in pipeline_engines:
        return True
    try:
        from .canvas_documents import THING_ENGINES
    except Exception:  # noqa: BLE001 - catalogue typing must not depend on a half-imported canvas
        return False
    return name in THING_ENGINES

# Which library card each engine answers, and the parameters that card is
# placed with. The studio owner reads this to give every listed item an
# engine; until it does, these cards still vanish when they are dropped.
LIBRARY_ITEM_ENGINES = {
    "f_type": {"engine": "shape.filter",
               "params": {"predicate": "item.type == ''", "mode": "keep"}},
    "f_cat": {"engine": "shape.filter",
              "params": {"predicate": "item.category == ''", "mode": "keep"}},
    "f_level": {"engine": "shape.filter",
                "params": {"predicate": "item.level == ''", "mode": "keep"}},
    "f_param": {"engine": "shape.filter",
                "params": {"predicate": "item.parameter == ''", "mode": "keep"}},
    "f_pred": {"engine": "shape.filter",
               "params": {"predicate": "", "mode": "keep"}},
    "t_setp": {"engine": "library.set_field",
               "params": {"field": "", "value": ""}},
    "t_move": {"engine": "library.move",
               "params": {"dx": "0", "dy": "0", "dz": "0"}},
    "t_rot": {"engine": "library.rotate",
              "params": {"degrees": "0", "cx": "0", "cy": "0"}},
    "t_scale": {"engine": "library.scale",
                "params": {"factor": "1", "cx": "0", "cy": "0"}},
    "t_group": {"engine": "shape.group", "params": {"by": ""}},
    "t_sort": {"engine": "shape.sort",
               "params": {"by": "", "direction": "asc"}},
    "l_if": {"engine": "control.if", "params": {"condition": ""}},
    "l_switch": {"engine": "control.switch", "params": {"key": "a", "cases": "a, b, c"}},
    "l_loop": {"engine": "control.foreach", "params": {}},
    "l_merge": {"engine": "control.merge", "params": {}},
    "a_text": {"engine": "library.add_text",
               "params": {"text": "", "x": "0", "y": "0"}},
    "a_dims": {"engine": "library.dimensions",
               "params": {"style": "aligned", "offset": "0"}},
    "c_sched": {"engine": "library.build_schedule", "params": {"columns": ""}},
    "c_legend": {"engine": "library.make_legend", "params": {"by": "type"}},
    "o_skill": {"engine": "library.save_skill",
                "params": {"path": "", "name": "", "description": ""}},
}

# Cards this module deliberately leaves without an engine: each needs a host
# write or a model this version does not carry, and inventing an answer for
# them is exactly the defect being fixed. Grey them out; do not fake them.
LIBRARY_ITEMS_WITHOUT_ENGINE = {
    "a_tags": "needs host element ids and leader placement",
    "a_rooms": "needs host room boundaries",
    "c_sheet": "needs a host sheet and viewport placement",
    "i_think": "needs a model call this build does not wire",
    "i_vis": "needs a vision model call this build does not wire",
    "i_match": "needs the brain skill matcher wired as an engine",
    "i_embed": "needs an embedding model call this build does not wire",
    "o_pdf": "needs the host print pipeline",
    "o_spk": "Speckle Manager is installed but no wire exists in this build",
    "o_email": "sending mail is the founder action, not the graph action",
    "o_notify": "needs a desktop notification surface this build does not carry",
}


# ------------------------------------------------------------ five more --
# Five cards that had no engine get one from what this build already has:
# the model route (think), the skills catalogue (match_skill), the brain
# recall (embed), the open Outlook (draft_email) and the tray (notify).

# How long one model call may hold the canvas (the pipeline runs under the
# app's mutation lock). Raise it per card with the timeout_s parameter.
MODEL_CALL_SECONDS = 30.0

_NOTIFY_SURFACE: list = []


def set_notify_surface(surface) -> None:
    """The desktop surface a notification lands on; the launcher registers its tray."""
    _NOTIFY_SURFACE[:] = [surface]


def _wired_text(feeds: Mapping[str, object]) -> str:
    import json
    held = _wired(feeds, "in", "text", "value")
    if held is None:
        return ""
    if isinstance(held, str):
        return held
    return json.dumps(held, default=str)[:12000]


# Model cards whose blank "model" row the pipeline run fills from the graph's
# composer pick (universal_pipeline.run_universal_pipeline) before it runs.
MODEL_PICK_ENGINES = frozenset({"library.think", "library.vision"})


def _model_route(params: Mapping[str, object]) -> str:
    """The card's model (the graph pick when it was blank), else the declared env route."""
    import os
    return _text(params, "model") or os.environ.get("ARCHHUB_AGENT_MODEL", "").strip()


def think(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Reason with the picked model over the wired stream; never a hidden default."""
    from . import model_router
    from .agent_composer import NO_MODEL_CHOSEN
    route = _model_route(params)
    if not route:
        return {"out": []}, NO_MODEL_CHOSEN
    prompt = _text(params, "prompt")
    context = _wired_text(feeds)
    if not prompt and not context:
        return {"out": []}, "nothing to think about: no prompt, nothing wired in"
    messages = [
        {"role": "system", "content": "You are ArchHub. Be terse and technical. Units: millimetres."},
        {"role": "user", "content": (prompt + chr(10) + chr(10) + context).strip()},
    ]
    try:
        # The pipeline runs under the app's one mutation lock, so a model call
        # holds the canvas while it waits: bounded, and the founder can raise
        # it on the card when he means to wait (audit 2026-09-07).
        answer = model_router.route_chat(
            route, messages, max_tokens=int(_number(params, "max_tokens", 600)),
            timeout=max(5.0, min(_number(params, "timeout_s", MODEL_CALL_SECONDS), 120.0)))
    except Exception as refused:
        return {"out": []}, "%s refused: %s" % (route, str(refused)[:160])
    text = str(answer.get("text") or "") if isinstance(answer, Mapping) else str(answer)
    return {"out": text}, "%s answered (%d chars)" % (route, len(text))


def match_skill(params: Mapping[str, object], feeds: Mapping[str, object]):
    """The saved skills whose name or description share words with the intent."""
    import re
    from .pipeline_engines import skills_catalogue
    intent = _text(params, "intent") or _wired_text(feeds)
    if not intent:
        return {"out": []}, "no intent given, nothing wired in"
    outputs, _said = skills_catalogue({}, {})
    words = set(re.findall(r"[a-z0-9]+", intent.casefold())) - {"a", "an", "the", "in", "of", "to", "for"}
    scored = []
    for row in as_list(outputs.get("out")):
        hay = ("%s %s" % (item_field(row, "name"), item_field(row, "description"))).casefold()
        hits = sum(1 for word in words if word in hay)
        if hits:
            scored.append((hits, str(item_field(row, "name")), row))
    scored.sort(key=lambda entry: (-entry[0], entry[1]))
    count = max(1, int(_number(params, "count", 3)))
    top = [dict(row, score=hits) for hits, _name, row in scored[:count]]
    if not top:
        return {"out": []}, "no saved skill shares a word with that intent"
    return {"out": top}, "%d skill(s) by word overlap, not a model: %s" % (
        len(top), ", ".join(str(row["name"]) for row in top))


def embed(params: Mapping[str, object], feeds: Mapping[str, object]):
    """What the brain recalls for a query: its own similarity search, not ours."""
    import json
    from .pipeline_engines import BrainSilent, _brain_call
    query = _text(params, "query") or _wired_text(feeds)
    if not query:
        return {"out": []}, "no query, nothing wired in"
    try:
        answer = str(_brain_call("brain.context", {"prompt": query}))
    except BrainSilent as silence:
        return {"out": []}, "no recall: %s" % silence
    try:
        parsed = json.loads(answer)
    except ValueError:
        parsed = None
    rows = []
    if isinstance(parsed, Mapping):
        for key in ("facts", "results", "hits", "context", "items"):
            if isinstance(parsed.get(key), list):
                rows = parsed[key]
                break
    elif isinstance(parsed, list):
        rows = parsed
    if rows:
        return {"out": rows}, "%d recalled fact(s) for %r" % (len(rows), query[:40])
    return {"out": answer}, "the brain answered in prose, not rows"


def notify(params: Mapping[str, object], feeds: Mapping[str, object]):
    """A desktop notification through the surface the app registered (its tray)."""
    # notice_title, not title: every placed card already holds its own title
    # property, so a "title" parameter could never be created (2026-09-24).
    title = _text(params, "notice_title") or "ArchHub"
    message = _text(params, "message") or _wired_text(feeds)
    if not message:
        return {"out": []}, "nothing to say: no message, nothing wired in"
    if not _NOTIFY_SURFACE:
        return {"out": message}, "no desktop surface registered; the app registers its tray at boot"
    try:
        _NOTIFY_SURFACE[0](title, message)
    except Exception as failed:
        return {"out": message}, "the desktop refused: %s" % failed
    return {"out": message}, "sent to the desktop tray: %s" % message[:60]


def _open_outlook():
    """The OPEN Outlook, or None; this never launches it."""
    from .host_brokers import _com_alive, _outlook_application
    if not _com_alive("Outlook.Application"):
        return None
    return _outlook_application()


_OUTLOOK = [_open_outlook]


def _draft_url_labels(content):
    import html
    from html.parser import HTMLParser

    class Links(HTMLParser):
        def __init__(self):
            super().__init__()
            self.lines = content.split('\n')
            self.pending = None
            self.replacements = []

        def source_position(self):
            line, column = self.getpos()
            return sum(len(part) + 1 for part in self.lines[:line - 1]) + column

        def handle_startendtag(self, tag, attrs):
            if tag == 'a':
                raise ValueError('self-closing draft links are not supported')

        def handle_starttag(self, tag, attrs):
            if tag == 'a':
                href = next((value for name, value in attrs if name == 'href'), None)
                if href is not None:
                    if self.pending is not None:
                        raise ValueError('nested draft links are not supported')
                    self.pending = (self.source_position() + len(self.get_starttag_text()), href)

        def handle_endtag(self, tag):
            if tag == 'a' and self.pending is not None:
                start, href = self.pending
                self.replacements.append((start, self.source_position(), html.escape(href)))
                self.pending = None

    parser = Links()
    parser.feed(content)
    parser.close()
    if parser.pending is not None:
        raise ValueError('draft link needs a closing anchor tag')
    for start, end, label in reversed(parser.replacements):
        content = content[:start] + label + content[end:]
    return content


# House format, binding since 2026-10-14: the letter sits inside his signature
# skeleton. One greeting, one close, one font. A broken draft is not saved.
_HOUSE_STYLE = 'font-family:Calibri;font-size:11pt;color:#1F497D'
_HOUSE_CLOSE = 'Thank you and best regards'
_HOUSE_GREETING = 'Dear,'


def _house_style(tag: str) -> bool:
    return re.search(
        r'(?i)font-family\s*:\s*[\'"]?Calibri[\'"]?\s*;\s*font-size\s*:\s*11pt\s*;\s*color\s*:\s*#1F497D\b',
        tag,
    ) is not None


# Word splits words across CR/LF, &nbsp; and tags; match the words, not the bytes.
_GAP = r'(?:\s|&nbsp;|&#160;|&#xa0;|\xa0|<[^>]+>)'
_GREETING_RE = re.compile(r'Dear%s*,' % _GAP, re.I)
_CLOSE_RE = re.compile((_GAP + '+').join(map(re.escape, _HOUSE_CLOSE.split())), re.I)


def _outside_comments(pattern, html: str) -> list:
    found = []
    for match in pattern.finditer(html):
        comment = html.rfind('<!--', 0, match.start())
        if comment == -1 or html.rfind('-->', 0, match.start()) > comment:
            found.append(match)
    return found


def _greeting_match(html: str):
    found = _outside_comments(_GREETING_RE, html)
    return found[0] if found else None


def _greeting_index(html: str) -> int:
    match = _greeting_match(html)
    return match.start() if match else -1


def _has_house_skeleton(html: str) -> bool:
    return bool(_greeting_match(html)) and bool(_outside_comments(_CLOSE_RE, html))


def _strip_vml(html: str) -> str:
    """Drop Word's VML picture copies (they keep the local file path); keep the plain <img>."""
    html = re.sub(r'(?is)<!--\[if gte vml 1\]>.*?<!\[endif\]-->', '', html)
    return re.sub(r'(?i)<!\[if !vml\]>|<!\[endif\]>', '', html)


def _reply_header_at(html: str) -> int:
    """Where Outlook's quoted original starts (its From: header block), or -1."""
    match = re.search(r'(?i)<b\b[^>]*>(?:\s|<[^>]+>)*From:', html)
    if match is None:
        return -1
    block = html.rfind('<div', 0, match.start())
    if block != -1 and not _visible_mail_text(html[block:match.start()]).strip():
        return block
    return match.start()


def _visible_mail_text(html: str) -> str:
    html = re.sub(r'(?is)<(script|style|head)\b[^>]*>.*?</\1>', ' ', html)
    html = re.sub(r'(?is)<!--.*?-->', ' ', html)
    html = re.sub(r'(?is)<[^>]+>', ' ', html)
    html = html.replace('\xa0', ' ')
    html = re.sub(r'(?i)&nbsp;|&#160;|&#xa0;', ' ', html)
    return html


def _house_line(text: str, *, body: bool = False) -> str:
    marker = ' data-archhub-body="1"' if body else ''
    return '<div%s style="%s">%s</div>' % (marker, _HOUSE_STYLE, text)


def _insert_after_greeting(signature: str, styled: str) -> str:
    match = _greeting_match(signature)
    if match is None:
        return styled + signature
    after = match.end()
    tag = re.match(r'(?is)\s*(?:</[^>]+>\s*)+', signature[after:])
    if tag:
        after += tag.end()
    return signature[:after] + styled + signature[after:]


def _compose_house(signature: str, content: str) -> str:
    """Put the letter inside Dear, / Thank you and best regards, never above it."""
    styled = _house_line(content, body=True)
    if signature and _has_house_skeleton(signature):
        if '{{body}}' in signature:
            return signature.replace('{{body}}', styled)
        return _insert_after_greeting(signature, styled)
    tail = ''
    if signature:
        tail = re.sub(r'(?i)</?(?:html|body)\b[^>]*>', '', signature.replace('{{body}}', ''))
    return '<html><body>' + _house_line(_HOUSE_GREETING) + styled + _house_line(
        _HOUSE_CLOSE + ',') + tail + '</body></html>'


def _house_draft_error(composed: str) -> str:
    """Named refusal. Empty means the skeleton is intact and may be saved."""
    closes = _outside_comments(_CLOSE_RE, composed)
    if len(closes) != 1:
        return 'double-close' if closes else 'missing-close'
    greeting = _greeting_match(composed)
    if greeting is None:
        return 'missing-greeting'
    if len(_outside_comments(_GREETING_RE, composed)) > 1:
        return 'double-greeting'
    if _visible_mail_text(composed[:greeting.start()]).strip():
        return 'text-above-greeting'
    middle = composed[greeting.end():closes[0].start()]
    match = re.search(r'<div\b[^>]*data-archhub-body="1"[^>]*>', middle, re.I)
    if match is None or not _house_style(match.group(0)):
        return 'body-outside-skeleton'
    return ''


# Classic Outlook names its default signatures here (Mail > Signatures: new messages / replies-forwards).
_SIGNATURE_KEYS = tuple(r'Software\Microsoft\Office\%s\Common\MailSettings' % v for v in ('16.0', '15.0'))


def default_signature(root: Path, reply: bool) -> str:
    """His own default Outlook signature name, so every draft sits inside his house style with no parameter.
    The profile's choice for new mail or replies first; else the only saved signature; else none."""
    names = []
    if os.name == 'nt':  # elsewhere there is no Outlook profile to read
        import winreg
        for path in _SIGNATURE_KEYS:
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
                    for value in (('ReplySignature', 'NewSignature') if reply else ('NewSignature',)):
                        try:
                            data = winreg.QueryValueEx(key, value)[0]
                        except OSError:
                            continue
                        if isinstance(data, bytes):
                            data = data.decode('utf-16-le', 'ignore')
                        names.append(str(data).strip('\x00 '))
            except OSError:
                continue
    for name in names:
        if name and Path(name).name == name and (root / (name + '.htm')).is_file():
            return name
    saved = sorted(root.glob('*.htm')) if root.is_dir() else []
    return saved[0].stem if len(saved) == 1 else ''


def draft_email(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Save a house-format draft; sending is deliberately not an operation.

    The body sits inside Dear, / Thank you and best regards, in Calibri 11 #1F497D.
    A second close, or any text above the greeting, is a named error and is not saved.
    """
    import html
    import os
    import re
    from pathlib import Path
    from .clean_office_adapter import coordination_arguments
    params = coordination_arguments('library.draft_email', params, feeds)
    to = str(params['to'])
    subject = str(params['subject'] or 'From ArchHub')
    if params['subject_case'] == 'UPPER':
        subject = subject.upper()
    elif params['subject_case'] != 'preserve':
        raise ValueError('subject_case must be UPPER or preserve')
    body = str(params['body'] or _wired_text(feeds))
    if not body:
        return {"out": []}, "nothing to write: no body, nothing wired in"
    if params['reply_to'] and params['forward_of']:
        raise ValueError('choose reply_to or forward_of')
    if params['body_format'] not in ('html', 'text'):
        raise ValueError('body_format must be text or html')
    content = body if params['body_format'] == 'html' else '<p>' + html.escape(body).replace('\n', '<br>') + '</p>'
    content = _draft_url_labels(content)
    signature = ''
    signature_assets = []
    root = Path(params['signature_dir'] or Path(os.environ.get('APPDATA', '')) / 'Microsoft' / 'Signatures')
    name = str(params['signature'] or default_signature(root, bool(params['reply_to'] or params['forward_of'])))
    if name:
        if Path(name).name != name or '/' in name or '\\' in name:
            raise ValueError('signature must be a saved signature name')
        raw = (root / (name + '.htm')).read_bytes()
        charset = re.search(rb'charset\s*=\s*[\"\x27]?([a-zA-Z0-9_-]+)', raw)
        signature = _strip_vml(raw.decode(charset[1].decode('ascii') if charset else 'utf-8-sig'))
        from urllib.parse import unquote
        def signature_image(match):
            source = html.unescape(match[3])
            if re.match(r'(?i)^(https?:|data:|cid:)', source):
                return match[0]
            image = (root / unquote(source.replace('\\', '/'))).resolve()
            if not image.is_relative_to(root.resolve()) or not image.is_file():
                raise ValueError('saved signature image is missing or outside its folder')
            cid = 'archhub-signature-%d@local' % len(signature_assets)
            signature_assets.append((image, cid))
            return match[1] + match[2] + 'cid:' + cid + match[2]
        signature = re.sub(r'(<img\b[^>]*\bsrc\s*=\s*)([\"\x27])([^\"\x27]+)\2',
                           signature_image, signature, flags=re.I)
    attachments = [Path(p).resolve() for p in params['attachments']]
    if any(not path.is_file() for path in attachments):
        raise ValueError('draft attachment does not exist')
    app = _OUTLOOK[0]()
    if app is None:
        return {"out": []}, "Outlook is not open; the draft needs it open"
    try:
        original = None
        reference = params['reply_to'] or params['forward_of']
        if reference:
            namespace = app.GetNamespace('MAPI')
            original = (namespace.GetItemFromID(reference, params['store_id']) if params['store_id']
                        else namespace.GetItemFromID(reference))
        mail = (original.ReplyAll() if params['reply_to'] else original.Forward()) if original is not None else app.CreateItem(0)
        if not signature and original is None and getattr(mail, 'GetInspector', None) is not None:
            signature = str(getattr(mail, 'HTMLBody', '') or '')
        quoted = str(getattr(mail, 'HTMLBody', '') or '') if original is not None else ''
        header_at = _reply_header_at(quoted)
        if header_at > 0 and _visible_mail_text(quoted[:header_at]).strip():
            # Outlook put its own reply signature above the quote: one skeleton only.
            head = quoted[:header_at]
            if not signature and _has_house_skeleton(head):
                signature = head + '</body></html>'
            styles = re.search(r'(?is)<head\b.*?</head>', head)
            quoted = (styles.group(0) if styles else '') + quoted[header_at:]
        if to:
            mail.To = to
        if params['cc']:
            mail.CC = str(params['cc'])
        if original is not None and not params['subject']:
            subject = str(mail.Subject)
            if params['subject_case'] == 'UPPER':
                subject = subject.upper()
        mail.Subject = subject
        mail.BodyFormat = 2
        composed = _compose_house(signature, content)
        if not re.search(r'<body\b', composed, flags=re.I):
            composed = '<html><body>' + composed + '</body></html>'
        problem = _house_draft_error(composed)
        if problem:
            return {"out": [], "ok": False, "error": problem}, problem
        if quoted:
            quoted = re.sub(r'</?(?:html|body)\b[^>]*>', '', quoted, flags=re.I)
            composed = re.sub(r'</body>', lambda _: '<br>' + quoted + '</body>', composed, count=1, flags=re.I)
        mail.HTMLBody = composed
        for path in attachments:
            mail.Attachments.Add(str(path))
        for image, cid in signature_assets:
            attached = mail.Attachments.Add(str(image))
            attached.PropertyAccessor.SetProperty('http://schemas.microsoft.com/mapi/proptag/0x3712001F', cid)
        mail.Save()
        if params['show']:
            mail.Display()
    except Exception as failed:
        return {"out": [], 'ok': False, 'reason': str(failed)}, "Outlook refused the draft: %s" % failed
    return {"out": {"to": str(mail.To), "subject": subject, "chars": len(body),
                    'id': str(mail.EntryID), 'draft_only': True}}, 'draft saved in Outlook; you send it'


LIBRARY_ENGINES.update({
    "library.think": think,
    "library.match_skill": match_skill,
    "library.embed": embed,
    "library.notify": notify,
    "library.draft_email": draft_email,
})

LIBRARY_ITEM_ENGINES.update({
    "i_think": {"engine": "library.think",
                "params": {"prompt": "", "model": "", "max_tokens": "600"}},
    "i_match": {"engine": "library.match_skill",
                "params": {"intent": "", "count": "3"}},
    "i_embed": {"engine": "library.embed", "params": {"query": ""}},
    "o_email": {"engine": "library.draft_email",
                "params": {"to": "", "subject": "", "body": ""}},
    "o_notify": {"engine": "library.notify",
                 "params": {"notice_title": "ArchHub", "message": ""}},
})
for _wired_now in ("i_think", "i_match", "i_embed", "o_email", "o_notify"):
    LIBRARY_ITEMS_WITHOUT_ENGINE.pop(_wired_now, None)

LIBRARY_ITEM_ENGINES.update({
    "tool_studio": {"engine": "tool.studio",
                    "params": {"tool": "studio"}},
    "tool_workshop": {"engine": "tool.workshop",
                      "params": {"tool": "workshop", "stale_claim_after_idle_minutes": "30",
                                 "archive_after_idle_days": "20", "tick_cadence_minutes": 5,
                                 "backup_count": 3, "backup_budget_bytes": 34359738368,
                                 "recovery_timeout_seconds": 30,
                                 "instance_retry_ms": 500,
                                 "preflight_database_ms": 1000,
                                 "broker_start_ms": 60000,
                                 "assistant_setup_ms": 10000,
                                 "home_load_ms": 5000,
                                 "refusal_poll_ms": 200,
                                 "quit_watchdog_ms": 3000,
                                 "account_http_ms": 25000,
                                 "program_wait_ms": 2000,
                                 "session_minimum_validity_seconds": 5,
                                 "session_poll_ms": 5000,
                                 "worker_join_ms": 5000,
                                 "host_stop_ms": 1000,
                                 "host_cancel_ms": 10,
                                 "mutation_poll_ms": 100,
                                 "desktop_refresh_ms": 5000,
                                 "archive_step_ms": 2000,
                                 "cloud_shutdown_ms": 1000,
                                 "update_shutdown_ms": 6000,
                                 "export_release_ms": 1000,
                                 "toast_visible_ms": 6000,
                                 "voice_hold_ms": 300,
                                 "model_request_ms": 90000,
                                 "model_cli_request_ms": 240000,
                                 "keep_running_in_tray": True,
                                 "update_check_interval_minutes": 30, "update_idle_minutes": 15,
                                 "update_auto_apply_on_quit": True,
                                 "update_preview_channel": False,
                                 "update_install_when_idle": True, "forget_idle_agents_hours": 72, "log_keep_days": 14, "cache_limit_gb": 4,
                                 "conversation_retention_days": 20}},
    "tool_brain": {"engine": "tool.brain",
                   "params": {"tool": "brain"}},
    "tool_baboom": {"engine": "tool.baboom",
                    "params": {"tool": "baboom", "start_with_archhub": True}},
    "tool_connectors": {"engine": "tool.connectors",
                        "params": {"tool": "connectors"}},
    "tool_cloud": {"engine": "tool.cloud",
                   "params": {"tool": "cloud"}},
})


def vision(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Read a sketch or screenshot with the picked model (agent_parity_tools.look, the one vision call)."""
    from pathlib import Path
    from .agent_composer import NO_MODEL_CHOSEN
    from .agent_parity_tools import IMAGE_TYPES, look
    from .pipeline_engines import _local_input_path
    route = _model_route(params)
    if not route:
        return {"out": []}, NO_MODEL_CHOSEN
    held = _wired(feeds, "in", "image_path", "path")
    try:
        path = _local_input_path(_text(params, "image_path") or (held if isinstance(held, str) else ""), label="image_path")
    except ValueError as missing:
        return {"out": []}, str(missing)
    kind = IMAGE_TYPES.get(Path(path).suffix.lower())
    if not kind:
        return {"out": []}, "not an image this card reads: %s" % Path(path).name
    raw = Path(path).read_bytes()
    if len(raw) > 8_000_000:
        return {"out": []}, "image too large for a model call: %.1f MB (8 MB is the ceiling)" % (len(raw) / 1e6)
    prompt = _text(params, "prompt") or (
        "Describe this architectural drawing: rooms, walls, openings, and any "
        "dimensions or text you can read. Millimetres. Be terse.")
    try:
        text, _route = look([(kind, raw)], prompt, route, int(_number(params, "max_tokens", 600)),
                            max(5.0, min(_number(params, "timeout_s", MODEL_CALL_SECONDS), 120.0)))
    except Exception as refused:
        return {"out": []}, "%s refused: %s" % (route, str(refused)[:160])
    return {"out": text, "image_path": path}, "%s read %s (%d chars)" % (route, Path(path).name, len(text))


LIBRARY_ENGINES["library.vision"] = vision
LIBRARY_ITEM_ENGINES["i_vis"] = {"engine": "library.vision",
                                 "params": {"image_path": "", "prompt": "", "model": "", "max_tokens": "600"}}
LIBRARY_ITEMS_WITHOUT_ENGINE.pop("i_vis", None)


PDF_NATIVE_SHEET_SIZE = "Use Sheet Size"
PDF_PAPER_FORMATS = {PDF_NATIVE_SHEET_SIZE: "Default", "A0": "ISO_A0", "A1": "ISO_A1", "A3": "ISO_A3"}


def pdf_sheet_size(value, document=None):
    if value == "From Projects":
        from .session_files import resolve_setting
        value = resolve_setting(document or {}, "Projects.Sheet size")["value"]
    if not isinstance(value, str) or value not in PDF_PAPER_FORMATS:
        raise ValueError("Choose Use Sheet Size, A0, A1 or A3 for PDF export.")
    return value


def pdf_color_depth(document=None):
    """Settings › Projects › Print and PDF › Pen table: the monochrome pen table prints black lines, the others colour."""
    from .session_files import resolve_setting
    return "BlackLine" if resolve_setting(document or {}, "Projects.Pen table")["value"] == "Office monochrome.ctb" else "Color"


PDF_SHEET_SETS = ("Office issue set", "Current sheet only", "Sheets changed since the last issue")
PDF_BASELINE_MISSING = "No verified last-issue baseline for this project. Select sheets explicitly."


def pdf_sheet_set(value, document=None):
    if value == "From Projects":
        from .session_files import resolve_setting
        return resolve_setting(document or {}, "Projects.Sheet set")["value"]
    return value


_EXPORT_PDF = """
var folder = %s;
var wanted = new List<string>{%s};
var allSheets = %s;
var matched = new HashSet<string>();
var sheets = new List<ElementId>();
var projectSet = %s;
if (projectSet == "Current sheet only") {
    var active = Doc.ActiveView as ViewSheet;
    if (active == null || active.IsPlaceholder || !active.CanBePrinted)
        throw new Exception("Open a printable sheet to publish.");
    sheets.Add(active.Id);
} else if (projectSet == "Office issue set") {
    var sets = new FilteredElementCollector(Doc).OfClass(typeof(ViewSheetSet))
        .Cast<ViewSheetSet>().Where(set => set.Name == projectSet).ToList();
    if (sets.Count != 1) throw new Exception("Choose one saved Office issue set.");
    foreach (View view in sets[0].OrderedViewList) {
        var sheet = view as ViewSheet;
        if (sheet != null && !sheet.IsPlaceholder && sheet.CanBePrinted) sheets.Add(sheet.Id);
    }
} else {
    foreach (ViewSheet vs in new FilteredElementCollector(Doc).OfClass(typeof(ViewSheet))) {
        if (vs.IsPlaceholder) continue;
        if (!allSheets) {
            if (!wanted.Contains(vs.SheetNumber)) continue;
            if (!vs.CanBePrinted) throw new Exception("selected sheet cannot be printed");
            if (!matched.Add(vs.SheetNumber)) throw new Exception("ambiguous sheet number");
        }
        sheets.Add(vs.Id);
    }
}
if (sheets.Count == 0 || (!allSheets && matched.Count != wanted.Count)) throw new Exception("no sheet to publish or incomplete sheet selection");
if (System.IO.Directory.Exists(folder)) throw new Exception("PDF export folder already exists");
System.IO.Directory.CreateDirectory(folder);
var options = new PDFExportOptions();
options.Combine = false;
options.PaperFormat = ExportPaperFormat.%s;
options.ColorDepth = ColorDepthType.%s;
if (!Doc.Export(folder, sheets, options)) throw new Exception("Revit declined the PDF export");
var written = new List<string>();
foreach (var f in System.IO.Directory.GetFiles(folder, "*.pdf")) written.Add(f);
result = new Dictionary<string, object>{ {"sheets", sheets.Count}, {"folder", folder}, {"files", written} };
"""


def publish_pdf(params: Mapping[str, object], feeds: Mapping[str, object]):
    """The sheets of the open model as PDF files, exported by the live Revit; files, never a claim."""
    import json
    import os
    import time
    from uuid import uuid4
    from .clean_revit_adapter import _execute, sole_session
    selection_inputs = [name for name in ("sheets", "in") if name in feeds]
    if len(selection_inputs) > 1:
        return {"out": []}, "Choose one sheet selection input."
    selection = feeds[selection_inputs[0]] if selection_inputs else params.get("sheets", "")
    # Both legacy PDF cards save an empty text parameter for the unwired all-sheets default.
    all_sheets = not selection_inputs and selection == ""
    wanted = []
    if not all_sheets:
        if isinstance(selection, str):
            text = selection.strip()
            if text.startswith(("[", "{")):
                try:
                    selection = json.loads(text)
                except ValueError:
                    return {"out": []}, "No valid sheet selection to publish."
            else:
                selection = text.split(",")
        rows = selection if isinstance(selection, list) else [selection]
        for row in rows:
            number = row.get("number") if isinstance(row, Mapping) else row
            if not isinstance(number, str) or not number.strip():
                return {"out": []}, "No valid sheet selection to publish."
            wanted.append(number.strip())
        if not wanted:
            return {"out": []}, "No sheets selected to publish."
    project_set = ""
    if all_sheets and ("sheet_set" in feeds or "sheet_set" in params):
        project_set = pdf_sheet_set(feeds.get("sheet_set", params.get("sheet_set")))
        if project_set == PDF_SHEET_SETS[-1]:
            return {"out": []}, PDF_BASELINE_MISSING
        if project_set not in PDF_SHEET_SETS:
            return {"out": []}, "Choose a valid project sheet set."
    session, why = sole_session()
    if session is None:
        return {"out": []}, why
    size = pdf_sheet_size(feeds.get("sheet_size", params.get("sheet_size", "From Projects")))
    # Always a fresh, dated folder under Documents/ArchHub/pdf: a graph is
    # data anyone can hand you, so a folder it names is only a NAME inside
    # that base (never a share, never a path of its own), and the listing
    # afterwards is exactly what this run wrote.
    from .user_paths import state_directory
    base = str(state_directory() / "pdf") if os.environ.get("ARCHHUB_TEST_STATE_DIR") else os.path.join(os.path.expanduser("~"), "Documents", "ArchHub", "pdf")
    stamp = time.strftime("%Y%m%d-%H%M%S")
    asked = os.path.basename(_text(feeds, "folder", _text(params, "folder")).replace(chr(92), "/").rstrip("/"))
    safe = "".join(ch for ch in asked if ch.isalnum() or ch in "-_ ").strip()
    run_name = "-".join(part for part in (safe, stamp, uuid4().hex) if part)
    folder = os.path.join(base, run_name)
    script = _EXPORT_PDF % (json.dumps(folder), ", ".join(json.dumps(number) for number in dict.fromkeys(wanted)),
                            str(all_sheets).lower(), json.dumps(project_set), PDF_PAPER_FORMATS[size], pdf_color_depth())
    try:
        # A sheet set takes longer than a read: three minutes before "did not answer".
        answer = _execute(session, script, "ArchHub publish pdf", timeout=180.0)
    except Exception as failed:
        return {"out": []}, "Revit did not answer: %s" % str(failed)[:160]
    if not isinstance(answer, Mapping) or answer.get("status") != "ok":
        return {"out": []}, "Revit refused: %s" % ((answer or {}).get("error") if isinstance(answer, Mapping) else answer)
    result = answer.get("result") if isinstance(answer.get("result"), Mapping) else {}
    files = [str(name) for name in as_list(result.get("files"))]
    return {"out": files, "folder": folder}, "%d PDF(s) in %s from %s" % (
        len(files), folder, session.get("document") or session["port"])


LIBRARY_ENGINES["library.publish_pdf"] = publish_pdf
LIBRARY_ITEM_ENGINES["o_pdf"] = {"engine": "library.publish_pdf",
                                 "params": {"sheets": "", "folder": "", "sheet_size": "From Projects", "sheet_set": "From Projects"},
                                 "paramDefs": [{"id": "sheet_size", "type": "enum", "options": ["From Projects", *PDF_PAPER_FORMATS]},
                                    {"id": "sheet_set", "type": "enum", "options": ["From Projects", *PDF_SHEET_SETS[:2]]}]}
LIBRARY_ITEMS_WITHOUT_ENGINE.pop("o_pdf", None)


# --------------------------------------------------- revit authoring --
# Three cards that write into the open model through the same broker the
# wall cards use. Each runs in one named transaction, skips what is already
# done, and answers with counts the model itself reported.

_TAG_ROOMS = """
var view = Doc.ActiveView;
var already = new HashSet<long>();
foreach (Element e in new FilteredElementCollector(Doc, view.Id).OfClass(typeof(SpatialElementTag))) {
    var rt = e as Autodesk.Revit.DB.Architecture.RoomTag; if (rt != null && rt.Room != null) already.Add(global::RevitMCPCore.RevitIds.Of(rt.Room.Id));
}
int tagged = 0, skipped = 0;
// The broker runs this inside the transaction it named; a second Start here would throw.
foreach (Element e in new FilteredElementCollector(Doc, view.Id).OfCategory(BuiltInCategory.OST_Rooms).WhereElementIsNotElementType()) {
    var room = e as Autodesk.Revit.DB.Architecture.Room;
    if (room == null || room.Area <= 0 || already.Contains(global::RevitMCPCore.RevitIds.Of(room.Id))) { skipped++; continue; }
    var lp = room.Location as LocationPoint;
    if (lp == null) { skipped++; continue; }
    Doc.Create.NewRoomTag(new LinkElementId(room.Id), new UV(lp.Point.X, lp.Point.Y), view.Id);
    tagged++;
}
result = new Dictionary<string, object>{ {"tagged", tagged}, {"skipped", skipped}, {"view", view.Name} };
"""


def tag_rooms(params: Mapping[str, object], feeds: Mapping[str, object]):
    """A room tag on every untagged room of the active view, placed at the room point."""
    from .clean_revit_adapter import authoring
    session, result = authoring(_TAG_ROOMS, "ArchHub tag rooms", params)
    if session is None:
        return {"out": []}, str(result)
    return {"out": result, "tagged": result.get("tagged")}, "%s room(s) tagged, %s skipped, in %s of %s" % (
        result.get("tagged"), result.get("skipped"), result.get("view"), session.get("document") or session["port"])


_PLACE_TAGS = """
var view = Doc.ActiveView;
var catName = %s;
BuiltInCategory bic;
if (!Enum.TryParse("OST_" + catName, out bic)) throw new Exception("unknown category " + catName);
bool leader = %s;
var already = new HashSet<long>();
foreach (Element e in new FilteredElementCollector(Doc, view.Id).OfClass(typeof(IndependentTag))) {
    var it = e as IndependentTag; if (it == null) continue;
    foreach (var id in it.GetTaggedLocalElementIds()) already.Add(global::RevitMCPCore.RevitIds.Of(id));
}
int tagged = 0, skipped = 0;
// The broker runs this inside the transaction it named; a second Start here would throw.
foreach (Element e in new FilteredElementCollector(Doc, view.Id).OfCategory(bic).WhereElementIsNotElementType()) {
    if (already.Contains(global::RevitMCPCore.RevitIds.Of(e.Id))) { skipped++; continue; }
    var bb = e.get_BoundingBox(view); if (bb == null) { skipped++; continue; }
    var c = (bb.Min + bb.Max) / 2;
    IndependentTag.Create(Doc, view.Id, new Reference(e), leader, TagMode.TM_ADDBY_CATEGORY, TagOrientation.Horizontal, c);
    tagged++;
}
result = new Dictionary<string, object>{ {"tagged", tagged}, {"skipped", skipped}, {"category", catName}, {"view", view.Name} };
"""


def place_tags(params: Mapping[str, object], feeds: Mapping[str, object]):
    """A tag on every untagged element of one category in the active view, leader optional."""
    import json
    category = _text(params, "category", "Doors")
    leader = _text(params, "leader", "true").casefold() in ("1", "true", "yes", "on")
    script = _PLACE_TAGS % (json.dumps(category), "true" if leader else "false")
    from .clean_revit_adapter import authoring
    session, result = authoring(script, "ArchHub place tags", params)
    if session is None:
        return {"out": []}, str(result)
    return {"out": result, "tagged": result.get("tagged")}, "%s %s tagged, %s skipped, in %s" % (
        result.get("tagged"), category.lower(), result.get("skipped"), result.get("view"))


_PLACE_ON_SHEET = """
var number = %s;
var names = new List<string>{%s};
ViewSheet sheet = null;
foreach (ViewSheet vs in new FilteredElementCollector(Doc).OfClass(typeof(ViewSheet))) if (vs.SheetNumber == number) { sheet = vs; break; }
long? createdTitleBlock = null;
var placed = new List<string>(); var skipped = new List<string>();
// The broker runs this inside the transaction it named; a second Start here would throw.
if (sheet == null) {
    %s
    sheet = ViewSheet.Create(Doc, tb);
    sheet.SheetNumber = number;
    %s
    createdTitleBlock = global::RevitMCPCore.RevitIds.Of(tb);
}
var box = sheet.Outline;
double w = box.Max.U - box.Min.U, h = box.Max.V - box.Min.V;
int i = 0;
foreach (var name in names) {
    View view = null;
    foreach (Element e in new FilteredElementCollector(Doc).OfClass(typeof(View))) { var v = e as View; if (v != null && !v.IsTemplate && v.Name == name) { view = v; break; } }
    if (view == null || !Viewport.CanAddViewToSheet(Doc, sheet.Id, view.Id)) { skipped.Add(name); continue; }
    int col = i %% 2, row = i / 2;
    var pt = new XYZ(box.Min.U + w * (0.25 + 0.5 * col), box.Max.V - h * (0.25 + 0.5 * row), 0);
    Viewport.Create(Doc, sheet.Id, view.Id, pt);
    placed.Add(name); i++;
}
result = new Dictionary<string, object>{ {"sheet", sheet.SheetNumber}, {"placed", placed}, {"skipped", skipped}, {"created_title_block_type_id", createdTitleBlock} };
"""


def place_on_sheet(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Named views onto one sheet (made if missing), two per row, through the live Revit."""
    import json
    number = _text(feeds, "sheet", _text(params, "sheet"))
    if not number:
        return {"out": []}, "no sheet number given"
    held = _wired(feeds, "views", "in")
    names = [str(item_field(row, "name") or row) for row in as_list(held)] if held is not None else [
        piece.strip() for piece in _text(params, "views").split(",") if piece.strip()]
    if not names:
        return {"out": []}, "no view named, nothing wired in"
    from .clean_revit_adapter import authoring, title_block_lookup, TITLE_BLOCK_READBACK
    from .clean_host_catalogue_source import PROJECT_TITLE_BLOCK_SOURCE
    from .nodeslib_v2_engines import resolve_sheet_title_block
    selected = resolve_sheet_title_block(feeds.get("title_block", params.get("title_block", PROJECT_TITLE_BLOCK_SOURCE)))
    script = _PLACE_ON_SHEET % (json.dumps(number), ", ".join(json.dumps(name) for name in names),
                                title_block_lookup(selected, first_if_unset=True), TITLE_BLOCK_READBACK if selected else "")
    session, result = authoring(script, "ArchHub place on sheet", params)
    if session is None:
        if selected:
            raise ValueError(str(result))
        return {"out": []}, str(result)
    placed = as_list(result.get("placed"))
    skipped = as_list(result.get("skipped"))
    return {"out": result, "placed": placed}, "%d view(s) on sheet %s%s" % (
        len(placed), result.get("sheet"), (", %d skipped" % len(skipped)) if skipped else "")


LIBRARY_ENGINES.update({
    "library.tag_rooms": tag_rooms,
    "library.place_tags": place_tags,
    "library.place_on_sheet": place_on_sheet,
})
LIBRARY_ITEM_ENGINES.update({
    "a_rooms": {"engine": "library.tag_rooms", "params": {}},
    "a_tags": {"engine": "library.place_tags", "params": {"category": "Doors", "leader": "true"}},
    "c_sheet": {"engine": "library.place_on_sheet", "params": {"sheet": "", "views": "", "title_block": "From Projects"}},
})
for _wired_now in ("a_rooms", "a_tags", "c_sheet"):
    LIBRARY_ITEMS_WITHOUT_ENGINE.pop(_wired_now, None)


# ------------------------------------------------------------- speckle --
# The last card. Same wire the 2026-05 client used: one object uploaded to
# /objects/<project>, one commitCreate on the branch, plain urllib, the
# token from the environment or the secrets store, never typed here.

SPECKLE_SERVER = "https://app.speckle.systems"
_COMMIT_CREATE = "mutation CreateCommit($commit: CommitCreateInput!) { commitCreate(commit: $commit) }"


def _speckle_token(environ=None, secrets_loader=None) -> str:
    import os
    env = os.environ if environ is None else environ
    token = str(env.get("SPECKLE_TOKEN") or "").strip()
    if token:
        return token
    if secrets_loader is None:
        def secrets_loader(name):
            try:
                from app import secrets_store  # noqa: PLC0415
                return str(secrets_store.load_api_key(name) or "")
            except Exception:
                return ""
    return str(secrets_loader("speckle") or "").strip()


def _speckle_object_id(obj: Mapping[str, object]) -> str:
    import hashlib
    import json
    canonical = json.dumps({k: v for k, v in obj.items() if k != "id"},
                           sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _speckle_call(url: str, body: object, token: str, opener=None) -> dict:
    import json
    import urllib.request
    request = urllib.request.Request(
        url, data=json.dumps(body, ensure_ascii=True, default=str).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json", "Accept": "application/json",
                 "Authorization": "Bearer " + token})
    return _speckle_send(request, opener)


def _speckle_objects(url: str, objects: list, token: str, opener=None) -> dict:
    """Upload a batch to /objects/<project> the way the server takes it.

    Speckle's object endpoint reads a MULTIPART file part whose content is the
    JSON array of objects (docs.speckle.systems, REST API); a raw JSON body is
    answered 400 and the card could never push (audit 2026-09-07)."""
    import json
    import urllib.request
    boundary = "archhub-" + _speckle_object_id({"batch": len(objects)})[:24]
    payload = json.dumps(objects, ensure_ascii=True, default=str).encode("utf-8")
    eol = (chr(13) + chr(10)).encode("ascii")
    body = b"".join([
        b"--" + boundary.encode("ascii") + eol,
        b'Content-Disposition: form-data; name="batch1"; filename="batch1"' + eol,
        b"Content-Type: application/json" + eol + eol,
        payload,
        eol + b"--" + boundary.encode("ascii") + b"--" + eol,
    ])
    request = urllib.request.Request(
        url, data=body, method="POST",
        headers={"Content-Type": "multipart/form-data; boundary=" + boundary,
                 "Accept": "application/json",
                 "Authorization": "Bearer " + token})
    return _speckle_send(request, opener)


def _speckle_origin_refusal(server: str) -> str:
    """The stored token belongs to SPECKLE_SERVER only; any other origin gets no token ("" = admitted)."""
    import urllib.parse
    wanted, given = urllib.parse.urlsplit(SPECKLE_SERVER), urllib.parse.urlsplit(server)
    if (given.scheme, given.hostname, given.port) != (wanted.scheme, wanted.hostname, wanted.port):
        return "the stored Speckle token is only sent to %s" % SPECKLE_SERVER
    return ""


def _speckle_no_redirect_opener():
    """urlopen without redirects: a 3xx is an error, so Authorization never follows a hop."""
    import urllib.request

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None
    return urllib.request.build_opener(_NoRedirect).open


def _speckle_send(request, opener=None) -> dict:
    import json
    import urllib.request
    opener = opener or _speckle_no_redirect_opener()
    with (opener or urllib.request.urlopen)(request, timeout=60) as response:
        raw = response.read()
    try:
        parsed = json.loads(raw.decode("utf-8")) if raw else {}
    except ValueError:
        parsed = {}
    return parsed if isinstance(parsed, dict) else {}


def push_speckle(params: Mapping[str, object], feeds: Mapping[str, object], *,
                 opener=None, environ=None, secrets_loader=None):
    """The wired rows as one Speckle object, committed to a branch of a project."""
    rows = _rows(feeds)
    if not rows:
        return {"out": []}, _EMPTY_LIST
    project = _text(params, "project")
    if not project:
        return {"out": []}, "no Speckle project id given"
    branch = _text(params, "branch", "archhub/main")
    message = _text(params, "message", "ArchHub push")
    server = (_text(params, "server") or SPECKLE_SERVER).rstrip("/")
    refused = _speckle_origin_refusal(server)
    if refused:
        return {"out": []}, refused
    token = _speckle_token(environ, secrets_loader)
    if not token:
        return {"out": []}, "no Speckle token: set SPECKLE_TOKEN or store a key named speckle"
    obj = {"speckle_type": "Objects.BuiltElements.ArchHub.RowSet@1.0.0", "__closure": {},
           "applicationId": None, "rows": rows, "count": len(rows)}
    obj["id"] = _speckle_object_id(obj)
    try:
        _speckle_objects("%s/objects/%s" % (server, project), [obj], token, opener)
        answer = _speckle_call("%s/graphql" % server, {
            "query": _COMMIT_CREATE,
            "variables": {"commit": {"streamId": project, "branchName": branch, "objectId": obj["id"],
                                     "message": message, "sourceApplication": "ArchHub"}},
        }, token, opener)
    except Exception as failed:
        return {"out": []}, "Speckle refused: %s" % str(failed)[:160]
    errors = answer.get("errors")
    if errors:
        first = errors[0] if isinstance(errors, list) and errors else errors
        return {"out": []}, "Speckle refused: %s" % (first.get("message") if isinstance(first, Mapping) else first)
    commit = str((answer.get("data") or {}).get("commitCreate") or "")
    if not commit:
        return {"out": []}, "Speckle made no commit"
    return {"out": {"commit_id": commit, "object_id": obj["id"], "branch": branch,
                    "project": project, "rows": len(rows)}}, (
        "commit %s on %s (%d rows) at %s" % (commit[:8], branch, len(rows), server))


LIBRARY_ENGINES["library.push_speckle"] = push_speckle
LIBRARY_ITEM_ENGINES["o_spk"] = {"engine": "library.push_speckle",
                                 "params": {"project": "", "branch": "archhub/main", "message": "ArchHub push", "server": ""}}
LIBRARY_ITEMS_WITHOUT_ENGINE.pop("o_spk", None)


def host_read(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Generic handoff host read, dispatched to the engines this build already runs."""
    host = _text(params, "host", "Revit").casefold()
    operation = _text(params, "operation", "List walls").casefold()
    if "revit" in host:
        op_map = {
            "list walls": "revit.list_walls",
            "list doors": "revit.list_doors",
            "list windows": "revit.list_windows",
            "list sheets": "revit.list_sheets",
            "list views": "revit.list_views",
            "list levels": "revit.list_levels",
            "get selection": "revit.get_selection",
            "list warnings": "revit.list_warnings",
        }
        if operation not in op_map:
            return {"out": []}, "unknown Revit read operation: %s" % _text(params, "operation", "operation")
        from .pipeline_engines import revit_read
        try:
            return revit_read({"operation": op_map[operation]}, feeds)
        except ValueError as refusal:
            return {"out": []}, str(refusal)
    if "autocad" in host:
        from .pipeline_engines import cad_lines_from_host
        return cad_lines_from_host(params, feeds)
    return {"out": []}, "%s read %r is not wired in this build" % (
        _text(params, "host", "host"), _text(params, "operation", "operation"))


def host_write(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Generic handoff host write: explicit refusal unless a specific broker owns it."""
    rows = _rows(feeds)
    if not rows:
        return {"out": []}, "nothing is wired in"
    return {"out": []}, (
        "host write needs a specific approved host operation; %d item(s) held"
        % len(rows)
    )


_LATEST_ON_BRANCH = ("query Latest($s: String!, $b: String!) { stream(id: $s) { branch(name: $b) "
                     "{ commits(limit: 1) { items { id referencedObject } } } } }")
_ONE_COMMIT = "query One($s: String!, $c: String!) { stream(id: $s) { commit(id: $c) { id referencedObject } } }"


def speckle_receive(params: Mapping[str, object], feeds: Mapping[str, object], *,
                    opener=None, environ=None, secrets_loader=None):
    """Read one Speckle commit (or the newest on a branch) back into rows. Reads only.

    Same wire as push_speckle: GraphQL for the commit's object id, then the
    object itself from /objects/<project>/<id>/single; the token from the
    environment or the Credential Manager key "speckle", never in a file."""
    import urllib.request
    project = _text(params, "project")
    if not project:
        return {"out": []}, "set the Speckle project before receiving"
    server = (_text(params, "server") or SPECKLE_SERVER).rstrip("/")
    refused = _speckle_origin_refusal(server)
    if refused:
        return {"out": []}, refused
    token = _speckle_token(environ, secrets_loader)
    if not token:
        return {"out": []}, "no Speckle token: set SPECKLE_TOKEN or store a key named speckle"
    commit = _text(params, "commit")
    branch = _text(params, "branch", "archhub/main")
    try:
        if commit:
            answer = _speckle_call("%s/graphql" % server, {"query": _ONE_COMMIT,
                                   "variables": {"s": project, "c": commit}}, token, opener)
            found = ((answer.get("data") or {}).get("stream") or {}).get("commit") or {}
        else:
            answer = _speckle_call("%s/graphql" % server, {"query": _LATEST_ON_BRANCH,
                                   "variables": {"s": project, "b": branch}}, token, opener)
            items = ((((answer.get("data") or {}).get("stream") or {}).get("branch") or {})
                     .get("commits") or {}).get("items") or []
            found = items[0] if items else {}
        object_id = str(found.get("referencedObject") or "")
        if not object_id:
            return {"out": []}, "no Speckle commit found on %s" % (commit or branch)
        request = urllib.request.Request(
            "%s/objects/%s/%s/single" % (server, project, object_id), method="GET",
            headers={"Accept": "application/json", "Authorization": "Bearer " + token})
        obj = _speckle_send(request, opener)
    except Exception as failed:
        return {"out": []}, "Speckle refused: %s" % str(failed)[:160]
    rows = obj.get("rows")
    if not isinstance(rows, list):
        rows = [{k: v for k, v in obj.items() if not k.startswith("__")}] if obj else []
    return {"out": rows, "commit_id": str(found.get("id") or ""), "object_id": object_id}, (
        "%d row(s) from Speckle %s" % (len(rows), str(found.get("id") or "")[:8]))


def speckle_diff(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Diff handoff node: refuses incomplete version pairs instead of guessing."""
    if not _text(params, "project"):
        return {"out": []}, "set the Speckle project before diffing"
    if not _text(params, "from"):
        return {"out": []}, "set the from version before diffing"
    return {"out": []}, "Speckle diff needs the Speckle download adapter"


LIBRARY_ENGINES.update({
    "host.read": host_read,
    "speckle.send": push_speckle,
    # ".read" makes it a pure node (canvas_documents._READ): it re-solves, it never writes.
    "speckle.read": speckle_receive,
})
LIBRARY_ITEM_ENGINES["h_speckle_receive"] = {"engine": "speckle.read",
                                             "params": {"project": "", "branch": "archhub/main", "commit": "", "server": ""}}

# Terminal: a real shell in a folder inside this ArchHub's admitted workspace
# root. The application server owns the sessions (terminal_sessions.py) and binds
# this engine to them; outside a server the card refuses rather than spawn a shell.
def terminal_unbound(params, feeds):
    raise ValueError("the terminal runs only inside the ArchHub application")


LIBRARY_ENGINES["library.terminal"] = terminal_unbound
LIBRARY_ITEM_ENGINES["o_term"] = {"engine": "library.terminal",
                                  "params": {"cwd": "", "command": ""}}
LIBRARY_ITEMS_WITHOUT_ENGINE.pop("o_term", None)

# The sockets an engine card is placed with. Every card has ``out`` and
# ``in``; a logic card's other branches are real, named sockets on the graph
# (universal_pipeline._ensure_pipeline_node_interfaces mints them), so what
# the library says a card does is what can be wired to it.
ENGINE_SOCKETS = {
    "revit.read": {"source": ("out",), "target": ("in", "operation", "session")},
    "speckle.read": {"source": ("out",), "target": ("in", "project", "branch", "commit", "server")},
    'research.weighted': {'source':('out',), 'target':('in','criteria','method')},
    "tool.workshop": {"source": ("out",), "target": (
        "tool", "stale_claim_after_idle_minutes", "archive_after_idle_days",
        "tick_cadence_minutes", "backup_count", "backup_budget_bytes", "recovery_timeout_seconds", "instance_retry_ms", "preflight_database_ms", "broker_start_ms", "refusal_poll_ms", "quit_watchdog_ms", "account_http_ms", "program_wait_ms", "session_minimum_validity_seconds", "session_poll_ms", "worker_join_ms", "host_stop_ms", "host_cancel_ms", "mutation_poll_ms", "desktop_refresh_ms", "archive_step_ms", "cloud_shutdown_ms", "update_shutdown_ms", "export_release_ms", "toast_visible_ms", "voice_hold_ms", "model_request_ms", "model_cli_request_ms", "keep_running_in_tray",
        "home_load_ms", "assistant_setup_ms", "update_check_interval_minutes", "update_idle_minutes", "update_auto_apply_on_quit", "update_preview_channel",
        "update_install_when_idle", "forget_idle_agents_hours", "log_keep_days", "cache_limit_gb",
        "conversation_retention_days")},
    "data.constant": {"source": ("value",), "target": ()},
    "data.list": {"source": ("value",), "target": ()},
    "input.parameter": {"source": ("value",), "target": ()},
    "trigger.emit": {"source": ("out", "fire"), "target": ()},
    "trigger.schedule": {"source": ("fire", "payload"), "target": ()},
    "trigger.file": {"source": ("fire", "payload"), "target": ()},
    "trigger.host": {"source": ("fire", "payload"), "target": ()},
    "trigger.approval": {"source": ("fire", "payload"), "target": ()},
    "approval.gate": {"source": ("out", "grant"), "target": ("in", "value", "grant")},
    "trigger.webhook": {"source": ("fire", "payload"), "target": ()},
    "output.parameter": {"source": (), "target": ("value",)},
    "watch.preview": {"source": ("out",), "target": ("in",)},
    "note": {"source": (), "target": ()},
    "reroute": {"source": ("out",), "target": ("in",)},
    "input.slider": {"source": ("value",), "target": ()},
    "ai.master": {"source": ("response", "intent"), "target": ("context",)},
    "brain.recall": {"source": ("out",), "target": ("in",)},
    "brain.remember": {"source": ("out",), "target": ("in",)},
    "skill.wrap": {"source": ("result",), "target": ("trace",)},
    "host.read": {"source": ("out",), "target": ("in",)},
    "office.read": {"source": ("out",), "target": ()},
    "speckle.send": {"source": ("out",), "target": ("in",)},
    "revit.elements_of_category": {"source": ("elements", "out"), "target": ()},
    "revit.get_parameter": {"source": ("values", "out"), "target": ("elements", "parameter")},
    "text.ops": {"source": ("text", "out"), "target": ("text", "items")},
    "math.expression": {"source": ("value", "out"), "target": ("a", "b", "c", "x", "y")},
    "math.series": {"source": ("values", "out"), "target": ()},
    "archhub.dry_run_diff": {"source": ("diff", "out"), "target": ("before", "after", "proposed")},
    "host.health": {"source": ("out",), "target": ()},
    "evidence.attach": {"source": ("evidence", "out"), "target": ("files",)},
    "control.if": {"source": ("true", "false"), "target": ("value", "condition")},
    "control.switch": {"source": ("a", "b", "c"), "target": ("value", "key")},
    "control.foreach": {"source": ("each", "results"), "target": ("items",)},
    "control.merge": {"source": ("value",), "target": ("a", "b")},
    "shape.map": {"source": ("items_out",), "target": ("items",)},
    "shape.filter": {"source": ("items_out",), "target": ("items",)},
    "shape.unique": {"source": ("items_out",), "target": ("items",)},
    "shape.pluck": {"source": ("values",), "target": ("items",)},
    "shape.count": {"source": ("count",), "target": ("items",)},
    "shape.slice": {"source": ("items_out",), "target": ("items",)},
    "shape.flatten": {"source": ("items_out",), "target": ("items",)},
    "shape.concat": {"source": ("items_out",), "target": ("a", "b")},
    "library.if": {"source": ("out", "false"), "target": ("in", "condition")},
    "library.switch": {"source": ("out", "a", "b", "c"), "target": ("in", "key")},
    "library.loop": {"source": ("out", "each"), "target": ("in",)},
    "library.merge": {"source": ("out",), "target": ("in", "b")},
    "library.rule_check": {"source": ("pass", "fail", "report", "out"), "target": ("in",)},
    "revit.set_parameter_by_name": {"source": ("elements", "out"), "target": ("elements", "parameter", "value", "grant")},
    "excel.write_range": {"source": ("file", "out"), "target": ("rows", "grant")},
    "revit.export_dwg": {"source": ("files", "receipt", "out"), "target": ("project_id", "session", "document", "path", "version", "setup", "setup_source", "setup_name", "views")},
    "revit.export_ifc": {"source": ("files", "receipt", "out"), "target": ("project_id", "session", "document", "path", "version", "setup", "setup_source", "setup_name", "views")},
    "library.publish_pdf": {"source": ("out",), "target": ("in", "sheets", "folder", "sheet_size", "sheet_set")},
    "library.place_on_sheet": {"source": ("out",), "target": ("in", "sheet", "views", "title_block")},
    "revit.create_sheets": {"source": ("sheets", "out"), "target": ("rows", "title_block", "grant")},
    "revit.renumber_rename": {"source": ("elements", "out"), "target": ("elements", "number_format", "name_format", "grant")},
}


def engine_sockets(engine: str) -> dict:
    """{"source": names, "target": names} for one engine card."""
    held = ENGINE_SOCKETS.get(str(engine or "").strip()) or {}
    return {
        "source": tuple(held["source"]) if "source" in held else ("out",),
        "target": tuple(held["target"]) if "target" in held else ("in",),
    }


# -------------------------------------------------- the base AI and Skill --
# The base catalogue's AI and Skill stems (ai.master, skill.wrap) answered
# "engine ... is pending" on every Run. They are the same model route, skill
# matcher, brain recall and skill reader the library cards already use.

def ai_master(params: Mapping[str, object], feeds: Mapping[str, object]):
    """AI: one model card with an action picker, over the wired context."""
    action = _text(params, "action", "think") or "think"
    context = feeds.get("context")
    shared = {} if context is None else {"in": context}
    prompt = _text(params, "prompt")
    if action in ("think", "converse"):
        outputs, shown = think(params, shared)
    elif action == "vision":
        outputs, shown = vision(params, shared)
    elif action == "match":
        outputs, shown = match_skill(dict(params, intent=prompt), shared)
    elif action == "embed":
        outputs, shown = embed(dict(params, query=prompt), shared)
    else:
        raise ValueError(
            "action %r is not one of converse, think, vision, match, embed" % action)
    return {"response": outputs.get("out"), "intent": prompt}, "%s: %s" % (action, shown)


def skill_wrap(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Skill: the saved skill this card names, as its instructions text."""
    from .pipeline_engines import skill_read
    name = _text(params, "name")
    if not name:
        raise ValueError("set the name parameter to a saved skill")
    outputs, shown = skill_read({"skill": name}, {})
    return {"result": outputs["out"]}, shown


STEM_EFFECT_ENGINES = {"ai.master": ai_master, "skill.wrap": skill_wrap}

# Library engines that compute over the wired stream alone: no host, no
# network, no model, no file, no shell. The clean shell (which carries no host
# adapter) runs only these and the owner-gated STEM_EFFECT_ENGINES.
PURE_LIBRARY_ENGINES = frozenset({
    "library.filter_field", "library.filter_compare", "library.filter_rule",
    "library.set_field", "library.move", "library.rotate", "library.scale",
    "library.group_by", "library.sort_by", "library.if", "library.switch",
    "library.loop", "library.merge", "library.add_text", "library.dimensions",
    "library.build_schedule", "library.make_legend",
})
MODEL_PICK_ENGINES = MODEL_PICK_ENGINES | {"ai.master"}


# ------------------------------------------------------ one node library --
# The hosts and reads the library offers, with the engines and parameters
# they are placed with. Studio used to type these (and every card title) in
# its own copy (node-registry.jsx AH_LIBRARY); it is served from here now.
LIBRARY_ITEM_ENGINES.update({
    "h_revit": {"engine": "revit.sessions", "params": {}},
    "h_autocad": {"engine": "cad.host_lines", "params": {}},
    "h_max": {"engine": "max.exec", "params": {"code": ""}},
    "h_rhino": {"engine": "rhino.exec", "params": {"code": ""}},
    "h_blender": {"engine": "blender.exec", "params": {"code": ""}},
    "h_excel": {"engine": "office.read", "params": {"operation": "excel.list_workbooks"}},
    "h_word": {"engine": "office.read", "params": {"operation": "word.list_documents"}},
    "h_ppt": {"engine": "office.read", "params": {"operation": "powerpoint.list_presentations"}},
    "h_outlook": {"engine": "outlook.inbox", "params": {"count": "20"}},
    "h_notion": {"engine": "notion.search", "params": {"query": ""}},
    "h_dropbox": {"engine": "dropbox.list", "params": {"path": ""}},
    "h_speckle": {"engine": "library.push_speckle",
                  "params": dict(LIBRARY_ITEM_ENGINES["o_spk"]["params"])},
    "r_walls": {"engine": "revit.read", "params": {"operation": "revit.list_walls"}},
    "r_doors": {"engine": "revit.read", "params": {"operation": "revit.list_doors"}},
    "r_windows": {"engine": "revit.read", "params": {"operation": "revit.list_windows"}},
    "r_sheets": {"engine": "revit.read", "params": {"operation": "revit.list_sheets"}},
    "r_views": {"engine": "revit.read", "params": {"operation": "revit.list_views"}},
    "r_levels": {"engine": "revit.read", "params": {"operation": "revit.list_levels"}},
    "r_selection": {"engine": "revit.read", "params": {"operation": "revit.get_selection"}},
    "r_warnings": {"engine": "revit.read", "params": {"operation": "revit.list_warnings"}},
    "r_xl_sheets": {"engine": "office.read", "params": {"operation": "excel.list_worksheets"}},
    "r_xl_range": {"engine": "office.read",
                   "params": {"operation": "excel.read_range", "file": "", "sheet": "Sheet1", "range": "A1:B10"}},
    "r_doc_paras": {"engine": "office.read", "params": {"operation": "word.list_paragraphs"}},
    "r_ppt_slides": {"engine": "office.read", "params": {"operation": "powerpoint.list_slides"}},
    "tr_manual": {"engine": "trigger.emit", "params": {}},
    "tr_schedule": {"engine": "trigger.schedule", "params": {"schedule": "every day 08:00", "every_seconds": "300", "daily_at": "08:00"}},
    "tr_file": {"engine": "trigger.file", "params": {"folder": "", "pattern": "*.*", "debounce_seconds": "5"}},
    "tr_host": {"engine": "trigger.host", "params": {"event": "revit.document_saved"}},
    "tr_approval": {"engine": "trigger.approval", "params": {"grant_id": "revit-write"}},
    "tr_webhook": {"engine": "trigger.webhook", "params": {"url": "", "token": ""}},
    "l_foreach": {"engine": "control.foreach", "params": {"items": ""}},
})

LIBRARY_ITEM_ENGINES.update({
    "n_number": {"engine": "data.constant",
                 "params": {"value": "0", "min": "", "max": ""}},
    "n_text": {"engine": "data.constant", "params": {"value": ""}},
    "n_list": {"engine": "data.list", "params": {"value": "[1, 2, 3]"}},
    "n_yesno": {"engine": "data.constant", "params": {"value": "false"}},
    "n_file": {"engine": "data.constant", "params": {"value": "", "extensions": ""}},
    "n_colour": {"engine": "data.constant", "params": {"value": "#d97757"}},
    "n_parameter": {"engine": "input.parameter",
                    "params": {"name": "parameter", "type": "any", "default": ""}},
    "n_slider": {"engine": "input.slider",
                 "params": {"min": "0", "max": "100", "step": "1", "value": "50"}},
    "n_run": {"engine": "trigger.emit", "params": {}},
    "h_read": {"engine": "host.read",
               "params": {"host": "Revit", "operation": "List walls", "view": "active"}},
    "b_all_category": {"engine": "revit.elements_of_category",
                       "params": {"category": "Walls", "scope": "document"}},
    "b_get_parameter": {"engine": "revit.get_parameter",
                        "params": {}},
    "s_filter": {"engine": "shape.filter",
                 "params": {"predicate": "item.height > 3000", "mode": "keep"}},
    "s_map": {"engine": "shape.map", "params": {"expression": "item"}},
    "s_sort": {"engine": "shape.sort",
               "params": {"by": "name", "direction": "asc"}},
    "s_group": {"engine": "shape.group", "params": {"by": "category"}},
    "s_unique": {"engine": "shape.unique", "params": {}},
    "s_pluck": {"engine": "shape.pluck", "params": {"field": "name"}},
    "s_count": {"engine": "shape.count", "params": {}},
    "s_slice": {"engine": "shape.slice", "params": {"count": "10", "from": "start"}},
    "s_flatten": {"engine": "shape.flatten", "params": {}},
    "s_join": {"engine": "shape.concat", "params": {}},
    "t_set_field": {"engine": "library.set_field",
                    "params": {"field": "", "value": ""}},
    "t_move_handoff": {"engine": "library.move",
                       "params": {"dx": "0", "dy": "0", "dz": "0"}},
    "t_rotate_handoff": {"engine": "library.rotate",
                         "params": {"degrees": "0", "cx": "0", "cy": "0"}},
    "t_scale_handoff": {"engine": "library.scale",
                        "params": {"factor": "1", "cx": "0", "cy": "0"}},
    "l_if_handoff": {"engine": "control.if", "params": {"condition": ""}},
    "l_switch_handoff": {"engine": "control.switch",
                         "params": {"key": "a", "cases": "a, b, c"}},
    "l_loop_handoff": {"engine": "control.foreach", "params": {}},
    "l_merge_handoff": {"engine": "control.merge", "params": {}},
    "d_add_text": {"engine": "library.add_text",
                   "params": {"text": "", "x": "0", "y": "0"}},
    "d_dimensions": {"engine": "library.dimensions",
                     "params": {"style": "aligned", "offset": "0"}},
    "d_tag_rooms": {"engine": "library.tag_rooms", "params": {}},
    "d_place_tags": {"engine": "library.place_tags",
                     "params": {"category": "Doors", "leader": "true"}},
    "d_place_sheet": {"engine": "library.place_on_sheet",
                      "params": {"sheet": "", "views": "", "title_block": "From Projects"}},
    "d_schedule": {"engine": "library.build_schedule", "params": {"columns": ""}},
    "d_legend": {"engine": "library.make_legend", "params": {"by": "type"}},
    "text_ops": {"engine": "text.ops",
                 "params": {"operation": "replace", "text": "", "pattern": "", "replacement": "",
                            "separator": ",", "template": "{value}", "width": "0", "fill": " "}},
    "math_expression": {"engine": "math.expression",
                        "params": {"expression": "a + b", "a": "0", "b": "0"}},
    "math_series": {"engine": "math.series",
                    "params": {"start": "0", "step": "1", "count": "10"}},
    "ai_master": {"engine": "ai.master",
                  "params": {"action": "think", "model": "", "prompt": ""}},
    "ai_recall": {"engine": "brain.recall", "params": {"query": "", "limit": "5"}},
    "g_remember": {"engine": "brain.remember",
                   "params": {"text": "", "source": "nodeslib"}},
    "g_dryrun_diff": {"engine": "archhub.dry_run_diff",
                      "params": {"changes": "[]"}},
    "g_host_health": {"engine": "host.health", "params": {"host": ""}},
    "g_evidence_attach": {"engine": "evidence.attach", "params": {"path": ""}},
    "file_export_dwg": {"engine": "revit.export_dwg", "params": {"project_id": "", "session": "", "document": "", "path": "", "version": "From Projects", "setup_source": "From Projects", "setup_name": "", "views": []},
                        "paramDefs": [{"id": "setup_source", "type": "choice", "name": "DWG setup source", "options": ["From Projects", "Revit default", "Named setup"]},
                                    {"id": "setup_name", "type": "text", "name": "Named DWG setup"},{"id": "document", "type": "file", "name": "Revit document"},
                                      {"id": "path", "type": "text", "name": "New DWG export folder"},
                                      {"id": "views", "type": "list", "name": "Revit view IDs"},
                                      {"id": "version", "type": "choice", "name": "DWG version", "options": ["From Projects", "2018", "2013"]}]},
    "file_export_ifc": {"engine": "revit.export_ifc", "params": {"project_id": "", "session": "", "document": "", "path": "", "version": "From Projects", "setup_source": "From Projects", "setup_name": "", "views": []},
                        "paramDefs": [{"id": "setup_source", "type": "choice", "name": "IFC setup source", "options": ["From Projects", "Revit default", "Named setup"]},
                                    {"id": "setup_name", "type": "text", "name": "Named IFC setup"},{"id": "document", "type": "file", "name": "Revit document"},
                                      {"id": "path", "type": "file", "name": "IFC output"},
                                      {"id": "views", "type": "list", "name": "View IDs (empty exports the model)"},
                                      {"id": "version", "type": "choice", "name": "IFC version", "options": ["From Projects", "IFC4", "IFC2x3", "IFC4.3", "IFC4DTV", "IFC4x3DTV"]}]},
    "g_approval_gate": {"engine": "approval.gate",
                        "params": {"operation": "revit.write", "scope": "revit.write"}},
    "g_rule_check": {"engine": "library.rule_check",
                     "params": {"parameter": "height", "operator": ">", "value": "3000"}},
    "b_set_parameter": {"engine": "revit.set_parameter_by_name",
                        "params": {}},
    "f_write_table": {"engine": "excel.write_range",
                      "params": {"format": "xlsx", "sheet": "Sheet1", "range": "A1"}},
    "b_create_sheets": {"engine": "revit.create_sheets", "params": {"title_block": "From Projects"}},
    "b_renumber": {"engine": "revit.renumber_rename",
                   "params": {}},
    "w_watch": {"engine": "watch.preview", "params": {"as": "table"}},
    "o_result": {"engine": "output.parameter", "params": {"name": "result"}},
    "o_skill_handoff": {"engine": "library.save_skill",
                        "params": {"name": "", "path": "", "description": ""}},
    "o_pdf_handoff": {"engine": "library.publish_pdf",
                      "params": {"sheets": "", "folder": "", "sheet_size": "From Projects", "sheet_set": "From Projects"},
                      "paramDefs": [{"id": "sheet_size", "type": "enum", "options": ["From Projects", *PDF_PAPER_FORMATS]},
                                    {"id": "sheet_set", "type": "enum", "options": ["From Projects", *PDF_SHEET_SETS[:2]]}]},
    "o_email_handoff": {"engine": "library.draft_email",
                        "params": {"to": "", "subject": ""}},
    "o_notify_handoff": {"engine": "library.notify",
                         "params": {"notice_title": "ArchHub", "message": ""}},
    "o_speckle_send": {"engine": "speckle.send",
                       "params": {"project": "", "branch": "main"}},
    "n_note": {"engine": "note", "params": {"text": ""}},
    "n_reroute": {"engine": "reroute", "params": {}},
    "sk_skill": {"engine": "skill.wrap", "params": {"name": "untitled skill"}},
})

# How each card is listed: category, then (item, title, one-line summary).
# This is the handoff catalogue, reconciled to executable engines in this build.
LIBRARY_PRESENTATION = (
    ("trigger", (
        ("tr_manual", "Manual run", "starts when you press Run"),
        ("tr_schedule", "Schedule trigger", "clock trigger"),
        ("tr_file", "File change", "folder and pattern watcher"),
        ("tr_host", "Host event", "event from Revit or another host"),
        ("tr_approval", "Approval", "runs after approval grant"),
        ("tr_webhook", "Webhook", "read-only URL trigger"),
    )),
    ("input", (
        ("n_number", "Number", "A number the graph holds"),
        ("n_text", "Text", "A text the graph holds"),
        ("n_list", "List", "A list, as JSON or comma-separated"),
        ("n_yesno", "Yes / No", "True or false"),
        ("n_file", "File", "A local file value"),
        ("n_colour", "Colour", "A hex colour value"),
        ("n_parameter", "Parameter", "Set by whoever runs this graph"),
        ("n_slider", "Slider", "A number set by dragging between two limits"),
        ("n_run", "Run button", "Starts the graph when you press Run"),
    )),
    ("host", (
        ("h_read", "Read from host", "Ask a connected host for elements"),
        ("r_xl_range", "Excel read range", "Rows from a fixture workbook range"),
        ("b_all_category", "All elements of category", "Read elements by Revit category"),
        ("b_get_parameter", "Get parameter by name", "Read a named parameter from elements"),
        ("b_set_parameter", "Set parameter by name", "Write a named parameter after approval"),
        ("b_create_sheets", "Create sheets", "Create sheets from approved rows"),
        ("b_renumber", "Renumber", "Renumber or rename approved elements"),
    )),
    ("shape", (
        ("s_filter", "Filter", "Keep or drop items by a rule"),
        ("s_map", "Map", "Change each item by an expression"),
        ("s_sort", "Sort", "Order items by a field"),
        ("s_group", "Group by", "Group items by a field"),
        ("s_unique", "Unique", "Drop duplicate items"),
        ("s_pluck", "Pluck", "Take one field from each item"),
        ("s_count", "Count", "How many items"),
        ("s_slice", "Slice", "First or last N items"),
        ("s_flatten", "Flatten", "Nested lists into one"),
        ("s_join", "Join lists", "Join lists end to end"),
    )),
    ("transform", (
        ("t_set_field", "Set field", "Write a value onto every item"),
        ("t_move_handoff", "Move", "Translate coordinates in millimetres"),
        ("t_rotate_handoff", "Rotate", "Turn coordinates about a centre"),
        ("t_scale_handoff", "Scale", "Scale coordinates about a centre"),
    )),
    ("logic", (
        ("l_if_handoff", "If", "Route by a rule"),
        ("l_foreach", "Batch", "Batch over a list"),
        ("l_switch_handoff", "Switch", "Route by a key"),
        ("l_loop_handoff", "For each", "Iterate a list"),
        ("l_merge_handoff", "Merge", "Merge streams"),
    )),
    ("document", (
        ("d_add_text", "Add text", "A text note in the stream"),
        ("d_dimensions", "Dimensions", "One dimension per line"),
        ("d_tag_rooms", "Tag rooms", "Tag every untagged room"),
        ("d_place_tags", "Place tags", "Tag every untagged element"),
        ("d_place_sheet", "Place on sheet", "Put named views on a sheet"),
        ("d_schedule", "Table schedule", "A table from the stream"),
        ("d_legend", "Legend", "One entry per symbol"),
    )),
    ("file", (
        ("f_write_table", "Write Excel / CSV", "Write rows to an Excel or CSV file"),
        ("file_export_dwg", "DWG export", "Export approved views to a new DWG folder"),
        ("file_export_ifc", "IFC export", "Export the selected Revit document after approval"),
    )),
    ("text", (
        ("text_ops", "Text ops", "Replace, split, join, format or pad text"),
    )),
    ("math", (
        ("math_expression", "Expression", "Safe numeric expression"),
        ("math_series", "Series", "Start, step and count"),
    )),
    ("ai", (
        ("ai_master", "AI", "Ask a model"),
        ("ai_recall", "Recall", "What the Brain remembers for a query"),
    )),
    ("governance", (
        ("g_remember", "Remember", "Write back to Brain"),
        ("g_dryrun_diff", "Dry-run diff", "Show proposed changes without applying them"),
        ("g_host_health", "Host health probe", "Read connector health"),
        ("g_evidence_attach", "Evidence attach", "Attach file hashes as evidence"),
        ("g_approval_gate", "Approval gate", "Hold data until approved"),
        ("g_rule_check", "Rule check", "Pass/fail report from a rule"),
    )),
    ("watch", (
        ("w_watch", "Watch", "See what flows through"),
    )),
    ("output", (
        ("o_result", "Result", "What this graph returns"),
        ("o_skill_handoff", "Save as skill", "Save this run as a skill file"),
        ("o_pdf_handoff", "Publish PDF", "Export sheets from open Revit"),
        ("o_email_handoff", "Email draft", "A draft in open Outlook"),
        ("o_notify_handoff", "Notify", "A desktop notification"),
        ("o_speckle_send", "Send to Speckle", "Send elements to Speckle"),
    )),
    ("note", (
        ("n_note", "Note", "Words on the canvas"),
        ("n_reroute", "Reroute", "A dot a wire passes through"),
    )),
    ("skill", (
        ("sk_skill", "Skill", "A saved graph as one node"),
    )),
    ('host', (
        ('h_revit', 'Revit', 'live sessions on this machine'),
        ('h_autocad', 'AutoCAD', 'line work from the live drawing'),
        ('h_max', '3ds Max', 'MAXScript / Python in the open scene'),
        ('h_rhino', 'Rhino', 'RhinoPython in the open model'),
        ('h_blender', 'Blender', 'Python in the open scene'),
        ('h_excel', 'Excel', 'open workbooks and their sheets'),
        ('h_word', 'Word', 'open documents and their paragraphs'),
        ('h_ppt', 'PowerPoint', 'open decks and their slides'),
        ('h_outlook', 'Outlook', 'the inbox, newest first'),
        ('max_render_view', 'Render a view', 'Render an active or named 3ds Max camera to PNG'),
        ('rhino_bake_geometry', 'Bake geometry', 'Bake wired geometry onto a named Rhino layer'),
        ('blender_render_scene', 'Render scene', 'Set Cycles or EEVEE samples and render the scene to PNG'),
        ('host_launch', 'Open a program', 'Open an installed program and connect its ArchHub add-in'),
    )),
    ('connect', (
        ('h_notion', 'Notion', 'search your workspace'),
        ('h_dropbox', 'Dropbox', 'files in your Dropbox folder'),
        ('script_python', 'Script', 'Python with typed inputs and outputs'),
        ('connector_call', 'Connector action', 'Run one action from a connected account'),
    )),
    ('office', (
        ('office_door_families', 'Door families', 'BA standard Revit door families'),
        ('office_window_families', 'Window families', 'BA standard Revit window families'),
        ('office_wall_details', 'Wall details', 'BA standard wall and partition details'),
        ('office_title_blocks', 'Title blocks', 'BA standard sheet title blocks and templates'),
    )),
    ('input', (
        ('r_walls', 'list_walls', 'pull walls from active view'),
        ('r_doors', 'list_doors', 'pull doors + swings + marks'),
        ('r_windows', 'list_windows', 'pull windows + types'),
        ('r_sheets', 'list_sheets', 'enumerate sheets in set'),
        ('r_views', 'list_views', 'plans, sections, schedules'),
        ('r_levels', 'list_levels', 'levels + elevations'),
        ('r_selection', 'get_selection', 'whatever is selected in host'),
        ('r_warnings', 'list_warnings', 'host warnings · by severity'),
        ('r_xl_sheets', 'excel worksheets', 'sheets of the workbook in front'),
        ('r_doc_paras', 'word paragraphs', 'paragraphs of the document in front'),
        ('r_ppt_slides', 'powerpoint slides', 'slides of the deck in front'),
        ('h_speckle_receive', 'receive_speckle', 'rows from a Speckle commit or branch'),
    )),
    ('shape', (
        ('f_type', 'where type', 'by family/type'),
        ('f_cat', 'where category', 'by Revit category'),
        ('f_level', 'where level', 'by level reference'),
        ('f_param', 'where parameter', 'predicate on a parameter'),
        ('f_pred', 'where custom', 'a comparison rule, e.g. item.height >= 3000'),
    )),
    ('transform', (
        ('t_setp', 'set parameter', 'sets a field on the stream'),
        ('t_move', 'move', 'translation'),
        ('t_rot', 'rotate', 'rotation'),
        ('t_scale', 'scale', 'uniform'),
        ('t_group', 'group by', 'key → list'),
        ('t_sort', 'sort by', 'asc / desc on key'),
    )),
    ('document', (
        ('a_dims', 'create_dimensions', 'aligned, parallel, baseline'),
        ('a_tags', 'place_tags', 'tag every untagged element of a category'),
        ('a_text', 'add_text', 'text note · positioned'),
        ('a_rooms', 'tag_rooms', 'tag every untagged room in the view'),
    )),
    ('document', (
        ('c_sched', 'build_schedule', 'table from a stream'),
        ('c_sheet', 'place_on_sheet', 'named views onto a sheet'),
        ('c_legend', 'make_legend', 'symbol legend block'),
    )),
    ('logic', (
        ('l_if', 'if', 'rule → out (true) / false branches'),
        ('l_switch', 'switch', 'key → branch a / b / c by its cases'),
        ('l_loop', 'loop', 'iterate a list: each (first) and out (all)'),
        ('l_merge', 'merge', 'concat / dedupe streams in + b'),
    )),
    ('ai', (
        ('i_think', 'think', 'reason with the picked model'),
        ('i_vis', 'vision', 'read a sketch / screenshot with the picked model'),
        ('i_match', 'match_skill', 'best saved skill for an intent'),
        ('i_embed', 'embed', 'similar facts from the brain'),
    )),
    ('agents', (
        ('w_workshop', 'Workshop', 'this conversation; routes wired agents into it'),
        ('w_agent', 'Agent session', 'one live native session through Workshop'),
        ('w_review', 'Independent review', 'a different agent reviews the wired artifact'),
    )),
    ('settings', (
        ('settings_projects', 'Projects', 'Units, the standard, templates, naming and folders'),
        ('settings_agents', 'Agents', 'Who works for you, on which model, what they may do, the Workshop, automations and tools'),
        ('settings_connections', 'Connections', 'Accounts, programs, your phone and notifications'),
        ('settings_account', 'Account', 'Your ArchHub account: the same values in the app and on archhub.io'),
        ('settings_this_pc', 'This PC', 'Language, theme, canvas feel, session files, backups, updates and privacy on this PC'),
        ('tool_studio', 'Studio', 'canvas and session workspace settings'),
        ('tool_workshop', 'Workshop', 'projects, tasks and governed work settings'),
        ('tool_brain', 'Brain', 'memory, facts and recall settings'),
        ('tool_baboom', 'BABOOM', 'desktop companion settings'),
        ('tool_connectors', 'Connectors', 'host bridge settings'),
        ('tool_cloud', 'Cloud', 'account, devices and relay settings'),
    )),
    ('output', (
        ('o_skill', 'save_skill', 'template this run'),
        ('o_pdf', 'publish_pdf', 'sheets → PDF files via the live Revit'),
        ('o_spk', 'push_speckle', 'commit the wired rows to a branch'),
        ('h_speckle', 'Speckle', 'commit the wired rows to a branch'),
        ('o_email', 'draft_email', 'draft in Outlook · you send'),
        ('o_notify', 'notify', 'desktop notification'),
        ('o_term', 'terminal', 'a shell in a folder this ArchHub admits'),
    )),
    ('models', ()),
    ('files', ()),
    ('workshop', ()),
    ('connectors', ()),
    ('workspaces', ()),
    ('daily work', ()),
)

# The shelf's category tree in the design's order (LIBCATS): (id, plain label, icon, the card categories it shows).
# A node type keeps the category its own card declares; this only names and orders those categories.
LIBRARY_TREE = (
    ("host", "Programs", "canvas", ("host",)),
    ("file", "Files", "folder", ("file", "files")),
    ("skill", "Workflows and skills", "group", ("skill",)),
    ("trigger", "Starts a run", "clock", ("trigger",)),
    ("governance", "Checks and standards", "check", ("governance", "enforce")),
    ("ai", "Agents and AI", "brain", ("ai", "agents", "models")),
    ("shape", "Lists and data", "library", ("shape",)),
    ("transform", "Change geometry", "arrange", ("transform",)),
    ("logic", "Decide and branch", "arrange", ("logic",)),
    ("input", "Inputs and project data", "settings", ("input", "workspaces")),
    ("math", "Maths", "code", ("math",)),
    ("text", "Text", "edit", ("text",)),
    ("document", "Drawings and media", "docs", ("document", "daily work")),
    ("watch", "Watch for changes", "eye", ("watch",)),
    ("output", "Deliver and send", "send", ("output", "workshop")),
    ("note", "Notes and team", "users", ("note",)),
    ("connect", "Connected services and scripts", "link", ("connect", "connectors")),
    ("office", "Office library (BABOOM)", "library", ("office",)),
    ("settings", "Settings", "settings", ("settings",)),
)

# Design row 7 & 8 node types, now wired to live engines (zero Coming soon / NOT_BUILT).
NOT_BUILT = "Not built yet"
COMING_NODE_TYPES = (
    {"id": "remote_tunnel", "cat": "trigger", "title": "Remote tunnel",
     "sub": "Reach this session from outside this PC while it is armed, held to your Settings policy",
     "engine": "remote.tunnel", "params": {"armed": False, "who_may_connect": "Only me", "ends_after": "1 hour"},
     "_types": {"who_may_connect": "enum", "ends_after": "enum"},
     "paramDefs": [{"id": "who_may_connect", "options": ["Only me", "My office", "Anyone with the link"]},
                   {"id": "ends_after", "options": ["15 minutes", "1 hour", "End of day"]}],
     "ports": {"source": [{"id": "fire", "type": "any"}, {"id": "connected", "type": "list"}],
               "target": [{"id": "policy", "type": "string"}]}},
    {"id": "model_json", "cat": "shape", "title": "Model JSON",
     "sub": "The building as plain data: levels, walls, rooms, doors",
     "engine": "model.json", "params": {"levels": 1},
     "ports": {"source": [{"id": "model", "type": "string"}], "target": [{"id": "brief", "type": "string"}]}},
    {"id": "check_model", "cat": "governance", "title": "Check model",
     "sub": "Checks every field before anything is built; each problem names its field and a suggestion",
     "engine": "model.check", "params": {"stop_on_problems": True},
     "ports": {"source": [{"id": "ok", "type": "string"}, {"id": "problems", "type": "list"}],
               "target": [{"id": "model", "type": "string"}]}},
    {"id": "place_views_on_sheets", "cat": "document", "title": "Place views on sheets",
     "sub": "Places the views itself so nothing overlaps; you choose the sheet size, the scale and the views",
     "engine": "sheets.place_views",
     "params": {"sheet_size": "A1", "scale": "From Projects", "views": "Plans, sections, schedules"},
     "_types": {"sheet_size": "enum", "scale": "enum"},
     "paramDefs": [{"id": "sheet_size", "options": ["A0", "A1", "A3"]},
                   {"id": "scale", "options": ["From Projects", "1:50", "1:100", "1:200", "1:500"]}],
     "ports": {"source": [{"id": "sheets", "type": "list"}], "target": [{"id": "views", "type": "list"}]}},
    # res-094 brief D (WikiSkill): runs only on Run; a better version replaces the skill only on its Approve card.
    {"id": "improve_skill", "cat": "skill", "title": "Improve this skill",
     "sub": "Runs the skill on your cases, learns what breaks, and offers a better version for your approval",
     "engine": "skill.improve", "params": {"skill_file": "", "rounds": 3, "promote": "Ask me", "budget": 0},
     "_types": {"promote": "enum"},
     "paramDefs": [{"id": "promote", "options": ["Ask me", "Never"]},
                   {"id": "rounds", "type": "integer", "min": 1, "max": 8},
                   {"id": "budget", "type": "number", "min": 0}],
     "ports": {"source": [{"id": "best", "type": "file"}, {"id": "report", "type": "list"}],
               "target": [{"id": "skill", "type": "file"}, {"id": "cases", "type": "list"}]}},
)


# Stable placement bindings from the pre-consolidation catalogue. These seed
# compatibility metadata in Cells; the visible catalogue remains LIBRARY_PRESENTATION.
LEGACY_LIBRARY_ITEM_ENGINES = {'a_dims': {'engine': 'library.dimensions', 'params': {'offset': '0', 'style': 'aligned'}},
 'a_rooms': {'engine': 'library.tag_rooms', 'params': {}},
 'a_tags': {'engine': 'library.place_tags', 'params': {'category': 'Doors', 'leader': 'true'}},
 'a_text': {'engine': 'library.add_text', 'params': {'text': '', 'x': '0', 'y': '0'}},
 'c_legend': {'engine': 'library.make_legend', 'params': {'by': 'type'}},
 'c_sched': {'engine': 'library.build_schedule', 'params': {'columns': ''}},
 'c_sheet': {'engine': 'library.place_on_sheet', 'params': {'sheet': '', 'views': ''}},
 'f_cat': {'engine': 'library.filter_field', 'params': {'field': 'category', 'mode': 'keep', 'value': ''}},
 'f_level': {'engine': 'library.filter_field', 'params': {'field': 'level', 'mode': 'keep', 'value': ''}},
 'f_param': {'engine': 'library.filter_compare',
             'params': {'field': '', 'mode': 'keep', 'operator': '==', 'value': ''}},
 'f_pred': {'engine': 'library.filter_rule', 'params': {'mode': 'keep', 'rule': ''}},
 'f_type': {'engine': 'library.filter_field', 'params': {'field': 'type', 'mode': 'keep', 'value': ''}},
 'h_autocad': {'engine': 'cad.host_lines', 'params': {}},
 'h_blender': {'engine': 'blender.exec', 'params': {'code': ''}},
 'h_dropbox': {'engine': 'dropbox.list', 'params': {'path': ''}},
 'h_excel': {'engine': 'office.read', 'params': {'operation': 'excel.list_workbooks'}},
 'h_max': {'engine': 'max.exec', 'params': {'code': ''}},
 'h_notion': {'engine': 'notion.search', 'params': {'query': ''}},
 'h_outlook': {'engine': 'outlook.inbox', 'params': {'count': '20'}},
 'h_ppt': {'engine': 'office.read', 'params': {'operation': 'powerpoint.list_presentations'}},
 'h_revit': {'engine': 'revit.sessions', 'params': {}},
 'h_rhino': {'engine': 'rhino.exec', 'params': {'code': ''}},
 'h_speckle': {'engine': 'library.push_speckle',
               'params': {'branch': 'archhub/main', 'message': 'ArchHub push', 'project': '', 'server': ''}},
 'h_word': {'engine': 'office.read', 'params': {'operation': 'word.list_documents'}},
 'i_embed': {'engine': 'library.embed', 'params': {'query': ''}},
 'i_match': {'engine': 'library.match_skill', 'params': {'count': '3', 'intent': ''}},
 'i_think': {'engine': 'library.think', 'params': {'max_tokens': '600', 'model': '', 'prompt': ''}},
 'i_vis': {'engine': 'library.vision',
           'params': {'image_path': '', 'max_tokens': '600', 'model': '', 'prompt': ''}},
 'l_if': {'engine': 'library.if', 'params': {'rule': ''}},
 'l_loop': {'engine': 'library.loop', 'params': {}},
 'l_merge': {'engine': 'library.merge', 'params': {'mode': 'concat'}},
 'l_switch': {'engine': 'library.switch', 'params': {'cases': 'a, b, c', 'key': 'a'}},
 'o_email': {'engine': 'library.draft_email', 'params': {'body': '', 'subject': '', 'to': ''}},
 'o_notify': {'engine': 'library.notify', 'params': {'message': '', 'notice_title': 'ArchHub'}},
 'o_pdf': {'engine': 'library.publish_pdf', 'params': {'folder': '', 'sheets': ''}},
 'o_skill': {'engine': 'library.save_skill', 'params': {'description': '', 'name': '', 'path': ''}},
 'o_spk': {'engine': 'library.push_speckle',
           'params': {'branch': 'archhub/main', 'message': 'ArchHub push', 'project': '', 'server': ''}},
 'o_term': {'engine': 'library.terminal', 'params': {'command': '', 'cwd': ''}},
 'r_doc_paras': {'engine': 'office.read', 'params': {'operation': 'word.list_paragraphs'}},
 'r_doors': {'engine': 'revit.read', 'params': {'operation': 'revit.list_doors'}},
 'r_levels': {'engine': 'revit.read', 'params': {'operation': 'revit.list_levels'}},
 'r_ppt_slides': {'engine': 'office.read', 'params': {'operation': 'powerpoint.list_slides'}},
 'r_selection': {'engine': 'revit.read', 'params': {'operation': 'revit.get_selection'}},
 'r_sheets': {'engine': 'revit.read', 'params': {'operation': 'revit.list_sheets'}},
 'r_views': {'engine': 'revit.read', 'params': {'operation': 'revit.list_views'}},
 'r_walls': {'engine': 'revit.read', 'params': {'operation': 'revit.list_walls'}},
 'r_warnings': {'engine': 'revit.read', 'params': {'operation': 'revit.list_warnings'}},
 'r_windows': {'engine': 'revit.read', 'params': {'operation': 'revit.list_windows'}},
 'r_xl_sheets': {'engine': 'office.read', 'params': {'operation': 'excel.list_worksheets'}},
 't_group': {'engine': 'library.group_by', 'params': {'by': ''}},
 't_move': {'engine': 'library.move', 'params': {'dx': '0', 'dy': '0', 'dz': '0'}},
 't_rot': {'engine': 'library.rotate', 'params': {'cx': '0', 'cy': '0', 'degrees': '0'}},
 't_scale': {'engine': 'library.scale', 'params': {'cx': '0', 'cy': '0', 'factor': '1'}},
 't_setp': {'engine': 'library.set_field', 'params': {'field': '', 'value': ''}},
 't_sort': {'engine': 'library.sort_by', 'params': {'by': '', 'direction': 'asc'}},
 'tool_baboom': {'engine': 'tool.baboom',
                 'params': {'start_with_archhub': True, 'tool': 'baboom'}},
 'tool_brain': {'engine': 'tool.brain', 'params': {'tool': 'brain'}},
 'tool_cloud': {'engine': 'tool.cloud', 'params': {'tool': 'cloud'}},
 'tool_connectors': {'engine': 'tool.connectors', 'params': {'tool': 'connectors'}},
 'tool_studio': {'engine': 'tool.studio', 'params': {'tool': 'studio'}},
 'tool_workshop': {'engine': 'tool.workshop',
                   'params': {'archive_after_idle_days': '20',
                              'stale_claim_after_idle_minutes': '30',
                              'tool': 'workshop'}}}
for _legacy_item, _legacy_binding in LEGACY_LIBRARY_ITEM_ENGINES.items():
    LIBRARY_ITEM_ENGINES.setdefault(_legacy_item, _legacy_binding)


_NUMBER_NAMES = {
    "min", "max", "step", "dx", "dy", "dz", "degrees", "cx", "cy", "factor", "offset",
    "x", "y", "limit", "temperature", "top_p",
}
_BOOL_NAMES = {
    "keep_running_in_tray", "start_with_archhub", "activate", "transaction",
    "update_auto_apply_on_quit", "update_preview_channel", "update_install_when_idle",
}
_INTEGER_NAMES = {"count", "port", "width_px", "max_tokens", "backup_count"}


def _param_kind(item_id, name, value, ports, explicit):
    """The parameter's real type. Numbers are not stored as digit strings."""
    if name in explicit:
        return explicit[name]
    if item_id == "n_number" and name in ("value", "min", "max", "step"):
        return "number"
    if item_id == "n_slider" and name in ("min", "max", "step", "value"):
        return "number"
    if item_id == "n_yesno" and name == "value":
        return "bool"
    if item_id in ("math_expression", "math_series") and name in ("a", "b", "c", "x", "y", "start"):
        return "number"
    source = {port.get("id"): port.get("type") for port in (ports or {}).get("source") or ()}
    if name == "value" and source.get("value") == "number":
        return "number"
    if name == "value" and source.get("value") == "boolean":
        return "bool"
    if isinstance(value, bool) or name in _BOOL_NAMES:
        return "bool"
    if name in _INTEGER_NAMES or str(name).endswith(("_ms", "_bytes")):
        return "integer"
    if name in _NUMBER_NAMES or str(name).endswith(("_seconds", "_minutes", "_days")):
        return "number"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    return "text"


def _blank_number(name, value):
    return name in ("min", "max") or value is None


def _coerce_kind(kind, name, value):
    if kind == "bool":
        if isinstance(value, bool):
            return value
        token = str(value).strip().casefold()
        if token in ("true", "1", "yes"):
            return True
        if token in ("false", "0", "no", ""):
            return False
        raise ValueError("%s must be true or false" % name)
    if kind in ("number", "integer"):
        if value is None or (isinstance(value, str) and not value.strip()):
            if _blank_number(name, value):
                return None
            raise ValueError("%s needs a number" % name)
        if isinstance(value, bool) or not isinstance(value, (int, float, str)):
            raise ValueError("%s is not a number" % name)
        try:
            number = float(value)
        except ValueError:
            raise ValueError("%s is not a number" % name) from None
        if not math.isfinite(number):
            raise ValueError("%s is not a finite number" % name)
        if kind == "integer" and number != int(number):
            raise ValueError("%s must be a whole number" % name)
        return int(number) if number == int(number) else number
    if value is None:
        return ""
    return value if isinstance(value, str) else value


def _within(name, value, low, high):
    if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
        return
    if low is not None and value < low:
        raise ValueError("%s is below min %s" % (name, low))
    if high is not None and value > high:
        raise ValueError("%s is above max %s" % (name, high))


_TYPING_SEEDS = False


def _setting_bounds(item_id):
    if _TYPING_SEEDS or item_id != "tool_workshop":
        return {}
    try:
        from .settings_owner import _APPLICATION_SETTING_SPECS
    except Exception:  # noqa: BLE001 - bounds are checked again when the settings node runs
        return {}
    return _APPLICATION_SETTING_SPECS


def _type_entry(entry):
    """Replace stringly params with their real types and give each one a socket."""
    explicit = entry.pop("_types", None) or {}
    raw = entry.get("ports") or {}
    ports = {
        "source": [dict(port) for port in raw.get("source") or ()],
        "target": [dict(port) for port in raw.get("target") or ()],
    }
    entry["ports"] = ports
    params = dict(entry.get("params") or {})
    bounds = _setting_bounds(entry.get("id"))
    supplied = {p['id']: p for p in entry.get('paramDefs', [])}
    definitions = []
    for name, value in params.items():
        kind = _param_kind(entry.get("id"), name, value, ports, explicit)
        coerced = _coerce_kind(kind, name, value)
        spec = bounds.get(name)
        low = high = None
        if spec and spec[0] == "number":
            low, high = spec[1]["min"], spec[1]["max"]
            _within(name, coerced, low, high)
        if entry.get("id") in ("n_number", "n_slider") and name == "value":
            low, high = params.get("min"), params.get("max")
            low = None if low in ("", None) else low
            high = None if high in ("", None) else high
        params[name] = coerced
        definition = {"id": name, "name": name.replace("_", " "), "type": kind}
        if name in supplied:
            definition.update(supplied[name])
        if kind in ("number", "integer") and (name in ("min", "max") or coerced is None):
            definition["optional"] = True
        if kind in ("number", "integer") and name not in ("min", "max") and low is not None:
            definition["min"] = low
        if kind in ("number", "integer") and name not in ("min", "max") and high is not None:
            definition["max"] = high
        definitions.append(definition)
    if entry.get("id") in ("n_number", "n_slider"):
        _within("value", params.get("value"), params.get("min"), params.get("max"))
        for definition in definitions:
            if definition["id"] == "value":
                definition["min"] = params.get("min")
                definition["max"] = params.get("max")
        for port in ports["source"]:
            if port.get("id") == "value":
                port["type"] = "number"
        if not any(port.get("id") == "value" for port in ports["source"]):
            ports["source"].append({"id": "value", "type": "number"})
    entry["params"] = params
    entry["paramDefs"] = definitions
    from .node_params import socket_type
    present = {port.get("id") for port in ports["target"]}
    for definition in definitions:
        if definition["id"] not in present and not (
                str(entry.get("id") or "").startswith("skill:") and definition["id"] in ("skill", "session_file")):
            ports["target"].append({"id": definition["id"], "type": socket_type(definition["type"])})
            present.add(definition["id"])
    entry["sockets"] = {
        "source": [port["id"] for port in ports["source"]],
        "target": [port["id"] for port in ports["target"]],
    }
    return entry


def _engine_category(engine):
    for category, rows in LIBRARY_PRESENTATION:
        if any(binding.get(item, {}).get('engine') == engine for item, _title, _summary in rows
               for binding in (LIBRARY_ITEM_ENGINES, LEGACY_LIBRARY_ITEM_ENGINES)):
            return category
    if engine == 'skill':
        return 'skill'
    families = (
        (("vision.", "cad."), "input"),
        (("lines.",), "watch"),
        (("notion.", "dropbox.", "connector."), "connect"),
        (("office_library.",), "office"),
        (("revit.", "max.", "rhino.", "blender.", "office.", "outlook.", "excel.", "pdf.",
          "acad.", "autocad.", "hosts.", "host."), "host"),
        (("brain.", "ai.", "baboom."), "ai"),
        (("tool.", "settings."), "settings"),
        (("trigger.", "remote."), "trigger"),
        (("model.json",), "shape"),
        (("model.check",), "governance"),
        (("sheets.",), "document"),
        (("skills.", "skill."), "skill"),
        (("control.", "mods."), "logic"),
        (("library.publish_package",), "output"),
    )
    category = next((category for prefixes, category in families if str(engine).startswith(prefixes)), None)
    if category is None:
        raise ValueError('Uncategorised engine: ' + str(engine))
    return category


def _engine_entry(engine):
    return {
        "id": "engine:" + str(engine).replace(".", "_"),
        "cat": _engine_category(engine),
        "title": str(engine).replace(".", " ").replace("_", " "),
        "sub": engine,
        "engine": engine,
        "params": {},
        "ports": {
            "source": [{"id": "out", "type": "any"}],
            "target": [{"id": "in", "type": "any"}],
        },
    }


def _host_entry(spec):
    params = dict(spec["params"] if spec.get("params") is not None else {})
    return {
        "id": spec["id"],
        "cat": spec.get("cat", "host"),
        "title": spec["title"],
        "sub": spec.get("sub") or spec["title"],
        "engine": spec["engine"],
        "params": params,
        "_types": dict(spec.get("types") or {}),
        **({"hidden": True} if spec.get("hidden") else {}),
        "ports": {key: [dict(port) for port in rows] for key, rows in spec["ports"].items()} if spec.get("ports") else {
            "source": [{"id": "out", "type": "any"}],
            "target": [{"id": "in", "type": "any"}],
        },
    }


def _canvas_extra_items():
    from .canvas_documents import thing_items
    from .node_datasets import CATALOGUE_ITEM as dataset_item, FIELD_ITEM
    from .node_params import CATALOGUE_ITEM
    rows = [{
        "id": "data.convert", "cat": "shape", "title": "Convert", "sub": "Convert a wired value",
        "engine": "data.convert", "params": {"target_type": "text"},
        "ports": {"source": [{"id": "out", "type": "any"}], "target": [{"id": "in", "type": "any"}]},
    }]
    rows.append({
        "id": "ui_element", "cat": "input", "title": "UI element",
        "sub": "An editable Button, Card, or Text element",
        "engine": "data.constant",
        "params": dict(element="Button", label="Button", value="Button", width=160, height=48,
                       colour="#3b82f6", enabled=True, action="Canvas"),
        "_types": {"colour": "color", "element": "enum"},
        "paramDefs": [{"id": "element", "options": ["Button", "Card", "Text"]}],
        "ports": {"source": [{"id": "value", "type": "string"}], "target": []},
    })
    rows.extend(thing_items())
    rows.extend(dict(item) for item in (CATALOGUE_ITEM, dataset_item, FIELD_ITEM, *COMING_NODE_TYPES))
    for row in rows:
        if row.get("available") is False:  # its own declaration: designed, not built; every add path refuses noEngine
            row.update(noEngine=True, reason=NOT_BUILT)
    return rows


# The Save as node type dialog's words, filed where the design files them (archhub-directions catOf).
SAVED_CATEGORIES = {'Checks': 'governance', 'Files': 'file', 'Project': 'input', 'Scripts': 'connectors', 'Skills: yours': 'skill'}


def _saved_category(chosen):
    """The category he chose when saving: kept when it is one of the Library's categories, else "skill"."""
    known = {category for category, _ in LIBRARY_PRESENTATION}
    category = SAVED_CATEGORIES.get(chosen, chosen)
    return category if category in known else 'skill'


def _skill_entry(loaded, items):
    from .session_files import skill_ports
    skill, path = loaded["skill"], loaded["path"]
    ports = skill_ports(skill, items)
    definition = skill.get('properties', {}).get('nodeType', {})
    public = definition.get('public', [])
    for index, entry in enumerate(public):
        for port in ports['target']:
            if port['id'] == entry['socket']:
                port['id'] = 'public_' + str(index)
    return {
        "id": "skill:" + skill["id"],
        "cat": _saved_category(definition.get('category')),
        "title": skill["title"],
        "sub": "Your workflow · %d steps · drops in as one node" % len(skill["nodes"]),
        "engine": "skill",
        "params": {"skill": skill["id"], "session_file": str(path), **{'public_'+str(i): entry['value'] for i, entry in enumerate(public)}},
        "paramDefs": [{'id': 'public_'+str(i), **{k: v for k, v in entry['definition'].items() if k != 'id'}} for i, entry in enumerate(public)],
        "path": str(path),
        "ports": ports,
    }


# Per saved file: (its size+mtime, the cards built before the skills, its finished card, its linked files' stamps).
_SKILL_CARDS = {}
_LOG = logging.getLogger(__name__)


def _file_stamp(path):
    try:
        info = os.stat(path)
    except OSError as missing:
        # A missing file has no stamp; its return or replacement changes the stamp and rebuilds the card.
        _LOG.debug("no stamp for %s: %s", path, missing)
        return None
    return info.st_mtime_ns, info.st_size


def _linked_files(skills):
    """Every file a skill links, followed through linked files (bounded like check_session_links), with its stamp.

    A linked file may live outside the Library folder; its edits change the skill's purity and sockets."""
    from .session_files import local_path, read_document
    found, queue = {}, list(skills)
    while queue and len(found) < 128:
        document = queue.pop()
        for node in document.get('nodes') or []:
            target = (node.get('params') or {}).get('session_file') if node.get('type') == 'skill' else None
            if not target:
                continue
            path = str(local_path(target))
            if path in found:
                continue
            found[path] = _file_stamp(path)
            try:
                queue.append(read_document(path))
            except (OSError, ValueError) as unreadable:
                # Its stamp is still recorded, so the card is rebuilt once the file is readable again.
                _LOG.debug("linked file %s not followed: %s", path, unreadable)
    return found


def _skill_card_reusable(held, mark, base):
    return (held is not None and held[0] == mark and held[1] == base
            and all(_file_stamp(path) == stamp for path, stamp in held[3].items()))


_CARDS_VERSION = 1
_CARDS_LOADED = set()  # card files already read in this process


def _cards_file():
    from .user_paths import state_directory
    return state_directory() / 'cache' / 'library-skill-cards.json'


def _stamp_tuple(value):
    return tuple(value) if value else None


def _load_skill_cards():
    """Disposable acceleration (spec 3.1.5): a missing, unreadable or older file only means the cards are rebuilt."""
    path = _cards_file()
    if str(path) in _CARDS_LOADED:
        return
    _CARDS_LOADED.add(str(path))
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(data, dict) or data.get('version') != _CARDS_VERSION or not isinstance(data.get('cards'), dict):
            raise ValueError('not a version %d card file' % _CARDS_VERSION)
        loaded = {key: (_stamp_tuple(mark), tuple(base), card, {link: _stamp_tuple(stamp) for link, stamp in links.items()})
                  for key, (mark, base, card, links) in data['cards'].items()}
    except (OSError, ValueError, TypeError, AttributeError) as unusable:
        _LOG.debug("Library card file %s not used: %s", path, unusable)
        return
    for key, held in loaded.items():
        _SKILL_CARDS.setdefault(key, held)


def _save_skill_cards():
    path = _cards_file()
    rows = {key: [list(mark) if mark else None, list(base), card, {link: list(stamp) if stamp else None
                                                                   for link, stamp in links.items()}]
            for key, (mark, base, card, links) in _SKILL_CARDS.items()}
    temporary = path.with_name(path.name + '.tmp')
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps({'version': _CARDS_VERSION, 'cards': rows}), encoding='utf-8')
        os.replace(temporary, path)
    except (OSError, TypeError, ValueError) as unsaved:
        # The cards stay in memory; the next start rebuilds them once.
        _LOG.debug("Library card file %s not saved: %s", path, unsaved)


def _host_program(entry: Mapping[str, object]) -> str | None:
    """Canonical program label for host cards (PROGS_G in archhub-directions)."""
    explicit = entry.get("program")
    if isinstance(explicit, str) and explicit:
        return explicit
    item_id = str(entry.get("id") or "")
    engine = str(entry.get("engine") or "")
    params = entry.get("params") if isinstance(entry.get("params"), Mapping) else {}
    operation = str(params.get("operation") or "")
    host_param = str(params.get("host") or "").strip().casefold()
    if engine.startswith("revit.") or item_id in ("h_revit", "r_walls", "r_doors", "r_windows", "r_sheets",
                                                  "r_views", "r_levels", "r_selection", "r_warnings") or host_param == "revit":
        return "Revit"
    if engine.startswith(("acad.", "autocad.", "cad.")) or item_id == "h_autocad" or host_param in ("autocad", "acad"):
        return "AutoCAD"
    if engine.startswith("excel.") or operation.startswith("excel.") or item_id in ("h_excel", "f_write_table", "r_xl_sheets", "r_xl_range") or host_param == "excel":
        return "Excel"
    if engine.startswith("outlook.") or item_id in ("h_outlook", "o_email", "o_email_handoff") or host_param == "outlook":
        return "Outlook"
    if engine.startswith("max.") or item_id in ("h_max", "max_render_view") or host_param == "max":
        return "3ds Max"
    if engine.startswith("rhino.") or item_id in ("h_rhino", "rhino_bake_geometry") or host_param == "rhino":
        return "Rhino"
    if engine.startswith("blender.") or item_id in ("h_blender", "blender_render_scene") or host_param == "blender":
        return "Blender"
    return None


def _complete_library(groups):
    """One catalogue: existing cards, every pipeline engine, every host tool, every skill file."""
    from .canvas_documents import node_contract
    from .native_host_tools import HOST_TOOLS
    from .pipeline_engines import PIPELINE_ENGINES

    items = [item for group in groups for item in group["items"]]
    seen = {item["id"] for item in items}

    def listed(item):
        return not item.get("hidden") and not item.get("noEngine")

    covered = {item["engine"] for item in items if listed(item)}

    def add(entry):
        _type_entry(entry)
        if entry["id"] in seen:
            return
        seen.add(entry["id"])
        items.append(entry)
        if listed(entry):
            covered.add(entry["engine"])
        LIBRARY_ITEM_ENGINES.setdefault(entry["id"], {"engine": entry["engine"], "params": dict(entry["params"])})
        if entry["engine"] not in ENGINE_SOCKETS:
            ENGINE_SOCKETS[entry["engine"]] = {
                "source": tuple(port["id"] for port in entry["ports"]["source"]) or ("out",),
                "target": tuple(port["id"] for port in entry["ports"]["target"]) or ("in",),
            }

    for item in list(items):
        _type_entry(item)
        held = LIBRARY_ITEM_ENGINES.get(item["id"])
        if held is not None:
            held["params"] = dict(item["params"])
    for entry in _canvas_extra_items():
        add(entry)
    present = {item["id"]: item for item in items}
    for spec in HOST_TOOLS:
        current = present.get(spec["id"])
        if current is not None:
            # The card already exists. A hidden compatibility row comes back
            # into the one catalogue; its parameters stay the card's own.
            if current.get("hidden"):
                current["hidden"] = False
                current["cat"] = "host"
            continue
        add(_host_entry(spec))
    for engine in sorted(PIPELINE_ENGINES):
        if engine not in covered:
            add(_engine_entry(engine))
            covered.add(engine)
    # Saved skills cost two document reads each (sockets, then purity through linked_session). Each file's
    # finished card is reused while that file, every file it links (inside or outside the Library folder) and the
    # cards built before the skills are unchanged; saving one canvas rebuilds only that canvas's card.
    from . import session_files as _sf
    read_document, sessions_directory = _sf.read_document, _sf.sessions_directory
    _load_skill_cards()
    base = tuple(sorted(seen))
    reused, fresh, present = set(), [], set()
    if getattr(_sf.load_skills, '__module__', '') != 'nodelang.session_files':
        for loaded in _sf.load_skills():
            add(_skill_entry(loaded, items))
    else:
        skill_dir = (sessions_directory(_wait_for_locks=False)
                     if getattr(sessions_directory, '__module__', '') == 'nodelang.session_files'
                     else sessions_directory())
        shared_doc = getattr(read_document, '__module__', '') == 'nodelang.session_files'
        for path in sorted(skill_dir.glob('*.archhub')):
            key, mark = str(path), _file_stamp(path)
            present.add(key)
            held = _SKILL_CARDS.get(key)
            if _skill_card_reusable(held, mark, base):
                entry = copy.deepcopy(held[2])
                reused.add(id(entry))
            else:
                try:
                    skill = read_document(path, shared=True) if shared_doc else read_document(path)
                except (OSError, ValueError) as unreadable:
                    _LOG.debug("saved session %s left out of the Library: %s", path, unreadable)
                    _SKILL_CARDS.pop(key, None)
                    continue
                entry = _skill_entry({'path': path, 'skill': skill}, items)
                fresh.append((key, mark, entry, skill))
            add(entry)
    gone = set(_SKILL_CARDS) - present if getattr(_sf.load_skills, '__module__', '') == 'nodelang.session_files' else set()
    for key in gone:
        del _SKILL_CARDS[key]
    for item in items:
        # A reused skill card keeps its saved, parameter-aware purity; the engine default must not replace it.
        kept = item.get('pure') if id(item) in reused else None
        item.update(node_contract(item.get("engine")))
        if item.get('engine') == 'script.python' or (item.get('engine') == 'skill' and id(item) not in reused):
            from .canvas_documents import is_pure
            item['pure'] = is_pure(item['engine'], item.get('params'))
        elif kept is not None:
            item['pure'] = kept
    for key, mark, entry, skill in fresh:
        _SKILL_CARDS[key] = (mark, base, copy.deepcopy(entry), _linked_files([skill]))
    if fresh or gone:
        _save_skill_cards()
    categories = engine_categories([{'items': items}])
    buckets = {category: [] for category, _rows in LIBRARY_PRESENTATION}
    for item in items:
        # A saved skill sits in the category he chose when saving (_saved_category); every other card sits with its engine.
        category = item['cat'] if item.get('engine') == 'skill' and item.get('cat') in buckets else categories.get(item['engine'])
        if category not in buckets:
            raise ValueError('Uncategorised engine: ' + item['engine'])
        item['cat'] = category
        if category == 'host' or item.get('program'):
            prog = _host_program(item)
            if prog:
                item['program'] = prog
        buckets[category].append(item)
    groups[:] = [{"cat": category, "items": rows} for category, rows in buckets.items() if rows]


def _type_seed_params():
    """The hand-kept card defaults become real types. Membership is filled when the catalogue is built."""
    global _TYPING_SEEDS
    _TYPING_SEEDS = True
    try:
        _type_seed_params_now()
    finally:
        _TYPING_SEEDS = False


def _type_seed_params_now():
    for item_id, wiring in LIBRARY_ITEM_ENGINES.items():
        entry = {"id": item_id, "engine": wiring.get("engine"), "params": dict(wiring.get("params") or {}),
                 "ports": {"source": [], "target": []}}
        try:
            _type_entry(entry)
        except ValueError:
            continue
        wiring["params"] = entry["params"]


_BUILDING_CATALOGUE = False
_CATALOGUE_PORTS: dict[tuple[str, str], dict] = {}


def library_catalogue() -> list:
    """One category tree, including old placement IDs and unavailable-card reasons."""
    global _BUILDING_CATALOGUE
    from .pipeline_engines import PIPELINE_ENGINES
    _BUILDING_CATALOGUE = True
    try:
        for item_id in [key for key in LIBRARY_ITEM_ENGINES if key not in _SEED_ITEM_IDS]:
            del LIBRARY_ITEM_ENGINES[item_id]
        listed_ids = {item for _category, rows in LIBRARY_PRESENTATION for item, _title, _summary in rows}
        sections = {}
        for category, rows in LIBRARY_PRESENTATION:
            sections.setdefault(category, []).extend(rows)
        for item, wiring in list(LIBRARY_ITEM_ENGINES.items()):
            if item not in _SEED_ITEM_IDS:
                continue
            if item not in listed_ids:
                raise ValueError('Uncategorised Library item: ' + item + ' (' + wiring['engine'] + ')')
        groups = []
        for category, rows in sections.items():
            items = []
            for item, title, summary in rows:
                wiring = LIBRARY_ITEM_ENGINES.get(item)
                if wiring is None:
                    continue
                entry = {
                    "id": item, "cat": category, "title": title, "sub": summary,
                    "engine": wiring["engine"], "params": dict(wiring["params"]),
                    "sockets": {side: list(names) for side, names in engine_sockets(wiring["engine"]).items()},
                    "ports": copy.deepcopy(wiring["ports"]) if wiring.get("ports") else library_item_ports(item, wiring["engine"], title),
                    **({"paramDefs": [dict(row) for row in wiring["paramDefs"]]} if wiring.get("paramDefs") else {}),
                    **({"program": wiring["program"]} if wiring.get("program") else {}),
                    **({"approvalRequired": True} if wiring.get("approvalRequired") else {}),
                    **({"effect": True} if wiring.get("effect") else {}),
                }
                legacy = LEGACY_LIBRARY_ITEM_ENGINES.get(item)
                if legacy is not None and legacy != wiring:
                    entry["compatibility"] = {legacy["engine"]: {
                        "engine": legacy["engine"], "params": dict(legacy["params"])}}
                reason = LIBRARY_ITEMS_WITHOUT_ENGINE.get(item)
                if not engine_runs(wiring["engine"], PIPELINE_ENGINES) or reason:
                    entry["noEngine"] = True
                    entry["reason"] = reason or "engine %s is not in this build" % wiring["engine"]
                items.append(entry)
            groups.append({"cat": category, "items": items})
        _complete_library(groups)
        _CATALOGUE_PORTS.clear()
        for group in groups:
            for row in group.get("items", ()):
                _CATALOGUE_PORTS[(str(row.get("id") or ""), str(row.get("engine") or ""))] = copy.deepcopy(row["ports"])
        return groups
    finally:
        _BUILDING_CATALOGUE = False


def _base_catalogue_interfaces() -> dict:
    """(name, engine) -> declared base catalogue interfaces."""
    from .base_universal_catalogue import BASE_CATALOGUE
    out = {}
    for entry in BASE_CATALOGUE:
        engine = entry.get("engine")
        name = entry.get("name")
        if not engine or not name:
            continue
        out[(str(name).casefold(), str(engine))] = dict(entry.get("interfaces") or {})
    return out

def _interface_ports(interfaces: Mapping[str, object], sockets: Mapping[str, object]) -> dict:
    by_side = {"source": [], "target": []}
    for name, spec in (interfaces or {}).items():
        if not isinstance(spec, Mapping):
            spec = {}
        direction = str(spec.get("direction") or "").lower()
        side = "source" if direction in ("output", "out", "source") else "target"
        type_name = str(spec.get("type") or spec.get("logical_type") or "any")
        cardinality = "many" if spec.get("multiple") or type_name == "list" else "one"
        by_side[side].append({
            "id": str(name),
            "type": type_name,
            "cardinality": cardinality,
        })
    known = {side: {port["id"] for port in ports} for side, ports in by_side.items()}
    for side, names in sockets.items():
        for name in names:
            if str(name) not in known[side]:
                by_side[side].append({
                    "id": str(name),
                    "type": "unknown",
                    "cardinality": "unknown",
                })
    return by_side

def library_item_ports(item: str, engine: str, title: str = "") -> dict:
    """Projected port metadata: id, type and cardinality for the library card."""
    if not _BUILDING_CATALOGUE and title and (str(item or ""), str(engine or "")) in _CATALOGUE_PORTS:
        return copy.deepcopy(_CATALOGUE_PORTS[(str(item or ""), str(engine or ""))])
    sockets = engine_sockets(engine)
    interfaces = _base_catalogue_interfaces().get((str(title or "").casefold(), str(engine or "")), {})
    from .clean_office_adapter import COORDINATION_NODES, coordination_catalogue
    if engine in COORDINATION_NODES:
        interfaces = next(entry['interfaces'] for entry in coordination_catalogue() if entry['engine'] == engine)
    if engine == 'research.weighted':
        interfaces = {'in':{'type':'list','direction':'input'},'criteria':{'type':'list','direction':'input'},
                      'method':{'type':'string','direction':'input'},
                      'out':{'type':'list','direction':'output'}}
    if engine in DECISION_INTERFACES:
        interfaces = DECISION_INTERFACES[engine]
    if engine == "library.publish_pdf":
        interfaces = {**interfaces, "sheet_set": {"type": "string", "direction": "input"}, "sheet_size": {"type": "string", "direction": "input"}}
    if engine == "library.place_on_sheet":
        interfaces = {**interfaces, "sheet": {"type": "string", "direction": "input"},
                      "views": {"type": "list", "direction": "input"}}
    if engine in ("revit.create_sheets", "library.place_on_sheet"):
        interfaces = {**interfaces, "title_block": {"type": "string", "direction": "input"}}
    return _interface_ports(interfaces, sockets)


def engine_categories(groups=None) -> dict:
    """Every engine uses the category assigned by the single Library tree."""
    from .pipeline_engines import PIPELINE_ENGINES
    categories = {}
    for category, rows in LIBRARY_PRESENTATION:
        for item, _title, _summary in rows:
            for binding in (LIBRARY_ITEM_ENGINES, LEGACY_LIBRARY_ITEM_ENGINES):
                if item in binding:
                    categories.setdefault(binding[item]['engine'], category)
    for item in _canvas_extra_items():
        categories.setdefault(item['engine'], item['cat'])
    engines = set(PIPELINE_ENGINES) | STEM_RUN_ENGINES | {'baboom.status', 'baboom.presence', 'skill'}
    if groups is not None:
        for group in groups:
            for item in group['items']:
                categories.setdefault(item['engine'], item['cat'])
                engines.add(item['engine'])
    for engine in sorted(engines):
        if engine not in categories:
            categories[engine] = _engine_category(engine)
    return categories

__all__ = [
    "LIBRARY_ENGINES",
    "set_notify_surface",
    "engine_categories",
    "LIBRARY_ITEM_ENGINES",
    "LIBRARY_ITEMS_WITHOUT_ENGINE",
    "ENGINE_SOCKETS",
    "STEM_EFFECT_ENGINES",
    "engine_sockets",
    "library_catalogue",
]


# Compatibility names share the NODES engine implementation and verifier state.
from . import nodeslib_v2_engines as _nodeslib  # noqa: E402
_digest_payload = _nodeslib._digest_payload
_params_with_wired_grant = _nodeslib._params_with_wired_grant
_verified_write_grant = _nodeslib._verified_write_grant
_require_grant = _nodeslib._require_grant
_require_file_grant = _nodeslib._require_file_grant
_confirmed_write = _nodeslib._confirmed_write
_revit = _nodeslib._revit
revit_elements_of_category = _nodeslib.revit_elements_of_category
revit_get_parameter = _nodeslib.revit_get_parameter
revit_set_parameter = _nodeslib.revit_set_parameter
revit_create_sheets = _nodeslib.revit_create_sheets
revit_renumber_rename = _nodeslib.revit_renumber_rename
write_table_file = _nodeslib.write_table_file
approval_gate = _nodeslib.approval_gate

# HOME3: the ordinary pipeline owns package publication; signed grants and the
# existing file broker remain mandatory, including when run from Workshop.
LIBRARY_ENGINES["library.publish_package"] = _nodeslib.publish_package
ENGINE_SOCKETS["library.publish_package"] = {"source": ("out", "folder", "receipt"), "target": ("grant",)}

# Appended identities keep every existing saved catalogue placement stable.
from .enforce import engine as _enforce_engine, defaults as _enforce_defaults
LIBRARY_ENGINES["archhub.enforce"] = _enforce_engine
LIBRARY_ITEM_ENGINES["archhub_enforce"] = {"engine": "archhub.enforce", "params": _enforce_defaults()}
ENGINE_SOCKETS["archhub.enforce"] = {
    "source": ("admitted", "diagnostics", "out"),
    "target": ("pending", *_enforce_defaults()),
}
LIBRARY_PRESENTATION = LIBRARY_PRESENTATION + (("enforce", (("archhub_enforce", "Enforce", "Check pending writes; correct compiler diagnostics before approval"),)),)
LIBRARY_ITEM_ENGINES['research_valuation'] = {'engine':'research.weighted','params':{'criteria':'[]','method':'TOPSIS'},
                                              'paramDefs':[{'id':'method','name':'Method','type':'choice','options':list(VALUATION_METHODS)}]}

# Existing catalogue projection seeds these same cards and their wireable parameters.
from .clean_office_adapter import COORDINATION_NODES as _COORDINATION_NODES
_coordination_rows = []
for _engine, _spec in _COORDINATION_NODES.items():
    _label, _defaults, _outputs = _spec['title'], _spec['params'], _spec['outputs']
    ENGINE_SOCKETS[_engine] = {'source': tuple(_outputs), 'target': ('in', *tuple(_defaults))}
    _card_defaults = {key: json.dumps(value) if isinstance(value, (list, dict, bool)) else value
                      for key, value in _defaults.items()}
    if _engine == 'library.draft_email':
        for _item in ('o_email', 'o_email_handoff'):
            LIBRARY_ITEM_ENGINES[_item]['params'] = dict(_card_defaults)
        continue
    _item = _engine.replace('.', '_')
    LIBRARY_ITEM_ENGINES[_item] = {'engine': _engine, 'params': dict(_card_defaults)}
    _coordination_rows.append((_item, _label, _label))
LIBRARY_PRESENTATION = (*LIBRARY_PRESENTATION, ('host', tuple(_coordination_rows)))
LIBRARY_PRESENTATION = LIBRARY_PRESENTATION + (('logic', (('research_valuation','Decision score','Rank wired options by weighted criteria (TOPSIS or weighted sum); re-ranks as you edit'),)),)

# Decision nodes: pure, time-bounded solvers over wired rows (decision_engines.py).
from .decision_engines import optimize as _decide_optimize, schedule as _decide_schedule, SENSES as _DECISION_SENSES, MAX_SOLVE_CAP as _DECISION_MAX_SOLVE_CAP
LIBRARY_ENGINES['decide.optimize'] = _decide_optimize
LIBRARY_ENGINES['decide.schedule'] = _decide_schedule
ENGINE_SOCKETS['decide.optimize'] = {
    'source': ('out', 'objective', 'status'),
    'target': ('in', 'objective', 'sense', 'constraints', 'max_each', 'whole_amounts', 'time_limit'),
}
ENGINE_SOCKETS['decide.schedule'] = {
    'source': ('out', 'finish', 'status'),
    'target': ('in', 'crews', 'time_limit'),
}
DECISION_INTERFACES = {
    'decide.optimize': {
        'in': {'type': 'list', 'direction': 'input'},
        'constraints': {'type': 'list', 'direction': 'input'},
        'objective': {'type': 'string', 'direction': 'input'},
        'sense': {'type': 'choice', 'direction': 'input'},
        'max_each': {'type': 'number', 'direction': 'input'},
        'whole_amounts': {'type': 'boolean', 'direction': 'input'},
        'time_limit': {'type': 'number', 'direction': 'input'},
        'out': {'type': 'list', 'direction': 'output'},
        'status': {'type': 'string', 'direction': 'output'},
    },
    'decide.schedule': {
        'in': {'type': 'list', 'direction': 'input'},
        'crews': {'type': 'number', 'direction': 'input'},
        'time_limit': {'type': 'number', 'direction': 'input'},
        'out': {'type': 'list', 'direction': 'output'},
        'finish': {'type': 'number', 'direction': 'output'},
        'status': {'type': 'string', 'direction': 'output'},
    },
}
LIBRARY_ITEM_ENGINES['decide_optimize'] = {'engine': 'decide.optimize', 'params': {
    'objective': 'cost', 'sense': 'Minimize', 'constraints': '[]', 'max_each': 1.0, 'whole_amounts': True, 'time_limit': 2.0},
    'paramDefs': [{'id': 'sense', 'name': 'Sense', 'type': 'choice', 'options': list(_DECISION_SENSES)},
                  {'id': 'time_limit', 'name': 'Time limit (s)', 'type': 'number', 'min': 0.1, 'max': _DECISION_MAX_SOLVE_CAP}]}
LIBRARY_ITEM_ENGINES['decide_schedule'] = {'engine': 'decide.schedule', 'params': {'crews': 2, 'time_limit': 2.0},
    'paramDefs': [{'id': 'crews', 'name': 'Crews', 'type': 'integer', 'min': 1},
                  {'id': 'time_limit', 'name': 'Time limit (s)', 'type': 'number', 'min': 0.1, 'max': _DECISION_MAX_SOLVE_CAP}]}
LIBRARY_PRESENTATION = LIBRARY_PRESENTATION + (('logic', (
    ('decide_optimize', 'Optimize', 'Best amount of each wired row under your limits (HiGHS); re-solves as you edit'),
    ('decide_schedule', 'Schedule', 'Start and end per task from durations, after-links and crews (HiGHS)'),
)),)

# Two generic nodes. Limits live here as parameters; host_exec reads them.
from .host_exec import host_exec as _host_exec, connector_call as _connector_call
from .host_exec import script_python as _script_python
LIBRARY_ENGINES['script.python'] = _script_python
LIBRARY_ITEM_ENGINES['script_python'] = {'engine': 'script.python', 'params': {
    'code': 'def run(a):\n    return {"result": a}\n', 'kind': 'pure', 'timeout': 30, 'a': ''}}
ENGINE_SOCKETS['script.python'] = {'source': ('result',), 'target': ('a', 'code', 'kind', 'timeout')}
LIBRARY_ENGINES["host.exec"] = _host_exec
LIBRARY_ENGINES["connector.call"] = _connector_call
LIBRARY_ITEM_ENGINES["host_exec"] = {"engine": "host.exec", "params": {
    "host": "revit", "code": "", "transaction_name": "ArchHub", "transaction": True,
    "document": "", "element_limit": 150, "sheet_limit": 1, "min_free_bytes": 2147483648,
    "max_hidden_core": 1, "log_sentinel": "ARCHHUB_CORE_DONE", "load_module": "acismobj25.dbx",
    "isolate_user": "", "isolate_folder": "", "timeout": 900,
}}
LIBRARY_ITEM_ENGINES["connector_call"] = {"engine": "connector.call", "params": {
    "connector": "notion", "action": "", "args": "",
}}
ENGINE_SOCKETS["host.exec"] = {
    "source": ("result", "log"),
    "target": ("host", "code", "transaction_name", "transaction", "document",
               "element_limit", "sheet_limit", "min_free_bytes", "max_hidden_core",
               "log_sentinel", "load_module", "isolate_user", "isolate_folder", "timeout"),
}
ENGINE_SOCKETS["connector.call"] = {
    "source": ("result",),
    "target": ("connector", "action", "args"),
}
LIBRARY_PRESENTATION = LIBRARY_PRESENTATION + (
    ("host", (
        ("host_exec", "Run in program", "Run code in the program you pick"),
    )),
)


# ------------------------------------ AG-16, AG-12a..d, AG-10..12 live nodes --
_WHOLE_DESIGN_LIMITS = {
    "id": "library.whole_design",
    "params": {
        "max_render_samples": 1024,
        "min_render_samples": 8,
        "default_render_samples": 64,
        "render_sample_step": 8,
        "sheet_margin_mm": 20,
        "sheet_gap_mm": 12,
        "default_view_w_mm": 18000,
        "default_view_h_mm": 12000,
        "smb_probe_seconds": 0.12,
        "smb_cache_seconds": 60.0,
    },
}

_SHEET_SIZES_MM = {
    "A0": (1189, 841),
    "A1": (841, 594),
    "A3": (420, 297),
}

_MODEL_COLLECTION_FIELDS = {
    "levels": ("id", "name", "elevation", "height"),
    "walls": ("id", "name", "level", "start", "end", "thickness", "height", "type", "fire_rating"),
    "rooms": ("id", "name", "number", "level", "area", "department"),
    "doors": ("id", "name", "mark", "level", "wall", "width", "height", "type", "fire_rating"),
}


def _configured_std_folder() -> str:
    from .user_paths import state_directory
    base = state_directory()
    for rel in (Path("settings") / "settings.json", Path("settings.json")):
        candidate = base / rel
        if not candidate.is_file():
            continue
        try:
            data = json.loads(candidate.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            _LOG.debug("Skipping unreadable settings file %s: %s", candidate, exc)
            continue
        if isinstance(data, Mapping):
            folder = str(data.get("stdFolder") or data.get("officeLibraryFolder") or "").strip()
            if folder:
                return folder
    return ""


_BASERVER_CACHE: dict[str, object] = {"at": 0.0, "ok": False}


def _baserver_reachable() -> bool:
    import socket
    import time
    limits = _WHOLE_DESIGN_LIMITS["params"]
    now = time.monotonic()
    if now - float(_BASERVER_CACHE["at"]) < float(limits["smb_cache_seconds"]):
        return bool(_BASERVER_CACHE["ok"])
    ok = False
    try:
        with socket.create_connection(("BASERVER", 445), timeout=float(limits["smb_probe_seconds"])):
            ok = True
    except OSError:
        ok = False
    _BASERVER_CACHE["at"] = now
    _BASERVER_CACHE["ok"] = ok
    return ok


def _ba_library_sources() -> tuple[list[Path], list[str]]:
    """Ordered BA library roots to inspect: configured stdFolder, \\\\BASERVER\\ba-bim-std, local 50.TOOLING/52.AEC-LIBRARIES."""
    override = os.environ.get("ARCHHUB_OFFICE_LIBRARY_ROOT")
    if override is not None:
        cleaned = override.strip()
        if not cleaned:
            return [], ["ARCHHUB_OFFICE_LIBRARY_ROOT (empty)"]
        target = Path(cleaned)
        return ([target] if target.exists() else []), [cleaned]
    checked: list[str] = []
    existing: list[Path] = []
    configured = _configured_std_folder()
    if configured:
        checked.append(configured)
        cfg_path = Path(configured)
        if cfg_path.exists():
            existing.append(cfg_path)
    if os.name == "nt":
        unc = Path(r"\\BASERVER\ba-bim-std")
        checked.append(str(unc))
        if _baserver_reachable():
            try:
                if unc.exists():
                    existing.append(unc)
            except OSError as exc:
                _LOG.debug("BA server share unavailable: %s", exc)
    try:
        local_aec = Path(__file__).resolve().parents[4] / "50.TOOLING" / "52.AEC-LIBRARIES"
        checked.append(str(local_aec))
        if local_aec.is_dir():
            existing.append(local_aec)
    except IndexError as exc:
        _LOG.debug("Local AEC library path outside workspace tree: %s", exc)
    return existing, checked


def _read_csv_file(path: Path) -> list[dict]:
    import csv
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            return [dict(row) for row in csv.DictReader(handle) if isinstance(row, dict)]
    except (OSError, UnicodeError, csv.Error) as exc:
        _LOG.debug("BA CSV unreadable (%s): %s", path, exc)
        return []


def _find_first_file(sources: list[Path], relative_candidates: tuple[str, ...]) -> Path | None:
    for root in sources:
        for rel in relative_candidates:
            candidate = root / rel
            if candidate.is_file():
                return candidate
    return None


def _read_published_ba_index(sources: list[Path]) -> list[dict]:
    rel_paths = (
        "52.03-BA-STANDARD/12.BABOOM-PUBLISH/02.REPO/library/v1/index.json",
        "12.BABOOM-PUBLISH/02.REPO/library/v1/index.json",
        "library/v1/index.json",
    )
    index_file = _find_first_file(sources, rel_paths)
    if index_file is None:
        return []
    try:
        payload = json.loads(index_file.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        _LOG.debug("BA published index unreadable (%s): %s", index_file, exc)
        return []
    items = payload.get("items") if isinstance(payload, Mapping) else payload
    return [dict(item) for item in items if isinstance(item, Mapping)] if isinstance(items, list) else []


def _published_about(page: Path) -> str:
    """The line under a published standard's title: its version, date and purpose; '' when the page has none."""
    try:
        with page.open(encoding="utf-8-sig", errors="replace") as stream:
            head = stream.read(131072)  # the line sits near the top; the rest is the standard itself
        match = re.search(r'<p class="sub">(.*?)</p>', head, re.S)
    except OSError as exc:
        _LOG.debug("Published standard page unavailable: %s", exc)
        return ""
    return " ".join(html.unescape(re.sub(r"<[^>]+>", "", match[1])).split()) if match else ""


def office_rules() -> dict:
    """The office standard's own published list (search.json, kind Standard) as {code, title} with the purpose it publishes (about), or why there is none."""
    sources, checked = _ba_library_sources()
    published = _find_first_file(sources, tuple(prefix + "search.json" for prefix in (
        "52.03-BA-STANDARD/12.BABOOM-PUBLISH/02.REPO/", "12.BABOOM-PUBLISH/02.REPO/", "")))
    if published is None:
        # An office share holds the documents themselves: 04-DOCUMENTS/BA-STD-01-NAMING-V2.0.docx.
        named = {}
        for root in sources:
            for path in sorted((root / "04-DOCUMENTS").glob("*-STD-*.docx")):
                match = re.fullmatch(r"(.+?-STD-\d+)-(.+?)(?:-V[\d.]+)?", path.stem)
                if match:
                    named[match[1]] = match[2].replace("-", " ").capitalize()
        if named:
            return {"rules": [{"code": code, "title": named[code]} for code in sorted(named)], "reason": ""}
        return {"rules": [], "reason": "No published standard in %s." % ", ".join(str(root) for root in sources)
                if sources else _unreachable_office(checked)[1]}
    try:
        rows = json.loads(published.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        return {"rules": [], "reason": "The published standard could not be read: %s" % exc}
    rules = []
    for row in rows if isinstance(rows, list) else ():
        if isinstance(row, list) and len(row) > 1 and row[1] == "Standard":
            code, _, title = str(row[0]).partition(" ")
            page = published.parent / str(row[2]) / "index.html" if len(row) > 2 else None
            rules.append({"code": code, "title": title or code})
            about = _published_about(page).removeprefix(code).lstrip(" \u00b7") if page else ""
            if about:
                rules[-1]["about"] = about
    return {"rules": rules, "reason": "" if rules else "%s lists no standards." % published}


def _filter_office_items(rows: list[dict], query: str) -> list[dict]:
    if not query:
        return rows
    tokens = query.split()
    matched = []
    for row in rows:
        haystack = " ".join(str(v) for v in row.values() if v is not None).casefold()
        if all(tok in haystack for tok in tokens):
            matched.append(row)
    return matched


def _unreachable_office(checked: list[str]):
    reason = "Office library is not reachable (checked: %s)" % (", ".join(checked) if checked else "stdFolder")
    return {"items": [], "out": [], "ok": False, "reason": reason}, reason


def _family_rows_for_folder(sources: list[Path], folder_code: str, fallback_category: str, code_token: str) -> tuple[list[dict], bool]:
    csv_path = _find_first_file(sources, (
        "02-LIBRARIES/01-FAMILIES/BA-FAMILY-LIBRARY-INDEX.csv",
        "BA-FAMILY-LIBRARY-INDEX.csv",
        "52.02-BA-FAMILIES/BA-FAMILY-LIBRARY-INDEX.csv",
        "52.02-BA-FAMILIES/02.SHARED/BA-FAMILY-LIBRARY-INDEX.csv",
    ))
    if csv_path is not None:
        rows = []
        for raw in _read_csv_file(csv_path):
            if str(raw.get("folder") or "").strip().upper() != folder_code:
                continue
            rows.append({
                "name": str(raw.get("family") or "").strip(),
                "folder": str(raw.get("folder") or "").strip(),
                "category": str(raw.get("revit_category") or fallback_category).strip(),
                "types": str(raw.get("types") or "").strip(),
                "uniclass": str(raw.get("uniclass_pr") or "").strip(),
                "path": str(raw.get("path") or "").strip(),
                "source": str(csv_path),
            })
        return rows, True
    published = _read_published_ba_index(sources)
    if published:
        rows = []
        for item in published:
            if str(item.get("kind") or "") != "family":
                continue
            folder = str(item.get("folder") or "").strip().upper()
            cat = str(item.get("category") or "").strip().casefold()
            ident = str(item.get("name") or item.get("id") or "").upper()
            if folder == folder_code or cat == fallback_category.casefold() or code_token in ident:
                rows.append({
                    "name": str(item.get("name") or item.get("id") or "").strip(),
                    "folder": folder or folder_code,
                    "category": str(item.get("category") or fallback_category).strip(),
                    "path": str(item.get("path") or item.get("file") or "").strip(),
                })
        return rows, True
    return [], False


def office_library_doors(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Read BA door families from BA-FAMILY-LIBRARY-INDEX.csv (folder == 'DOR') or local BA standard index."""
    query = str(feeds.get("search") if isinstance(feeds, Mapping) and feeds.get("search") is not None else (params.get("search") or "")).strip().casefold()
    sources, checked = _ba_library_sources()
    if not sources:
        return _unreachable_office(checked)
    rows, found = _family_rows_for_folder(sources, "DOR", "Doors", "-DOR-")
    if not found:
        return _unreachable_office(checked)
    matched = _filter_office_items(rows, query)
    return {"items": matched, "out": matched}, "%d door famil%s" % (len(matched), "y" if len(matched) == 1 else "ies")


def office_library_windows(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Read BA window families from BA-FAMILY-LIBRARY-INDEX.csv (folder == 'WIN') or local BA standard index."""
    query = str(feeds.get("search") if isinstance(feeds, Mapping) and feeds.get("search") is not None else (params.get("search") or "")).strip().casefold()
    sources, checked = _ba_library_sources()
    if not sources:
        return _unreachable_office(checked)
    rows, found = _family_rows_for_folder(sources, "WIN", "Windows", "-WIN-")
    if not found:
        return _unreachable_office(checked)
    matched = _filter_office_items(rows, query)
    return {"items": matched, "out": matched}, "%d window famil%s" % (len(matched), "y" if len(matched) == 1 else "ies")


def office_library_wall_details(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Read BA wall and partition details from BA-DETAILS-LIBRARY/INDEX.csv."""
    query = str(feeds.get("search") if isinstance(feeds, Mapping) and feeds.get("search") is not None else (params.get("search") or "")).strip().casefold()
    sources, checked = _ba_library_sources()
    if not sources:
        return _unreachable_office(checked)
    wall_words = ("wall", "partition", "parapet", "curtain", "masonry", "blockwork", "drywall", "cladding", "facade")
    csv_path = _find_first_file(sources, (
        "02-LIBRARIES/03-DETAILS/01-BA-DETAILS-LIBRARY/INDEX.csv",
        "BA-DETAILS-LIBRARY/INDEX.csv",
        "INDEX.csv",
        "52.01-BA-DETAILS/02.SHARED/BA-DETAILS-LIBRARY/INDEX.csv",
    ))
    rows: list[dict] = []
    found = False
    if csv_path is not None:
        found = True
        for raw in _read_csv_file(csv_path):
            code = str(raw.get("code") or "").strip()
            section = str(raw.get("section") or "").strip()
            folder = str(raw.get("folder") or "").strip()
            title = str(raw.get("title") or "").strip()
            blob = ("%s %s %s" % (section, folder, title)).casefold()
            if any(word in blob for word in wall_words):
                rows.append({
                    "code": code,
                    "title": title or code,
                    "section": section,
                    "folder": folder,
                    "scale": str(raw.get("scale") or "").strip(),
                    "source": str(csv_path),
                })
    else:
        published = _read_published_ba_index(sources)
        if published:
            found = True
            for item in published:
                if str(item.get("kind") or "") != "detail":
                    continue
                blob = " ".join(str(item.get(k) or "") for k in ("name", "title", "category", "folder", "section")).casefold()
                if any(word in blob for word in wall_words):
                    rows.append({
                        "code": str(item.get("id") or item.get("code") or "").strip(),
                        "title": str(item.get("title") or item.get("name") or "").strip(),
                        "folder": str(item.get("folder") or item.get("category") or "").strip(),
                        "path": str(item.get("path") or item.get("file") or "").strip(),
                    })
    if not found:
        return _unreachable_office(checked)
    matched = _filter_office_items(rows, query)
    return {"items": matched, "out": matched}, "%d wall detail(s)" % len(matched)


def office_library_title_blocks(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Read BA title blocks from BA-FAMILY-LIBRARY-INDEX.csv ('00-STD-TTB'), 00-STD-TTB families, and template indices."""
    query = str(feeds.get("search") if isinstance(feeds, Mapping) and feeds.get("search") is not None else (params.get("search") or "")).strip().casefold()
    sources, checked = _ba_library_sources()
    if not sources:
        return _unreachable_office(checked)
    seen: set[str] = set()
    rows: list[dict] = []
    found = False

    def _add_row(entry: dict) -> None:
        key = (str(entry.get("name") or "") + "|" + str(entry.get("path") or "")).casefold()
        if key and key not in seen:
            seen.add(key)
            rows.append(entry)

    csv_path = _find_first_file(sources, (
        "02-LIBRARIES/01-FAMILIES/BA-FAMILY-LIBRARY-INDEX.csv",
        "BA-FAMILY-LIBRARY-INDEX.csv",
        "52.02-BA-FAMILIES/BA-FAMILY-LIBRARY-INDEX.csv",
        "52.02-BA-FAMILIES/02.SHARED/BA-FAMILY-LIBRARY-INDEX.csv",
    ))
    if csv_path is not None:
        found = True
        for raw in _read_csv_file(csv_path):
            folder = str(raw.get("folder") or "").strip().upper()
            cat = str(raw.get("revit_category") or "").strip().casefold()
            if folder == "00-STD-TTB" or "title block" in cat:
                _add_row({
                    "name": str(raw.get("family") or "").strip(),
                    "folder": folder or "00-STD-TTB",
                    "category": str(raw.get("revit_category") or "Title Blocks").strip(),
                    "types": str(raw.get("types") or "").strip(),
                    "path": str(raw.get("path") or "").strip(),
                    "source": str(csv_path),
                })
    for root in sources:
        for rel_dir in ("02-LIBRARIES/01-FAMILIES/00-STD-TTB", "00-STD-TTB"):
            ttb_dir = root / rel_dir
            if ttb_dir.is_dir():
                found = True
                for rfa in sorted(ttb_dir.glob("*.rf*")):
                    if rfa.suffix.casefold() in (".rfa", ".rft"):
                        _add_row({
                            "name": rfa.stem,
                            "folder": "00-STD-TTB",
                            "category": "Title Blocks",
                            "path": str(rfa),
                            "source": str(ttb_dir),
                        })
        for rel_tpl in (
            "01-TEMPLATES/02-REVIT/ASSETS-INDEX.csv",
            "01-TEMPLATES/01-AUTOCAD/ASSETS-INDEX.csv",
            "ASSETS-INDEX.csv",
        ):
            tpl_csv = root / rel_tpl
            if tpl_csv.is_file():
                found = True
                for raw in _read_csv_file(tpl_csv):
                    name = str(raw.get("name") or raw.get("file") or raw.get("asset") or raw.get("family") or "").strip()
                    path_val = str(raw.get("path") or raw.get("relative_path") or raw.get("file") or "").strip()
                    kind = str(raw.get("kind") or raw.get("type") or raw.get("category") or "Template").strip()
                    if name or path_val:
                        _add_row({
                            "name": name or Path(path_val).stem,
                            "folder": "01-TEMPLATES",
                            "category": kind,
                            "path": path_val,
                            "source": str(tpl_csv),
                        })
    if not rows:
        published = _read_published_ba_index(sources)
        if published:
            found = True
            for item in published:
                ident = str(item.get("name") or item.get("id") or "")
                cat = str(item.get("category") or "").casefold()
                kind = str(item.get("kind") or "").casefold()
                if "-TTB-" in ident.upper() or "title" in cat or kind == "template":
                    _add_row({
                        "name": ident.strip(),
                        "folder": "00-STD-TTB" if "-TTB-" in ident.upper() else "01-TEMPLATES",
                        "category": str(item.get("category") or kind.capitalize() or "Title Blocks"),
                        "path": str(item.get("path") or item.get("file") or "").strip(),
                    })
    if not found:
        return _unreachable_office(checked)
    matched = _filter_office_items(rows, query)
    return {"items": matched, "out": matched}, "%d title block(s)" % len(matched)


def settings_area_projects(_params: Mapping[str, object], _feeds: Mapping[str, object]):
    """Live Settings > Projects area node."""
    from .user_paths import state_directory
    base = state_directory()
    settings_file = base / "settings" / "settings.json"
    workspaces_file = base / "settings" / "workspaces.json"
    cfg: dict = {}
    roots: list = []
    if settings_file.is_file():
        try:
            loaded = json.loads(settings_file.read_text(encoding="utf-8-sig"))
            if isinstance(loaded, dict):
                cfg = loaded
        except (OSError, ValueError) as exc:
            _LOG.debug("Settings read skipped in settings.projects: %s", exc)
    if workspaces_file.is_file():
        try:
            ws = json.loads(workspaces_file.read_text(encoding="utf-8-sig"))
            if isinstance(ws, Mapping) and isinstance(ws.get("roots"), list):
                roots = ws["roots"]
        except (OSError, ValueError) as exc:
            _LOG.debug("Workspaces read skipped in settings.projects: %s", exc)
    standard = str(cfg.get("stdFolder") or cfg.get("projectStandard") or "BA BIM Standard")
    folder = str((roots[0].get("path") if roots and isinstance(roots[0], Mapping) else "") or cfg.get("sessionsFolder") or "")
    summary = {"standard": standard, "project_folder": folder, "workspaces": len(roots)}
    return {"standard": standard, "project_folder": folder, "out": summary}, "Projects (%d workspace(s))" % len(roots)


def settings_area_agents(_params: Mapping[str, object], _feeds: Mapping[str, object]):
    """Live Settings > Agents area node."""
    from .hook_decision import read_permissions
    from .settings_owner import read_router_settings
    from .user_paths import state_directory
    perms = read_permissions(path=state_directory() / "settings" / "permissions.json")
    try:
        router = read_router_settings()
        picked = str(router.get("default_model") or "")
    except Exception as exc:  # noqa: BLE001
        _LOG.debug("Router read skipped in settings.agents: %s", exc)
        picked = ""
    current = str(perms.get("runMode") or "")
    policy = json.dumps({"runMode": current, "defaultModel": picked}, sort_keys=True)
    return {"policy": policy, "out": {"runMode": current, "defaultModel": picked}}, "Agents (%s)" % (current or "ask")


def settings_area_connections(_params: Mapping[str, object], _feeds: Mapping[str, object]):
    """Live Settings > Connections area node."""
    from .user_paths import state_directory
    hosts_path = state_directory() / "settings" / "hosts.json"
    disabled: list = []
    if hosts_path.is_file():
        try:
            raw = json.loads(hosts_path.read_text(encoding="utf-8-sig"))
            if isinstance(raw, Mapping) and isinstance(raw.get("disabled"), list):
                disabled = [str(x) for x in raw["disabled"]]
        except (OSError, ValueError) as exc:
            _LOG.debug("Hosts settings read skipped: %s", exc)
    try:
        from . import custom_mcp
        servers = [str(row.get("name") or row.get("id") or "") for row in custom_mcp.servers()]
    except Exception as exc:  # noqa: BLE001
        _LOG.debug("MCP servers read skipped: %s", exc)
        servers = []
    programs = ", ".join(p for p in ("Revit", "AutoCAD", "Excel", "Outlook", "3ds Max", "Rhino", "Blender")
                         if p.casefold().replace(" ", "") not in {d.casefold() for d in disabled})
    accounts = ", ".join(servers) if servers else "local profile"
    return {"accounts": accounts, "programs": programs, "out": {"accounts": servers, "disabled": disabled}}, "Connections"


def settings_area_account(_params: Mapping[str, object], _feeds: Mapping[str, object]):
    """Live Settings > Account area node."""
    from .user_paths import state_directory
    settings_path = state_directory() / "settings" / "settings.json"
    email = ""
    if settings_path.is_file():
        try:
            data = json.loads(settings_path.read_text(encoding="utf-8-sig"))
            if isinstance(data, Mapping):
                email = str(data.get("accountEmail") or data.get("email") or "").strip()
        except (OSError, ValueError) as exc:
            _LOG.debug("Account settings read skipped: %s", exc)
    label = email or "Local profile (not signed in)"
    return {"account": label, "out": {"account": label, "signedIn": bool(email)}}, label


def settings_area_this_pc(_params: Mapping[str, object], _feeds: Mapping[str, object]):
    """Live Settings > This PC area node."""
    from .settings_owner import preference_settings
    from .user_paths import state_directory
    base = state_directory()
    settings_path = base / "settings" / "settings.json"
    app_cfg: dict = {}
    if settings_path.is_file():
        try:
            loaded = json.loads(settings_path.read_text(encoding="utf-8-sig"))
            if isinstance(loaded, dict):
                app_cfg = loaded
        except (OSError, ValueError) as exc:
            _LOG.debug("This PC settings read skipped: %s", exc)
    prefs = [row["id"] for row in preference_settings().get("appearanceSettings", ())]
    profile = json.dumps({"stateDir": str(base), "preferences": len(prefs), "settings": app_cfg}, sort_keys=True, default=str)
    return {"profile": profile, "out": {"stateDir": str(base), "preferences": prefs, **app_cfg}}, "This PC"


def remote_tunnel_engine(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Remote tunnel trigger held strictly to the user's Settings policy."""
    from .user_paths import state_directory
    armed = bool(params.get("armed", False))
    who = str(params.get("who_may_connect") or "Only me")
    ends_after = str(params.get("ends_after") or "1 hour")
    policy = str((feeds.get("policy") if isinstance(feeds, Mapping) else None) or params.get("policy") or "").strip()
    if who not in ("Only me", "My office", "Anyone with the link"):
        raise ValueError("who_may_connect must be Only me, My office, or Anyone with the link")
    if ends_after not in ("15 minutes", "1 hour", "End of day"):
        raise ValueError("ends_after must be 15 minutes, 1 hour, or End of day")
    relay_file = state_directory() / "settings" / "tunnel.json"
    connected: list[dict] = []
    if armed and relay_file.is_file():
        try:
            held = json.loads(relay_file.read_text(encoding="utf-8-sig"))
            if isinstance(held, Mapping) and isinstance(held.get("connected"), list):
                connected = [dict(row) for row in held["connected"] if isinstance(row, Mapping)]
        except (OSError, ValueError) as exc:
            _LOG.debug("Tunnel state file unreadable: %s", exc)
    state = {
        "armed": armed,
        "who_may_connect": who,
        "ends_after": ends_after,
        "policy": policy or who,
        "connected": connected,
    }
    label = ("armed (%s, %s) · %d connected" % (who, ends_after, len(connected))) if armed else "disarmed"
    return {"fire": state if armed else None, "connected": connected, "out": state}, label


def model_json_engine(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Pure structured building model JSON builder (levels, walls, rooms, doors)."""
    raw_levels = feeds.get("levels") if isinstance(feeds, Mapping) and feeds.get("levels") is not None else params.get("levels", 1)
    try:
        level_count = max(1, int(float(raw_levels)))
    except (TypeError, ValueError):
        raise ValueError("levels must be a positive integer") from None
    brief_raw = (feeds.get("brief") if isinstance(feeds, Mapping) and feeds.get("brief") is not None else params.get("brief")) or ""
    if isinstance(brief_raw, Mapping):
        base = dict(brief_raw)
    elif isinstance(brief_raw, str) and brief_raw.strip().startswith("{"):
        try:
            parsed = json.loads(brief_raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON brief: {exc.msg}") from exc
        if not isinstance(parsed, Mapping):
            raise ValueError("Invalid JSON brief: root must be a JSON object")
        base = dict(parsed)
    else:
        base = {}
    story_mm = 3600
    levels = list(base.get("levels")) if isinstance(base.get("levels"), list) and base.get("levels") else [
        {"id": "L%d" % (idx + 1), "name": "Level %d" % (idx + 1), "elevation": idx * story_mm, "height": story_mm}
        for idx in range(level_count)
    ]
    walls = list(base.get("walls")) if isinstance(base.get("walls"), list) else []
    rooms = list(base.get("rooms")) if isinstance(base.get("rooms"), list) else []
    doors = list(base.get("doors")) if isinstance(base.get("doors"), list) else []
    if isinstance(brief_raw, str) and brief_raw.strip() and not brief_raw.strip().startswith("{"):
        first_level = str(levels[0].get("name") or "Level 1")
        for idx, chunk in enumerate([part.strip() for part in brief_raw.replace("\n", ",").split(",") if part.strip()]):
            rooms.append({"id": "R%d" % (idx + 1), "name": chunk, "number": "%03d" % (idx + 1), "level": first_level})
    model = {"levels": levels, "walls": walls, "rooms": rooms, "doors": doors}
    encoded = json.dumps(model, sort_keys=True)
    return {"model": encoded, "out": model}, "%d level(s), %d room(s)" % (len(levels), len(rooms))


def check_model_engine(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Validate every field of a building model JSON and suggest fixes by JSONPath."""
    import difflib
    stop_on_problems = bool(params.get("stop_on_problems", True))
    raw_model = feeds.get("model") if isinstance(feeds, Mapping) and feeds.get("model") is not None else params.get("model", "")
    problems: list[dict] = []
    if isinstance(raw_model, Mapping):
        data = dict(raw_model)
    elif isinstance(raw_model, str) and raw_model.strip():
        try:
            parsed = json.loads(raw_model)
        except json.JSONDecodeError as exc:
            problems.append({"field": "$", "problem": "invalid JSON: %s" % exc.msg, "suggestion": "Provide valid Model JSON"})
            data = {}
        else:
            if isinstance(parsed, Mapping):
                data = dict(parsed)
            else:
                problems.append({"field": "$", "problem": "model root must be an object", "suggestion": "levels, walls, rooms, doors"})
                data = {}
    else:
        data = {"levels": [], "walls": [], "rooms": [], "doors": []}

    allowed_top = tuple(_MODEL_COLLECTION_FIELDS)
    for key, value in data.items():
        if key not in _MODEL_COLLECTION_FIELDS:
            close = difflib.get_close_matches(str(key), allowed_top, n=1, cutoff=0.5)
            problems.append({
                "field": "$.%s" % key,
                "problem": "unknown collection",
                "suggestion": close[0] if close else "Use one of: " + ", ".join(allowed_top),
            })
            continue
        if not isinstance(value, list):
            problems.append({
                "field": "$.%s" % key,
                "problem": "must be a list",
                "suggestion": "[]",
            })
            continue
        allowed_fields = _MODEL_COLLECTION_FIELDS[key]
        for idx, element in enumerate(value):
            path_prefix = "$.%s[%d]" % (key, idx)
            if not isinstance(element, Mapping):
                problems.append({"field": path_prefix, "problem": "element must be an object", "suggestion": "{}"})
                continue
            for field_name, field_val in element.items():
                if field_name not in allowed_fields:
                    close = difflib.get_close_matches(str(field_name), allowed_fields, n=1, cutoff=0.5)
                    problems.append({
                        "field": "%s.%s" % (path_prefix, field_name),
                        "problem": "unknown field",
                        "suggestion": close[0] if close else allowed_fields[0],
                    })
                elif field_name in ("thickness", "width", "height", "area") and isinstance(field_val, (int, float)) and field_val <= 0:
                    problems.append({
                        "field": "%s.%s" % (path_prefix, field_name),
                        "problem": "must be positive",
                        "suggestion": "Set %s > 0" % field_name,
                    })
    passed = len(problems) == 0
    ok_text = "true" if (passed or not stop_on_problems) else "false"
    summary = "Model OK" if passed else "%d problem(s)" % len(problems)
    return {"ok": ok_text, "problems": problems, "out": {"ok": passed, "problems": problems}}, summary


def place_views_on_sheets_engine(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Pack wired views onto non-overlapping A0/A1/A3 sheet cells at the chosen scale."""
    sheet_size = str(
        (feeds.get("sheet_size") if isinstance(feeds, Mapping) and feeds.get("sheet_size") is not None else params.get("sheet_size"))
        or "A1"
    ).strip().upper()
    if sheet_size not in _SHEET_SIZES_MM:
        raise ValueError("sheet_size must be A0, A1, or A3")
    scale_text = str(
        (feeds.get("scale") if isinstance(feeds, Mapping) and feeds.get("scale") is not None else params.get("scale"))
        or "1:100"
    ).strip()
    if scale_text == "From Projects":  # Settings › Projects › Print and PDF › Default scale
        from .session_files import resolve_setting
        scale_text = resolve_setting({}, "Projects.Default scale")["value"]
    if ":" not in scale_text:
        raise ValueError("scale must look like 1:50, 1:100, or 1:200")
    try:
        denom = max(1, int(scale_text.split(":", 1)[1]))
    except ValueError:
        raise ValueError("scale denominator must be an integer") from None

    raw_views = feeds.get("views") if isinstance(feeds, Mapping) and isinstance(feeds.get("views"), list) else None
    filter_spec = str(params.get("views") or "").strip()
    if raw_views is None:
        if isinstance(params.get("views"), list):
            raw_views = list(params["views"])
        else:
            raw_views = []
    limits = _WHOLE_DESIGN_LIMITS["params"]
    sheet_w, sheet_h = _SHEET_SIZES_MM[sheet_size]
    margin = int(limits["sheet_margin_mm"])
    gap = int(limits["sheet_gap_mm"])
    usable_w = max(100, sheet_w - 2 * margin)
    usable_h = max(100, sheet_h - 2 * margin)

    filter_tokens = [tok.strip().rstrip("s").casefold() for tok in filter_spec.split(",") if tok.strip()]
    default_filter = filter_spec == "Plans, sections, schedules"
    selected_views = []
    for index, item in enumerate(raw_views):
        if isinstance(item, Mapping):
            name = str(item.get("name") or item.get("title") or item.get("id") or ("View %d" % (index + 1)))
            kind = str(item.get("type") or item.get("view_type") or item.get("category") or "")
            model_w = float(item.get("width_mm") or limits["default_view_w_mm"])
            model_h = float(item.get("height_mm") or limits["default_view_h_mm"])
        else:
            name = str(item)
            kind = ""
            model_w = float(limits["default_view_w_mm"])
            model_h = float(limits["default_view_h_mm"])
        if not default_filter and filter_tokens:
            blob = ("%s %s" % (name, kind)).casefold()
            if not any(tok in blob for tok in filter_tokens):
                continue
        paper_w = min(usable_w, max(40.0, round(model_w / denom, 1)))
        paper_h = min(usable_h, max(30.0, round(model_h / denom, 1)))
        selected_views.append({"name": name, "width_mm": paper_w, "height_mm": paper_h})

    sheets: list[dict] = []
    cur_placements: list[dict] = []
    cursor_x, cursor_y, row_h = float(margin), float(margin), 0.0
    for view in selected_views:
        vw, vh = view["width_mm"], view["height_mm"]
        if cur_placements and cursor_x + vw > sheet_w - margin:
            cursor_x = float(margin)
            cursor_y += row_h + gap
            row_h = 0.0
        if cur_placements and cursor_y + vh > sheet_h - margin:
            sheets.append({
                "number": "A-%03d" % (len(sheets) + 1),
                "sheet_size": sheet_size,
                "scale": scale_text,
                "views": cur_placements,
            })
            cur_placements = []
            cursor_x, cursor_y, row_h = float(margin), float(margin), 0.0
        cur_placements.append({
            "view": view["name"],
            "x_mm": round(cursor_x, 1),
            "y_mm": round(cursor_y, 1),
            "width_mm": vw,
            "height_mm": vh,
        })
        cursor_x += vw + gap
        row_h = max(row_h, vh)
    if cur_placements:
        sheets.append({
            "number": "A-%03d" % (len(sheets) + 1),
            "sheet_size": sheet_size,
            "scale": scale_text,
            "views": cur_placements,
        })
    return {"sheets": sheets, "out": sheets}, "%d sheet(s) packed (%s, %s)" % (len(sheets), sheet_size, scale_text)


from .host_brokers import (  # noqa: E402
    LAUNCH_NODE,
    blender_render_scene,
    launch_host,
    max_render_view,
    rhino_bake_geometry,
)

LIBRARY_ENGINES["max.render_view"] = max_render_view
LIBRARY_ENGINES["rhino.bake_geometry"] = rhino_bake_geometry
LIBRARY_ENGINES["blender.render_scene"] = blender_render_scene
ENGINE_SOCKETS["max.render_view"] = {"source": ("image", "out"), "target": ("task", "Camera", "Quality")}
ENGINE_SOCKETS["rhino.bake_geometry"] = {"source": ("out",), "target": ("geometry", "Layer", "grant", "in")}
ENGINE_SOCKETS["blender.render_scene"] = {"source": ("image", "out"), "target": ("task", "Samples")}

LIBRARY_ENGINES["host.launch"] = launch_host
ENGINE_SOCKETS["host.launch"] = {"source": ("out",), "target": ("task", "app", "version", "profile", "timeout_seconds")}
# Opening a program is an effect on the machine: Run, then the Approve card.
LIBRARY_ITEM_ENGINES["host_launch"] = {
    "engine": "host.launch",
    "approvalRequired": True,
    "effect": True,
    "params": {"app": "revit", "version": "", "profile": "default",
               "timeout_seconds": LAUNCH_NODE["params"]["timeout_seconds"]},
    "paramDefs": [
        {"id": "app", "name": "Program", "type": "choice",
         "options": ["revit", "autocad", "rhino", "max", "blender", "excel", "word", "powerpoint", "outlook"]},
        {"id": "version", "name": "Version", "type": "text"},
        {"id": "profile", "name": "Profile", "type": "choice", "options": ["default"]},
        {"id": "timeout_seconds", "name": "Wait (s)", "type": "number", "min": 1,
         "max": LAUNCH_NODE["params"]["max_timeout_seconds"]},
    ],
    "ports": {
        "target": [{"id": "task", "type": "event"}],
        "source": [{"id": "out", "type": "any"}],
    },
}
LIBRARY_ITEM_ENGINES["max_render_view"] = {
    "engine": "max.render_view",
    "program": "3ds Max",
    "approvalRequired": True,
    "effect": True,
    "params": {"Camera": "Camera01", "Quality": "Draft"},
    "paramDefs": [
        {"id": "Camera", "name": "Camera", "type": "text"},
        {"id": "Quality", "name": "Quality", "type": "choice", "options": ["Draft", "Final"]},
    ],
    "ports": {
        "target": [{"id": "task", "type": "event"}],
        "source": [{"id": "image", "type": "file"}],
    },
}
LIBRARY_ITEM_ENGINES["rhino_bake_geometry"] = {
    "engine": "rhino.bake_geometry",
    "program": "Rhino",
    "approvalRequired": True,
    "effect": True,
    "params": {"Layer": "ArchHub"},
    "paramDefs": [{"id": "Layer", "name": "Layer", "type": "text"}],
    "ports": {
        "target": [{"id": "geometry", "type": "elements", "cardinality": "many"}],
        "source": [{"id": "out", "type": "elements", "cardinality": "many"}],
    },
}
LIBRARY_ITEM_ENGINES["blender_render_scene"] = {
    "engine": "blender.render_scene",
    "program": "Blender",
    "approvalRequired": True,
    "effect": True,
    "params": {"Samples": int(_WHOLE_DESIGN_LIMITS["params"]["default_render_samples"])},
    "paramDefs": [{
        "id": "Samples",
        "name": "Samples",
        "type": "integer",
        "min": int(_WHOLE_DESIGN_LIMITS["params"]["min_render_samples"]),
        "max": int(_WHOLE_DESIGN_LIMITS["params"]["max_render_samples"]),
        "step": int(_WHOLE_DESIGN_LIMITS["params"]["render_sample_step"]),
    }],
    "ports": {
        "target": [{"id": "task", "type": "event"}],
        "source": [{"id": "image", "type": "file"}],
    },
}

LIBRARY_ENGINES["office_library.doors"] = office_library_doors
LIBRARY_ENGINES["office_library.windows"] = office_library_windows
LIBRARY_ENGINES["office_library.wall_details"] = office_library_wall_details
LIBRARY_ENGINES["office_library.title_blocks"] = office_library_title_blocks
ENGINE_SOCKETS["office_library.doors"] = {"source": ("items", "out"), "target": ("search",)}
ENGINE_SOCKETS["office_library.windows"] = {"source": ("items", "out"), "target": ("search",)}
ENGINE_SOCKETS["office_library.wall_details"] = {"source": ("items", "out"), "target": ("search",)}
ENGINE_SOCKETS["office_library.title_blocks"] = {"source": ("items", "out"), "target": ("search",)}
_OFFICE_PORTS = {
    "target": [{"id": "search", "type": "string"}],
    "source": [{"id": "items", "type": "list"}],
}
_OFFICE_PARAM_DEFS = [{"id": "search", "name": "Search", "type": "text"}]
LIBRARY_ITEM_ENGINES["office_door_families"] = {
    "engine": "office_library.doors",
    "params": {"search": ""},
    "paramDefs": [dict(d) for d in _OFFICE_PARAM_DEFS],
    "ports": copy.deepcopy(_OFFICE_PORTS),
}
LIBRARY_ITEM_ENGINES["office_window_families"] = {
    "engine": "office_library.windows",
    "params": {"search": ""},
    "paramDefs": [dict(d) for d in _OFFICE_PARAM_DEFS],
    "ports": copy.deepcopy(_OFFICE_PORTS),
}
LIBRARY_ITEM_ENGINES["office_wall_details"] = {
    "engine": "office_library.wall_details",
    "params": {"search": ""},
    "paramDefs": [dict(d) for d in _OFFICE_PARAM_DEFS],
    "ports": copy.deepcopy(_OFFICE_PORTS),
}
LIBRARY_ITEM_ENGINES["office_title_blocks"] = {
    "engine": "office_library.title_blocks",
    "params": {"search": ""},
    "paramDefs": [dict(d) for d in _OFFICE_PARAM_DEFS],
    "ports": copy.deepcopy(_OFFICE_PORTS),
}

for _settings_id, _settings_engine, _settings_fn, _settings_sources in (
    ("settings_projects", "settings.projects", settings_area_projects,
     [{"id": "standard", "type": "string"}, {"id": "project_folder", "type": "folder"}]),
    ("settings_agents", "settings.agents", settings_area_agents,
     [{"id": "policy", "type": "string"}]),
    ("settings_connections", "settings.connections", settings_area_connections,
     [{"id": "accounts", "type": "string"}, {"id": "programs", "type": "string"}]),
    ("settings_account", "settings.account", settings_area_account,
     [{"id": "account", "type": "string"}]),
    ("settings_this_pc", "settings.this_pc", settings_area_this_pc,
     [{"id": "profile", "type": "string"}]),
):
    LIBRARY_ENGINES[_settings_engine] = _settings_fn
    ENGINE_SOCKETS[_settings_engine] = {
        "source": (*tuple(p["id"] for p in _settings_sources), "out"),
        "target": (),
    }
    LIBRARY_ITEM_ENGINES[_settings_id] = {
        "engine": _settings_engine,
        "params": {},
        "ports": {"target": [], "source": list(_settings_sources)},
    }

LIBRARY_ENGINES["remote.tunnel"] = remote_tunnel_engine
LIBRARY_ENGINES["model.json"] = model_json_engine
LIBRARY_ENGINES["model.check"] = check_model_engine
LIBRARY_ENGINES["sheets.place_views"] = place_views_on_sheets_engine


def improve_skill_engine(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Improve this skill runs its variants through a canvas Run (session_files._improve_skill), never on its own."""
    raise ValueError("Improve this skill runs when you press Run on its canvas.")


LIBRARY_ENGINES["skill.improve"] = improve_skill_engine
ENGINE_SOCKETS["remote.tunnel"] = {"source": ("fire", "connected", "out"), "target": ("policy", "armed", "who_may_connect", "ends_after")}
ENGINE_SOCKETS["model.json"] = {"source": ("model", "out"), "target": ("brief", "levels")}
ENGINE_SOCKETS["model.check"] = {"source": ("ok", "problems", "out"), "target": ("model", "stop_on_problems")}
ENGINE_SOCKETS["sheets.place_views"] = {"source": ("sheets", "out"), "target": ("views", "sheet_size", "scale")}



def share_session_engine(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Share a session with another ArchHub account (F426, D-067); the work is the session owner's."""
    from .session_files import share_session
    return share_session(str(feeds.get("session") or params.get("session") or ""),
                         str(feeds.get("email") or params.get("email") or "").strip(),
                         str(params.get("role") or "Viewer"), str(params.get("data_class") or ""))


LIBRARY_ENGINES["account.share"] = share_session_engine
ENGINE_SOCKETS["account.share"] = {"source": ("out",), "target": ("session", "email", "role", "data_class")}
# Giving another account a session is an effect: Run, then the Approve card, which names the data class.
LIBRARY_ITEM_ENGINES["share_session"] = {
    "engine": "account.share",
    "approvalRequired": True,
    "effect": True,
    "params": {"session": "", "email": "", "role": "Viewer", "data_class": "Not client data"},
    "paramDefs": [
        {"id": "session", "name": "Session", "type": "file"},
        {"id": "email", "name": "Share with (email)", "type": "text"},
        {"id": "role", "name": "Role", "type": "choice", "options": ["Viewer", "Editor", "Remove"]},
        {"id": "data_class", "name": "Data class", "type": "choice", "options": ["Not client data", "Client data"]},
    ],
    "ports": {
        "target": [{"id": "session", "type": "file"}, {"id": "email", "type": "string"}],
        "source": [{"id": "out", "type": "any"}],
    },
}
LIBRARY_PRESENTATION = LIBRARY_PRESENTATION + (("output", (
    ("share_session", "Share session", "Share a session with another ArchHub account by email"),)),)


def _register_pure_thing_engines() -> None:
    """Expose pure catalogue/model/settings readers to canvas_documents.THING_ENGINES so solve() runs them purely."""
    from .canvas_documents import THING_ENGINES
    pure_specs = (
        ("office_library.doors", office_library_doors, [{"id": "search", "type": "string"}], [{"id": "items", "type": "list"}]),
        ("office_library.windows", office_library_windows, [{"id": "search", "type": "string"}], [{"id": "items", "type": "list"}]),
        ("office_library.wall_details", office_library_wall_details, [{"id": "search", "type": "string"}], [{"id": "items", "type": "list"}]),
        ("office_library.title_blocks", office_library_title_blocks, [{"id": "search", "type": "string"}], [{"id": "items", "type": "list"}]),
        ("settings.projects", settings_area_projects, [], [{"id": "standard", "type": "string"}, {"id": "project_folder", "type": "folder"}]),
        ("settings.agents", settings_area_agents, [], [{"id": "policy", "type": "string"}]),
        ("settings.connections", settings_area_connections, [], [{"id": "accounts", "type": "string"}, {"id": "programs", "type": "string"}]),
        ("settings.account", settings_area_account, [], [{"id": "account", "type": "string"}]),
        ("settings.this_pc", settings_area_this_pc, [], [{"id": "profile", "type": "string"}]),
        ("model.json", model_json_engine, [{"id": "brief", "type": "string"}], [{"id": "model", "type": "string"}]),
        ("model.check", check_model_engine, [{"id": "model", "type": "string"}], [{"id": "ok", "type": "string"}, {"id": "problems", "type": "list"}]),
    )
    for eng_name, fn, inputs, outputs in pure_specs:
        THING_ENGINES[eng_name] = {"pure": True, "run": fn, "in": inputs, "out": outputs}


_register_pure_thing_engines()
_type_seed_params()
_SEED_ITEM_IDS = frozenset(LIBRARY_ITEM_ENGINES)
