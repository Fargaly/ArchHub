"""Source-bound Watcher drafts and annotations in one plain owner file, settings/watcher.json (no graph)."""
import hashlib
import json
import math
import os
from pathlib import Path
import secrets
import tempfile
import threading


PREFIX = "app:watcher-proposal:"
SCALE_MM = 15.0
_LOCK = threading.Lock()


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _number(value):
    if type(value) not in (int, float) or not math.isfinite(value) or abs(value) > 10000000:
        raise ValueError("Watcher coordinates must be finite numbers within the drawing budget")
    return value


def _point(value):
    if type(value) is not dict or set(value) != {"x", "y"}:
        raise ValueError("A drawing point needs x and y")
    return {key:_number(value[key]) for key in ("x", "y")}


class WatcherOwner:
    def __init__(self, state_dir, request_id=""):
        self.path = Path(state_dir) / "settings" / "watcher.json"
        self.request_id = str(request_id or secrets.token_hex(16))
        self.root = "app:watcher"

    def _file(self):
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {"revision":0, "records":{}}

    def _read(self, root):
        return self._file()["records"].get(root)

    def _save(self, root, value, parent=None, *, state=None, record_limit: int = 65536):
        records = [(root, value)] + ([(self.root, state)] if state is not None else [])
        if any(len(json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()) > record_limit
               for _, record in records):
            raise ValueError("Watcher record exceeds 64 KiB; existing content is unchanged")
        with _LOCK:
            data = self._file()
            if all(data["records"].get(key) == record for key, record in records):
                return
            data["records"].update(records)
            data["revision"] += 1
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, temporary = tempfile.mkstemp(dir=self.path.parent, suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as stream:
                    json.dump(data, stream, ensure_ascii=False, indent=1)
                os.replace(temporary, self.path)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)

    def _state(self):
        return self._read(self.root) or {"source":None, "pendingY":None, "proposal":None,
            "proposals":[], "annotations":[], "applied":False}

    def read(self):
        state = self._state()
        source = state["source"] or {}
        element = source.get("element") or {}
        start, end = element.get("start", [0, 0]), element.get("end", [0, 0])
        selected = [a for a in state["annotations"] if a["source"] == self._binding(source)]
        return {"owner":self.root, "host":source.get("host", ""), "view":source.get("view", ""),
            "views":source.get("views", []), "elementId":element.get("id", ""),
            "elementLabel":element.get("label", ""), "sourceRevision":element.get("revision", ""),
            "document":source.get("document", ""), "wallY":start[1],
            "pendingY":state["pendingY"] if state["pendingY"] is not None else start[1],
            "lengthMm":element.get("lengthMm", 0), "thicknessMm":element.get("thicknessMm", 0),
            "appliedLengthMm":element.get("lengthMm", 0), "appliedThicknessMm":element.get("thicknessMm", 0),
            "marks":[a for a in selected if a["kind"] == "mark"],
            "comments":[{**a, "y":a["y"]+(start[1]-a["anchorY"] if a["element"] == element.get("id") else 0)} for a in selected if a["kind"] == "comment"],
            "dimensions":[a for a in selected if a["kind"] == "dimension"],
            "geometry":{"outline":[], "walls":[[*start, *end]] if element else [], "doors":[], "tags":[]},
            "proposal":state["proposal"], "applied":state["applied"],
            "status":"loaded" if element else "Select one source wall or line in the host",
            "showDimensions":True, "dimensionAlignment":"Aligned", "mask":next((a["bounds"] for a in reversed(selected) if a.get("tool") == "Mask"), None)}

    @staticmethod
    def _binding(source):
        return {key:source.get(key) for key in ("host", "instance", "document", "view")}

    def _source(self, state):
        if not state["source"] or not state["source"].get("element"):
            raise ValueError("Select one wall or line in the source program, then choose its host")
        return state["source"]

    def _draft(self, state):
        if state["proposal"]:
            raise ValueError("Discard the current proposal before changing its source or edit")

    def set_host(self, host):
        from .host_brokers import watcher_read
        if host not in {"Revit", "AutoCAD"}:
            raise ValueError("Choose Revit or AutoCAD for source geometry")
        state = self._state()
        self._draft(state)
        if state["pendingY"] is not None:
            raise ValueError("Discard pending geometry before changing source")
        source = watcher_read(host)
        state.update(source=source, pendingY=None, applied=False)
        self._save(self.root, state)
        return self.read()

    def set_view(self, view):
        from .host_brokers import watcher_read
        state = self._state()
        source = self._source(state)
        self._draft(state)
        if type(view) is not str or view not in source["views"] or state["pendingY"] is not None:
            raise ValueError("Choose an available view after discarding pending geometry")
        state["source"] = watcher_read(source["host"], instance=source["instance"], view=view,
                                        document=source["document"], element=source["element"]["id"])
        self._save(self.root, state)
        return self.read()

    def edit(self, y):
        y = _number(y)
        state = self._state()
        source = self._source(state)
        self._draft(state)
        masks = [a["bounds"] for a in state["annotations"] if a.get("tool") == "Mask" and a["source"] == self._binding(source)]
        if masks:
            bounds = masks[-1]
            shift = y-source["element"]["start"][1]
            for point in (source["element"]["start"], source["element"]["end"]):
                if (not bounds["x"] <= point[0] <= bounds["x"]+bounds["w"] or
                        not all(bounds["y"] <= value <= bounds["y"]+bounds["h"] for value in (point[1], point[1]+shift))):
                    raise ValueError("The edited element would leave your mask")
        # shortcut: offset editing only; add typed length/type edits with their own host validation.
        state.update(pendingY=y if y != source["element"]["start"][1] else None, applied=False)
        self._save(self.root, state)
        return self.read()

    def annotate(self, kind, values):
        from .settings_owner import display_name
        state = self._state()
        source = self._source(state)
        if type(values) is not dict:
            raise ValueError("Annotation inputs must be named values")
        row = {"id":self.root + ":annotation:" + self.request_id, "kind":kind,
            "source":self._binding(source), "element":source["element"]["id"],
            "revision":source["element"]["revision"], "anchorY":source["element"]["start"][1], "author":display_name()}
        if kind == "dimension":
            if set(values) != {"from", "to"}:
                raise ValueError("A dimension needs its two endpoints")
            start, end = _point(values["from"]), _point(values["to"])
            distance = math.hypot(end["x"]-start["x"], end["y"]-start["y"]) * SCALE_MM
            if distance < 1:
                raise ValueError("Choose two different points")
            row.update({"from":start, "to":end, "valueMm":distance})
        elif kind == "mark":
            if (set(values) != {"tool", "points"} or values["tool"] not in {"Sketch", "Mark", "Mask"}
                    or type(values["points"]) is not list or not 2 <= len(values["points"]) <= 2000):
                raise ValueError("A sketch or mark needs 2-2000 points")
            row.update(tool=values["tool"], points=[_point(p) for p in values["points"]])
            if row["tool"] == "Mask":
                self._draft(state)
                if state["pendingY"] is not None:
                    raise ValueError("Discard the pending geometry before changing its mask")
                xs, ys = [p["x"] for p in row["points"]], [p["y"] for p in row["points"]]
                if max(xs) == min(xs) or max(ys) == min(ys):
                    raise ValueError("A mask needs a nonzero rectangular area")
                row["bounds"] = {"x":min(xs), "y":min(ys), "w":max(xs)-min(xs), "h":max(ys)-min(ys)}
        else:
            if (set(values) != {"text", "x", "y", "element"} or type(values["text"]) is not str
                    or not values["text"].strip() or len(values["text"]) > 2000
                    or values["element"] != row["element"]):
                raise ValueError("A comment needs text and the selected source element")
            row.update(text=values["text"].strip(), **_point({"x":values["x"], "y":values["y"]}))
        old = next((a for a in state["annotations"] if a["id"] == row["id"]), None)
        if old and old != row:
            raise ValueError("This annotation request already names another value")
        if not old:
            state["annotations"].append(row)
            self._save(self.root, state)
        return self.read()

    def propose(self):
        state = self._state()
        source = self._source(state)
        if state["proposal"]:
            return self.card(state["proposal"])
        if state["pendingY"] is None:
            raise ValueError("Edit a source wall or line before proposing a change")
        payload = {"source":source, "offsetMm":(state["pendingY"]-source["element"]["start"][1])*SCALE_MM}
        root = PREFIX + _digest([self.root, self.request_id])
        if self._read(root) is not None:
            raise ValueError("This proposal request already names a closed transaction; use a fresh request identity")
        proposal = {"owner":self.root, "payload":payload, "input_digest":_digest(payload), "status":"pending"}
        # The proposal is sealed before linking; an interrupted link creates no executable card.
        self._save(root, proposal)
        state["proposal"] = root
        state["proposals"].append(root)
        self._save(self.root, state)
        return self.card(root)

    def proposal(self, root):
        state = self._state()
        if type(root) is not str or root not in state["proposals"]:
            raise ValueError("This proposal belongs to another Watcher or account")
        return self._read(root)

    def card(self, root):
        proposal = self.proposal(root)
        source = proposal["payload"]["source"]
        element = source["element"]
        review = {"status":"pending", "rows":[], "rubric":{}, "events":[]}
        rows = review["rows"] or [{"element":element["id"], "before":str(element["start"]),
            "after":str(proposal["payload"]["offsetMm"]) + " mm offset"}]
        return {**review, "rows":rows, "id":root, "delegation":root, "work":self.root,
            "input_digest":proposal["input_digest"], "approvalKind":"watcher", "kind":"qc",
            "title":"Move " + element["label"], "elementId":element["id"],
            "sourceRevision":element["revision"], "status":review["status"] if proposal["status"] == "pending" else proposal["status"],
            "revision":self._file()["revision"]}

    def reviews(self):
        return [self.card(root) for root in self._state()["proposals"]]

    def discard(self):
        state = self._state()
        if state["proposal"]:
            root = state["proposal"]
            proposal = self.proposal(root)
            if proposal["status"] in {"executing", "unconfirmed"}:
                raise ValueError("Host outcome needs reconciliation; discard cannot undo an uncertain write")
            if proposal["status"] == "approved":
                state.update(source=proposal["readback"], pendingY=None, proposal=None, applied=True)
                self._save(self.root, state)
                return self.read()
            proposal["status"] = "declined"
            state.update(pendingY=None, proposal=None)
            self._save(root, proposal, state=state)
        else:
            state.update(pendingY=None)
            self._save(self.root, state)
        return self.read()

    def apply(self, root, digest, decision, capability=None):
        from .hook_decision import _holds_capability
        if not _holds_capability(capability, store=self.path):   # D-085: the running app's broker for this folder
            raise PermissionError("Only ArchHub's running app decides an approval; nothing ran.")
        from .host_brokers import watcher_read, watcher_write
        proposal = self.proposal(root)
        if (decision not in {"approve", "deny"} or digest != proposal["input_digest"]
                or digest != _digest(proposal["payload"])):
            raise ValueError("Review the exact source revision and change before deciding")
        if proposal["status"] == "approved" and decision == "approve":
            return self.card(root)
        state = self._state()
        if state["proposal"] != root or proposal["status"] != "pending":
            raise ValueError("This Watcher proposal is closed or needs reconciliation")
        if decision == "deny":
            self.discard()
            return self.card(root)
        source = proposal["payload"]["source"]
        current = watcher_read(source["host"], instance=source["instance"], view=source["view"],
            document=source["document"], element=source["element"]["id"])
        if current != source:
            raise ValueError("Source revision changed; discard and review a fresh edit")
        proposal["status"] = "executing"
        self._save(root, proposal)
        try:
            watcher_write(proposal["payload"])
            actual = watcher_read(source["host"], instance=source["instance"], view=source["view"],
                document=source["document"], element=source["element"]["id"])
            expected = source["element"]
            result = actual.get("element") or {}
            shift = proposal["payload"]["offsetMm"]/SCALE_MM
            if (self._binding(actual) != self._binding(source) or result.get("id") != expected["id"]
                    or any(not math.isclose(result.get(key, float("nan")), expected[key], abs_tol=0.001)
                           for key in ("lengthMm", "thicknessMm"))
                    or any(len(result.get(key, [])) != 2 or
                           not math.isclose(result[key][0], expected[key][0], abs_tol=0.001) or
                           not math.isclose(result[key][1], expected[key][1]+shift, abs_tol=0.001)
                           for key in ("start", "end"))):
                raise ValueError("Host readback differs from the approved wall position")
        except Exception:
            proposal["status"] = "unconfirmed"
            self._save(root, proposal)
            raise
        proposal.update(status="approved", readback=actual)
        state.update(source=actual, pendingY=None, proposal=None, applied=True)
        self._save(root, proposal, state=state)
        return self.card(root)

