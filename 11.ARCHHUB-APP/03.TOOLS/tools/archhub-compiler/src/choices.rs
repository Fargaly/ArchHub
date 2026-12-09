//! Values that belong in an owner file, not in product code.
//! Choices (spec §4.3): a Settings row and its node parameter are one value in one owner file. Refused: a
//! node's `params` value with no Settings row, a Settings card row with no owner value, and a function that
//! writes a file for the user that nothing calls. Privacy: a personal path or the founder's name written into
//! product code instead of read from the private-roots / Display name setting (patterns: rules.json
//! `privacy_literals`). Known debt is listed in ALLOWLIST; it may only shrink, unless the same change shows
//! the new item to the founder as a "Coming soon" part (a UI.Soon label in the Studio).
//! Not caught: a choice hard-coded as a bare literal (E0007 covers those) or living only in agent-written files.
use crate::{children, grammar, language_name, product_source, scalar, text, Diagnostic};
use serde_json::Value;
use std::collections::{BTreeMap, BTreeSet};
use tree_sitter::{Node, Parser};

pub const ALLOWLIST: &str = "05.EVIDENCE/choice-allowlist.json";
const CODE: &str = "E0005";
const STUDIO: &str = "01.APP/nodelang/studio/";

struct Hit {
    file: String,
    choice: String,
    line: usize,
    column: usize,
    message: String,
    help: String,
}

fn in_scope(file: &str) -> bool {
    product_source(file)
        && !["02.TESTS/", "03.TOOLS/", "04.DOCS/", "05.EVIDENCE/"].iter().any(|area| file.starts_with(area))
}

fn diagnostic(file: &str, line: usize, column: usize, message: String, help: &str) -> Diagnostic {
    Diagnostic {
        code: CODE.into(),
        language: language_name(file).into(),
        file: file.into(),
        line,
        column,
        message,
        note: crate::explain(CODE).unwrap_or_default().into(),
        help: help.into(),
    }
}

fn parse(file: &str, source: &str) -> Option<tree_sitter::Tree> {
    let language = grammar(language_name(file), file)?;
    let mut parser = Parser::new();
    parser.set_language(&language).ok()?;
    parser.parse(source, None)
}

fn walk<'a>(node: Node<'a>, visit: &mut dyn FnMut(Node<'a>)) {
    visit(node);
    for child in children(node) {
        walk(child, visit);
    }
}

fn hit(file: &str, node: Node<'_>, choice: String, message: String, help: String) -> Hit {
    let at = node.start_position();
    Hit { file: file.into(), choice, line: at.row + 1, column: at.column + 1, message, help }
}

fn pairs<'a>(object: Node<'a>, source: &str) -> Vec<(String, Node<'a>, Node<'a>)> {
    children(object)
        .into_iter()
        .filter(|p| p.kind() == "pair")
        .filter_map(|p| {
            let key = p.child_by_field_name("key")?;
            Some((scalar(key, source)?, key, p.child_by_field_name("value")?))
        })
        .collect()
}

/// `name = value` (Python) or `const name = value` (JS).
fn binding<'a>(node: Node<'a>, source: &'a str) -> Option<(&'a str, Node<'a>)> {
    let (name, value) = match node.kind() {
        "assignment" => (node.child_by_field_name("left")?, node.child_by_field_name("right")?),
        "variable_declarator" => (node.child_by_field_name("name")?, node.child_by_field_name("value")?),
        _ => return None,
    };
    Some((text(name, source), value))
}

