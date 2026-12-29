//! The agents' pre-tool hook entry, a native exe with no Python and no crates (std only). With `--after <vendor>` it is
//! also Claude's PostToolUse / Gemini's AfterTool entry: no Python starts unless that session has a pending card.
//!
//! An agent may run a call whose hook crashed, timed out or printed something unusable
//! (developers.openai.com/codex/hooks). This launcher is the outer boundary: it runs the installed
//! `nodelang/hook_decision.py --vendor <vendor>` with the installed `.venv` interpreter (both found from this exe's
//! place, `<app>/runtime/hooks/`), within two thirds of the hook timeout the agent was registered with
//! (`--within <seconds>`, written by workshop_config). The whole process tree runs in a Windows Job Object that dies
//! with this exe, and one deadline covers the child's exit AND the end of its answer pipe. Only a strict, recognised
//! answer in the vendor's own format passes, re-written canonically: `{}`, a note, or a deny/ask. Anything else (bad
//! arguments, a missing interpreter, a panic included) is a deny naming the cause and the one-step fix, and the
//! failure is written to `<state>/hooks/codex-hook-health.json` so Home shows it; the next good answer of the same
//! vendor clears it. The record's shape is owned by nodelang/hook_health.py.
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicU8, Ordering};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

const REPAIR: &str = "This rests on your hook rule: a call the safety check has not judged does not run. \
Try the same call again.";
const CREATE_NO_WINDOW: u32 = 0x0800_0000;
const CAP: usize = 4 * 1024 * 1024;
const MAX_WITHIN: f64 = 3600.0;

#[derive(Clone, Copy, Debug, PartialEq)]
enum Vendor {
    Codex,
    Claude,
    Gemini,
}

impl Vendor {
    fn parse(word: &str) -> Option<Vendor> {
        match word {
            "codex" => Some(Vendor::Codex),
            "claude" | "claude-code" => Some(Vendor::Claude),
            "gemini" | "gemini-cli" => Some(Vendor::Gemini),
            _ => None,
        }
    }
    /// The name hook_decision.py and the pending-ask markers use.
    fn name(self) -> &'static str {
        match self {
            Vendor::Codex => "codex",
            Vendor::Claude => "claude-code",
            Vendor::Gemini => "gemini-cli",
        }
    }
}

#[derive(Debug, PartialEq)]
enum Json {
    Null,
    Bool(bool),
    Number,
    Text(String),
    List(Vec<Json>),
    Object(Vec<(String, Json)>),
}

struct Parser<'a> {
    bytes: &'a [u8],
    at: usize,
}

impl Parser<'_> {
    fn space(&mut self) {
        while self.at < self.bytes.len() && matches!(self.bytes[self.at], b' ' | b'\n' | b'\r' | b'\t') {
            self.at += 1;
        }
    }
    fn eat(&mut self, byte: u8) -> Result<(), String> {
        self.space();
        if self.bytes.get(self.at) == Some(&byte) {
            self.at += 1;
            Ok(())
        } else {
            Err(format!("expected '{}' at byte {}", byte as char, self.at))
        }
    }
    fn word(&mut self, word: &str, value: Json) -> Result<Json, String> {
        if self.bytes[self.at..].starts_with(word.as_bytes()) {
            self.at += word.len();
            Ok(value)
        } else {
            Err(format!("unknown value at byte {}", self.at))
        }
    }
    fn digits(&mut self) -> usize {
        let start = self.at;
        while self.bytes.get(self.at).is_some_and(u8::is_ascii_digit) {
            self.at += 1;
        }
        self.at - start
    }
    /// RFC 8259: -? (0 | [1-9][0-9]*) (. [0-9]+)? ([eE] [+-]? [0-9]+)?
    fn number(&mut self) -> Result<Json, String> {
        let bad = |at| Err(format!("bad number at byte {at}"));
        if self.bytes.get(self.at) == Some(&b'-') {
            self.at += 1;
        }
        match self.bytes.get(self.at) {
            Some(b'0') => self.at += 1,
            Some(b'1'..=b'9') => {
                self.digits();
            }
            _ => return bad(self.at),
        }
        if self.bytes.get(self.at) == Some(&b'.') {
            self.at += 1;
            if self.digits() == 0 {
                return bad(self.at);
            }
        }
        if matches!(self.bytes.get(self.at), Some(b'e' | b'E')) {
            self.at += 1;
            if matches!(self.bytes.get(self.at), Some(b'+' | b'-')) {
                self.at += 1;
            }
            if self.digits() == 0 {
                return bad(self.at);
            }
        }
        Ok(Json::Number)
    }
    fn value(&mut self, depth: usize) -> Result<Json, String> {
        if depth > 32 {
            return Err("answer nested too deep".into());
        }
        self.space();
        match self.bytes.get(self.at) {
            Some(b'{') => {
                self.at += 1;
                let mut pairs: Vec<(String, Json)> = Vec::new();
                self.space();
                if self.bytes.get(self.at) == Some(&b'}') {
                    self.at += 1;
                    return Ok(Json::Object(pairs));
                }
                loop {
                    self.space();
                    let key = self.text()?;
                    if pairs.iter().any(|(seen, _)| *seen == key) {
                        return Err(format!("duplicate key {key:?}"));
                    }
                    self.eat(b':')?;
                    pairs.push((key, self.value(depth + 1)?));
                    self.space();
                    match self.bytes.get(self.at) {
                        Some(b',') => self.at += 1,
                        Some(b'}') => {
                            self.at += 1;
                            return Ok(Json::Object(pairs));
                        }
                        _ => return Err(format!("bad object at byte {}", self.at)),
                    }
                }
            }
            Some(b'[') => {
                self.at += 1;
                let mut items = Vec::new();
                self.space();
                if self.bytes.get(self.at) == Some(&b']') {
                    self.at += 1;
                    return Ok(Json::List(items));
                }
                loop {
                    items.push(self.value(depth + 1)?);
                    self.space();
                    match self.bytes.get(self.at) {
                        Some(b',') => self.at += 1,
                        Some(b']') => {
                            self.at += 1;
                            return Ok(Json::List(items));
                        }
                        _ => return Err(format!("bad list at byte {}", self.at)),
                    }
                }
            }
            Some(b'"') => Ok(Json::Text(self.text()?)),
            Some(b't') => self.word("true", Json::Bool(true)),
            Some(b'f') => self.word("false", Json::Bool(false)),
            Some(b'n') => self.word("null", Json::Null),
            Some(b'-' | b'0'..=b'9') => self.number(),
            _ => Err(format!("unexpected byte at {}", self.at)),
        }
    }
    fn hex4(&mut self) -> Result<u32, String> {
        let hex = self.bytes.get(self.at..self.at + 4).ok_or("short unicode escape")?;
        if !hex.iter().all(u8::is_ascii_hexdigit) {
            return Err("bad unicode escape".into());
        }
        self.at += 4;
        Ok(hex.iter().fold(0, |code, digit| code * 16 + (*digit as char).to_digit(16).unwrap_or(0)))
    }
    fn text(&mut self) -> Result<String, String> {
        if self.bytes.get(self.at) != Some(&b'"') {
            return Err(format!("expected a string at byte {}", self.at));
        }
        self.at += 1;
        let mut out = String::new();
        loop {
            let byte = *self.bytes.get(self.at).ok_or("unterminated string")?;
            self.at += 1;
            match byte {
                b'"' => return Ok(out),
                b'\\' => {
                    let escaped = *self.bytes.get(self.at).ok_or("unterminated escape")?;
                    self.at += 1;
                    out.push(match escaped {
                        b'"' => '"',
                        b'\\' => '\\',
                        b'/' => '/',
                        b'b' => '\u{8}',
                        b'f' => '\u{c}',
                        b'n' => '\n',
                        b'r' => '\r',
                        b't' => '\t',
                        b'u' => {
                            let high = self.hex4()?;
                            let code = if (0xd800..0xdc00).contains(&high) {
                                if self.bytes.get(self.at..self.at + 2) != Some(b"\\u") {
                                    return Err("lone surrogate".into());
                                }
                                self.at += 2;
                                let low = self.hex4()?;
                                if !(0xdc00..0xe000).contains(&low) {
                                    return Err("lone surrogate".into());
                                }
                                0x10000 + ((high - 0xd800) << 10) + (low - 0xdc00)
                            } else {
                                high
                            };
                            char::from_u32(code).ok_or("lone surrogate")?
                        }
                        _ => return Err("bad escape".into()),
                    });
                }
                0..=0x1f => return Err("control byte in string".into()),
                0..=0x7f => out.push(byte as char),
                _ => {
                    // parse() checked the whole answer is UTF-8, so the lead byte gives the width
                    let start = self.at - 1;
                    let width = match byte { 0xc0..=0xdf => 2, 0xe0..=0xef => 3, _ => 4 };
                    let piece = self.bytes.get(start..start + width).ok_or("cut UTF-8")?;
                    out.push_str(std::str::from_utf8(piece).map_err(|_| "bad UTF-8")?);
                    self.at = start + width;
                }
            }
        }
    }
}

