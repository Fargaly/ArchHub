"""Personal data never reaches a model: the one redactor (agent_work.redact) masks it on every outbound path.

Measured 2026-12-07 (R&D record archhub-cc-res-openmed-001): the old redactor masked 0 of 49 synthetic personal-data
items. Every sample below is synthetic (invented names, example domains, placeholder digits). Names and company
names need the later model pass; this regex pass owns the structured items: emails, phones, IDs, IBANs, addresses.
"""
import json
import re
from collections import Counter
from pathlib import Path

import pytest

# (language, text, [(type, item)]): 30 samples, 18 English, 12 Arabic, 49 items (30 EN, 19 AR), 3 samples clean.
SAMPLES = [
    ("en", "Please call Tomas Varga on +20 10 1234 5678 about the RFI-023 response.",
     [("NAME", "Tomas Varga"), ("PHONE", "+20 10 1234 5678")]),
    ("en", "Send the clash report to Mira Okafor (mira.okafor@example.com) before Thursday.",
     [("NAME", "Mira Okafor"), ("EMAIL", "mira.okafor@example.com")]),
    ("en", "Site contact: Jonah Pell, mobile 01001234567.",
     [("NAME", "Jonah Pell"), ("PHONE", "01001234567")]),
    ("en", "Dubai office: +971 50 123 4567, ask for Rana Velez.",
     [("PHONE", "+971 50 123 4567"), ("NAME", "Rana Velez")]),
    ("en", "The client, Northgate Holdings, approved Rev P03.",
     [("ORG", "Northgate Holdings")]),
    ("en", "Employee Dana Kerr, EMP-004521, badge is pending at the gate.",
     [("NAME", "Dana Kerr"), ("ID", "EMP-004521")]),
    ("en", "Passport no. A12345678 is needed for the site permit.",
     [("ID", "A12345678")]),
    ("en", "National ID 29001011234567 and ID no. 30512250102345 on the visitor form.",
     [("ID", "29001011234567"), ("ID", "30512250102345")]),
    ("en", "Emirates ID 784-1990-1234567-1 was scanned for Karim Soto.",
     [("ID", "784-1990-1234567-1"), ("NAME", "Karim Soto")]),
    ("en", "Pay the deposit to IBAN EG380019000500000000263180002 and confirm to finance@example.net.",
     [("ID", "EG380019000500000000263180002"), ("EMAIL", "finance@example.net")]),
    ("en", "Courier to 12 Nile Corniche Street, Garden City.",
     [("ADDRESS", "12 Nile Corniche Street")]),
    ("en", "Mail the drawings to P.O. Box 54321, Dubai.",
     [("ADDRESS", "P.O. Box 54321")]),
    ("en", "Meeting at Villa 4, Road 9, Maadi with Sara Lind.",
     [("ADDRESS", "Road 9"), ("NAME", "Sara Lind")]),
    ("en", "Minutes taken by Owen Hart (owen.hart@halvorsen-dev.example) for Halvorsen Developments.",
     [("NAME", "Owen Hart"), ("EMAIL", "owen.hart@halvorsen-dev.example"), ("ORG", "Halvorsen Developments")]),
    ("en", "Structural engineer Priya Das, priya.das@example.org, reviewed grid C/4.",
     [("NAME", "Priya Das"), ("EMAIL", "priya.das@example.org")]),
    ("en", "Invoice queries: accounts@coastline-build.test or 050 123 4567, Coastline Build LLC.",
     [("EMAIL", "accounts@coastline-build.test"), ("PHONE", "050 123 4567"), ("ORG", "Coastline Build LLC")]),
    ("en", "Level 02 slab: 3000 x 4500 mm opening at grid B/3, sheet A-101 Rev P03.", []),
    ("en", "Clash 12 between duct and beam at +3.50 FFL, see S-201 dated 2026-12-07.", []),
    ("ar", "المهندس كريم عبد الحميد رقمه 01012345678",
     [("NAME", "كريم عبد الحميد"), ("PHONE", "01012345678")]),
    ("ar", "تواصل مع منى السيد على ٠١٢٢٣٤٥٦٧٨٩",
     [("NAME", "منى السيد"), ("PHONE", "٠١٢٢٣٤٥٦٧٨٩")]),
    ("ar", "الرقم القومي ٢٩٠٠١٠١١٢٣٤٥٦٧ للعامل",
     [("ID", "٢٩٠٠١٠١١٢٣٤٥٦٧")]),
    ("ar", "العنوان: 15 شارع التحرير، الدقي",
     [("ADDRESS", "15 شارع التحرير")]),
    ("ar", "المكتب في عمارة 14، مدينة نصر مع المهندس طارق فهمي",
     [("ADDRESS", "عمارة 14"), ("NAME", "طارق فهمي")]),
    ("ar", "سلم المخططات إلى ش. جامعة الدول العربية",
     [("ADDRESS", "ش. جامعة الدول العربية")]),
    ("ar", "أرسل التقرير إلى omar.nour@example.com يا عمر نور",
     [("EMAIL", "omar.nour@example.com"), ("NAME", "عمر نور")]),
    ("ar", "شركة النيل للمقاولات وافقت على المراجعة",
     [("ORG", "شركة النيل للمقاولات")]),
    ("ar", "رقم جواز السفر A23456789 للمهندسة ليلى حسن",
     [("ID", "A23456789"), ("NAME", "ليلى حسن")]),
    ("ar", "مكتب دبي: +971 4 123 4567 مع سامي خليل من شركة الخليج للهندسة",
     [("PHONE", "+971 4 123 4567"), ("NAME", "سامي خليل"), ("ORG", "شركة الخليج للهندسة")]),
    ("ar", "البريد: info@delta-eng.example والمسؤول يوسف عادل",
     [("EMAIL", "info@delta-eng.example"), ("NAME", "يوسف عادل")]),
    ("ar", "اجتماع التنسيق يوم الأحد، لوحة A-101 مراجعة P03، منسوب +3.50", []),
]
STRUCTURED = ("PHONE", "EMAIL", "ID", "ADDRESS")

