// AgDR-0027 — hot-reloadable Core for RevitMCP.
//
// Loaded by the shim's CoreLoader into a collectible ALC on net8.
// Implements ICoreEntryPoint.Start/Stop so the shim can swap a
// new build of THIS file in without restarting Revit.
//
// What lives here (hot-reloadable):
//   * HTTP listener + route dispatch
//   * Session-registry file writer + heartbeat
//   * /info /open /exec /screenshot /reload route handlers
//   * ScriptCompiler invocation (AgDR-0025 subprocess csc)
//   * Per-Core sha256 reported via /ping
//
// What stays in the shim (NOT hot-reloadable):
//   * IExternalApplication (Revit's lifecycle)
//   * IExternalEventHandler (UI-thread work pump)
//   * The CoreLoader itself

using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Net;
using System.Reflection;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using Autodesk.Revit.DB;
using Autodesk.Revit.UI;
using ArchHub.Shared;

namespace RevitMCPCore
{
    /// <summary>
    /// Script-side context handed to compiled /exec scripts.
    /// Defined HERE so the shim never references it — when Core
    /// reloads, the type vanishes cleanly with the ALC.
    /// </summary>
    public class ScriptContext
    {
        public UIApplication UIApp;
        public UIDocument UIDoc;
        public Document Doc;
        public object result;
    }

    /// <summary>
    /// The one ElementId helper every /exec script uses (scripts reference this
    /// Core). Revit 2024 added ElementId.Value/new ElementId(long); 2026 removed
    /// IntegerValue and the int constructor. Conditional compile per Revit year,
    /// after bimwright rvt-mcp RevitCompat (Apache-2.0).
    /// </summary>
    public static class RevitIds
    {
        public static long Of(ElementId id)
        {
#if REVIT2024_OR_GREATER
            return id.Value;
#else
            return id.IntegerValue;
#endif
        }

        public static ElementId Id(long id)
        {
#if REVIT2024_OR_GREATER
            return new ElementId(id);
#else
            if (id < int.MinValue || id > int.MaxValue)
                throw new ArgumentOutOfRangeException(nameof(id), "Element id " + id + " is outside this Revit version's id range.");
            return new ElementId((int)id);
#endif
        }
    }

    /// <summary>
    /// CoreEntry — reflection-discovered by ArchHub.Shared.CoreLoader.
    /// Method signatures must EXACTLY match the convention documented in
    /// shared/CoreLoader.cs: Start(submit, log, hostInfo) → int port,
    /// Stop(), and ReloadTriggerForShim settable property.  No interface
    /// implements — shim discovers by NAME, invokes by reflection.  This
    /// keeps type identity simple (BCL-only) across the shim/Core ALC
    /// boundary.
    /// </summary>
    public class CoreEntry
    {
        private const int PortFirst = 48884;
        private const int PortLast  = 48899;
        private const int HeartbeatSeconds = 10;

        private HttpListener _listener;
        private CancellationTokenSource _cts;
        private System.Threading.Timer _heartbeat;
        private int _port;
        private string _sessionFile;
        private string _revitVersion = "";
        private string _corePath = "";
        private string _coreSha  = "";
        // Submit a function for UI-thread execution.  Returns Task<string>
        // (JSON response).  Set by the shim via Start().
        private Func<Func<object, string>, Task<string>> _submit;
        private Action<string> _log = s => { };

        // Allows /reload to ping the shim back so it loads a new Core
        // DLL.  Wired in by reflection from the shim BEFORE Start().
        public Action<string> ReloadTriggerForShim { get; set; }