fn parse(bytes: &[u8]) -> Result<Json, String> {
    std::str::from_utf8(bytes).map_err(|_| "the answer is not UTF-8")?;
    let mut parser = Parser { bytes, at: 0 };
    let value = parser.value(0)?;
    parser.space();
    if parser.at != bytes.len() {
        return Err("text after the answer".into());
    }
    Ok(value)
}

/// The values of exactly these fields, in this order; None when a field is missing or any other is present.
fn exactly<'a>(answer: &'a Json, names: &[&str]) -> Option<Vec<&'a Json>> {
    let Json::Object(pairs) = answer else { return None };
    if pairs.len() != names.len() {
        return None;
    }
    names.iter().map(|name| pairs.iter().find(|(key, _)| key == name).map(|(_, value)| value)).collect()
}

fn text(value: &Json) -> Option<&str> {
    match value {
        Json::Text(text) => Some(text),
        _ => None,
    }
}

/// The vendor's recognised answers, re-written canonically: Some((true, text)) a deny or ask, Some((false, text)) an
/// allow ({} or a note), None anything else.
fn canonical(vendor: Vendor, answer: &Json) -> Option<(bool, String)> {
    if exactly(answer, &[]).is_some() {
        return Some((false, "{}".into()));
    }
    if vendor == Vendor::Gemini {
        // geminicli.com/docs/hooks/reference: decision "allow" | "deny" (alias "block"); Gemini has no "ask", so
        // ArchHub's ask (a held card) goes out as a deny naming the card, as Codex's does.
        if let Some(found) = exactly(answer, &["decision"]) {
            return (text(found[0])? == "allow").then(|| (false, "{\"decision\": \"allow\"}".into()));
        }
        if let Some(found) = exactly(answer, &["decision", "reason"]) {
            let blocks = matches!(text(found[0])?, "deny" | "block" | "ask");
            let decision = if blocks { "deny" } else { text(found[0]).filter(|d| *d == "allow")? };
            return Some((blocks, format!("{{\"decision\": {}, \"reason\": {}}}", quote(decision), quote(text(found[1])?))));
        }
        let found = exactly(answer, &["systemMessage"])?;
        return Some((false, format!("{{\"systemMessage\": {}}}", quote(text(found[0])?))));
    }
    let out = exactly(answer, &["hookSpecificOutput"])?[0];
    if vendor == Vendor::Claude {
        // code.claude.com/docs/en/hooks: an allow may come without a reason
        if let Some(found) = exactly(out, &["hookEventName", "permissionDecision"]) {
            return (text(found[0])? == "PreToolUse" && text(found[1])? == "allow").then(|| {
                (false, "{\"hookSpecificOutput\": {\"hookEventName\": \"PreToolUse\", \"permissionDecision\": \"allow\"}}".into())
            });
        }
    }
    if let Some(found) = exactly(out, &["hookEventName", "permissionDecision", "permissionDecisionReason"]) {
        let decision = text(found[1])?;
        let blocks = decision == "deny" || (decision == "ask" && vendor == Vendor::Claude);
        if !blocks && !(decision == "allow" && vendor == Vendor::Claude) {
            return None;
        }
        let reason = text(found[2])?;
        return (text(found[0])? == "PreToolUse").then(|| (blocks, hook_output(decision, reason)));
    }
    let found = exactly(out, &["hookEventName", "additionalContext"])?;
    let note = text(found[1])?;
    (text(found[0])? == "PreToolUse").then(|| {
        (false, format!("{{\"hookSpecificOutput\": {{\"hookEventName\": \"PreToolUse\", \"additionalContext\": {}}}}}", quote(note)))
    })
}

fn hook_output(decision: &str, reason: &str) -> String {
    format!("{{\"hookSpecificOutput\": {{\"hookEventName\": \"PreToolUse\", \"permissionDecision\": {}, \"permissionDecisionReason\": {}}}}}",
            quote(decision), quote(reason))
}

fn quote(text: &str) -> String {
    let mut out = String::from("\"");
    for c in text.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            c if (c as u32) < 0x20 || (c as u32) > 0x7e => {
                for unit in c.encode_utf16(&mut [0; 2]) {
                    out.push_str(&format!("\\u{unit:04x}"));
                }
            }
            c => out.push(c),
        }
    }
    out.push('"');
    out
}

fn deny(vendor: Vendor, cause: &str) -> String {
    let reason = format!("ArchHub safety check failed: {cause}; the call was stopped. {REPAIR}");
    match vendor {
        Vendor::Gemini => format!("{{\"decision\": \"deny\", \"reason\": {}}}", quote(&reason)),
        _ => hook_output("deny", &reason),
    }
}

fn state_directory() -> PathBuf {
    // The same order as nodelang.user_paths.state_directory.
    if let Some(dir) = std::env::var_os("ARCHHUB_TEST_STATE_DIR") {
        return PathBuf::from(dir);
    }
    if let Some(dir) = std::env::var_os("ARCHHUB_STATE_DIR").filter(|v| !v.is_empty()) {
        return PathBuf::from(dir);
    }
    let local = std::env::var_os("LOCALAPPDATA").map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from(std::env::var_os("USERPROFILE").unwrap_or_default()).join("AppData").join("Local"));
    local.join("ArchHub")
}

