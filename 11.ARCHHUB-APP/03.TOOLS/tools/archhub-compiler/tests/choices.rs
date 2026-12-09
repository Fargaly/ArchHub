//! Behaviour of the owner-file value checks (choices + privacy literals) on whole source sets and on real
//! fixture repositories in temp folders, through the shipped `scan` command.
use archhub_compiler::{choices::ALLOWLIST, compile, Diagnostic};
use std::{fs, path::{Path, PathBuf}, process::Command};

const OURS: &[&str] = &["Settings row", "nothing calls", "listed", "personal path/name", "allowlist is unreadable", "no owner value"];

fn ours(sources: &[(&str, &str)]) -> Vec<Diagnostic> {
    let owned: Vec<(String, String)> = sources.iter().map(|(f, s)| (f.to_string(), s.to_string())).collect();
    compile(&owned, None).diagnostics.into_iter().filter(|d| d.code == "E0005" && OURS.iter().any(|m| d.message.contains(m))).collect()
}

const BRIDGE: &str = "01.APP/bridges/demo/link.mjs";
const NODE_JS: &str = "const NODE = { id: 'demo.link', params: { reconnectMs: 3000 } };\nexport const wait = NODE.params.reconnectMs;\n";

fn entry(file: &str, choice: &str, extra: &str) -> String {
    format!("{{\"file\": \"{file}\", \"choice\": \"{choice}\", \"audit\": \"fixture audit row\", \"owner\": \"demo owner\"{extra}}}")
}
fn allowlist(entries: &[String]) -> String {
    format!("{{\"schema_version\": 1, \"entries\": [\n{}\n]}}\n", entries.join(",\n"))
}

#[test]
fn node_param_without_settings_row_is_refused_with_file_line_and_fix() {
    let found = ours(&[(BRIDGE, NODE_JS)]);
    assert_eq!(found.len(), 1, "{found:?}");
    let d = &found[0];
    assert_eq!((d.file.as_str(), d.line), (BRIDGE, 1));
    assert!(d.message.contains("`demo.link.reconnectMs`") && d.help.contains("add a Settings row"), "{d:?}");
}

#[test]
fn node_param_with_owner_settings_row_passes() {
    let owner = "01.APP/nodelang/settings_owner.py";
    let rows = "DECLARED_ROWS = (_declared('Connections', 'Demo', 'Reconnect', 'demo.link.reconnectMs', 'number', 3000),)\n";
    assert!(ours(&[(BRIDGE, NODE_JS), (owner, rows)]).is_empty());
    let python_node = "DEMO_NODE = {'id': 'demo.py', 'params': {'retry_s': 5}}\nprint(DEMO_NODE['params']['retry_s'])\n";
    let file = "01.APP/nodelang/demo.py";
    assert_eq!(ours(&[(file, python_node)]).len(), 1);
    assert!(ours(&[(file, python_node), (owner, "_APPLICATION_SETTING_SPECS = {'retry_s': {'type': 'int'}}\n")]).is_empty());
}

#[test]
fn rpc_messages_and_tests_are_not_node_definitions() {
    let rpc = "def call(i):\n    return {'id': i, 'method': 'x', 'params': {'a': 1}}\n";
    assert!(ours(&[("01.APP/nodelang/rpc.py", rpc)]).is_empty());
    assert!(ours(&[("02.TESTS/tests/test_demo.py", "DEMO_NODE = {'id': 'd', 'params': {'a': 1}}\n")]).is_empty());
}

#[test]
fn allowlist_admits_listed_debt_and_refuses_stale_entries() {
    let listed = allowlist(&[entry(BRIDGE, "demo.link.reconnectMs", "")]);
    assert!(ours(&[(BRIDGE, NODE_JS), (ALLOWLIST, &listed)]).is_empty());
    let fixed = "const NODE = { id: 'demo.link', params: {} };\nexport const n = NODE;\n";
    let stale = ours(&[(BRIDGE, fixed), (ALLOWLIST, &listed)]);
    assert_eq!(stale.len(), 1, "{stale:?}");
    assert_eq!((stale[0].file.as_str(), stale[0].line), (ALLOWLIST, 2));
    let unowned = allowlist(&["{\"file\": \"x\", \"choice\": \"y\"}".into()]);
    assert!(ours(&[(ALLOWLIST, &unowned)])[0].message.contains("needs file, choice, audit"));
}