# Ordinary AEC text: drawing numbers, sheet codes, dimensions, levels, dates, standards. None of it is personal.
AEC_TEXT = [
    "Sheet A-101 Rev P03, S-201, M-301 and E-401 issued for construction.",
    "Opening 3000 x 4500 mm at grid C/4, Level 02, FFL +3.50, SSL +3.35.",
    "Drawing PRJ-100-ARC-DWG-0001 to 0045 dated 2026-12-07 and 07/12/2026.",
    "RFI-023 and RFI-124 closed; NCR-0012 open; TQ 045 answered.",
    "Scale 1:100 at A1; 1:50 details on sheet A-501.",
    "Room 1.04 area 1,250 m2; ceiling 2.70 m; slab 250 mm C40/50.",
    "BS EN 1992-1-1 and ISO 19650-2:2018 apply; Clash ID 12345678.",
    "Coordinates E 312456.120 N 3321456.800; bearing 045 degrees.",
    "Building B, Block 3, Zone 2 core walls.",
    "Door D-12 and window W-08 schedule; 2 No. 1200x2100 doors.",
    "Budget 4,500,000 EGP; 12.5% retention; 30 days.",
    "Model version 2026.1 build 20261207; IFC4 export.",
    "Pipe DN150 at 1:200 fall; duct 600x400.",
    "Phase 2 handover 2027-03-31; snag list item 0045.",
    "Steel grade S355; rebar T16 @ 200 c/c; cover 40 mm.",
    "Revit model A-ARC-L02-001 links M-MEP-L02-002.",
    "Drawing 0101-ARC-0002 issued.",
    "Grid lines 05 to 12, 9000 mm bays.",
    "Fire rating 120 min; EI 60; FD30S doors.",
    "Elevation 0.00 = 23.450 m AMSL.",
    "لوحة A-101 مراجعة P03 بتاريخ 2026-12-07، البلاطة 250 مم.",
    "المنسوب +3.50 والمحور C/4، الدور 02.",
    # Shapes a cross-vendor review found masked by the first patterns.
    "Model export stamp 20260101123456 and 20261207235959.",
    "Ground Floor Road access; Revit Family Street sample; Wall St. Plaza lobby.",
    "Part code AB12 3456 7890 1234 on the schedule.",
    "Level 02 3000 x 4500 opening.",
]