fn record(vendor: Vendor, failing: bool, cause: &str) {
    let path = state_directory().join("hooks").join("codex-hook-health.json");
    if !failing {
        // a good call writes nothing unless a failure of this vendor is on record (a record without one is Codex's)
        let ours = format!("\"vendor\": \"{}\"", vendor.name());
        match std::fs::read_to_string(&path) {
            Ok(text) if text.contains("\"failing\": true")
                && (text.contains(&ours) || (vendor == Vendor::Codex && !text.contains("\"vendor\""))) => {}
            _ => return,
        }
    }
    let at = SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0);
    let body = format!("{{\"failing\": {failing}, \"vendor\": \"{}\", \"cause\": {}, \"at\": {at}, \"fix\": {}, \"seen\": false}}",
                       vendor.name(), quote(cause), quote(REPAIR));
    let temporary = path.with_extension(format!("{}.tmp", std::process::id()));
    let written = path.parent().map_or(Ok(()), std::fs::create_dir_all)
        .and_then(|_| std::fs::write(&temporary, body))
        .and_then(|_| std::fs::rename(&temporary, &path));
    if let Err(error) = written {
        // the deny still stops the call; only Home's notice is missing
        eprintln!("ArchHub: the hook health record was not written ({error}).");
    }
}

/// This exe joins a new Job Object that kills every process in it when its last handle closes. The handle is never
/// closed by hand, so it closes when this exe exits: the hook decision and every process it started die with it, on
/// time or not, and nothing is left holding the answer pipe. Joined before the child starts, so no descendant escapes.
#[cfg(windows)]
fn contain() -> Result<(), String> {
    use std::ffi::c_void;
    #[repr(C)]
    struct Basic {
        per_process_user_time: i64,
        per_job_user_time: i64,
        limit_flags: u32,
        minimum_working_set: usize,
        maximum_working_set: usize,
        active_process_limit: u32,
        affinity: usize,
        priority_class: u32,
        scheduling_class: u32,
    }
    #[repr(C)]
    struct Extended {
        basic: Basic,
        io: [u64; 6],
        process_memory_limit: usize,
        job_memory_limit: usize,
        peak_process_memory_used: usize,
        peak_job_memory_used: usize,
    }
    #[link(name = "kernel32")]
    extern "system" {
        fn CreateJobObjectW(attributes: *mut c_void, name: *const u16) -> *mut c_void;
        fn SetInformationJobObject(job: *mut c_void, class: i32, info: *mut c_void, length: u32) -> i32;
        fn AssignProcessToJobObject(job: *mut c_void, process: *mut c_void) -> i32;
        fn GetCurrentProcess() -> *mut c_void;
    }
    const EXTENDED_INFO_CLASS: i32 = 9; // JOBOBJECTINFOCLASS: the extended record above (Win32 ABI)
    const KILL_ON_JOB_CLOSE: u32 = 0x2000;
    static JOINED: std::sync::OnceLock<Result<(), String>> = std::sync::OnceLock::new();
    JOINED.get_or_init(|| unsafe {
        let job = CreateJobObjectW(std::ptr::null_mut(), std::ptr::null());
        if job.is_null() {
            return Err(format!("the hook decision could not be contained ({})", std::io::Error::last_os_error()));
        }
        let mut limits: Extended = std::mem::zeroed();
        limits.basic.limit_flags = KILL_ON_JOB_CLOSE;
        if SetInformationJobObject(job, EXTENDED_INFO_CLASS,&mut limits as *mut Extended as *mut c_void,
                                   std::mem::size_of::<Extended>() as u32) == 0
            || AssignProcessToJobObject(job, GetCurrentProcess()) == 0 {
            return Err(format!("the hook decision could not be contained ({})", std::io::Error::last_os_error()));
        }
        Ok(())
    }).clone()
}

#[cfg(not(windows))]
fn contain() -> Result<(), String> {
    Ok(())
}

/// Use the app's existing authenticated decision pipe before paying for another Python interpreter.
/// This is transport only: the same Python owner classifies and renders the call, and canonical() below
/// still validates its vendor wire format. An old app that only serves permits keeps the existing fallback.
/// What the running ArchHub said: its answer, nothing (run the full check here), or nothing in time.
enum Warm {
    Answer(String),
    Cold,
    Late(f64),
}

fn broker_answer(vendor: Vendor, payload: &[u8], within: f64) -> Warm {
    match install_root() {
        Ok(root) => broker_answer_at(vendor, payload, within, root, state_directory()),
        Err(_) => Warm::Cold,
    }
}

/// The agent's environment and folder, so ArchHub judges the call as the hook started here would; None when
/// either cannot be said exactly.
fn surroundings() -> Option<(String, String)> {
    let mut pairs = Vec::new();
    for (name, value) in std::env::vars_os() {
        let (name, value) = (name.into_string().ok()?, value.into_string().ok()?);
        if !name.starts_with('=') {
            pairs.push(format!("{}:{}", quote(&name), quote(&value)));
        }
    }
    let cwd = std::env::current_dir().ok()?.into_os_string().into_string().ok()?;
    Some((format!("{{{}}}", pairs.join(",")), quote(&cwd)))
}

/// `within` is what is left of the whole limit: an ArchHub that holds the call is waited for that long, and no
/// second check starts beside it.
fn broker_answer_at(vendor: Vendor, payload: &[u8], within: f64, root: PathBuf, state: PathBuf) -> Warm {
    if !matches!(parse(payload), Ok(Json::Object(_))) {
        return Warm::Cold;
    }
    let (Ok(body), Some((env, cwd))) = (std::str::from_utf8(payload), surroundings()) else { return Warm::Cold };
    let limit = within * 2.0 / 3.0;
    let request = format!("{{\"op\":\"check\",\"vendor\":{},\"within\":{limit:.3},\"cwd\":{cwd},\"env\":{env},\"raw\":{}}}",
                          quote(vendor.name()), quote(body));
    if request.len() > 900_000 || limit <= 0.0 {
        return Warm::Cold;
    }
    let (sender, receiver) = std::sync::mpsc::channel();
    // A synchronous Windows pipe operation is isolated in this bounded worker. The process cannot wait past the
    // limit on a stalled server: the receive deadline ends this attempt and the call is denied.
    let wait = Duration::from_secs_f64(limit);
    let until = Instant::now() + wait;
    std::thread::spawn(move || {
        let mut answer = broker_transport(&root, &state, request.as_bytes(), until);
        // every deciding turn was taken (several hooks at once): ask again while this attempt still waits
        while answer.as_deref().is_some_and(busy) && Instant::now() < until {
            std::thread::sleep(Duration::from_millis(25));
            answer = broker_transport(&root, &state, request.as_bytes(), until);
        }
        let _ = sender.send(answer);
    });
    match receiver.recv_timeout(wait) {
        Ok(Some(answer)) => broker_reply(vendor, &answer).map_or(Warm::Cold, Warm::Answer),
        Ok(None) => Warm::Cold,
        Err(_) => Warm::Late(limit),
    }
}

fn busy(bytes: &[u8]) -> bool {
    matches!(parse(bytes), Ok(Json::Object(pairs)) if pairs.len() == 1 && pairs[0].0 == "_busy")
}