#[test]
fn setter_with_no_caller_is_refused_and_a_product_caller_clears_it() {
    let link = "01.APP/nodelang/link.py";
    let setter = "import json\n\ndef keep_only(ids, home):\n    (home / 'allow.json').write_text(json.dumps(ids))\n";
    let found = ours(&[(link, setter), ("01.APP/bridges/x.mjs", "// written by link.keep_only\n")]);
    assert_eq!(found.len(), 1, "{found:?}");
    assert!(found[0].message.contains("`keep_only`") && found[0].line == 3, "{found:?}");
    assert_eq!(ours(&[(link, setter), ("02.TESTS/tests/test_link.py", "from link import keep_only\nkeep_only([], None)\n")]).len(), 1);
    assert!(ours(&[(link, setter), ("01.APP/nodelang/owner.py", "from link import keep_only\nkeep_only([], None)\n")]).is_empty());
}

#[test]
fn settings_card_row_without_owner_value_is_refused() {
    let page = "01.APP/nodelang/studio/ds_settings3.jsx";
    let cards = "const areaCardSpecs = [{area:'Projects', id:'register', rows:[['projNumber', 'Project number', '', 'text', '']]}];\nexport default areaCardSpecs;\n";
    let found = ours(&[(page, cards)]);
    assert_eq!(found.len(), 1, "{found:?}");
    assert!(found[0].message.contains("`projNumber` on Projects"));
    let owner = ("01.APP/nodelang/settings_owner.py", "ROWS = [{'storageKey': 'projNumber'}]\n");
    assert!(ours(&[(page, cards), owner]).is_empty());
}

#[test]
fn personal_paths_and_the_founder_name_are_refused_outside_the_privacy_owner() {
    let file = "01.APP/nodelang/demo.py";
    let found = ours(&[(file, "ROOT = 'E:/01.PERSONAL/x'\n# 20.CLIENTS in a comment is prose\n")]);
    assert_eq!(found.len(), 1, "{found:?}");
    assert_eq!(found[0].message, "personal path/name literal in product code (01.PERSONAL)");
    assert_eq!(found[0].help, "read it from the private-roots / Display name setting");
    assert!(ours(&[("01.APP/nodelang/hook_decision.py", "ROOT = 'E:/01.PERSONAL'\n")]).is_empty());
    assert_eq!(ours(&[(file, "ROOT = \"e:/20.clients/x\"\n")]).len(), 1, "Windows paths compare case-blind");
    assert_eq!(ours(&[("01.APP/nodelang/studio/page.html", "<script>const r = 'E:/60.PERSONAL';</script>\n")]).len(), 1);
}

fn fnv1a(word: &str) -> String {
    let mut hash: u64 = 0xcbf29ce484222325;
    for byte in word.to_lowercase().bytes() {
        hash = (hash ^ byte as u64).wrapping_mul(0x100000001b3);
    }
    format!("{hash:016x}")
}

#[test]
fn a_configured_name_is_refused_as_a_display_string_and_the_public_config_holds_only_hashes() {
    // A synthetic name: the real one is never written in this public repository.
    let config = serde_json::json!({"paths": [], "name_fnv1a64": [fnv1a("Zorblat")], "owners": []});
    let check = |text: &str| archhub_compiler::choices::check_with(&[("01.APP/nodelang/studio/hello.jsx".into(), text.into())], &config);
    let found = check("export const Hello = () => <p>Good morning, Zorblat</p>;\n");
    assert!(found.len() == 1 && found[0].message.contains("founder name"), "{found:?}");
    assert!(check("export const Hello = () => <p>Good morning, {me.name}</p>;\n").is_empty());
    let production = &archhub_compiler::intent::authority()["privacy_literals"];
    let hashes = production["name_fnv1a64"].as_array().unwrap();
    assert!(!hashes.is_empty() && hashes.iter().all(|h| h.as_str().is_some_and(|h| h.len() == 16 && h.chars().all(|c| c.is_ascii_hexdigit()))));
    assert!(production["paths"].as_array().is_some_and(|p| !p.is_empty()));
}

#[test]
fn an_unreadable_allowlist_admits_nothing_and_still_reports_every_hit() {
    let found = ours(&[(BRIDGE, NODE_JS), (ALLOWLIST, "{not json")]);
    assert_eq!(found.len(), 2, "{found:?}");
}