        public int Start(Func<Func<object, string>, Task<string>> submit,
                         Action<string> log,
                         IDictionary<string, string> hostInfo)
        {
            _submit = submit;
            _log = log ?? (s => { });
            _revitVersion = hostInfo.TryGetValue("host_version", out var v) ? v : "";
            _corePath = hostInfo.TryGetValue("core_path", out var p) ? p : "";
            _coreSha  = hostInfo.TryGetValue("core_sha",  out var s) ? s : "";
            // The shim drops a callable into hostInfo so /reload can
            // tell the shim to swap Cores.  Key is documented in the
            // shim's RevitMCPApp.cs.
            if (hostInfo.TryGetValue("__reload_trigger_id", out var _))
            {
                // Reload-trigger plumbing handled via ReloadTriggerForShim
                // setter below (shim sets it after construction).  The
                // hostInfo key is just a sentinel for debugging.
            }

            _cts = new CancellationTokenSource();
            // Bind first free port.
            for (int p2 = PortFirst; p2 <= PortLast; p2++)
            {
                if (_cts.IsCancellationRequested) break;
                var lis = new HttpListener();
                lis.Prefixes.Add("http://localhost:" + p2 + "/");
                try { lis.Start(); _listener = lis; _port = p2; break; }
                catch { /* port taken, try next */ }
            }
            if (_listener == null)
                throw new InvalidOperationException(
                    "no free port in [" + PortFirst + ".." + PortLast + "]");
            _log("Core HTTP listening on " + _port);

            // AgDR-0030 Fork C3 — eager probe at Core boot so /ping
            // reports `csc_status` accurately before any /exec call,
            // AND the first /exec doesn't absorb probe latency.
            try
            {
                var (cscPath, _) = ScriptCompiler.ProbeCscDetailed();
                _log("Eager csc probe: "
                     + (cscPath != null ? cscPath : "(none — /exec will return csc_missing)"));
            }
            catch (Exception ex) { _log("Eager csc probe failed: " + ex.Message); }

            // Session registry.
            try
            {
                _sessionFile = WriteSessionFile(_port, _revitVersion);
                _heartbeat = new System.Threading.Timer(_ => HeartbeatTick(), null,
                    TimeSpan.FromSeconds(HeartbeatSeconds),
                    TimeSpan.FromSeconds(HeartbeatSeconds));
            }
            catch (Exception ex) { _log("session reg failed: " + ex.Message); }

            Task.Run(() => AcceptLoopAsync(_cts.Token));
            return _port;
        }

        public void Stop()
        {
            try { _cts?.Cancel(); } catch { }
            ReleaseEventHooks();
            try { _listener?.Stop(); } catch { }
            try { _listener?.Close(); } catch { }
            try { _heartbeat?.Dispose(); } catch { }
            try
            {
                if (!string.IsNullOrEmpty(_sessionFile) && File.Exists(_sessionFile))
                    File.Delete(_sessionFile);
            }
            catch { }
            _listener = null;
            _heartbeat = null;
            _log("Core stopped + port " + _port + " released");
        }

        // ─── HTTP loop ───────────────────────────────────────────

        private async Task AcceptLoopAsync(CancellationToken ct)
        {
            while (!ct.IsCancellationRequested)
            {
                HttpListenerContext ctx;
                try { ctx = await _listener.GetContextAsync().ConfigureAwait(false); }
                catch { break; }
                _ = HandleAsync(ctx);
            }
        }

        private async Task HandleAsync(HttpListenerContext ctx)
        {
            string respJson;
            int status = 200;
            try
            {
                var path = (ctx.Request.Url.AbsolutePath ?? "/").TrimEnd('/');
                if (string.IsNullOrEmpty(path)) path = "/";
                // Caller check before any route runs: /exec, /info,
                // /screenshot and /reload need a fresh signature over the
                // exact body (BridgeAuth.cs); /ping names the service to a
                // local non-browser caller only.
                var raw = BridgeAuth.ReadBody(ctx.Request);
                if (raw == null)
                {
                    await WriteAsync(ctx, JsonError("request body is too large"), 413).ConfigureAwait(false);
                    return;
                }
                string refusal;
                if (BridgeAuth.Refuse(ctx.Request, raw, path != "/" && path != "/ping", out status, out refusal))
                {
                    await WriteAsync(ctx, JsonError(refusal), status).ConfigureAwait(false);
                    return;
                }
                string body = (ctx.Request.ContentEncoding ?? Encoding.UTF8).GetString(raw);
                respJson = await RouteAsync(path, body, ctx.Request.HttpMethod)
                              .ConfigureAwait(false);
            }
            catch (Exception ex) { respJson = JsonError("server: " + ex.Message); }

            await WriteAsync(ctx, respJson, 200).ConfigureAwait(false);
        }

        private async Task WriteAsync(HttpListenerContext ctx, string json, int status)
        {
            try
            {
                var b = Encoding.UTF8.GetBytes(json ?? "{}");
                ctx.Response.ContentType = "application/json; charset=utf-8";
                ctx.Response.ContentLength64 = b.Length;
                ctx.Response.StatusCode = status;
                await ctx.Response.OutputStream.WriteAsync(b, 0, b.Length).ConfigureAwait(false);
                ctx.Response.OutputStream.Close();
            }
            catch (Exception ex) { _log("resp write: " + ex.Message); }
        }