fn broker_reply(vendor: Vendor, bytes: &[u8]) -> Option<String> {
    let Json::Object(pairs) = parse(bytes).ok()? else { return None };
    if pairs.len() > 2 || pairs.first()?.0 != "decision" {
        return None;
    }
    // a full check also says how it ended: an allow counts only from a clean end, a deny at any
    let clean = match pairs.get(1) {
        None => true,
        Some((name, _)) if name == "code" => bytes.ends_with(b"\"code\": 0}"),
        _ => return None,
    };
    let (stops, answer) = canonical(vendor, &pairs[0].1)?;
    (stops || clean).then_some(answer)
}

#[cfg(not(windows))]
fn broker_transport(_root: &Path, _state: &Path, _request: &[u8], _until: Instant) -> Option<Vec<u8>> {
    None
}

#[cfg(windows)]
fn broker_transport(root: &Path, state: &Path, request: &[u8], until: Instant) -> Option<Vec<u8>> {
    use std::os::windows::fs::OpenOptionsExt;
    use std::os::windows::io::AsRawHandle;
    let canonical = native_broker::canonical(state)?;
    let digest = native_broker::sha256(canonical.as_bytes())?;
    let name = format!(r"\\.\pipe\ArchHub-decisions-{}", &digest[..24]);
    let mut pipe = loop {
        // FILE_READ/WRITE_DATA, FILE_READ/WRITE_ATTRIBUTES, SYNCHRONIZE. Generic write also asks for
        // FILE_CREATE_PIPE_INSTANCE, which the existing broker deliberately excludes from its DACL.
        match std::fs::OpenOptions::new().read(true).write(true).access_mode(0x100183).open(&name) {
            Ok(pipe) => break pipe,
            Err(error) if error.raw_os_error() == Some(231) && Instant::now() < until => {
                native_broker::wait_pipe(&name);
            }
            Err(_) => return None,
        }
    };
    if !native_broker::trusted(pipe.as_raw_handle(), root) {
        return None;
    }
    native_broker::message_mode(pipe.as_raw_handle())?;
    pipe.write_all(request).ok()?;
    let mut answer = vec![0; 1 << 20];
    let count = pipe.read(&mut answer).ok()?;
    if count == 0 || count == answer.len() {
        return None;
    }
    answer.truncate(count);
    Some(answer)
}

