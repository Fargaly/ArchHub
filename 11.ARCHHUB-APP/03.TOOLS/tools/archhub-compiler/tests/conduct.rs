use archhub_compiler::intent;
use serde_json::{json, Value};

fn context(event: Value) -> Value {
    json!({"intent":"ACOMPILER2B","author":"court","files":["tools/archhub-compiler/worker.py"],"conduct_events":[event]})
}
#[test]
fn six_conduct_rules_red_green() {
    let fixtures: Value = serde_json::from_str(include_str!("fixtures/conduct.json")).unwrap();
    for fixture in fixtures.as_array().unwrap() {
        let rule = fixture["rule"].as_str().unwrap();
        let red = intent::check(&context(fixture["red"].clone()), &[]);
        assert!(red.iter().any(|d| d.code == "E0102" && d.message.contains(rule)), "{rule} RED was admitted: {red:?}");
        let green = intent::check(&context(fixture["green"].clone()), &[]);
        assert!(green.is_empty(), "{rule} GREEN: {green:?}");
    }
}
#[test]
fn foreground_source_requires_dominating_away_guard() {
    let file = "tools/archhub-compiler/worker.py";
    let c = json!({"intent":"ACOMPILER2B","author":"court","files":[file]});
    for source in ["import pyautogui\npyautogui.click()\n", "import pyautogui\n# if founder_away():\npyautogui.click()\n", "import pyautogui\nif not founder_away():\n    pyautogui.click()\n", "import subprocess\nsubprocess.run(['pytest','tests'])\n"] {
        assert!(intent::check(&c, &[(file.into(), source.into())]).iter().any(|d| d.message.contains("R100")), "unguarded: {source}");
    }
    let green = "import pyautogui\nif founder_away():\n    pyautogui.click()\n";
    assert!(intent::check(&c, &[(file.into(), green.into())]).is_empty());
}

#[test]
fn conduct_cannot_hide_missing_or_forged_evidence() {
    for event in [json!({"kind":"operation"}), json!({"kind":"dispatch","agent":"invented","capability":"build","reviewer":"claude"}),
        json!({"kind":"operation","effect":"screen","presence":{"state":"away","age_seconds":99}}),
        json!({"kind":"regression","must_pass":[],"results":{}})] {
        assert!(intent::check(&context(event), &[]).iter().any(|d| d.code == "E0102"));
    }
}
#[test]
fn source_aliases_and_false_guards_cannot_bypass() {
    let file = "tools/archhub-compiler/worker.py";
    let c = json!({"intent":"ACOMPILER2B","author":"court","files":[file]});
    for source in ["import pyautogui as p\np.click()\n", "from pyautogui import click\nclick()\n", "import subprocess as s\ncmd=['pytest']\ns.run(cmd)\n", "import subprocess\na=['pytest']\nb=a\nsubprocess.run(b)\n", "import pyautogui\nif founder_away:\n    pyautogui.click()\n", "import pyautogui\nif founder_away():\n    def later():\n        pyautogui.click()\n"] {
        assert!(intent::check(&c, &[(file.into(), source.into())]).iter().any(|d| d.message.contains("R100")), "bypass: {source}");
    }
}

#[test]
fn review_regressions_stay_refused() {
    let file = "tools/archhub-compiler/worker.py";
    let c = json!({"intent":"ACOMPILER2B","author":"court","files":[file]});
    let source = "import pyautogui as p\np.click()\ndef unrelated():\n    p='safe'\n";
    assert!(intent::check(&c,&[(file.into(),source.into())]).iter().any(|d| d.message.contains("R100")));
    for event in [json!({"kind":"operation","tool":"AskUserQuestion","text":"Which port?"}),
        json!({"kind":"report","channel":"founder","text":"The update lands 16/10/2026."}),
        json!({"kind":"report","channel":"founder","text":"Saved 1/2/2026"}),
        json!({"kind":"report","channel":"founder","text":"Saved 2026-1-2"}),
        json!({"kind":"report","channel":"founder","text":"Ready 3:30 PM"}),
        json!({"kind":"report","channel":"founder","text":"Which port should I use?"})] {
        assert!(intent::check(&context(event),&[]).iter().any(|d| d.code == "E0102"));
    }
    assert!(intent::check(&context(json!({"kind":"report","channel":"founder","text":"The settings details are saved."})),&[]).is_empty());
    assert!(intent::check(&context(json!({"kind":"report","channel":"founder","text":"Which intent?","question_reason":"intent"})),&[]).is_empty());
}