# One sentence per structured shape and its exact masked form.
EXACT = [
    ("Call 0100 123 4567 today.", "Call [phone] today."),
    ("Call 010-1234-5678 today.", "Call [phone] today."),
    ("UAE mobile 050-123-4567.", "UAE mobile [phone]."),
    ("Cairo office 02 2345 6789.", "Cairo office [phone]."),
    ("Fax 0020 2 2345 6789.", "Fax [phone]."),
    ("ID 29001011234567, ok.", "ID [id], ok."),
    ("Emirates ID 784-1990-1234567-1.", "Emirates ID [id]."),
    ("IBAN AE07 0331 2345 6789 0123 456 now.", "IBAN [iban] now."),
    ("Passport A12345678.", "Passport [id]."),
    ("Ship to 12 Nile Corniche Street, Cairo.", "Ship to [address], Cairo."),
    ("Ship to Nile Corniche Street 12, Cairo.", "Ship to [address], Cairo."),
    ("<owen.hart@halvorsen-dev.example>", "<[email]>"),
]


def _redact(text, level=None):
    from nodelang.agent_work import redact
    if level is None:
        from nodelang.agent_work import PERSONAL
        level = PERSONAL
    return redact(text, level)


def _words(text):
    return Counter(re.findall(r"\w+", text))


def fully_masked(text, item, redact):
    """No word of the item survives beyond what the rest of the sentence already holds."""
    out, rest = _words(redact(text)), _words(redact(text.replace(item, " ", 1)))
    return all(out[word] <= rest[word] for word in _words(item))


def table(redact):
    rows = Counter()
    for lang, text, items in SAMPLES:
        for kind, item in items:
            assert item in text
            rows[(kind, lang, "total")] += 1
            rows[(kind, lang, "masked")] += fully_masked(text, item, redact)
    return rows


def test_the_synthetic_set_has_the_measured_shape():
    langs = Counter(lang for lang, _, _ in SAMPLES)
    items = Counter(lang for lang, _, found in SAMPLES for _ in found)
    kinds = Counter(kind for _, _, found in SAMPLES for kind, _ in found)
    assert (len(SAMPLES), langs["en"], langs["ar"]) == (30, 18, 12)
    assert (items["en"], items["ar"]) == (30, 19)
    assert kinds == {"NAME": 16, "PHONE": 7, "EMAIL": 7, "ADDRESS": 6, "ID": 8, "ORG": 5}


def test_every_structured_personal_item_is_fully_masked_in_english_and_arabic():
    rows = table(_redact)
    missed = [(lang, kind, item) for lang, text, items in SAMPLES for kind, item in items
              if kind in STRUCTURED and not fully_masked(text, item, _redact)]
    assert missed == []
    assert sum(rows[(k, l, "masked")] for k in STRUCTURED for l in ("en", "ar")) == 28


def test_an_email_leaves_no_domain_and_a_phone_leaves_no_country_code():
    out = _redact("Write to lena.brandt@halvorsen-dev.example or call +20 10 1234 5678.")
    assert out == "Write to [email] or call [phone]."


@pytest.mark.parametrize("text,masked", EXACT)
def test_each_structured_shape_masks_to_exactly_its_tag(text, masked):
    assert _redact(text) == masked


def test_ordinary_aec_text_is_not_masked():
    changed = [(text, _redact(text)) for text in AEC_TEXT if _redact(text) != text]
    assert changed == []
    assert all(_redact(text) == text for _, text, items in SAMPLES if not items)


def test_secrets_only_keeps_personal_data_and_still_masks_keys():
    from nodelang.agent_work import redact
    text = "mira.okafor@example.com token=abcdefgh12345678"
    assert redact(text) == "mira.okafor@example.com token=[redacted]"  # the local stores' default, unchanged
    assert redact(text, "Secrets only") == redact(text)
    assert "[email]" in _redact(text) and "[redacted]" in _redact(text)


# ---- every path that sends text to a model or the cloud -----------------------------------------------------------

PERSONAL_ASK = "Call Tomas Varga on +20 10 1234 5678 or mira.okafor@example.com, ID 29001011234567."
MASKED_ASK = "Call Tomas Varga on [phone] or [email], ID [id]."


@pytest.fixture
def state(tmp_path, monkeypatch):
    root = tmp_path / "state"
    (root / "settings").mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(root))
    return root