#[cfg(windows)]
mod native_broker {
    use super::*;
    use std::ffi::c_void;
    type Handle = *mut c_void;
    #[repr(C)]
    #[derive(Clone, Copy, Default)]
    struct FileTime { low: u32, high: u32 }
    impl FileTime {
        fn ticks(self) -> u64 { ((self.high as u64) << 32) | self.low as u64 }
    }
    #[repr(C)]
    struct ProcessBasicInformation {
        exit_status: i32, peb: Handle, affinity: usize, priority: i32, pid: usize, parent: usize,
    }
    #[link(name = "kernel32")]
    extern "system" {
        fn CloseHandle(handle: Handle) -> i32;
        fn OpenProcess(access: u32, inherit: i32, pid: u32) -> Handle;
        fn GetCurrentProcess() -> Handle;
        fn QueryFullProcessImageNameW(handle: Handle, flags: u32, name: *mut u16, size: *mut u32) -> i32;
        fn GetProcessTimes(handle: Handle, created: *mut FileTime, exited: *mut FileTime,
                           kernel: *mut FileTime, user: *mut FileTime) -> i32;
        fn GetNamedPipeServerProcessId(pipe: Handle, pid: *mut u32) -> i32;
        fn SetNamedPipeHandleState(pipe: Handle, mode: *const u32, max: *const u32, timeout: *const u32) -> i32;
        fn WaitNamedPipeW(name: *const u16, timeout: u32) -> i32;
    }
    #[link(name = "ntdll")]
    extern "system" {
        fn NtQueryInformationProcess(process: Handle, class: u32, value: *mut c_void,
                                     size: u32, returned: *mut u32) -> i32;
    }
    #[link(name = "advapi32")]
    extern "system" {
        fn OpenProcessToken(process: Handle, access: u32, token: *mut Handle) -> i32;
        fn GetTokenInformation(token: Handle, class: u32, value: *mut c_void, size: u32, needed: *mut u32) -> i32;
        fn EqualSid(left: *const c_void, right: *const c_void) -> i32;
    }
    #[link(name = "bcrypt")]
    extern "system" {
        fn BCryptOpenAlgorithmProvider(algorithm: *mut Handle, name: *const u16, implementation: *const u16, flags: u32) -> i32;
        fn BCryptHash(algorithm: Handle, secret: *const u8, secret_size: u32, input: *const u8,
                      input_size: u32, output: *mut u8, output_size: u32) -> i32;
        fn BCryptCloseAlgorithmProvider(algorithm: Handle, flags: u32) -> i32;
    }
    struct Owned(Handle);
    impl Owned {
        fn new(handle: Handle) -> Option<Self> {
            (!handle.is_null() && handle as isize != -1).then_some(Self(handle))
        }
    }
    impl Drop for Owned {
        fn drop(&mut self) { unsafe { CloseHandle(self.0); } }
    }
    fn wide(text: &str) -> Vec<u16> { text.encode_utf16().chain(Some(0)).collect() }
    pub fn canonical(path: &Path) -> Option<String> {
        let value = std::fs::canonicalize(path).ok()?.to_str()?.replace('/', "\\");
        let plain = if let Some(rest) = value.strip_prefix(r"\\?\UNC\") {
            format!(r"\\{rest}")
        } else { value.strip_prefix(r"\\?\").unwrap_or(&value).to_string() };
        Some(if plain.len() == 3 && plain.as_bytes()[1] == b':' {
            plain.to_lowercase()
        } else { plain.trim_end_matches('\\').to_lowercase() })
    }
    pub fn sha256(text: &[u8]) -> Option<String> {
        let size: u32 = text.len().try_into().ok()?;
        let mut algorithm = std::ptr::null_mut();
        let mut digest = [0u8; 32];
        unsafe {
            if BCryptOpenAlgorithmProvider(&mut algorithm, wide("SHA256").as_ptr(), std::ptr::null(), 0) != 0 {
                return None;
            }
            let status = BCryptHash(algorithm, std::ptr::null(), 0, text.as_ptr(), size,
                                    digest.as_mut_ptr(), digest.len() as u32);
            BCryptCloseAlgorithmProvider(algorithm, 0);
            (status == 0).then(|| digest.iter().map(|b| format!("{b:02x}")).collect())
        }
    }
    pub fn wait_pipe(name: &str) { unsafe { WaitNamedPipeW(wide(name).as_ptr(), 25); } }
    pub fn message_mode(handle: Handle) -> Option<()> {
        let mode = 2; // PIPE_READMODE_MESSAGE
        (unsafe { SetNamedPipeHandleState(handle, &mode, std::ptr::null(), std::ptr::null()) } != 0).then_some(())
    }
    fn token(process: Handle) -> Option<Owned> {
        let mut value = std::ptr::null_mut();
        if unsafe { OpenProcessToken(process, 8, &mut value) } == 0 { return None }
        Owned::new(value)
    }
    fn user(token: Handle) -> Option<Vec<usize>> {
        let mut needed = 0;
        unsafe { GetTokenInformation(token, 1, std::ptr::null_mut(), 0, &mut needed); }
        if needed == 0 || needed > 65536 { return None }
        // TOKEN_USER starts with a SID pointer; usize storage keeps that pointer aligned on both Windows ABIs.
        let mut data = vec![0usize; (needed as usize + std::mem::size_of::<usize>() - 1) / std::mem::size_of::<usize>()];
        if unsafe { GetTokenInformation(token, 1, data.as_mut_ptr().cast(), needed, &mut needed) } == 0 { return None }
        Some(data)
    }
    fn same_user(process: Handle, own: Handle) -> Option<()> {
        let token = token(process)?;
        let left = user(token.0)?;
        let right = user(own)?;
        (unsafe { EqualSid(left[0] as *const c_void, right[0] as *const c_void) } != 0).then_some(())
    }
    fn image(process: Handle) -> Option<String> {
        let mut text = vec![0u16; 32768];
        let mut size = text.len() as u32;
        if unsafe { QueryFullProcessImageNameW(process, 0, text.as_mut_ptr(), &mut size) } == 0 { return None }
        canonical(Path::new(&String::from_utf16(&text[..size as usize]).ok()?))
    }
    fn created(process: Handle) -> Option<u64> {
        let (mut born, mut ended, mut kernel, mut user) = (FileTime::default(), FileTime::default(), FileTime::default(), FileTime::default());
        (unsafe { GetProcessTimes(process, &mut born, &mut ended, &mut kernel, &mut user) } != 0).then(|| born.ticks())
    }
    fn parent(process: Handle) -> Option<u32> {
        // Query the process already pinned by our handle. Enumerating the entire machine for every hook
        // amplified12 simultaneous decisions; the existing Python trust check uses this same bounded query.
        let mut row: ProcessBasicInformation = unsafe { std::mem::zeroed() };
        let status = unsafe { NtQueryInformationProcess(process, 0, (&mut row as *mut ProcessBasicInformation).cast(),
                                    std::mem::size_of::<ProcessBasicInformation>() as u32, std::ptr::null_mut()) };
        if status < 0 { return None }
        row.parent.try_into().ok()
    }
    fn check(pipe: Handle, root: &Path) -> Option<()> {
        let config = std::fs::read_to_string(root.join(".venv/pyvenv.cfg")).ok()?;
        let base = config.lines().find_map(|line| line.split_once('=').filter(|(k, _)| k.trim() == "home").map(|(_, v)| PathBuf::from(v.trim())))?;
        let expected = canonical(&base.join("pythonw.exe"))?;
        let expected_parent = canonical(&root.join(".venv/Scripts/pythonw.exe"))?;
        let mut pid = 0;
        if unsafe { GetNamedPipeServerProcessId(pipe, &mut pid) } == 0 { return None }
        let process = Owned::new(unsafe { OpenProcess(0x1000, 0, pid) })?;
        if image(process.0)? != expected { return None }
        let own = token(unsafe { GetCurrentProcess() })?;
        same_user(process.0, own.0)?;
        let parent = Owned::new(unsafe { OpenProcess(0x1000, 0, parent(process.0)?) })?;
        if image(parent.0)? != expected_parent || created(parent.0)? > created(process.0)? { return None }
        same_user(parent.0, own.0)
    }
    pub fn trusted(pipe: Handle, root: &Path) -> bool { check(pipe, root).is_some() }
}

/// Runs the hook decision with the call on stdin. One deadline covers the answer pipe's end (every holder closed it)
/// and the child's exit; an answer past the cap, a hang or an unreadable pipe is an Err. Ok((answer, exit code)).
fn ask(payload: &[u8], within: f64, vendor: &str, python: &Path, script: &Path) -> Result<(Vec<u8>, i32), String> {
    if !python.is_file() {
        return Err(format!("the ArchHub Python interpreter is missing ({})", python.display()));
    }
    if !script.is_file() {
        return Err(format!("the hook decision is missing ({})", script.display()));
    }
    let limit = Duration::from_secs_f64(within * 2.0 / 3.0);
    let late = || format!("the hook decision gave no answer within {:.0} s", limit.as_secs_f64());
    let deadline = Instant::now() + limit; // before the job object and the spawn, so they count too
    contain()?;
    let mut command = Command::new(python);
    command.arg(script).args(["--vendor", vendor]).stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::null());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(CREATE_NO_WINDOW);
    }
    let mut child = command.spawn().map_err(|e| format!("the hook decision could not start ({e})"))?;
    let mut stdin = child.stdin.take().ok_or("no stdin to the hook decision")?;
    let payload = payload.to_vec();
    // never joined: a child that does not read its stdin must not hold the deadline
    std::thread::spawn(move || {
        let _ = stdin.write_all(&payload); // a child that exits early closes its stdin; its answer decides
    });
    let stdout = child.stdout.take().ok_or("no stdout from the hook decision")?;
    let (sent, answer) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        let mut out = Vec::new();
        let _ = sent.send(stdout.take(CAP as u64 + 1).read_to_end(&mut out).map(|_| out));
    });
    let out = match answer.recv_timeout(deadline.saturating_duration_since(Instant::now())) {
        Ok(Ok(out)) if out.len() > CAP => return Err(format!("the hook decision's answer is larger than {CAP} bytes")),
        Ok(Ok(out)) => out, // read to EOF inside the cap: every holder of the pipe closed it
        Ok(Err(e)) => return Err(format!("the answer was unreadable ({e})")),
        Err(_) => {
            let _ = child.kill(); // the job ends the rest when this exe exits
            return Err(late());
        }
    };
    loop {
        if let Some(status) = child.try_wait().map_err(|e| format!("the hook decision could not be watched ({e})"))? {
            return Ok((out, status.code().unwrap_or(-1)));
        }
        if Instant::now() >= deadline {
            let _ = child.kill();
            return Err(late());
        }
        std::thread::sleep(Duration::from_millis(5));
    }
}

#[derive(Debug, PartialEq)]
struct Arguments {
    within: f64,
    vendor: Vendor,
    after: bool,
}

/// `--within <seconds> [--vendor <agent>]` or `--after <agent> --within <seconds>`, each once.
fn arguments(words: &[String]) -> Result<Arguments, String> {
    let shown = |word: &str| quote(&word.chars().take(40).collect::<String>());
    let (mut within, mut vendor, mut after) = (None, None, None);
    let mut rest = words.iter();
    while let Some(word) = rest.next() {
        let slot = match word.as_str() {
            "--within" => &mut within,
            "--vendor" => &mut vendor,
            "--after" => &mut after,
            _ => return Err(format!("the launcher was given an unknown argument {}", shown(word))),
        };
        let value = rest.next().ok_or_else(|| format!("the launcher was given {word} without a value"))?;
        if slot.replace(value.as_str()).is_some() {
            return Err(format!("the launcher was given {word} twice"));
        }
    }
    let text = within.ok_or("the launcher was registered without --within")?;
    let plain = |part: &str| !part.is_empty() && part.bytes().all(|b| b.is_ascii_digit());
    let seconds = match text.split_once('.') {
        Some((whole, part)) => plain(whole) && plain(part),
        None => plain(text),
    }.then(|| text.parse::<f64>().ok()).flatten().filter(|s| *s > 0.0 && *s <= MAX_WITHIN)
        .ok_or_else(|| format!("the launcher was given --within {}, not a number of seconds above 0 and up to {MAX_WITHIN}", shown(text)))?;
    let agent = |word: &str| Vendor::parse(word)
        .ok_or_else(|| format!("the launcher was given the agent {}, which it does not serve", shown(word)));
    match (after, vendor) {
        (Some(_), Some(_)) => Err("the launcher was given --vendor with --after".into()),
        (Some(word), None) => Ok(Arguments { within: seconds, vendor: agent(word)?, after: true }),
        (None, word) => Ok(Arguments { within: seconds, vendor: word.map_or(Ok(Vendor::Codex), agent)?, after: false }),
    }
}