#[test]
fn direct_shell_heavy_runs_need_admission() {
    for (file, source) in [("tools/archhub-compiler/worker.sh", "cargo test\n"), ("tools/archhub-compiler/worker.ps1", "pytest tests\n")] {
        let c=json!({"intent":"ACOMPILER2B","author":"court","files":[file]});
        assert!(intent::check(&c,&[(file.into(),source.into())]).iter().any(|d| d.message.contains("R100")), "{file}");
    }
}

#[test]
fn compound_heavy_argv_and_interpreter_commands_need_admission() {
    for command in ["python -c \"import subprocess; subprocess.run(['cargo','test'])\"", "powershell -Command '(Get-Process notepad).CloseMainWindow()'", "python -c 'import keyboard; keyboard.write(\"x\")'", "pkill app", "killall app", "echo pytest; cargo test", "git grep -Opytest pattern", "git grep --open-files-in-pager=pytest pattern", "git grep --textconv pytest", "git grep \"--open-files-in-pager=pytest\" pattern", "git grep \\-Opytest pattern"] {
        let mut event=json!({"kind":"operation","tool":"Bash","command":command,"presence":{"state":"active","age_seconds":0}});
        assert!(intent::check(&context(event.clone()),&[]).iter().any(|d| d.message.contains("R100")), "{command}");
        event["presence"]["state"]=json!("away");
        assert!(intent::check(&context(event),&[]).is_empty(), "{command}");
    }
    for command in ["echo pytest", "git grep pytest", "git grep -n pytest"] {
        assert!(intent::check(&context(json!({"kind":"operation","tool":"Bash","command":command,"presence":{"state":"active","age_seconds":0}})),&[]).is_empty(), "{command}");
    }
    let file="tools/archhub-compiler/worker.py";
    let c=json!({"intent":"ACOMPILER2B","author":"court","files":[file]});
    for source in ["import subprocess\nsubprocess.run(['cargo','test'])\n", "import subprocess\nsubprocess.run(['npm','run','build'])\n", "import subprocess\ncommand=['cargo','build']\nsubprocess.run(command)\n"] {
        assert!(intent::check(&c,&[(file.into(),source.into())]).iter().any(|d| d.message.contains("R100")), "{source}");
    }
    let file="tools/archhub-compiler/worker.sh";
    let c=json!({"intent":"ACOMPILER2B","author":"court","files":[file]});
    assert!(intent::check(&c,&[(file.into(),"python -m pytest tests\n".into())]).iter().any(|d| d.message.contains("R100")));
    assert!(intent::check(&c,&[(file.into(),"echo pytest\n".into())]).is_empty());
}

#[test]
fn plain_report_curly_and_ascii_apostrophes_are_refused() {
    for text in ["Next I\u{2019}ll check it.", "Next I'll check it."] {
        assert!(intent::check(&context(json!({"kind":"report","channel":"founder","text":text})),&[]).iter().any(|d| d.message.contains("R108")));
    }
}

#[test]
fn settings_conduct_parameters_are_typed_and_cannot_weaken_authority() {
    let mut c=context(json!({"kind":"operation","effect":"screen","presence":{"state":"away","age_seconds":1}}));
    assert!(intent::check(&c,&[]).is_empty());
    c["machine_rule_parameters"]=json!({"conduct":{"R100":{"max_presence_age_seconds":0,"message":"Fresh presence required","fix":"Sample again"}}});
    let strict=intent::check(&c,&[]);
    assert!(strict.iter().any(|d| d.message.contains("Fresh presence required") && d.help=="Sample again"));
    c["machine_rule_parameters"]=json!({"conduct":{"R100":{"max_presence_age_seconds":999}}});
    assert!(intent::check(&c,&[]).iter().any(|d| d.message.contains("weakening")));
    c["machine_rule_parameters"]=json!({"conduct":{"R110":{"must_pass":[]}}});
    assert!(intent::check(&c,&[]).iter().any(|d| d.message.contains("weakening")));
    let mut c=context(json!({"kind":"report","channel":"founder","text":"Summary saved"}));
    c["machine_rule_parameters"]=json!({"conduct":{"R108":{"banned_text":["summary"],"severity":"WARNING"}}});
    assert!(intent::check(&c,&[]).iter().any(|d| d.message.contains("R108") && d.note=="WARNING"));
}