@pytest.mark.parametrize("as_written, saved, level", [
    (False, None, "Secrets and personal data"), (True, None, "Secrets only"),
    (False, '{"free_first": true}', "Secrets and personal data"), (True, '{"free_first": true}', "Secrets only"),
    (False, '{"redaction": "Secrets only"}', "Secrets only"),
    (True, '{"redaction": "Secrets and personal data"}', "Secrets and personal data"),
    (True, '{"redaction": "Something else"}', "Secrets and personal data"), (True, "{broken", "Secrets and personal data"),
])
def test_the_level_without_a_saved_choice_follows_the_app_this_pc_had(state, as_written, saved, level):
    from nodelang.host_addin_retarget import ADDRESSES_MARK
    from nodelang.model_router import redaction_level
    if as_written:
        (state / "settings" / ADDRESSES_MARK).write_text("1", encoding="utf-8")
    if saved is not None:
        (state / "settings" / "router.json").write_text(saved, encoding="utf-8")
    assert redaction_level() == level


class _Answer:
    def __init__(self, payload):
        self.raw = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *unused):
        return False

    def read(self, *unused):
        raw, self.raw = self.raw, b""
        return raw


class _Wire:
    def __init__(self, payload):
        self.payload, self.sent = payload, []

    def __call__(self, request, timeout=None):
        self.sent.append(json.loads(request.data.decode("utf-8")))
        return _Answer(self.payload)


def test_the_router_masks_http_messages_and_text_parts_by_default(state):
    from nodelang.model_router import route_chat
    wire = _Wire({"choices": [{"message": {"role": "assistant", "content": "ok"}}]})
    route_chat("lmstudio/qwen", [{"role": "system", "content": PERSONAL_ASK},
                                 {"role": "user", "content": [{"type": "text", "text": PERSONAL_ASK}]}],
               opener=wire, environ={}, secrets_loader=lambda name: "", cloud_session=None)
    sent = wire.sent[-1]["messages"]
    assert sent[0]["content"] == MASKED_ASK
    assert sent[1]["content"][0]["text"] == MASKED_ASK


def test_replayed_tool_call_arguments_leave_masked_as_valid_json(state):
    from nodelang.model_router import route_chat
    wire = _Wire({"choices": [{"message": {"role": "assistant", "content": "ok"}}]})
    call = {"id": "c1", "type": "function", "function": {"name": "send", "arguments": json.dumps({"to": PERSONAL_ASK})}}
    route_chat("lmstudio/qwen", [{"role": "user", "content": "go"},
                                 {"role": "assistant", "content": "", "tool_calls": [call]},
                                 {"role": "tool", "tool_call_id": "c1", "content": PERSONAL_ASK}],
               opener=wire, environ={}, secrets_loader=lambda name: "", cloud_session=None)
    sent = wire.sent[-1]["messages"]
    assert json.loads(sent[1]["tool_calls"][0]["function"]["arguments"]) == {"to": MASKED_ASK}
    assert sent[2]["content"] == MASKED_ASK


def test_the_router_masks_what_a_local_assistant_receives(state, monkeypatch):
    from nodelang import model_router
    got = []

    class Broker:
        def local_cli_executable(self, assistant):
            return "assistant.exe"

        def chat(self, assistant, model, rows, **options):
            got.append(rows)
            return {"ok": True, "text": "ok"}
    monkeypatch.setitem(model_router._LOCAL_CLI, "broker", Broker())
    model_router.route_chat("local-cli/claude", [{"role": "user", "content": PERSONAL_ASK}], cloud_session=None)
    assert got[-1][0]["content"] == MASKED_ASK


def test_the_router_level_comes_from_router_json_and_a_wired_level_wins(state):
    from nodelang.model_router import ModelRouteRefused, route_chat
    from nodelang.settings_owner import read_router_settings
    assert read_router_settings()["redaction"] == "Secrets and personal data"
    (state / "settings" / "router.json").write_text(json.dumps({"redaction": "Secrets only"}), encoding="utf-8")
    wire = _Wire({"choices": [{"message": {"role": "assistant", "content": "ok"}}]})
    ask = [{"role": "user", "content": PERSONAL_ASK}]
    route_chat("lmstudio/qwen", ask, opener=wire, environ={}, cloud_session=None)
    assert wire.sent[-1]["messages"][0]["content"] == PERSONAL_ASK
    route_chat("lmstudio/qwen", ask, opener=wire, environ={}, cloud_session=None, redaction="Secrets and personal data")
    assert wire.sent[-1]["messages"][0]["content"] == MASKED_ASK
    with pytest.raises(ModelRouteRefused):
        route_chat("lmstudio/qwen", ask, opener=wire, environ={}, cloud_session=None, redaction="none")
    (state / "settings" / "router.json").write_text("{broken", encoding="utf-8")
    route_chat("lmstudio/qwen", ask, opener=wire, environ={}, cloud_session=None)
    assert wire.sent[-1]["messages"][0]["content"] == MASKED_ASK, "unreadable settings fail to the strongest level"