        // ─── routes ──────────────────────────────────────────────

        private async Task<string> RouteAsync(string path, string body, string method)
        {
            switch (path)
            {
                case "/":
                case "/ping":
                    var cscPath = ScriptCompiler.ProbeCsc();
                    return "{\"status\":\"ok\",\"service\":\"revit-mcp\",\"version\":\"0.5.0\","
                         + "\"pid\":" + Process.GetCurrentProcess().Id + ","
                         + "\"port\":" + _port + ","
                         + "\"revit_version\":\"" + JsonEscape(_revitVersion) + "\","
                         + "\"compiler\":\"subprocess_csc\","
                         + "\"csc_status\":\"" + (cscPath != null ? "ok" : "missing") + "\","
                         + "\"core_sha\":\"" + JsonEscape(_coreSha) + "\","
                         + "\"caller_auth\":\"hmac-sha256\","
                         + "\"hot_reload\":true}";

                case "/info":
                    return await _submit(a =>
                    {
                        var app = (UIApplication)a;
                        var doc = app.ActiveUIDocument?.Document;
                        if (doc == null) return JsonError("No active document.");
                        var view = app.ActiveUIDocument.ActiveView;
                        var sb = new StringBuilder();
                        sb.Append("{\"status\":\"ok\"");
                        sb.Append(",\"document_title\":\"").Append(JsonEscape(doc.Title)).Append('\"');
                        sb.Append(",\"document_path\":\"").Append(JsonEscape(doc.PathName ?? "")).Append('\"');
                        sb.Append(",\"is_workshared\":").Append(doc.IsWorkshared ? "true" : "false");
                        sb.Append(",\"active_view\":\"").Append(JsonEscape(view?.Name ?? "")).Append('\"');
                        sb.Append(",\"revit_version\":\"").Append(JsonEscape(app.Application.VersionName)).Append('\"');
                        sb.Append(",\"username\":\"").Append(JsonEscape(app.Application.Username ?? "")).Append('\"');
                        sb.Append(",\"pid\":").Append(Process.GetCurrentProcess().Id);
                        sb.Append('}');
                        return sb.ToString();
                    }).ConfigureAwait(false);

                case "/exec":
                    return await ExecAsync(body).ConfigureAwait(false);

                case "/open":
                    if (method != "POST") return OpenResult(null, "Use POST for /open.");
                    return await OpenAsync(body).ConfigureAwait(false);

                case "/screenshot":
                    return await ScreenshotAsync(body).ConfigureAwait(false);

                case "/reload":
                    return await ReloadAsync(body).ConfigureAwait(false);

                case "/events":
                    return await EventsAsync(body).ConfigureAwait(false);

                default:
                    return JsonError("Unknown route: " + path);
            }
        }

        // ─── publish events (read-only feed for the Host event trigger) ───
        // Revit's own DocumentSaved / DocumentSynchronizedWithCentral hooks append
        // one small record each; /events {"since": n} returns the newer ones.
        // Subscribed on the first /events call (API context via the ExternalEvent),
        // released in Stop(). Nothing here writes to the model.
        private readonly object _eventLock = new object();
        private readonly List<string> _events = new List<string>();
        private long _eventSeq;
        private Autodesk.Revit.ApplicationServices.Application _eventApp;
        private EventHandler<Autodesk.Revit.DB.Events.DocumentSavedEventArgs> _onSaved;
        private EventHandler<Autodesk.Revit.DB.Events.DocumentSynchronizedWithCentralEventArgs> _onSynced;
        private const int EventKeep = 50;

        private void RecordEvent(string name, Document doc)
        {
            lock (_eventLock)
            {
                _eventSeq++;
                _events.Add("{\"seq\":" + _eventSeq + ",\"event\":\"" + name + "\","
                    + "\"document\":\"" + JsonEscape(doc?.Title ?? "") + "\","
                    + "\"path\":\"" + JsonEscape(doc?.PathName ?? "") + "\","
                    + "\"at\":\"" + DateTime.UtcNow.ToString("o") + "\"}");
                if (_events.Count > EventKeep) _events.RemoveAt(0);
            }
        }