/// Settings row keys held by an owner, under a Python name holding SETTING or DECLARED_ROWS: dict keys, the
/// first string of each row tuple, the key argument of `_declared`/`_choices`; plus every `storageKey` value.
fn settings_keys(sources: &[(String, String)]) -> BTreeSet<String> {
    // shortcut: keys are global, not per owner scope; a collision can only hide a violation, never invent one.
    // Upgrade when one settings registry owns every row.
    let mut keys = BTreeSet::new();
    for (file, source) in sources.iter().filter(|(f, _)| language_name(f) == "python" && in_scope(f)) {
        let Some(tree) = parse(file, source) else { continue };
        walk(tree.root_node(), &mut |node| {
            if node.kind() == "pair" {
                let key = node.child_by_field_name("key").and_then(|k| scalar(k, source));
                if key.as_deref() == Some("storageKey") {
                    keys.extend(node.child_by_field_name("value").and_then(|v| scalar(v, source)));
                }
            }
            let Some((name, value)) = binding(node, source) else { return };
            let name = name.to_uppercase();
            if name.contains("SETTING") || name.contains("DECLARED_ROWS") {
                walk(value, &mut |n| {
                    let first_string = |n: Node<'_>| children(n).into_iter().next().filter(|c| c.kind() == "string").and_then(|c| scalar(c, source));
                    match n.kind() {
                        "pair" => keys.extend(n.child_by_field_name("key").filter(|k| k.kind() == "string").and_then(|k| scalar(k, source))),
                        "tuple" if n.parent().is_some_and(|p| p.id() == value.id()) => keys.extend(first_string(n)),
                        "call" if n.child_by_field_name("function").is_some_and(|f| matches!(text(f, source), "_declared" | "_choices")) => {
                            let args = n.child_by_field_name("arguments").map(children).unwrap_or_default();
                            keys.extend(args.get(3).filter(|a| a.kind() == "string").and_then(|a| scalar(*a, source)));
                        }
                        _ => {}
                    }
                });
            }
        });
    }
    keys
}

/// `NODE = {id: '...', params: {...}}` where the name is NODE or ends in _NODE: each param is a user choice.
fn node_params(file: &str, root: Node<'_>, source: &str, keys: &BTreeSet<String>, hits: &mut Vec<Hit>) {
    walk(root, &mut |node| {
        let Some((name, object)) = binding(node, source) else { return };
        if !(name == "NODE" || name.ends_with("_NODE")) || !matches!(object.kind(), "dictionary" | "object") {
            return;
        }
        let fields = pairs(object, source);
        let id = fields.iter().find(|(k, _, _)| k == "id").and_then(|(_, _, v)| scalar(*v, source));
        let params = fields.iter().find(|(k, _, v)| k == "params" && matches!(v.kind(), "dictionary" | "object"));
        let (Some(id), Some((_, _, params))) = (id, params) else { return };
        for (param, key, _) in pairs(*params, source) {
            let choice = format!("{id}.{param}");
            if keys.contains(&choice) || keys.contains(&param) {
                continue;
            }
            hits.push(hit(file, key, choice.clone(),
                format!("the choice `{choice}` is fixed in the node's params and has no Settings row"),
                format!("add a Settings row for `{choice}` in its owner's settings file (declared in settings_owner.py) and make this param read it")));
        }
    });
}

/// Studio `areaCardSpecs` rows: each row's key must resolve to an owner row, as cardOwner() resolves it.
fn card_rows(file: &str, root: Node<'_>, source: &str, keys: &BTreeSet<String>, hits: &mut Vec<Hit>) {
    walk(root, &mut |node| {
        let Some(("areaCardSpecs", array)) = binding(node, source) else { return };
        for card in children(array).into_iter().filter(|c| c.kind() == "object") {
            let fields = pairs(card, source);
            let area = fields.iter().find(|(k, _, _)| k == "area").and_then(|(_, _, v)| scalar(*v, source)).unwrap_or_default();
            // shortcut: This PC rows resolve through pcOwner(), which reads other owners; checked when it does not.
            if area == "This PC" {
                continue;
            }
            let Some((_, _, rows)) = fields.iter().find(|(k, _, v)| k == "rows" && v.kind() == "array") else { continue };
            for row in children(*rows).into_iter().filter(|r| r.kind() == "array") {
                let Some(first) = children(row).into_iter().next() else { continue };
                let Some(id) = scalar(first, source).filter(|_| first.kind() == "string") else { continue };
                let mut upper = id.chars();
                let profile = upper.next().map(|c| format!("profile{}{}", c.to_uppercase(), upper.as_str())).unwrap_or_default();
                if [id.clone(), format!("agents.{id}"), profile].iter().any(|k| keys.contains(k)) {
                    continue;
                }
                hits.push(hit(file, first, format!("settings.{area}.{id}"),
                    format!("the Settings row `{id}` on {area} has no owner value, in any settings owner file"),
                    format!("declare `{id}` in its owner (settings_owner.py DECLARED_ROWS or the page's owner rows) so the row and its node param are one value")));
            }
        }
    });
}