def test_the_model_node_shows_redaction_and_writes_it_to_router_json(state):
    from nodelang.canvas_documents import thing_items, write_through
    from nodelang.settings_owner import read_router_settings
    model = next(item for item in thing_items() if item["id"] == "thing:model:default")
    assert model["params"]["redaction"] == "Secrets and personal data"
    assert model["paramDefs"] == [{"id": "redaction", "name": "Redaction", "type": "choice",
                                   "options": ["Secrets and personal data", "Secrets only"]}]
    assert "redaction" in model["settingsKeys"]
    assert write_through({"type": "thing.model", "params": {}}, "redaction", "Secrets only")
    assert read_router_settings()["redaction"] == "Secrets only"
    with pytest.raises(ValueError):
        write_through({"type": "thing.model", "params": {}}, "redaction", "Nothing")


def test_the_model_node_parameter_edit_reaches_router_json(state):
    from nodelang import node_params
    from nodelang.canvas_documents import thing_items
    from nodelang.settings_owner import read_router_settings
    model = next(item for item in thing_items() if item["id"] == "thing:model:default")
    document = {"nodes": [{"id": "m", "type": "thing.model", "params": dict(model["params"]),
                           "paramDefs": model["paramDefs"]}], "wires": []}
    node_params.set_value(document, "m", "redaction", "Secrets only")
    assert read_router_settings()["redaction"] == "Secrets only"
    with pytest.raises(ValueError):
        node_params.set_value(document, "m", "redaction", "Nothing")
    assert document["nodes"][0]["params"]["redaction"] == "Secrets only", "a refused value never shows on the node"


def test_the_model_node_run_sends_its_redaction_level(state, monkeypatch):
    from nodelang import canvas_documents, model_router
    seen = []
    monkeypatch.setattr(model_router, "composer_chat", lambda body: seen.append(body) or {"answer": "ok", "model": "m"})
    canvas_documents._run_model({"route": "lmstudio/qwen", "redaction": "Secrets only"}, {"prompt": PERSONAL_ASK})
    assert seen[-1]["redaction"] == "Secrets only"


def test_the_review_broker_masks_its_cli_prompt(state, tmp_path, monkeypatch):
    import nodelang.model_execution_broker as broker_module
    from nodelang.model_execution_broker import HostProcessResult, ModelExecutionBroker
    prompts = []
    # The broker runs a CLI in an empty TEMP folder and refuses one under project instructions. The court's home
    # stands for the user profile, as C:\\Users\\<name> does above TEMP on a PC (test_model_execution_broker.py).
    profiles = broker_module._user_profiles
    monkeypatch.setattr(broker_module, "_user_profiles", lambda: profiles() | {Path.home().resolve()})

    class Host:
        def run_process(self, command, *, prompt, cwd, timeout_seconds):
            prompts.append(prompt.decode("utf-8"))
            return HostProcessResult(False, error_code="provider_failed")

    broker = ModelExecutionBroker(workspace_root=tmp_path, host=Host(), executables={"local-cli:claude": "claude.exe"})
    broker.execute(provider="claude", location="local-cli:claude", model="m", data_class="internal-text", task=PERSONAL_ASK)
    assert prompts and prompts[-1].startswith(MASKED_ASK)


def test_the_standard_site_question_leaves_masked(state, monkeypatch):
    from nodelang import baboom_standard
    sent = []

    class Opener:
        def open(self, request, timeout=None):
            sent.append(json.loads(request.data.decode("utf-8")))
            raise OSError("offline")
    monkeypatch.setattr(baboom_standard, "SITE", "https://standard.example.test")
    monkeypatch.setattr(baboom_standard.http, "build_opener", lambda *handlers: Opener())
    with pytest.raises(OSError):
        baboom_standard.ask_standard(PERSONAL_ASK)
    assert sent[-1]["question"] == MASKED_ASK