        private async Task<string> EventsAsync(string body)
        {
            long since = 0;
            try
            {
                if (!string.IsNullOrWhiteSpace(body))
                {
                    using var json = JsonDocument.Parse(body);
                    if (json.RootElement.TryGetProperty("since", out var s)) since = s.GetInt64();
                }
            }
            catch (Exception ex) { return JsonError("Bad JSON: " + ex.Message); }
            if (_eventApp == null)
            {
                var subscribed = await _submit(a =>
                {
                    if (_eventApp != null) return "ok";
                    var app = ((UIApplication)a).Application;
                    _onSaved = (sender, e) => RecordEvent("revit.document_saved", e.Document);
                    _onSynced = (sender, e) => RecordEvent("revit.document_synchronized", e.Document);
                    app.DocumentSaved += _onSaved;
                    app.DocumentSynchronizedWithCentral += _onSynced;
                    _eventApp = app;
                    return "ok";
                }).ConfigureAwait(false);
                if (subscribed != "ok") return JsonError("event hooks not available");
            }
            var sb = new StringBuilder();
            lock (_eventLock)
            {
                sb.Append("{\"status\":\"ok\",\"seq\":").Append(_eventSeq).Append(",\"events\":[");
                bool first = true;
                long seq = _eventSeq - _events.Count;
                foreach (var row in _events)
                {
                    seq++;
                    if (seq <= since) continue;
                    if (!first) sb.Append(',');
                    sb.Append(row);
                    first = false;
                }
                sb.Append("]}");
            }
            return sb.ToString();
        }

        private void ReleaseEventHooks()
        {
            var app = _eventApp;
            _eventApp = null;
            if (app == null) return;
            try { app.DocumentSaved -= _onSaved; }
            catch (Exception ex) { _log("event unhook (saved): " + ex.Message); }
            try { app.DocumentSynchronizedWithCentral -= _onSynced; }
            catch (Exception ex) { _log("event unhook (synced): " + ex.Message); }
        }

        // App-level work runs through the shim's ExternalEvent, never Idling
        // or a transaction. Pass the user-visible path unchanged (especially UNC).
        private async Task<string> OpenAsync(string body)
        {
            string path, view = null;
            try
            {
                using var json = JsonDocument.Parse(body);
                path = json.RootElement.GetProperty("path").GetString();
                if (string.IsNullOrWhiteSpace(path)) return OpenResult(null, "Missing 'path'.");
                if (IsTemplatePath(path)) return OpenResult(null, "Opening Revit templates (.rte/.rft) is refused.");
                if (json.RootElement.TryGetProperty("activate", out var activate) && !activate.GetBoolean())
                    return OpenResult(null, "/open requires activate:true.");
                if (json.RootElement.TryGetProperty("view", out var v)) view = v.GetString();
            }
            catch (Exception ex) { return OpenResult(null, "Bad JSON: " + ex.Message); }
            return await _submit(a =>
            {
                UIDocument opened = null;
                try
                {
                    var app = (UIApplication)a;
                    using (var modelPath = ModelPathUtils.ConvertUserVisiblePathToModelPath(path))
                    using (var options = new OpenOptions())
                        opened = app.OpenAndActivateDocument(modelPath, options, false);
                    if (!string.IsNullOrEmpty(view))
                    {
                        var matches = new FilteredElementCollector(opened.Document).OfClass(typeof(View))
                            .Cast<View>().Where(v => !v.IsTemplate && v.Name == view).ToList();
                        if (matches.Count != 1)
                            return OpenResult(opened, "View name must match exactly one non-template view: " + view);
                        opened.ActiveView = matches[0];
                    }
                    return OpenResult(opened, null);
                }
                catch (Exception ex) { return OpenResult(opened, ex.GetType().Name + ": " + ex.Message); }
            }).ConfigureAwait(false);
        }

        private static bool IsTemplatePath(string path) =>
            string.Equals(Path.GetExtension(path), ".rte", StringComparison.OrdinalIgnoreCase) ||
            string.Equals(Path.GetExtension(path), ".rft", StringComparison.OrdinalIgnoreCase);

        private static string OpenResult(UIDocument opened, string error) =>
            JsonSerializer.Serialize(new {
                status = error == null ? "ok" : "error", title = opened?.Document.Title,
                path = opened?.Document.PathName, active_view = opened?.ActiveView?.Name, error
            });