/// The deny format for these words, read before anything can fail: their --vendor when it is one, else Codex's.
fn deny_format(words: &[String]) -> Vendor {
    words.iter().position(|w| w == "--vendor").and_then(|i| words.get(i + 1)).and_then(|w| Vendor::parse(w))
        .unwrap_or(Vendor::Codex)
}

fn install_root() -> Result<PathBuf, String> {
    let exe = std::env::current_exe().map_err(|e| format!("the launcher cannot find itself ({e})"))?;
    exe.parent().and_then(Path::parent).and_then(Path::parent).map(Path::to_path_buf)
        .ok_or_else(|| "the launcher is not inside an install".to_string())
}

fn decision_paths() -> Result<(PathBuf, PathBuf), String> {
    let root = install_root()?;
    Ok((root.join(".venv").join("Scripts").join("python.exe"), root.join("nodelang").join("hook_decision.py")))
}

/// The pending-ask marker name (nodelang/hook_health.marker_name): hex of UTF-8 "vendor\nsession".
fn marker_name(vendor: &str, session: &str) -> String {
    format!("{vendor}\n{session}").bytes().map(|b| format!("{b:02x}")).collect()
}

/// Claude's and Codex's PostToolUse / Gemini's AfterTool (`--after <vendor>`): the call already ran. Only when this session has a
/// pending card (its marker) does the Python decision load, to close that card; otherwise `{}` at once. Never blocks.
fn after(vendor: Vendor, within: f64, payload: &[u8]) -> String {
    let session = match parse(payload) {
        Ok(Json::Object(pairs)) => ["agent_id", "session_id", "sessionId"].iter()
            .find_map(|key| match pairs.iter().find(|(k, _)| k == key) { Some((_, Json::Text(s))) if !s.is_empty() => Some(s.clone()), _ => None }),
        _ => None,
    };
    let Some(session) = session else { return "{}".into() };
    if !state_directory().join("hooks").join("pending-asks").join(marker_name(vendor.name(), &session)).exists() {
        return "{}".into();
    }
    let closed = decision_paths().and_then(|(python, script)| ask(payload, within, vendor.name(), &python, &script));
    if let Err(cause) = closed {
        eprintln!("ArchHub: the card for this call stays listed ({cause}).");
    }
    "{}".into()
}

/// The instant this process started: the hook's limit runs from the launch, not from when main got to work
/// (loading this exe and reading the call can take seconds on a busy PC).
#[cfg(windows)]
fn launched() -> Instant {
    #[link(name = "kernel32")]
    extern "system" {
        fn GetCurrentProcess() -> *mut std::ffi::c_void;
        fn GetProcessTimes(process: *mut std::ffi::c_void, created: *mut u64, exited: *mut u64,
                           kernel: *mut u64, user: *mut u64) -> i32;
    }
    let (mut created, mut exited, mut kernel, mut user) = (0u64, 0u64, 0u64, 0u64);
    let now = Instant::now();
    if unsafe { GetProcessTimes(GetCurrentProcess(), &mut created, &mut exited, &mut kernel, &mut user) } == 0 {
        return now;
    }
    // FILETIME: 100 ns steps since 1601, 11 644 473 600 s before 1970
    let wall = SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0) + 11_644_473_600.0;
    let age = (wall - created as f64 / 1e7).clamp(0.0, MAX_WITHIN);
    now.checked_sub(Duration::from_secs_f64(age)).unwrap_or(now)
}

#[cfg(not(windows))]
fn launched() -> Instant {
    Instant::now()
}

/// The call on stdin, read by the deadline: a caller that never closes it gets a deny, not silence.
fn read_call(deadline: Instant) -> Result<Vec<u8>, String> {
    let (sender, receiver) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        let mut payload = Vec::new();
        let read = std::io::stdin().take(CAP as u64 + 1).read_to_end(&mut payload);
        let _ = sender.send(read.map(|_| payload));
    });
    match receiver.recv_timeout(deadline.saturating_duration_since(Instant::now())) {
        Ok(Ok(payload)) if payload.len() > CAP => Err(format!("the call is larger than {CAP} bytes")),
        Ok(Ok(payload)) => Ok(payload),
        Ok(Err(e)) => Err(format!("the call could not be read ({e})")),
        Err(_) => Err("the call did not arrive in time".into()),
    }
}

/// The health record, never longer than a second: a stuck disk must not hold the answer's caller.
fn note(vendor: Vendor, failing: bool, cause: &str) {
    let (sender, receiver) = std::sync::mpsc::channel();
    let cause = cause.to_string();
    std::thread::spawn(move || {
        record(vendor, failing, &cause);
        let _ = sender.send(());
    });
    let _ = receiver.recv_timeout(Duration::from_secs(1));
}

fn run(arguments: &Arguments, payload: &[u8], launched: Instant) -> Result<String, String> {
    if std::env::var_os("ARCHHUB_TEST_LAUNCHER_PANIC").is_some() {
        panic!("a test asked for a panic"); // proves the panic hook; it can only turn this call into a deny
    }
    let left = arguments.within - launched.elapsed().as_secs_f64() * 1.5;
    match broker_answer(arguments.vendor, payload, left.max(0.0)) {
        Warm::Answer(answer) => return Ok(answer),
        Warm::Late(limit) => return Err(format!("the hook decision gave no answer within {limit:.0} s")),
        Warm::Cold => {}
    }
    // The warm attempt and cold fallback share the original deadline; trying the existing broker never
    // extends the registered hook budget. ask() takes two thirds of the remaining registration allowance.
    let remaining = arguments.within - launched.elapsed().as_secs_f64() * 1.5;
    if remaining <= 0.0 {
        return Err(format!("the hook decision gave no answer within {:.0} s", arguments.within * 2.0 / 3.0));
    }
    let (python, script) = decision_paths()?;
    let (out, code) = ask(payload, remaining, arguments.vendor.name(), &python, &script)?;
    match parse(&out).ok().as_ref().and_then(|answer| canonical(arguments.vendor, answer)) {
        Some((true, answer)) => Ok(answer), // a deny or ask stops the call at any exit code
        Some((false, answer)) if code == 0 => Ok(answer),
        _ => Err(format!("the hook decision exited {code} with {}",
                         if out.iter().all(u8::is_ascii_whitespace) { "no answer" } else { "an unrecognised answer" })),
    }
}