fn git(root: &Path, args: &[&str]) {
    let out = Command::new("git").arg("-C").arg(root).args(args).output().unwrap();
    assert!(out.status.success(), "git {args:?}: {}", String::from_utf8_lossy(&out.stderr));
}
fn write(root: &Path, file: &str, text: &str) {
    let path = root.join(file);
    fs::create_dir_all(path.parent().unwrap()).unwrap();
    fs::write(path, text).unwrap();
}
fn repo(name: &str) -> PathBuf {
    let root = std::env::temp_dir().join(format!("archhub-choice-{name}-{}", std::process::id()));
    if root.exists() {
        // A fresh name per run: never delete; a leftover from a crashed run gets a new suffix.
        return repo(&format!("{name}-again"));
    }
    fs::create_dir_all(&root).unwrap();
    git(&root, &["init", "-q"]);
    git(&root, &["config", "user.email", "fixture@example.invalid"]);
    git(&root, &["config", "user.name", "fixture"]);
    root
}
fn scan(root: &Path) -> Vec<String> {
    let out = Command::new(env!("CARGO_BIN_EXE_archhub-compiler")).args(["scan", "--root"]).arg(root)
        .args(["--json", "--report-only"]).output().unwrap();
    assert!(out.status.success(), "{}", String::from_utf8_lossy(&out.stderr));
    let report: serde_json::Value = serde_json::from_slice(&out.stdout).unwrap();
    report["diagnostics"].as_array().unwrap().iter()
        .filter(|d| d["code"] == "E0005" && OURS.iter().any(|m| d["message"].as_str().unwrap().contains(m)))
        .map(|d| format!("{}:{} {}", d["file"].as_str().unwrap(), d["line"], d["message"].as_str().unwrap())).collect()
}

#[test]
fn committed_allowlist_only_shrinks_unless_the_change_adds_a_coming_soon_open_item() {
    let root = repo("growth");
    let second = "01.APP/bridges/other/link.mjs";
    let other = "const NODE = { id: 'other.link', params: { paceMs: 10 } };\nexport const p = NODE.params.paceMs;\n";
    write(&root, BRIDGE, NODE_JS);
    write(&root, ALLOWLIST, &allowlist(&[entry(BRIDGE, "demo.link.reconnectMs", "")]));
    git(&root, &["add", "-A"]);
    git(&root, &["commit", "-qm", "baseline"]);
    assert_eq!(scan(&root), Vec::<String>::new(), "the committed list passes as it stands");

    // A new violation listed without a founder-visible open item: refused at the new entry.
    write(&root, second, other);
    write(&root, ALLOWLIST, &allowlist(&[entry(BRIDGE, "demo.link.reconnectMs", ""), entry(second, "other.link.paceMs", "")]));
    let refused = scan(&root);
    assert_eq!(refused.len(), 1, "{refused:?}");
    assert!(refused[0].starts_with(&format!("{ALLOWLIST}:3 new listed debt `other.link.paceMs`")), "{refused:?}");

    // A label that only appears in a comment is not a part the founder sees.
    let soon = "01.APP/nodelang/studio/settings_soon.jsx";
    write(&root, soon, "// <window.UI.Soon label=\"Other link pace\">\nexport const Pace = () => <span>Pace</span>;\n");
    write(&root, ALLOWLIST, &allowlist(&[entry(BRIDGE, "demo.link.reconnectMs", ""), entry(second, "other.link.paceMs", ", \"open_item\": \"Other link pace\"")]));
    assert_eq!(scan(&root).len(), 1);

    // The same entry with an open item that names a rendered UI.Soon part: admitted.
    write(&root, soon, "export const Pace = () => <window.UI.Soon block label=\"Other link pace\"><span>Pace</span></window.UI.Soon>;\n");
    assert_eq!(scan(&root), Vec::<String>::new());

    // Shrinking (the listed choice fixed, its entry removed) passes; the unlisted new one is still refused.
    write(&root, BRIDGE, "const NODE = { id: 'demo.link', params: {} };\nexport const n = NODE;\n");
    write(&root, ALLOWLIST, &allowlist(&[]));
    let left = scan(&root);
    assert!(left.len() == 1 && left[0].contains("`other.link.paceMs` is fixed in the node's params"), "{left:?}");
    fs::rename(root.join(second), root.join("01.APP/bridges/other/link.mjs.txt")).unwrap();
    assert_eq!(scan(&root), Vec::<String>::new(), "removing an entry with its fix passes");
}