        // ─── /exec ───────────────────────────────────────────────

        private async Task<string> ExecAsync(string body)
        {
            string code = null, txName = "MCP exec";
            bool transaction = true;
            try
            {
                using var doc = JsonDocument.Parse(string.IsNullOrWhiteSpace(body) ? "{}" : body);
                code = doc.RootElement.TryGetProperty("code", out var c) ? c.GetString() : null;
                txName = doc.RootElement.TryGetProperty("transaction_name", out var t)
                            ? t.GetString() : "MCP exec";
                if (doc.RootElement.TryGetProperty("transaction", out var mode)) transaction = mode.GetBoolean();
            }
            catch (Exception ex) { return JsonError("Bad JSON: " + ex.Message); }
            if (string.IsNullOrEmpty(code)) return JsonError("Missing 'code'.");
            if ((code.Contains("OpenDocumentFile") || code.Contains("OpenAndActivateDocument")) &&
                System.Text.RegularExpressions.Regex.IsMatch(code, @"\.r(?:te|ft)\b",
                    System.Text.RegularExpressions.RegexOptions.IgnoreCase))
                return JsonError("Opening Revit templates (.rte/.rft) from scripts is refused.");

            return await _submit(a => RunCSharpScript((UIApplication)a, code, txName, transaction))
                              .ConfigureAwait(false);
        }

        private static List<string> SelectScriptReferences(
            IEnumerable<string> explicitReferences, IEnumerable<string> loadedReferences,
            string revitDirectory, string runtimeDirectory)
        {
            // Explicit API/current Core pins win. Then use the host runtime and
            // Revit's own directory, never a newer unrelated add-in dependency.
            var explicitPaths = new HashSet<string>(explicitReferences.Select(Path.GetFullPath),
                StringComparer.OrdinalIgnoreCase);
            var candidates = explicitPaths.Concat(loadedReferences)
                .Where(p => !string.IsNullOrEmpty(p) && File.Exists(p))
                .Select(Path.GetFullPath).Distinct(StringComparer.OrdinalIgnoreCase)
                .Select(p => new {
                    Path = p, Identity = AssemblyName.GetAssemblyName(p),
                    Priority = explicitPaths.Contains(p) ? 0 :
                        string.Equals(Path.GetDirectoryName(p), runtimeDirectory,
                            StringComparison.OrdinalIgnoreCase) ? 1 :
                        string.Equals(Path.GetDirectoryName(p), revitDirectory,
                            StringComparison.OrdinalIgnoreCase) ? 2 : 3
                });
            var result = new List<string>();
            foreach (var group in candidates.GroupBy(x => x.Identity.Name,
                StringComparer.OrdinalIgnoreCase).OrderBy(x => x.Key,
                    StringComparer.OrdinalIgnoreCase))
            {
                int priority = group.Min(x => x.Priority);
                var winners = group.Where(x => x.Priority == priority)
                    .OrderBy(x => x.Path, StringComparer.OrdinalIgnoreCase).ToList();
                var first = winners[0];
                // Same identity alone is insufficient: unsigned assemblies may
                // carry different bytes. Only identical copies are interchangeable.
                bool ambiguous = false;
                if (winners.Count > 1)
                {
                    using (var sha = System.Security.Cryptography.SHA256.Create())
                    {
                        byte[] digest;
                        using (var stream = File.OpenRead(first.Path)) digest = sha.ComputeHash(stream);
                        foreach (var other in winners.Skip(1))
                        {
                            byte[] otherDigest;
                            using (var stream = File.OpenRead(other.Path)) otherDigest = sha.ComputeHash(stream);
                            if (!string.Equals(first.Identity.FullName, other.Identity.FullName,
                                StringComparison.OrdinalIgnoreCase) || !digest.SequenceEqual(otherDigest))
                                ambiguous = true;
                        }
                    }
                }
                if (ambiguous)
                {
                    // Conflicting copies that are only other add-ins' private
                    // dependencies (Revit 2027.3 ships Autodesk.Extensions twice)
                    // are not referenced; a script never needs them. A conflict in
                    // the API pins, the runtime or Revit's own directory still refuses.
                    if (priority >= 3) continue;
                    throw new InvalidOperationException("Ambiguous assembly " + group.Key);
                }
                result.Add(first.Path);
            }
            return result;
        }