fn fnv1a(word: &str) -> String {
    let mut hash: u64 = 0xcbf29ce484222325;
    for byte in word.to_lowercase().bytes() {
        hash = (hash ^ byte as u64).wrapping_mul(0x100000001b3);
    }
    format!("{hash:016x}")
}

/// Personal paths in an HTML page's text, scripts included (no grammar splits them out here).
fn privacy_text(file: &str, source: &str, config: &Value, hits: &mut Vec<Hit>) {
    let paths: Vec<String> = config["paths"].as_array().into_iter().flatten().filter_map(Value::as_str).map(str::to_string).collect();
    for (i, line) in source.lines().enumerate() {
        let lower = line.to_lowercase();
        for path in paths.iter().filter(|p| lower.contains(&p.to_lowercase())) {
            hits.push(Hit { file: file.into(), choice: format!("privacy:{path}"), line: i + 1, column: 1,
                message: format!("personal path/name literal in product code ({path})"),
                help: "read it from the private-roots / Display name setting".into() });
        }
    }
}

/// Personal paths and the founder's name in product strings. The name is configured as FNV-1a hashes of its
/// spellings, so the public repository never carries it.
fn privacy(file: &str, root: Node<'_>, source: &str, config: &Value, hits: &mut Vec<Hit>) {
    let list = |k: &str| config[k].as_array().into_iter().flatten().filter_map(Value::as_str).map(str::to_string).collect::<Vec<_>>();
    if list("owners").iter().any(|owner| owner == file) {
        return;
    }
    let (paths, names) = (list("paths"), list("name_fnv1a64"));
    walk(root, &mut |node| {
        if !matches!(node.kind(), "string" | "template_string" | "jsx_text") {
            return;
        }
        // Decoded where the literal allows it; paths compare case-blind (Windows paths are).
        let literal = scalar(node, source).unwrap_or_else(|| text(node, source).to_string());
        let lower = literal.to_lowercase();
        let mut found: Vec<String> = paths.iter().filter(|p| lower.contains(&p.to_lowercase())).cloned().collect();
        let words = literal.split(|c: char| !c.is_alphabetic()).filter(|w| !w.is_empty());
        if words.into_iter().any(|w| names.contains(&fnv1a(w))) {
            found.push("founder name".into());
        }
        for what in found {
            hits.push(hit(file, node, format!("privacy:{what}"),
                format!("personal path/name literal in product code ({what})"),
                "read it from the private-roots / Display name setting".into()));
        }
    });
}

const WRITES: &[&str] = &[".write_text(", ".write_bytes(", "json.dump(", "atomic_write", "write_json("];

fn identifiers(line: &str, mut each: impl FnMut(&str)) {
    let mut start = None;
    for (i, c) in line.char_indices().chain(std::iter::once((line.len(), ' '))) {
        let word = c.is_ascii_alphanumeric() || c == '_';
        match (word, start) {
            (true, None) => start = Some(i),
            (false, Some(s)) => {
                each(&line[s..i]);
                start = None;
            }
            _ => {}
        }
    }
}

fn code_part<'a>(file: &str, line: &'a str) -> &'a str {
    let marker = if language_name(file) == "python" { "#" } else { "//" };
    line.split(marker).next().unwrap_or("")
}