static AFTER: AtomicBool = AtomicBool::new(false);
static FORMAT: AtomicU8 = AtomicU8::new(0);

fn say(answer: &str) {
    let mut out = std::io::stdout().lock();
    let _ = writeln!(out, "{answer}");
    let _ = out.flush();
}

/// Any panic, on any thread: a deny (`{}` after the call already ran), then exit before anything else can print.
fn on_panic(info: &std::panic::PanicHookInfo) {
    let vendor = [Vendor::Codex, Vendor::Claude, Vendor::Gemini][FORMAT.load(Ordering::SeqCst) as usize % 3];
    let detail = info.payload().downcast_ref::<&str>().map(|s| s.to_string())
        .or_else(|| info.payload().downcast_ref::<String>().cloned()).unwrap_or_default();
    let cause = format!("the launcher failed ({})", detail.chars().take(200).collect::<String>());
    if AFTER.load(Ordering::SeqCst) {
        say("{}");
    } else {
        say(&deny(vendor, &cause));
        record(vendor, true, &cause);
    }
    std::process::exit(0);
}

fn main() {
    let began = launched();
    std::panic::set_hook(Box::new(on_panic));
    let words: Vec<String> = std::env::args().skip(1).collect();
    let vendor = deny_format(&words);
    FORMAT.store(vendor as u8, Ordering::SeqCst);
    let parsed = arguments(&words);
    let within = parsed.as_ref().map_or(30.0, |arguments| arguments.within);
    let read = read_call(began + Duration::from_secs_f64(within * 2.0 / 3.0));
    if let Ok(Arguments { within, vendor, after: true }) = parsed {
        AFTER.store(true, Ordering::SeqCst);
        let left = (within - began.elapsed().as_secs_f64() * 1.5).max(0.0);
        say(&read.map_or_else(|_| "{}".into(), |payload| after(vendor, left, &payload)));
        return;
    }
    let answer = match parsed.and_then(|arguments| read.and_then(|payload| run(&arguments, &payload, began))) {
        Ok(answer) => {
            note(vendor, false, "");
            answer
        }
        Err(cause) => {
            note(vendor, true, &cause);
            deny(vendor, &cause)
        }
    };
    say(&answer);
}

#[cfg(test)]
mod tests {
    use super::*;

    fn pass(vendor: Vendor, text: &[u8]) -> Option<(bool, String)> {
        parse(text).ok().as_ref().and_then(|answer| canonical(vendor, answer))
    }