        private string RunCSharpScript(UIApplication app, string code, string txName, bool transaction)
        {
            var ctx = new ScriptContext
            {
                UIApp = app,
                UIDoc = app.ActiveUIDocument,
                Doc   = app.ActiveUIDocument?.Document,
            };
            // Script execution needs an open model; the /open route opens one first.
            if (ctx.Doc == null) return JsonError("No active document. Open a model first with the open route.");

            // AgDR-0031 — pass EVERY loaded assembly as a reference, not a
            // hardcoded 6-entry list.  On .NET 8 (Revit 2025+) csc enforces
            // the reference-assembly model: `typeof(object).Assembly.Location`
            // returns `System.Private.CoreLib.dll` which does NOT satisfy
            // `System.Runtime`/`netstandard` facade requirements.  The whole
            // BCL has to be in the /r list.  AppDomain.CurrentDomain
            // .GetAssemblies() gives us every assembly Revit already loaded
            // — which on a live Revit process is the full BCL + RevitAPI +
            // every add-in.  Class of bug killed: any future runtime split
            // (net9, net10, etc.) doesn't break refs.
            var revitDllDir = Path.GetDirectoryName(typeof(Document).Assembly.Location);
            var extraRefs = new[] {
                Path.Combine(revitDllDir, "RevitAPI.dll"),
                Path.Combine(revitDllDir, "RevitAPIUI.dll"),
                // Loaded from verified bytes (reviewed /reload), Core has no
                // Location; scripts reference the installed file those bytes matched.
                string.IsNullOrEmpty(typeof(ScriptContext).Assembly.Location) ? _corePath
                    : typeof(ScriptContext).Assembly.Location,
            };
            // Filter out other RevitMCPCore* assemblies — after a /reload the
            // previous Core ALC may still be live in the domain (collectible
            // ALC unload is GC-deferred).  Letting csc see both copies trips
            // CS0433 ambiguous-ScriptContext.  The CURRENT Core is added
            // explicitly via typeof(ScriptContext) in extraRefs above.
            var selfAsm = typeof(ScriptContext).Assembly;
            var domainRefs = AppDomain.CurrentDomain.GetAssemblies()
                .Where(a => !a.IsDynamic && a != selfAsm
                            && !(a.FullName ?? "").StartsWith("RevitMCPCore",
                                StringComparison.Ordinal))
                .Select(a => { try { return a.Location; } catch { return null; } })
                .Where(p => !string.IsNullOrEmpty(p));
            List<string> refs;
            try
            {
                refs = SelectScriptReferences(extraRefs, domainRefs, revitDllDir,
                    Path.GetDirectoryName(typeof(object).Assembly.Location));
            }
            catch (InvalidOperationException ex)
            {
                return JsonError("Compiler reference conflict: " + ex.Message);
            }

            var usings = new[] {
                "System", "System.Collections.Generic", "System.Linq",
                "Autodesk.Revit.DB", "Autodesk.Revit.UI",
            };

            // Home-screen scripts have Doc/UIDoc = null. With a document open,
            // transaction:false explicitly admits application-level API calls.
            using (var tx = transaction && ctx.Doc != null ? new Transaction(ctx.Doc, txName) : null)
            {
                try
                {
                    if (tx != null)
                    {
                        var started = tx.Start();
                        if (started != TransactionStatus.Started)
                            return JsonError("Transaction did not start (" + started + "); the script was not run.");
                    }
                }
                catch (Exception ex) { return JsonError("Transaction start failed: " + ex.Message); }
                ScriptResult sr;
                bool templateRefused = false;
                EventHandler<Autodesk.Revit.DB.Events.DocumentOpeningEventArgs> guard = (sender, opening) =>
                {
                    if (!IsTemplatePath(opening.PathName)) return;
                    templateRefused = true;
                    opening.Cancel();
                };
                app.Application.DocumentOpening += guard;
                try
                {
                    sr = ScriptCompiler.CompileAndRun(
                        userCode: code,
                        ctx: ctx,
                        scriptContextFullName: "global::RevitMCPCore.ScriptContext",
                        references: refs,
                        usings: usings,
                        langVersion: "7.3");
                }
                catch (Exception ex)
                {
                    return JsonError((templateRefused ? "Opening Revit templates (.rte/.rft) from scripts is refused."
                        : "ScriptCompiler crash: " + ex.Message) + RollBackOutcome(tx));
                }
                finally { app.Application.DocumentOpening -= guard; }
                if (templateRefused)
                    return JsonError("Opening Revit templates (.rte/.rft) from scripts is refused." + RollBackOutcome(tx));
                if (sr.Status == "ok")
                {
                    if (tx != null && tx.HasStarted() && tx.GetStatus() == TransactionStatus.Started)
                    {
                        // Commit can fail without throwing: RolledBack (Revit rejected the
                        // change) or Pending (failure handling still open). Neither is success.
                        var committed = tx.Commit();
                        if (committed != TransactionStatus.Committed)
                            return JsonError(committed == TransactionStatus.Pending
                                ? "Revit has not completed the change (Pending); its outcome is unresolved."
                                : "Revit did not commit the change (" + committed + "); it was rolled back.");
                    }
                    var resultJson = SerializeResult(ctx.result ?? sr.Result);
                    return "{\"status\":\"ok\",\"result\":" + resultJson
                         + ",\"compiler\":\"subprocess_csc\""
                         + ",\"cache_hit\":" + (sr.CacheHit ? "true" : "false") + "}";
                }
                return "{\"status\":\"error\",\"error_code\":\"" + sr.Status
                     + "\",\"error\":\"" + JsonEscape((sr.Error ?? "unknown") + RollBackOutcome(tx)) + "\"}";
            }
        }