fn uncalled_setters(sources: &[(String, String)], hits: &mut Vec<Hit>) {
    let mut setters = vec![];
    for (file, source) in sources.iter().filter(|(f, _)| language_name(f) == "python" && in_scope(f)) {
        let lines: Vec<&str> = source.lines().collect();
        for (i, line) in lines.iter().enumerate() {
            let Some(rest) = line.strip_prefix("def ").or_else(|| line.strip_prefix("async def ")) else { continue };
            let name: String = rest.chars().take_while(|c| c.is_ascii_alphanumeric() || *c == '_').collect();
            let body = lines[i + 1..].iter().take_while(|l| l.is_empty() || l.starts_with([' ', '\t']));
            let opened_for_write = |l: &str| l.contains("open(") && ["'w'", "\"w\"", "'wb'", "\"wb\"", "'a'", "\"a\""].iter().any(|m| l.contains(m));
            if !name.is_empty() && body.map(|l| code_part(file, l)).any(|l| opened_for_write(l) || WRITES.iter().any(|w| l.contains(w))) {
                setters.push((file.clone(), name, i + 1));
            }
        }
    }
    let wanted: BTreeSet<String> = setters.iter().map(|(_, n, _)| n.clone()).collect();
    // shortcut: a caller is any other mention of the name in product code (an import counts); calls are not
    // resolved to their module. Same-named definitions do not count for each other.
    let mut uses: BTreeMap<String, usize> = BTreeMap::new();
    let mut definitions: BTreeMap<String, usize> = BTreeMap::new();
    // Tests, tools, docs and this allowlist do not count as callers (as for E0002).
    for (file, source) in sources.iter().filter(|(f, _)| in_scope(f) && language_name(f) != "asset") {
        for line in source.lines() {
            let definition = line.trim_start().trim_start_matches("async ").strip_prefix("def ").map(|r| r.split('(').next().unwrap_or("").trim());
            if let Some(name) = definition.filter(|n| wanted.contains(*n)) {
                *definitions.entry(name.to_string()).or_default() += 1;
            }
            identifiers(code_part(file, line), |word| {
                if wanted.contains(word) {
                    *uses.entry(word.to_string()).or_default() += 1;
                }
            });
        }
    }
    for (file, name, line) in setters {
        if uses.get(&name).copied().unwrap_or(0) <= definitions.get(&name).copied().unwrap_or(0) {
            hits.push(Hit {
                message: format!("`{name}` writes a file for the user but nothing calls it, so no Settings row or node can set it"),
                help: format!("call `{name}` from its Settings row's owner (and expose it as a node param), or remove it"),
                choice: name,
                file,
                line,
                column: 1,
            });
        }
    }
}

struct Entry {
    file: String,
    choice: String,
    count: usize,
    open_item: String,
    line: usize,
}

type Key = (String, String);

fn entries(source: &str) -> Result<Vec<Entry>, String> {
    let data: Value = serde_json::from_str(source).map_err(|e| e.to_string())?;
    let rows = data["entries"].as_array().ok_or("needs an `entries` list")?;
    let mut seen = BTreeSet::new();
    let mut out = vec![];
    for row in rows {
        let field = |k: &str| row[k].as_str().map(str::trim).unwrap_or("").to_string();
        let (file, choice) = (field("file"), field("choice"));
        let needle = format!("\"choice\": {}", Value::from(choice.as_str()));
        let line = source.lines().position(|l| l.contains(&needle) && l.contains(&file)).map_or(1, |i| i + 1);
        let count = match &row["count"] {
            Value::Null => 1,
            n => n.as_u64().filter(|n| *n > 0).ok_or(format!("entry on line {line} needs a positive count"))? as usize,
        };
        if file.is_empty() || choice.is_empty() || field("audit").is_empty() || field("owner").is_empty() {
            return Err(format!("entry on line {line} needs file, choice, audit (its audit row) and owner (who fixes it)"));
        }
        if !seen.insert((file.clone(), choice.clone())) {
            return Err(format!("entry on line {line} repeats `{choice}` in {file}"));
        }
        out.push(Entry { file, choice, count, open_item: field("open_item"), line });
    }
    Ok(out)
}

/// Every refused value not on the allowlist, plus allowlist entries that are malformed or no longer match.
pub fn check(sources: &[(String, String)]) -> Vec<Diagnostic> {
    check_with(sources, &crate::intent::authority()["privacy_literals"])
}