    #[test]
    fn warm_broker_requires_one_recognized_vendor_decision() {
        assert_eq!(broker_reply(Vendor::Codex, br#"{"decision":{}}"#), Some("{}".into()));
        let deny = br#"{"decision":{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"blocked"}}}"#;
        assert_eq!(broker_reply(Vendor::Codex, deny), Some(hook_output("deny", "blocked")));
        assert!(broker_reply(Vendor::Gemini, deny).is_none());
        for malformed in [&br#"{"taken":false}"#[..], br#"{"decision":{},"error":"failed"}"#,
                          br#"{"decision":{},"decision":{}}"#, br#"{"decision":"{}"}"#,
                          br#"{"decision":{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"allow"}}}"#] {
            assert!(broker_reply(Vendor::Codex, malformed).is_none());
        }
    }

    #[cfg(windows)]
    #[test]
    fn pipe_hash_uses_sha256() {
        assert_eq!(native_broker::sha256(b"abc").as_deref(),
                   Some("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"));
    }

    /// The caller starts the real candidate Pythonw broker in a disposable state folder. This test changes
    /// neither the installed launcher nor registrations; the production transport and trust checks run intact.
    #[cfg(windows)]
    #[test]
    #[ignore = "requires a candidate Pythonw broker and explicit ARCHHUB_HOOK_PROOF_ROOT"]
    fn warm_broker_load() {
        std::env::var_os("ARCHHUB_HOOK_PROOF_ROOT").expect("explicit installed interpreter root");
        assert!(std::env::var_os("ARCHHUB_TEST_STATE_DIR").is_some(), "proof requires disposable state");
        let times = native_load("tests::warm_broker_one");
        let p95 = times[(times.len() as f64 * 0.95).ceil() as usize - 1];
        println!("HOOKLATENCY native agents=12 calls={} passed={} p50_ms={:.3} p95_ms={p95:.3} max_ms={:.3} samples={times:?}",
                 times.len(), times.len(), times[17], times.last().unwrap());
        assert_eq!(times.len(), 36);
        assert!(p95 < 1000.0, "routine read p95 budget exceeded: {p95:.3} ms");
    }

    #[cfg(windows)]
    #[test]
    #[ignore = "measures36 native no-broker process starts under the same12-worker load"]
    fn startup_floor_load() {
        let times = native_load("tests::arguments_are_strict");
        let p95 = times[(times.len() as f64 * 0.95).ceil() as usize - 1];
        println!("HOOKLATENCY startup-only agents=12 calls={} passed={} p50_ms={:.3} p95_ms={p95:.3} max_ms={:.3} samples={times:?}",
                 times.len(), times.len(), times[17], times.last().unwrap());
    }

    #[cfg(windows)]
    fn native_load(test: &'static str) -> Vec<f64> {
        let start = std::sync::Arc::new(std::sync::Barrier::new(12));
        let handles: Vec<_> = (0..12).map(|agent| {
            let start = start.clone();
            std::thread::spawn(move || {
                start.wait();
                (0..3).map(|_round| {
                    let began = Instant::now();
                    // The broker deliberately admits only one connection per PID. Each fake hook therefore gets
                    // its own process, just like12 real agents; the sample also includes native process startup.
                    use std::os::windows::process::CommandExt;
                    let mut command = Command::new(std::env::current_exe().unwrap());
                    command.args(["--exact", test, "--nocapture", "--test-threads=1"])
                        .env("ARCHHUB_HOOK_PROOF_AGENT", format!("{}-{agent}", std::process::id()));
                    if test == "tests::warm_broker_one" { command.arg("--ignored"); }
                    let child = command
                        .creation_flags(CREATE_NO_WINDOW).output().expect("fake native hook started");
                    let ms = began.elapsed().as_secs_f64() * 1000.0;
                    assert!(child.status.success(), "{}\n{}", String::from_utf8_lossy(&child.stdout), String::from_utf8_lossy(&child.stderr));
                    ms
                }).collect::<Vec<_>>()
            })
        }).collect();
        let mut times: Vec<_> = handles.into_iter().flat_map(|handle| handle.join().expect("fake agent completed")).collect();
        times.sort_by(f64::total_cmp);
        times
    }

    #[cfg(windows)]
    #[test]
    #[ignore = "one fake native hook; launched only by warm_broker_load"]
    fn warm_broker_one() {
        let root = PathBuf::from(std::env::var_os("ARCHHUB_HOOK_PROOF_ROOT").expect("explicit installed interpreter root"));
        assert!(std::env::var_os("ARCHHUB_TEST_STATE_DIR").is_some(), "proof requires disposable state");
        let state = state_directory();
        let agent = std::env::var("ARCHHUB_HOOK_PROOF_AGENT").unwrap_or_else(|_| "single".into());
        let payload = format!("{{\"hook_event_name\":\"PreToolUse\",\"session_id\":\"hook-latency-native-{}\",\"cwd\":{},\"tool_name\":\"Read\",\"tool_input\":{{\"file_path\":{}}}}}",
                              agent, quote(&root.to_string_lossy()), quote(&root.join("BUILD_ID").to_string_lossy()));
        let Warm::Answer(rendered) = broker_answer_at(Vendor::Codex, payload.as_bytes(), 30.0, root, state)
            else { panic!("the trusted production broker did not answer") };
        assert!(pass(Vendor::Codex, rendered.as_bytes()).is_some_and(|(deny, _)| !deny), "{rendered}");
    }

    fn words(text: &str) -> Vec<String> {
        text.split_whitespace().map(String::from).collect()
    }

    #[test]
    fn only_the_vendors_own_answers_pass_canonically() {
        assert_eq!(pass(Vendor::Codex, b" {} "), Some((false, "{}".into())));
        let deny = br#"{"hookSpecificOutput": {"permissionDecisionReason": "x", "hookEventName": "PreToolUse", "permissionDecision": "deny"}}"#;
        assert_eq!(pass(Vendor::Codex, deny).unwrap().1, hook_output("deny", "x"));
        assert!(pass(Vendor::Codex, br#"{"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "note"}}"#).is_some_and(|(b, _)| !b));
        let ask = br#"{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask", "permissionDecisionReason": "x"}}"#;
        assert_eq!(pass(Vendor::Codex, ask), None);
        assert!(pass(Vendor::Claude, ask).is_some_and(|(b, _)| b));
        assert!(pass(Vendor::Gemini, br#"{"decision": "deny", "reason": "r"}"#).is_some_and(|(b, _)| b));
        assert!(pass(Vendor::Gemini, br#"{"systemMessage": "m"}"#).is_some_and(|(b, _)| !b));
        for bad in [&br#"{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow"}}"#[..], b"[]",
                    b"{} {}", b"Traceback", br#"{"decision": "approve"}"#, b"",
                    br#"{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": "x", "updatedInput": {}}}"#,
                    br#"{"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": "n"}}"#,
                    br#"{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": 1}}"#] {
            assert_eq!(pass(Vendor::Codex, bad), None, "{}", String::from_utf8_lossy(bad));
        }
        assert_eq!(pass(Vendor::Gemini, br#"{"decision": "deny", "reason": "r", "x": 1}"#), None);
        assert_eq!(pass(Vendor::Gemini, br#"{"decision": "approve", "reason": "r"}"#), None);
        assert_eq!(pass(Vendor::Gemini, br#"{"decision": "allow"}"#), Some((false, r#"{"decision": "allow"}"#.into())));
        assert_eq!(pass(Vendor::Gemini, br#"{"decision": "ask", "reason": "card"}"#),
                   Some((true, r#"{"decision": "deny", "reason": "card"}"#.into())));
        assert_eq!(pass(Vendor::Gemini, br#"{"decision": "block", "reason": "r"}"#).map(|(b, _)| b), Some(true));
        let allow = br#"{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow"}}"#;
        assert_eq!(pass(Vendor::Claude, allow).map(|(b, _)| b), Some(false));
        assert_eq!(pass(Vendor::Codex, allow), None);
        let reasoned = br#"{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow", "permissionDecisionReason": "ok"}}"#;
        assert_eq!(pass(Vendor::Claude, reasoned).map(|(b, _)| b), Some(false));
        assert_eq!(pass(Vendor::Codex, reasoned), None);
    }

    #[test]
    fn the_parser_is_strict() {
        // escapes spelled in pieces: an escaped pair (e-acute, a surrogate pair for U+1F600) as the answer carries it
        let escaped = concat!("\"\\", "u00e9", "\\", "ud83d", "\\", "ude00", "\\b\"");
        let listed = format!("[{escaped}, \"\\n\\/\"]");
        for good in [&b"[0, -0, 1.5, -2e10, 3E+2, 4e-1, 10]"[..], listed.as_bytes(), "[\"\u{e9}\u{1f600}\"]".as_bytes()] {
            assert!(parse(good).is_ok(), "{}", String::from_utf8_lossy(good));
        }
        for bad in [&b"[01]"[..], b"[1.]", b"[.5]", b"[-]", b"[1e]", b"[+1]", b"[1-2]", b"[--1]", b"[Infinity]", b"[NaN]",
                    br#"{"a": 1, "a": 2}"#, br#"["\ud83d"]"#, br#"["\ude00"]"#, br#"["\u+123"]"#, b"[\"\xff\"]",
                    b"\xef\xbb\xbf{}", b"[\"a\x01\"]"] {
            assert!(parse(bad).is_err(), "{}", String::from_utf8_lossy(bad));
        }
        assert_eq!(parse(escaped.as_bytes()), Ok(Json::Text("\u{e9}\u{1f600}\u{8}".into())));
    }

    #[test]
    fn quoting_round_trips_every_character() {
        let text = "a \"b\" \\ \n \u{e9} \u{1f600}";
        assert_eq!(parse(quote(text).as_bytes()), Ok(Json::Text(text.into())));
    }

    #[test]
    fn arguments_are_strict() {
        assert_eq!(arguments(&words("--within 30")), Ok(Arguments { within: 30.0, vendor: Vendor::Codex, after: false }));
        assert_eq!(arguments(&words("--vendor gemini --within 1.5")), Ok(Arguments { within: 1.5, vendor: Vendor::Gemini, after: false }));
        assert_eq!(arguments(&words("--after claude-code --within 30")), Ok(Arguments { within: 30.0, vendor: Vendor::Claude, after: true }));
        assert_eq!(arguments(&words("--after codex --within 30")), Ok(Arguments { within: 30.0, vendor: Vendor::Codex, after: true }));
        for bad in ["", "--within", "--within inf", "--within NaN", "--within 1e400", "--within 1e3", "--within -1", "--within 0",
                    "--within 0.0", "--within 3601", "--within +30", "--within 30.", "--within .5", "--within 30 --within 30",
                    "--within 30 --bogus 1", "--within 30 stray", "--within 30 --vendor cursor", "--after cursor --within 30", "--after --within 30",
                    "--after claude-code --vendor codex --within 30", "--vendor codex --vendor gemini --within 30"] {
            assert!(arguments(&words(bad)).is_err(), "{bad}");
        }
        assert_eq!(deny_format(&words("--within x --vendor gemini")), Vendor::Gemini);
        assert_eq!(deny_format(&words("--vendor")), Vendor::Codex);
    }

    #[test]
    fn the_marker_name_is_hex_of_vendor_and_session() {
        // nodelang/hook_health.marker_name("claude-code", "s1")
        assert_eq!(marker_name("claude-code", "s1"), "636c617564652d636f64650a7331");
    }

    #[test]
    fn each_deny_is_its_vendors_valid_json_with_the_fix() {
        for vendor in [Vendor::Codex, Vendor::Claude, Vendor::Gemini] {
            let text = deny(vendor, "a \"quoted\" cause\n");
            assert!(pass(vendor, text.as_bytes()).is_some_and(|(b, _)| b), "{text}");
            assert!(text.contains("Try the same call again."));
        }
    }
}