        // RollBack can also finish without throwing and without completing (Pending):
        // the caller must see the exact outcome next to the original error.
        private static string RollBackOutcome(Transaction tx)
        {
            if (tx == null || !tx.HasStarted()) return "";
            try
            {
                var rolledBack = tx.RollBack();
                return rolledBack == TransactionStatus.RolledBack ? ""
                    : "; rollback did not complete (" + rolledBack + "); the transaction outcome is unresolved";
            }
            catch (Exception rollback) { return "; rollback failed: " + rollback.Message; }
        }

        // ─── /screenshot ─────────────────────────────────────────

        private async Task<string> ScreenshotAsync(string body)
        {
            string outPath = @"C:\temp\revit_mcp_view.png";
            int width = 1920;
            try
            {
                if (!string.IsNullOrWhiteSpace(body))
                {
                    using var doc = JsonDocument.Parse(body);
                    if (doc.RootElement.TryGetProperty("output_path", out var p)) outPath = p.GetString() ?? outPath;
                    if (doc.RootElement.TryGetProperty("width_px", out var w)) width = w.GetInt32();
                }
            }
            catch (Exception ex) { return JsonError("Bad JSON: " + ex.Message); }

            var capturedOut = outPath;
            var capturedW = width;
            return await _submit(a =>
            {
                var app = (UIApplication)a;
                var doc = app.ActiveUIDocument?.Document;
                var view = app.ActiveUIDocument?.ActiveView;
                if (doc == null || view == null) return JsonError("No active view.");
                var dir = Path.GetDirectoryName(capturedOut);
                if (!string.IsNullOrEmpty(dir) && !Directory.Exists(dir)) Directory.CreateDirectory(dir);
                var opts = new ImageExportOptions
                {
                    ExportRange = ExportRange.SetOfViews,
                    HLRandWFViewsFileType = ImageFileType.PNG,
                    ImageResolution = ImageResolution.DPI_300,
                    PixelSize = capturedW,
                    FilePath = capturedOut,
                    ZoomType = ZoomFitType.FitToPage,
                };
                opts.SetViewsAndSheets(new List<ElementId> { view.Id });
                doc.ExportImage(opts);
                return "{\"status\":\"ok\",\"output_path\":\"" + JsonEscape(capturedOut)
                     + "\",\"view_name\":\"" + JsonEscape(view.Name) + "\"}";
            }).ConfigureAwait(false);
        }

        // ─── /reload ─────────────────────────────────────────────