/// `check` with the privacy patterns given (rules.json `privacy_literals` in production).
pub fn check_with(sources: &[(String, String)], config: &Value) -> Vec<Diagnostic> {
    let keys = settings_keys(sources);
    let mut hits = vec![];
    for (file, source) in sources.iter().filter(|(f, _)| in_scope(f)) {
        if language_name(file) == "html" && !config["owners"].as_array().is_some_and(|o| o.iter().any(|v| v == file.as_str())) {
            privacy_text(file, source, config, &mut hits);
        }
        if !matches!(language_name(file), "python" | "javascript" | "typescript") {
            continue;
        }
        let Some(tree) = parse(file, source) else { continue };
        node_params(file, tree.root_node(), source, &keys, &mut hits);
        if file.starts_with(STUDIO) {
            card_rows(file, tree.root_node(), source, &keys, &mut hits);
        }
        privacy(file, tree.root_node(), source, config, &mut hits);
    }
    uncalled_setters(sources, &mut hits);
    let mut out = vec![];
    let listed = match sources.iter().find(|(f, _)| f == ALLOWLIST).map(|(_, s)| entries(s)) {
        None => vec![],
        Some(Ok(listed)) => listed,
        Some(Err(problem)) => {
            // Every hit is still reported: an unreadable list admits nothing.
            out.push(diagnostic(ALLOWLIST, 1, 1, format!("the choice allowlist is unreadable: {problem}"),
                "repair 05.EVIDENCE/choice-allowlist.json; until it reads, no listed debt is admitted"));
            vec![]
        }
    };
    let mut admitted: BTreeMap<Key, usize> = listed.iter().map(|e| ((e.file.clone(), e.choice.clone()), e.count)).collect();
    let mut present: BTreeMap<Key, usize> = BTreeMap::new();
    for h in &hits {
        let key = (h.file.clone(), h.choice.clone());
        *present.entry(key.clone()).or_default() += 1;
        match admitted.get_mut(&key) {
            Some(left) if *left > 0 => *left -= 1,
            _ => out.push(diagnostic(&h.file, h.line, h.column, h.message.clone(), &h.help)),
        }
    }
    out.extend(listed.iter().filter(|e| present.get(&(e.file.clone(), e.choice.clone())).copied().unwrap_or(0) < e.count).map(|e| {
        diagnostic(ALLOWLIST, e.line, 1, format!("`{}` in {} is fixed or gone (or fewer than listed), but still listed as debt", e.choice, e.file),
            "remove or lower this entry in the same change that fixed it; the allowlist only shrinks")
    }));
    out
}

/// Literal `label` attributes of `<UI.Soon>` / `<window.UI.Soon>` elements in the Studio's JSX.
fn soon_labels(sources: &[(String, String)]) -> BTreeSet<String> {
    let mut labels = BTreeSet::new();
    for (file, source) in sources.iter().filter(|(f, _)| f.starts_with(STUDIO) && f.ends_with(".jsx")) {
        let Some(tree) = parse(file, source) else { continue };
        walk(tree.root_node(), &mut |node| {
            if !matches!(node.kind(), "jsx_opening_element" | "jsx_self_closing_element") {
                return;
            }
            let name = node.child_by_field_name("name").map(|n| text(n, source)).unwrap_or("");
            if name != "UI.Soon" && name != "window.UI.Soon" {
                return;
            }
            for attribute in children(node).into_iter().filter(|a| a.kind() == "jsx_attribute") {
                let parts = children(attribute);
                if parts.first().map(|n| text(*n, source)) != Some("label") {
                    continue;
                }
                let literal = parts.get(1).copied().and_then(|v| match v.kind() {
                    "string" => scalar(v, source),
                    "jsx_expression" => children(v).into_iter().next().filter(|e| e.kind() == "string").and_then(|e| scalar(e, source)),
                    _ => None,
                });
                labels.extend(literal.filter(|l| !l.trim().is_empty()));
            }
        });
    }
    labels
}

/// The allowlist may only shrink: an entry new to (or counting more than) the committed `baseline` is
/// admitted only when its `open_item` names a "Coming soon" part the founder can see (a literal UI.Soon label
/// in the Studio). No committed list (the change that introduces it) admits the list as it stands.
pub fn growth(sources: &[(String, String)], baseline: Option<&str>) -> Vec<Diagnostic> {
    let (Some(baseline), Some((_, current))) = (baseline, sources.iter().find(|(f, _)| f == ALLOWLIST)) else { return vec![] };
    // An unreadable committed list admits nothing by itself: every entry of its replacement is new debt.
    let before = entries(baseline).unwrap_or_default();
    let Ok(after) = entries(current) else { return vec![] };
    let before: BTreeMap<Key, usize> = before.into_iter().map(|e| ((e.file, e.choice), e.count)).collect();
    let labels = soon_labels(sources);
    after
        .into_iter()
        .filter(|e| before.get(&(e.file.clone(), e.choice.clone())).is_none_or(|n| e.count > *n) && !labels.contains(&e.open_item))
        .map(|e| {
            diagnostic(ALLOWLIST, e.line, 1,
                format!("new listed debt `{}` in {} has no open item the founder can see", e.choice, e.file),
                "fix it instead (Settings row + node param), or show it in the Studio as <UI.Soon label=\"...\"> and put that label in open_item")
        })
        .collect()
}