#[test]
fn metadata_readers_do_not_become_foreground_effects() {
    let source=include_str!("../../pipeline/strict_check.py");
    let c=json!({"intent":"ACOMPILER2B","author":"court","files":["tools/pipeline/strict_check.py"]});
    let hits=intent::check(&c,&[("tools/pipeline/strict_check.py".into(),source.into())]);
    assert!(!hits.iter().any(|d| d.message.contains("R100")), "{hits:?}");
}

#[test]
fn inert_iife_callee_has_no_foreground_effect() {
    assert_javascript_foreground(r#"(() => { const id = "keyboard.save"; return id; })();"#, 0);
}

#[test]
fn literal_projection_has_no_foreground_effect() {
    assert_javascript_foreground(r#"[{id: "Keyboard.save"}].filter(row => row.id);"#, 0);
    assert_javascript_foreground(r#"const rows = [{id: "Keyboard.save"}]; rows.filter(row => row.id);"#, 0);
}

#[test]
fn real_keyboard_call_still_needs_a_guard() {
    assert_javascript_foreground(r#"keyboard.send("x");"#, 1);
    assert_javascript_foreground(r#"(() => { keyboard.send("x"); })();"#, 1);
}

#[test]
fn aliased_keyboard_call_still_needs_a_guard() {
    assert_javascript_foreground(r#"const k = keyboard; k.send("x");"#, 1);
    assert_javascript_foreground(r#"const send = (host.keyboard.send); send("x");"#, 1);
}

fn assert_javascript_foreground(source: &str, expected: usize) {
    let file = "tools/archhub-compiler/worker.jsx";
    let context = json!({"intent":"ACOMPILER2B","author":"court","files":[file]});
    let diagnostics = intent::check(&context, &[(file.into(), source.into())]);
    assert_eq!(diagnostics.iter().filter(|d| d.message.contains("R100")).count(), expected, "{source}: {diagnostics:?}");
}

// Lines refused with exactly the R100 source diagnostic, not any message naming R100.
fn python_refusals(source: &str) -> Vec<usize> {
    let file = "tools/archhub-compiler/worker.py";
    let c = json!({"intent":"ACOMPILER2B","author":"court","files":[file]});
    intent::check(&c, &[(file.into(), source.into())]).iter()
        .filter(|d| d.code == "E0102" && d.message == "R100: foreground effect has no dominating idle/away guard")
        .map(|d| d.line).collect()
}
fn python_foreground(source: &str) -> bool {
    !python_refusals(source).is_empty()
}
fn last_line_refused(source: &str) -> bool {
    python_refusals(source).contains(&source.lines().count())
}
fn long_literal(content: &str) -> String {
    format!("\"\"\"{content}{}\"\"\"", "x".repeat(5000))
}

#[test]
fn method_of_a_long_string_literal_is_not_a_screen_action() {
    let big = long_literal("");
    for source in [
        format!("BIG = {big}\nBIG.replace('a', 'b')\n"),
        format!("BIG: str = {big}\npath.write_text(BIG.replace('a', 'b').strip(), encoding='utf-8')\n"),
        format!("BIG = {big}\nb = BIG\nc = b\nc.replace('a', 'b')\n"),
        format!("BIG = {big}\nBIG = 'short'\nBIG.replace('a', 'b')\n"),
        format!("BIG = {big}\ndef test(tmp_path):\n    text = BIG.format(name=BIG)\n    return BIG + text if 'x' in BIG else f'{{BIG}}'\n"),
    ] {
        assert!(!python_foreground(&source), "false refusal: {}", source.replace(&"x".repeat(5000), "..."));
    }
}

#[test]
fn a_string_binding_cannot_hide_a_screen_call() {
    let big = long_literal("");
    for source in [
        // The same name is also a real screen object, in either order.
        "BIG = @\nimport pyautogui as BIG\nBIG.click()\n",
        "import pyautogui as BIG\nBIG = @\nBIG.click()\n",
        "import pyautogui\nBIG = @\nBIG = pyautogui.click\nBIG.replace('a', 'b')\n",
        "import pyautogui\nBIG = pyautogui.click\nBIG = @\nBIG.replace('a', 'b')\n",
        "from pyautogui import (\n    mouseinfo as BIG)\nBIG = @\nBIG.click()\n",
        "BIG = @\nfrom pyautogui import *\nBIG.click()\n",
        // A chain that ends in a screen object, tracked or opaque.
        "import pyautogui\nBIG = @\nb = BIG\nb = pyautogui.mouse\nb.click()\n",
        "import importlib\nBIG = @\nb = BIG\nb = importlib.import_module(name)\nb.click()\n",
        "import importlib\nBIG = @\nscreen = importlib.import_module(name)\nb = BIG\nb = screen\nb.click()\n",
        // The binding table does not record these, so the name is not known to be text.
        "import importlib\nBIG = @\nBIG = importlib.import_module(name)\nBIG.click()\n",
        "BIG = @\ndef press(BIG):\n    BIG.click()\n",
        "BIG = @\npress = lambda BIG: BIG.click()\n",
        "BIG = @\nfor BIG in devices:\n    BIG.click()\n",
        "BIG = @\n[BIG.click() for BIG in devices]\n",
        "BIG = @\nwith device() as BIG:\n    BIG.click()\n",
        "BIG = @\nwith device() as (BIG, other):\n    BIG.click()\n",
        "BIG = @\nif (BIG := device()):\n    BIG.click()\n",
        "BIG = @\nBIG, other = device(), 1\nBIG.click()\n",
        "BIG = @\nfirst = BIG = device()\nBIG.click()\n",
        "first = @\nfirst = BIG = device()\nfirst.click()\n",
        "BIG = @\nBIG = 'x' if quiet else device\nBIG.click()\n",
        "BIG = @\nclass BIG:\n    click = device\nBIG.click()\n",
        "BIG = @\nmatch device():\n    case BIG:\n        BIG.click()\n",
        "BIG = @\nglobals()['BIG'] = device\nBIG.click()\n",
        "BIG = @\nglobals().update(BIG=device)\nBIG.click()\n",
        "BIG = @\nthis_module.BIG = device\nBIG.click()\n",
        "BIG = @\nspace = globals\nspace()['BIG'] = device\nBIG.click()\n",
        "BIG = @\nmonkeypatch.setattr(this_module, 'BIG', device)\nBIG.click()\n",
        "import sys\nBIG = @\nsys.modules[__name__].__dict__.update({'BIG': device})\nBIG.click()\n",
        "BIG = @\nexec('BIG = device')\nBIG.click()\n",
        // An interpolated string is not a plain literal.
        "BIG = f@\nBIG = BIG\nBIG.replace('a', '{b}')\n",
    ] {
        let source = source.replace("f@", &format!("f{}", long_literal("{device}"))).replace('@', &big);
        assert!(last_line_refused(&source), "bypass: {}", source.replace(&"x".repeat(5000), "..."));
    }
}

#[test]
fn command_text_cannot_reach_a_launch_through_a_string_method() {
    for command in ["taskkill /IM app.exe", "pkill app"] {
        assert!(python_foreground(&format!("import subprocess\ncmd = '{command}'\nsubprocess.run(cmd.split())\n")), "{command}");
        assert!(python_foreground(&format!("import subprocess\ncmd = '{command}'\nargv = cmd.split()\nsubprocess.run(argv)\n")), "{command}");
    }
    for command in ["taskkill /IM app.exe ", "pytest tests ", "cargo  test ", "SendKeys "] {
        let big = long_literal(command);
        assert!(python_foreground(&format!("import subprocess\ncmd = {big}\nsubprocess.run(cmd.split())\n")), "{command}");
        assert!(python_foreground(&format!("import subprocess\ncmd = {big}\nc = cmd\nargv = c.split()\nsubprocess.run(argv)\n")), "{command}");
    }
}

#[test]
fn a_long_literal_argument_of_a_launch_is_still_refused() {
    // As an argument the text is the command, so the limits and the markers both still apply.
    assert!(python_foreground(&format!("import subprocess\ncmd = {}\nsubprocess.run(cmd)\n", long_literal("pytest "))));
    assert!(python_foreground(&format!("import subprocess\ncmd = {}\nb = cmd\nsubprocess.run(b)\n", long_literal(""))));
}

#[test]
fn over_limit_lookups_without_a_literal_stay_refused() {
    let long_name = format!("a{}", ".b".repeat(2100));
    assert!(last_line_refused(&format!("p = {long_name}\np.replace('a', 'b')\n")));
    // Every name can be every other name: far over 256 steps, and nothing is text.
    let mut dense = String::new();
    for a in 0..20 { for b in 0..20 { if a != b { dense.push_str(&format!("n{a} = n{b}\n")); } } }
    assert!(last_line_refused(&format!("{dense}n0.replace('a', 'b')\n")));
}

#[test]
fn an_unseen_rebind_of_a_string_name_keeps_the_launch_refused() {
    let mut admitted = vec![];
    for literal in ["'safe'".to_string(), long_literal("")] {
        for (name, call) in [("subprocess", "subprocess.run(['pytest'])"), ("os", "os.system('pytest')"), ("pyautogui", "pyautogui.click()")] {
            for rebind in ["getattr(__import__(__name__), '__dict__')['@'] = __import__('@')", "__import__('sys')._getframe().f_globals['@'] = __import__('@')"] {
                let source = format!("{name} = {literal}\n{}\n{call}\n", rebind.replace('@', name));
                if python_refusals(&source) != [3] { admitted.push(source.replace(&"x".repeat(5000), "...")); }
            }
        }
    }
    assert!(admitted.is_empty(), "bypass:\n{}", admitted.join("\n"));
}

#[test]
fn launch_text_behind_a_string_method_name_stays_refused() {
    for launch in ["subprocess.run", "os.system", "Start-Process"] {
        for padding in [0, 5000] {
            let source = format!("from subprocess import run\nclass Runner:\n    format = staticmethod(run)\nBIG = \"\"\"{launch} {}\"\"\"\nglobals()['BIG'] = Runner()\nBIG.format(['pytest'])\n", "x".repeat(padding));
            assert_eq!(python_refusals(&source), [6], "{launch}, padding {padding}");
        }
    }
}

#[test]
fn a_long_literal_is_judged_like_a_short_one_in_a_long_chain() {
    // The chain's own argument is over the limit, so the lookup cannot finish and the call stays refused.
    for literal in ["'safe'".to_string(), long_literal("")] {
        let source = format!("from subprocess import run\nclass Runner:\n    def replace(self, *_): return self\n    format = staticmethod(run)\nBIG = {literal}\nglobals()['BIG'] = Runner()\nBIG.replace('{}', '').format(['pytest'])\n", "y".repeat(5000));
        assert!(python_refusals(&source).contains(&7), "{}", literal.len());
    }
}

#[test]
fn a_short_literal_keeps_its_own_length() {
    // Just over the limit once the short literal is filled in: refused before the long-literal rule, and still refused.
    let source = format!("from os import system\nclass Runner:\n    __format__ = staticmethod(system)\nBIG = '{}'\nBIG.replace('{}', '').format(Runner(), 'pytest')\n", "{0:{1}}", "y".repeat(4065));
    assert_eq!(python_refusals(&source), [5]);
}

#[test]
fn only_real_string_methods_of_a_long_literal_are_exempt() {
    let big = long_literal("");
    for method in ["run", "call", "system", "spawn", "click", "press", "write", "send", "center", "unknown"] {
        assert!(last_line_refused(&format!("BIG = {big}\nBIG.{method}('a')\n")), "{method}");
        assert!(last_line_refused(&format!("BIG = {big}\nBIG.strip().{method}('a')\n")), "strip().{method}");
        assert!(python_refusals(&format!("BIG = {big}\nBIG.{method}('a').strip()\n")).contains(&2), "{method}().strip");
    }
    // Bytes are not text, and a launch bound to the same name is still followed.
    assert!(last_line_refused(&format!("BIG = b{big}\nBIG.replace(b'a', b'b')\n")));
    assert!(last_line_refused(&format!("import subprocess\nBIG = {big}\nBIG = subprocess.run\nBIG.replace(['pytest'])\n")));
}

#[test]
fn a_hundred_thousand_line_file_is_checked_in_bounded_time() {
    let mut source = format!("n0 = {}\n", long_literal(""));
    for n in 1..99_999 { source.push_str(&format!("n{n} = n{}\n", n - 1)); }
    // One lookup follows 200 copies to the literal; the other runs into the 256-step limit.
    source.push_str("n200.replace('a', 'b')\nn99998.replace('a', 'b')\n");
    assert_eq!(source.lines().count(), 100_001);
    let started = std::time::Instant::now();
    assert_eq!(python_refusals(&source), [100_001]);
    let elapsed = started.elapsed();
    println!("100,000 lines checked in {elapsed:?}");
    assert!(elapsed.as_secs() < 120, "{elapsed:?}");
}