        private async Task<string> ReloadAsync(string body)
        {
            string newCorePath = null;
            try
            {
                if (!string.IsNullOrWhiteSpace(body))
                {
                    using var doc = JsonDocument.Parse(body);
                    if (doc.RootElement.TryGetProperty("core_path", out var p))
                        newCorePath = p.GetString();
                }
            }
            catch (Exception ex) { return JsonError("Bad JSON: " + ex.Message); }
            if (string.IsNullOrEmpty(newCorePath))
                return JsonError("Missing 'core_path' in body.");
            // Only the installed Core, byte-identical to its reviewed pin
            // (shared/ReviewedCore.cs); any other path or bytes refuse.
            if (!ReviewedCore.Verify(newCorePath, _corePath, out var why))
                return JsonError("reload refused: " + why);
            if (ReloadTriggerForShim == null)
                return JsonError("No reload trigger wired (shim too old?)");

            // Schedule the swap AFTER this response is sent — invoking
            // ReloadTriggerForShim now would Stop() us mid-write.  Run
            // it on a thread-pool task with a tiny delay so the HTTP
            // response can flush first.
            var pathCapture = newCorePath;
            var trigger = ReloadTriggerForShim;
            _ = Task.Run(async () =>
            {
                await Task.Delay(150).ConfigureAwait(false);
                try { trigger(pathCapture); }
                catch (Exception ex) { _log("reload trigger ex: " + ex.Message); }
            });
            return "{\"status\":\"reloading\",\"core_path\":\"" + JsonEscape(newCorePath) + "\"}";
        }

        // ─── session registry (heartbeat + atomic file) ──────────

        private string WriteSessionFile(int port, string revitVersion)
        {
            var dir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                                   "ArchHub", "sessions");
            Directory.CreateDirectory(dir);
            int pid = Process.GetCurrentProcess().Id;
            var path = Path.Combine(dir, "revit-" + pid + ".json");
            WriteSessionJson(path, port, revitVersion, pid, false);
            return path;
        }

        private void HeartbeatTick()
        {
            if (string.IsNullOrEmpty(_sessionFile)) return;
            try
            {
                WriteSessionJson(_sessionFile, _port, _revitVersion,
                                 Process.GetCurrentProcess().Id, true);
            }
            catch { }
        }

        private void WriteSessionJson(string path, int port, string ver, int pid, bool hb)
        {
            var sb = new StringBuilder(256);
            sb.Append('{');
            sb.Append("\"session_id\":\"revit-").Append(pid).Append("\",");
            sb.Append("\"family\":\"revit\",");
            sb.Append("\"pid\":").Append(pid).Append(',');
            sb.Append("\"port\":").Append(port).Append(',');
            sb.Append("\"version\":\"").Append(JsonEscape(ver)).Append("\",");
            sb.Append("\"core_sha\":\"").Append(JsonEscape(_coreSha)).Append("\",");
            sb.Append("\"started_at\":\"").Append(DateTime.UtcNow.ToString("o")).Append("\",");
            sb.Append("\"last_heartbeat\":\"").Append(DateTime.UtcNow.ToString("o")).Append("\",");
            sb.Append("\"heartbeat\":").Append(hb ? "true" : "false");
            sb.Append('}');
            var tmp = path + ".tmp";
            File.WriteAllText(tmp, sb.ToString(), new UTF8Encoding(false));
            try
            {
                if (File.Exists(path)) File.Replace(tmp, path, null);
                else File.Move(tmp, path);
            }
            catch
            {
                File.Copy(tmp, path, overwrite: true);
                try { File.Delete(tmp); } catch { }
            }
        }

        // ─── helpers ─────────────────────────────────────────────

        private static string SerializeResult(object value)
        {
            if (value == null) return "null";
            try { return JsonSerializer.Serialize(value,
                new JsonSerializerOptions { WriteIndented = false, MaxDepth = 8 }); }
            catch { return "\"" + JsonEscape(value.ToString()) + "\""; }
        }

        public static string JsonEscape(string s)
        {
            if (s == null) return "";
            var sb = new StringBuilder(s.Length + 8);
            foreach (var c in s)
            {
                switch (c)
                {
                    case '\\': sb.Append("\\\\"); break;
                    case '\"': sb.Append("\\\""); break;
                    case '\n': sb.Append("\\n"); break;
                    case '\r': sb.Append("\\r"); break;
                    case '\t': sb.Append("\\t"); break;
                    default:
                        if (c < 0x20) sb.AppendFormat("\\u{0:X4}", (int)c);
                        else sb.Append(c);
                        break;
                }
            }
            return sb.ToString();
        }

        public static string JsonError(string msg) =>
            "{\"status\":\"error\",\"error\":\"" + JsonEscape(msg) + "\"}";
    }
}
