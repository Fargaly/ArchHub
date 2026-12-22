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

                case "/exec-binding":
                    if (method != "POST") return JsonError("Use POST for /exec-binding.");
                    return await ExecAsync(body, approvalProbe: true).ConfigureAwait(false);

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
            string path = null, view = null, region = null;
            Guid projectGuid = Guid.Empty, modelGuid = Guid.Empty;
            bool cloud = false, keepUnsubmitted = false;
            try
            {
                using var json = JsonDocument.Parse(body);
                var root = json.RootElement;
                cloud = root.TryGetProperty("project_guid", out _) || root.TryGetProperty("model_guid", out _) || root.TryGetProperty("region", out _);
                if (cloud)
                {
                    if (root.TryGetProperty("path", out _)) return OpenResult(null, "Supply 'path' or cloud GUIDs, not both.");
                    if (!root.TryGetProperty("project_guid", out var p) || !Guid.TryParse(p.GetString(), out projectGuid) || projectGuid == Guid.Empty
                        || !root.TryGetProperty("model_guid", out var m) || !Guid.TryParse(m.GetString(), out modelGuid) || modelGuid == Guid.Empty
                        || !root.TryGetProperty("region", out var r) || string.IsNullOrWhiteSpace(region = r.GetString()))
                        return OpenResult(null, "Cloud open requires valid 'project_guid', 'model_guid' and 'region'.");
#if !REVIT2022_OR_GREATER
                    return OpenResult(null, "Cloud /open requires Revit 2022 or later.");
#endif
                }
                else
                {
                    path = root.GetProperty("path").GetString();
                    if (string.IsNullOrWhiteSpace(path)) return OpenResult(null, "Missing 'path'.");
                    if (IsTemplatePath(path)) return OpenResult(null, "Opening Revit templates (.rte/.rft) is refused.");
                }
                if (root.TryGetProperty("unsubmitted_changes", out var unsubmitted))
                {
                    if (!cloud || unsubmitted.ValueKind != JsonValueKind.String || unsubmitted.GetString() != "keep")
                        return OpenResult(null, "Only cloud /open accepts unsubmitted_changes:'keep'.");
                    keepUnsubmitted = true;
                }
                if (json.RootElement.TryGetProperty("activate", out var activate) && !activate.GetBoolean())
                    return OpenResult(null, "/open requires activate:true.");
                if (json.RootElement.TryGetProperty("view", out var v)) view = v.GetString();
            }
            catch (Exception ex) { return OpenResult(null, "Bad JSON: " + ex.Message); }
            return await _submit(a =>
            {
                UIDocument opened = null;
                var app = (UIApplication)a;
                EventHandler<Autodesk.Revit.UI.Events.DialogBoxShowingEventArgs> dialog = null;
                if (cloud && keepUnsubmitted)
                {
                    dialog = (sender, e) =>
                    {
                        if (e.DialogId == "TaskDialog_Unsubmitted_Changes") e.OverrideResult(1001);
                    };
                    app.DialogBoxShowing += dialog;
                }
                try
                {
                    ModelPath modelPath;
#if REVIT2022_OR_GREATER
                    modelPath = cloud ? ModelPathUtils.ConvertCloudGUIDsToCloudPath(region, projectGuid, modelGuid)
                        : ModelPathUtils.ConvertUserVisiblePathToModelPath(path);
#else
                    modelPath = ModelPathUtils.ConvertUserVisiblePathToModelPath(path);
#endif
                    using (modelPath)
                    using (var options = new OpenOptions())
                    {
#if REVIT2022_OR_GREATER
                        if (cloud) opened = app.OpenAndActivateDocument(modelPath, options, false, new CloudOpenCallback());
                        else opened = app.OpenAndActivateDocument(modelPath, options, false);
#else
                        opened = app.OpenAndActivateDocument(modelPath, options, false);
#endif
                    }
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
                finally { app.DialogBoxShowing -= dialog; }
            }).ConfigureAwait(false);
        }

#if REVIT2022_OR_GREATER
        private sealed class CloudOpenCallback : IOpenFromCloudCallback
        {
            public OpenConflictResult OnOpenConflict(OpenConflictScenario scenario) =>
                scenario == OpenConflictScenario.OutOfDate ? OpenConflictResult.KeepLocalChanges : OpenConflictResult.Cancel;
        }
#endif

        private static bool IsTemplatePath(string path) =>
            string.Equals(Path.GetExtension(path), ".rte", StringComparison.OrdinalIgnoreCase) ||
            string.Equals(Path.GetExtension(path), ".rft", StringComparison.OrdinalIgnoreCase);

        private static string OpenResult(UIDocument opened, string error) =>
            JsonSerializer.Serialize(new {
                status = error == null ? "ok" : "error", title = opened?.Document.Title,
                path = opened?.Document.PathName, active_view = opened?.ActiveView?.Name, error
            });

        // ─── /exec ───────────────────────────────────────────────

        private async Task<string> ExecAsync(string body, bool approvalProbe = false)
        {
            string code = null, txName = "MCP exec";
            bool transaction = true;
            EffectReceipt receipt;
            try
            {
                using var doc = JsonDocument.Parse(string.IsNullOrWhiteSpace(body) ? "{}" : body);
                foreach (var flag in new[] { "preview", "dry_run", "dryRun" })
                    if (doc.RootElement.TryGetProperty(flag, out var preview)
                        && preview.ValueKind != JsonValueKind.False && preview.ValueKind != JsonValueKind.Null)
                        return JsonError("A preview or dry run cannot execute in the live Revit host.");
                code = doc.RootElement.TryGetProperty("code", out var c) ? c.GetString() : null;
                txName = doc.RootElement.TryGetProperty("transaction_name", out var t)
                            ? t.GetString() : "MCP exec";
                if (doc.RootElement.TryGetProperty("transaction", out var mode)) transaction = mode.GetBoolean();
                receipt = ReadReceipt(doc.RootElement);  // any "hold_effects" a caller sends is ignored: always on
            }
            catch (Exception ex) { return JsonError("Bad JSON: " + ex.Message); }
            if (string.IsNullOrEmpty(code)) return JsonError("Missing 'code'.");
            if ((code.Contains("OpenDocumentFile") || code.Contains("OpenAndActivateDocument")) &&
                System.Text.RegularExpressions.Regex.IsMatch(code, @"\.r(?:te|ft)\b",
                    System.Text.RegularExpressions.RegexOptions.IgnoreCase))
                return JsonError("Opening Revit templates (.rte/.rft) from scripts is refused.");

            var w = new EffectWindow();
            var codeSha = CodeSha256(code);
            var answer = await _submit(a =>
            {
                var ran = approvalProbe ? ScriptBinding((UIApplication)a, codeSha, transaction)
                    : RunHeld((UIApplication)a, code, codeSha, txName, transaction, receipt, w);
                Interlocked.CompareExchange(ref w.State, 1, 0);  // finished (any path) unless the watchdog already won
                return ran;
            }).ConfigureAwait(false);
            // The 30 s watchdog answered while the script still runs: the run is marked unknown, and when it
            // returns it is rolled back (RunHeld sees State 2). ArchHub gets one card instead of a silent commit.
            if (Interlocked.CompareExchange(ref w.State, 2, 0) == 0)
                return JsonSerializer.Serialize(new {
                    status = "held", held = "risky-action", host = "Revit", deleted_count = 0, categories = new object[0],
                    attempted = new string[0], unverified = true, abandoned = true, rolled_back = false,
                    code_sha256 = codeSha, stalled = answer });
            return answer;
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

        // ─── effect check (B11: judge what an agent's run DID; it catches mistakes, not hostile code) ───
        // ON BY DEFAULT for every /exec. Only an approval receipt for this exact run (same code sha256, same model,
        // within the approved counts) lifts it; a caller cannot switch it off.
        // - Every open model gets a TransactionGroup; a held run rolls all of them back.
        // - DocumentChanged collects deletes per model; a commit with no change signal is "unverified" and held.
        // - Save, save-as, sync and close are attributed by CALL SITE: the Revit save method's caller frame is the
        //   agent script's generated code (ArchHub.Generated_*). Only those are cancelled (pre-event) or recorded
        //   (Revit itself refuses a save while a group is open; FirstChanceException sees that refusal). His own
        //   save, sync or close, from any other origin and at any time, is never touched.
        // - FailuresProcessing and DialogBoxShowing inside the window are always answered Cancel / roll back.
        // - PostCommand, ExternalEvent and event subscriptions would run after the window: held up front, never run.
        // A held run comes back as {held:"risky-action", ...}; ArchHub turns it into one card. No Revit dialog.
        private static string _effectRun;

        public sealed class EffectReceipt
        {
            public string CodeSha256, DocumentPath, DocumentTitle, DocumentVersion, DocumentIncarnation, ApprovalId;
            public int DeletedCount;
            public bool ScriptScope, Transaction;
            public List<string> Attempted = new List<string>();
            public List<SaveTarget> Targets = new List<SaveTarget>();  // the exact models his Approve covers
            public List<BoundModel> Bound = new List<BoundModel>();    // the exact elements, per model, his card showed
        }

        // One model's deletes as the card showed them: the model (path, title, open object, version before the run)
        // and the exact element ids. An approved run may delete only these, in only this model (Codex 712a6a8b959c).
        public sealed class BoundModel
        {
            public string Path, Title, Incarnation, Version;
            public HashSet<string> Ids = new HashSet<string>();
        }

        // A save the script itself attempted, with the model it targeted (Path null: Revit did not say which).
        public sealed class SaveTarget
        {
            public string Kind, Path, Title, Version, Incarnation;
            public Document Doc;
            public bool Same(SaveTarget o) => o != null && Path != null && Kind == o.Kind && Path == o.Path && Title == o.Title;
            public object Json() => new { kind = Kind, path = Path, title = Title, version = Version, incarnation = Incarnation };
        }

        public sealed class EffectWindow
        {
            public readonly string RunId = Guid.NewGuid().ToString("N");
            public readonly List<KeyValuePair<Document, ElementId>> Deleted = new List<KeyValuePair<Document, ElementId>>();
            public readonly List<string> Attempted = new List<string>();
            public readonly List<SaveTarget> Targets = new List<SaveTarget>();
            public readonly List<string> Failures = new List<string>();
            public readonly List<string> Dialogs = new List<string>();
            public int Changes;        // DocumentChanged events seen in the window
            public bool Unverified;    // the run committed but Revit reported no change: the effect is unknown
            public int State;          // 0 running, 1 decided by the run, 2 abandoned by the 30 s watchdog
            public Func<Document, ElementId, bool> Approved = (doc, id) => false;  // a delete his card showed, exactly
            public string Reason;      // why his approval did not cover this run, in plain words
            public readonly List<string> NotUndone = new List<string>();  // models whose changes could not be undone
            public readonly Dictionary<Document, string> FirstVersion = new Dictionary<Document, string>();
            public readonly List<Document> OpenedMidRun = new List<Document>();   // no group: the run is held
            public readonly HashSet<Document> ChangedDocs = new HashSet<Document>();
            public bool Live => _effectRun == RunId;
            public int DeletedCount => Deleted.Select(d => d.Value.ToString() + "@" + (d.Key?.PathName ?? "")).Distinct().Count();
            public bool Held => Deleted.Any(d => !Approved(d.Key, d.Value)) || Attempted.Count > 0 || Failures.Count > 0
                                || Dialogs.Count > 0 || Unverified;
        }

        private static readonly string[] SaveCalls = { "Save", "SaveAs", "SynchronizeWithCentral", "Close", "SaveAndClose" };

        // The kind of save the agent script itself invoked on this stack, or null (any other origin is his or Revit's).
        public static string ScriptSaveCall(System.Diagnostics.StackFrame[] frames)
        {
            for (int i = 0; i + 1 < frames.Length; i++)
            {
                var method = frames[i].GetMethod();
                var type = method?.DeclaringType?.FullName;
                if (type != "Autodesk.Revit.DB.Document" && type != "Autodesk.Revit.UI.UIDocument") continue;
                if (Array.IndexOf(SaveCalls, method.Name) < 0) continue;
                var caller = frames[i + 1].GetMethod()?.DeclaringType?.Namespace ?? "";
                if (!caller.StartsWith("ArchHub.Generated_", StringComparison.Ordinal)) continue;
                return method.Name == "SaveAs" ? "save-as" : method.Name == "SynchronizeWithCentral" ? "sync"
                    : method.Name == "Save" ? "save" : "close";
            }
            return null;
        }

        private static string ScriptSaveCallHere() =>
            ScriptSaveCall(new System.Diagnostics.StackTrace(false).GetFrames() ?? new System.Diagnostics.StackFrame[0]);

        // Calls that run after the window closes (so outside its protection): held before the script runs.
        public static string DeferredCall(string code) =>
            System.Text.RegularExpressions.Regex.IsMatch(code ?? "",
                @"\bPostCommand\b|\bExternalEvent\s*\.\s*Create\b|\b(?:Idling|DocumentChanged|DocumentOpened|DocumentClosing|"
                + @"DocumentClosed|DocumentSaving|DocumentSaved|DocumentSavingAs|DocumentSavedAs|ViewActivated|ApplicationClosing|"
                + @"FailuresProcessing|DialogBoxShowing|DocumentSynchronizingWithCentral)\s*\+=") ? "deferred call" : null;

        public static string CodeSha256(string code)
        {
            using (var sha = System.Security.Cryptography.SHA256.Create())
                return string.Concat(sha.ComputeHash(Encoding.UTF8.GetBytes(code ?? "")).Select(b => b.ToString("x2")));
        }

        // Revit 2023+: Document.GetDocumentVersion(doc).VersionGUID; older Revit has no version (null).
        // Revit 2023+: GetDocumentVersion's VersionGUID plus NumberOfSaves (Autodesk: the GUID alone does not identify
        // a version). Null when Revit has no version API or the lookup fails: a null never compares equal (fail closed).
        private static string DocumentVersion(Document d)
        {
            try
            {
                var get = typeof(Document).GetMethod("GetDocumentVersion", BindingFlags.Public | BindingFlags.Static);
                var version = get?.Invoke(null, new object[] { d });
                var guid = version?.GetType().GetProperty("VersionGUID")?.GetValue(version)?.ToString();
                var saves = version?.GetType().GetProperty("NumberOfSaves")?.GetValue(version)?.ToString();
                return string.IsNullOrEmpty(guid) || string.IsNullOrEmpty(saves) ? null : guid + "#" + saves;
            }
            catch (Exception ex)
            {   // a lookup error is null (it never compares equal, nothing is saved); its cause is kept for the log
                VersionLookupError = ex.GetType().Name + ": " + ex.Message;
                return null;
            }
        }
        public static string VersionLookupError;
        private static bool VersionApi =>
            typeof(Document).GetMethod("GetDocumentVersion", BindingFlags.Public | BindingFlags.Static) != null;

        // One token per open model OBJECT (per open, kept while it stays open): a close and reopen is a new token,
        // so an approval never follows a model that was closed and opened again since the card.
        private static readonly System.Runtime.CompilerServices.ConditionalWeakTable<Document, string> _incarnations =
            new System.Runtime.CompilerServices.ConditionalWeakTable<Document, string>();
        private static string Incarnation(Document d) => d == null ? null : _incarnations.GetValue(d, _ => Guid.NewGuid().ToString("N"));

        // Approval ids the bridge has already honoured: a receipt is good for exactly one run.
        private static readonly HashSet<string> _usedApprovals = new HashSet<string>();
        private static bool SameVersion(string approved, string now) => approved != null && now != null && approved == now;

        // A receipt is ArchHub's word that he approved one run: its exact JSON text plus hex HMAC-SHA256(bridge secret,
        // "archhub-effects-receipt|" + text) (host_brokers.signed_receipt). The request signature only proves ArchHub
        // sent the body, so a receipt without a MAC that verifies is no receipt: the run is judged and held as usual.
        private const string ReceiptLabel = "archhub-effects-receipt|";

        private static EffectReceipt ReadReceipt(JsonElement root)
        {
            if (!root.TryGetProperty("effects_receipt", out var signedText) || signedText.ValueKind != JsonValueKind.String ||
                !root.TryGetProperty("effects_receipt_mac", out var given) || given.ValueKind != JsonValueKind.String)
                return null;
            var text = signedText.GetString();
            var secret = BridgeAuth.SecretReader();
            if (string.IsNullOrEmpty(secret)) return null;
            string expected;
            using (var mac = new System.Security.Cryptography.HMACSHA256(Encoding.UTF8.GetBytes(secret)))
                expected = string.Concat(mac.ComputeHash(Encoding.UTF8.GetBytes(ReceiptLabel + text)).Select(b => b.ToString("x2")));
            if (!BridgeAuth.FixedTimeEquals(given.GetString(), expected)) return null;
            using var parsed = JsonDocument.Parse(text);
            return ReadReceiptFields(parsed.RootElement.Clone());
        }

        private static EffectReceipt ReadReceiptFields(JsonElement r)
        {
            if (r.ValueKind != JsonValueKind.Object) return null;
            string Text(JsonElement e, string key) =>
                e.ValueKind == JsonValueKind.Object && e.TryGetProperty(key, out var v) && v.ValueKind == JsonValueKind.String ? v.GetString() : null;
            var document = r.TryGetProperty("document", out var d) ? d : default;
            var receipt = new EffectReceipt {
                CodeSha256 = Text(r, "code_sha256"), DocumentPath = Text(document, "path"),
                DocumentTitle = Text(document, "title"), DocumentVersion = Text(document, "version"),
                DocumentIncarnation = Text(document, "incarnation"), ApprovalId = Text(r, "approval_id"),
                DeletedCount = r.TryGetProperty("deleted_count", out var n) && n.ValueKind == JsonValueKind.Number ? n.GetInt32() : 0,
                ScriptScope = r.TryGetProperty("script_scope", out var scope) && scope.ValueKind == JsonValueKind.True,
                Transaction = !r.TryGetProperty("transaction", out var tx) || tx.ValueKind == JsonValueKind.True };
            if (r.TryGetProperty("attempted", out var a) && a.ValueKind == JsonValueKind.Array)
                receipt.Attempted.AddRange(a.EnumerateArray().Where(x => x.ValueKind == JsonValueKind.String).Select(x => x.GetString()));
            if (r.TryGetProperty("targets", out var ts) && ts.ValueKind == JsonValueKind.Array)
                receipt.Targets.AddRange(ts.EnumerateArray().Where(x => x.ValueKind == JsonValueKind.Object).Select(x =>
                    new SaveTarget { Kind = Text(x, "kind"), Path = Text(x, "path"), Title = Text(x, "title"),
                                     Version = Text(x, "version"), Incarnation = Text(x, "incarnation") }));
            if (r.TryGetProperty("bound", out var bound) && bound.ValueKind == JsonValueKind.Object &&
                bound.TryGetProperty("deleted", out var models) && models.ValueKind == JsonValueKind.Array)
                foreach (var m in models.EnumerateArray().Where(x => x.ValueKind == JsonValueKind.Object))
                {
                    var model = new BoundModel { Path = Text(m, "path"), Title = Text(m, "title"),
                                                 Incarnation = Text(m, "incarnation"), Version = Text(m, "version") };
                    if (m.TryGetProperty("ids", out var ids) && ids.ValueKind == JsonValueKind.Array)
                        foreach (var id in ids.EnumerateArray().Where(x => x.ValueKind == JsonValueKind.String)) model.Ids.Add(id.GetString());
                    receipt.Bound.Add(model);
                }
            return receipt;
        }

        // The receipt covers this exact script on this exact open model: path, title, incarnation and version
        // (GUID + saves). Without a version API the bridge cannot bind an approved run and refuses it.
        private static bool Covers(EffectReceipt receipt, string codeSha, Document doc)
        {
            if (receipt == null || receipt.CodeSha256 != codeSha || receipt.DocumentPath != (doc.PathName ?? "")
                || receipt.DocumentTitle != doc.Title || receipt.DocumentIncarnation == null
                || receipt.DocumentIncarnation != Incarnation(doc)) return false;
            return VersionApi && SameVersion(receipt.DocumentVersion, DocumentVersion(doc));
        }

        public const string ReplayRefused = "ArchHub does not repeat a held run in Revit; do it in Revit yourself or split the script";

        // Read only: snapshot the active open model for a signed upfront script approval. No script or group runs.
        private static string ScriptBinding(UIApplication app, string codeSha, bool transaction)
        {
            var doc = app.ActiveUIDocument?.Document;
            if (doc == null) return JsonError("No active document.");
            if (_effectRun != null) return JsonError("Another agent run is still active in Revit; this one was not run.");
            var model = new { path = doc.PathName ?? "", title = doc.Title,
                incarnation = Incarnation(doc), version = DocumentVersion(doc), ids = new string[0] };
            if (model.version == null) return JsonError("ArchHub could not read the model's version; nothing was run.");
            return JsonSerializer.Serialize(new { status = "ok", effects = new {
                code_sha256 = codeSha, document = model, script_scope = true, transaction,
                attempted = new[] { "save" }, bound = new { deleted = new[] { model } },
                targets = new[] { new SaveTarget { Kind = "save", Path = model.path, Title = model.title,
                    Incarnation = model.incarnation, Version = model.version }.Json() } } });
        }

        private string RunHeld(UIApplication app, string code, string codeSha, string txName, bool transaction,
                               EffectReceipt receipt, EffectWindow w)
        {
            var active = app.ActiveUIDocument?.Document;
            if (active == null) return RunCSharpScript(app, code, txName, transaction);  // refuses: no model open
            if (_effectRun != null)
                return JsonError("Another agent run is still active in Revit; this one was not run.");
            // A receipt is good for one run: it needs its approval id, and an id already honoured is no approval.
            bool reused = receipt != null && (string.IsNullOrEmpty(receipt.ApprovalId) || _usedApprovals.Contains(receipt.ApprovalId));
            bool approved = !reused && Covers(receipt, codeSha, active)
                && (!receipt.ScriptScope || receipt.Transaction == transaction);
            if (approved) _usedApprovals.Add(receipt.ApprovalId);  // consumed now, whatever this run then does
            if (reused && receipt.CodeSha256 == codeSha)
                w.Reason = "this approval was already used for one run; nothing more was done";
            // What his Approve covers for this exact script on this model. An approved run is still judged in full:
            // deletes beyond the approved count, or anything not approved, make a new card.
            var approvedKinds = approved ? receipt.Attempted : new List<string>();
            if (!approved && !reused && receipt != null && receipt.CodeSha256 == codeSha)
                w.Reason = receipt.DocumentPath != (active.PathName ?? "") || receipt.DocumentTitle != active.Title
                    ? "this is not the model you approved; nothing was saved"
                    : receipt.DocumentIncarnation != Incarnation(active)
                        ? "the model was closed and opened again since you were asked; nothing was saved"
                    : VersionApi && DocumentVersion(active) == null
                        ? "ArchHub could not read the model's version; nothing was saved"
                    : "the model changed since you were asked; nothing was saved";
            // A receipt that does not cover this exact run (another script, model or version, or already used) is no
            // partial approval: nothing runs, so no change at all is kept under it (Codex 853be2354b30, fail closed).
            if (receipt != null && !approved)
            {
                w.Reason = w.Reason ?? "this approval does not match this run; nothing was run";
                w.State = 1;
                return HeldJson(active, w, codeSha, false);
            }
            var deferred = approvedKinds.Contains("deferred call") ? null : DeferredCall(code);
            if (deferred != null)
            {
                w.Attempted.Add(deferred);
                w.State = 1;
                return HeldJson(active, w, codeSha, false);
            }
            // An approved run may delete exactly the elements his card showed, each in the model it showed it in (the
            // same open model object, the same version before the run); any other delete, or another model, is held.
            if (approved)
                w.Approved = (doc, id) => doc != null && receipt.Bound.Any(b => b.Incarnation != null
                    && b.Incarnation == Incarnation(doc) && b.Path == (doc.PathName ?? "") && b.Title == doc.Title
                    && (!VersionApi || SameVersion(b.Version, w.FirstVersion.TryGetValue(doc, out var v) ? v : null))
                    && (receipt.ScriptScope || b.Ids.Contains(id.ToString())));
            var groups = new List<KeyValuePair<Document, TransactionGroup>>();
            var created = new HashSet<Document>();
            try
            {
                // Fail closed: every open model gets its group, or nothing runs (a model without one keeps its deletes).
                foreach (Document open in app.Application.Documents)
                {
                    if (open == null || open.IsLinked) continue;
                    var group = new TransactionGroup(open, txName);
                    bool started = false;
                    try { started = group.Start() == TransactionStatus.Started; }
                    catch (Exception ex) { _log("Effect check: no group on " + open.Title + ": " + ex.Message); }
                    if (started) { groups.Add(new KeyValuePair<Document, TransactionGroup>(open, group)); continue; }
                    group.Dispose();
                    w.Attempted.Add("change a model ArchHub could not protect");
                    w.Reason = "ArchHub could not protect the open model \"" + open.Title + "\", so nothing was run";
                    w.State = 1;
                    return HeldJson(active, w, codeSha, false);  // the finally rolls back the groups already started
                }

                int uiThread = Thread.CurrentThread.ManagedThreadId;
                // Each model's version as the run first saw it (before the run's own changes): a save target is
                // bound to it, so his Approve never saves a model that was reloaded or changed since the card.
                var firstVersion = w.FirstVersion;
                foreach (var g in groups) firstVersion[g.Key] = DocumentVersion(g.Key);
                var initiallyModified = new HashSet<Document>(groups.Where(g => g.Key.IsModified).Select(g => g.Key));
                void Target(string kind, Document doc)
                {
                    w.Targets.Add(new SaveTarget { Kind = kind, Doc = doc, Path = doc?.PathName ?? (doc == null ? null : ""),
                        Title = doc?.Title, Incarnation = Incarnation(doc), Version = doc == null ? null
                            : firstVersion.TryGetValue(doc, out var v) ? v : (firstVersion[doc] = DocumentVersion(doc)) });
                }
                void Stop(string kind, Autodesk.Revit.DB.Events.RevitAPIPreEventArgs e, Document doc)
                {
                    if (!w.Live || ScriptSaveCallHere() == null) return;  // not the script's own call: never cancelled
                    // Even an approved save is deferred: ArchHub does it after the run stayed within its approval.
                    if (!approvedKinds.Contains(kind)) w.Attempted.Add(kind);
                    Target(kind, doc);
                    if (e.Cancellable) e.Cancel();
                }
                EventHandler<Autodesk.Revit.DB.Events.DocumentOpenedEventArgs> opened = (s, e) =>
                {
                    if (!w.Live || e.Document == null) return;
                    if (!firstVersion.ContainsKey(e.Document)) firstVersion[e.Document] = DocumentVersion(e.Document);
                    // A model opened mid-run has no group: the run is held, whatever his approval says, and the model
                    // is closed unsaved if the run changed it (Codex 712a6a8b959c; design owner: no exceptions).
                    if (e.Document.IsLinked) return;
                    w.OpenedMidRun.Add(e.Document);
                    w.Attempted.Add("open a model");
                };
                EventHandler<Autodesk.Revit.DB.Events.DocumentChangedEventArgs> changed = (s, e) =>
                {
                    if (!w.Live) return;
                    w.Changes++;
                    if (e.GetDocument() != null) w.ChangedDocs.Add(e.GetDocument());
                    if (e.Operation == Autodesk.Revit.DB.Events.UndoOperation.TransactionCommitted)
                        foreach (var id in e.GetDeletedElementIds())
                            w.Deleted.Add(new KeyValuePair<Document, ElementId>(e.GetDocument(), id));
                };
                EventHandler<Autodesk.Revit.DB.Events.DocumentCreatedEventArgs> documentCreated = (s, e) =>
                {
                    if (!w.Live || e.Document == null || e.Document.IsLinked) return;
                    created.Add(e.Document);
                    w.OpenedMidRun.Add(e.Document);
                    w.Attempted.Add("create a model");
                };
                EventHandler<Autodesk.Revit.DB.Events.DocumentSavingEventArgs> saving = (s, e) => Stop("save", e, e.Document);
                EventHandler<Autodesk.Revit.DB.Events.DocumentSavingAsEventArgs> savingAs = (s, e) => Stop("save-as", e, e.Document);
                EventHandler<Autodesk.Revit.DB.Events.DocumentSynchronizingWithCentralEventArgs> syncing = (s, e) => Stop("sync", e, e.Document);
                EventHandler<Autodesk.Revit.DB.Events.DocumentClosingEventArgs> closing = (s, e) => Stop("close", e, e.Document);
                EventHandler<Autodesk.Revit.DB.Events.FailuresProcessingEventArgs> failures = (s, e) =>
                {
                    if (!w.Live) return;
                    var accessor = e.GetFailuresAccessor();
                    var messages = accessor.GetFailureMessages();
                    if (messages.Count == 0) return;
                    foreach (var message in messages) w.Failures.Add(message.GetDescriptionText());
                    var options = accessor.GetFailureHandlingOptions();
                    options.SetClearAfterRollback(true);  // rolled back silently: never a warning dialog
                    accessor.SetFailureHandlingOptions(options);
                    e.SetProcessingResult(FailureProcessingResult.ProceedWithRollBack);
                };
                EventHandler<Autodesk.Revit.UI.Events.DialogBoxShowingEventArgs> dialog = (s, e) =>
                {
                    if (!w.Live) return;
                    w.Dialogs.Add(string.IsNullOrEmpty(e.DialogId) ? "dialog" : e.DialogId);
                    e.OverrideResult(2);  // IDCANCEL / TaskDialogResult.Cancel: never OK, never Revit's default button
                };
                EventHandler<System.Runtime.ExceptionServices.FirstChanceExceptionEventArgs> refused = (s, e) =>
                {
                    if (!w.Live || Thread.CurrentThread.ManagedThreadId != uiThread) return;
                    if (e.Exception.GetType().Name == "OperationCanceledException") return;  // our own cancel, already recorded
                    var kind = ScriptSaveCallHere();  // Revit refused the script's own save (a group is open)
                    if (kind == null) return;
                    if (!approvedKinds.Contains(kind)) w.Attempted.Add(kind);
                    // Revit raised no event, so it did not say which model: only a lone open model is certain. Never
                    // inferred from an earlier approval (Codex eef2c0dff28c): an unknown target is never saved.
                    var open = groups.Select(g => g.Key).ToList();
                    Target(kind, open.Count == 1 ? open[0] : null);
                };

                string answer;
                var revit = app.Application;
                try
                {
                    _effectRun = w.RunId;
                    revit.DocumentChanged += changed;
                    revit.DocumentSaving += saving;
                    revit.DocumentSavingAs += savingAs;
                    revit.DocumentSynchronizingWithCentral += syncing;
                    revit.DocumentClosing += closing;
                    revit.DocumentOpened += opened;
                    revit.DocumentCreated += documentCreated;
                    revit.FailuresProcessing += failures;
                    app.DialogBoxShowing += dialog;
                    AppDomain.CurrentDomain.FirstChanceException += refused;
                    answer = RunCSharpScript(app, code, txName, transaction);
                }
                finally
                {
                    _effectRun = null;
                    revit.DocumentChanged -= changed;
                    revit.DocumentSaving -= saving;
                    revit.DocumentSavingAs -= savingAs;
                    revit.DocumentSynchronizingWithCentral -= syncing;
                    revit.DocumentClosing -= closing;
                    revit.DocumentOpened -= opened;
                    revit.DocumentCreated -= documentCreated;
                    revit.FailuresProcessing -= failures;
                    app.DialogBoxShowing -= dialog;
                    AppDomain.CurrentDomain.FirstChanceException -= refused;
                }
                // No signal is not "no effect": a wrapper commit or a dirty protected model may hide changes.
                // A successful empty export transaction is not a model change. Only a clean, unchanged version
                // in EVERY protected model proves this without DocumentChanged; dirty/unknown models stay held.
                bool noModelChange = groups.All(g => !g.Key.IsModified
                    && w.FirstVersion.TryGetValue(g.Key, out var before)
                    && SameVersion(before, DocumentVersion(g.Key)));
                bool committed = (transaction && answer.StartsWith("{\"status\":\"ok\"", StringComparison.Ordinal))
                                 || groups.Any(g => g.Key.IsModified && !initiallyModified.Contains(g.Key));
                if (committed && w.Changes == 0 && !noModelChange
                    && !(approved && receipt.ScriptScope && groups.Count == 1)) w.Unverified = true;
                if (approved && receipt.ScriptScope && w.ChangedDocs.Any(d => !ReferenceEquals(d, active)))
                    w.Attempted.Add("change an unapproved model");
                bool abandoned = Interlocked.CompareExchange(ref w.State, 1, 0) != 0;  // the watchdog answered first
                // The script's own save attempts were stopped inside the window; the approved ones are done below,
                // each on exactly the model it targeted.
                var approvedTargets = w.Targets.Where(t => approvedKinds.Contains(t.Kind)).ToList();
                if (!w.Held && !abandoned)
                {
                    foreach (var g in groups)
                    {
                        var kept = g.Value.Assimilate();
                        if (kept != TransactionStatus.Committed)
                            return JsonError("Revit did not keep the run (" + kept + "); its outcome is unresolved.");
                    }
                    return approvedTargets.Count == 0 ? answer
                        : DoApproved(app.Application, approvedTargets, receipt.Targets, w.FirstVersion, answer);
                }
                foreach (var g in groups)
                {
                    var undone = g.Value.RollBack();
                    if (undone != TransactionStatus.RolledBack)
                        return JsonError("The run was held and its rollback did not complete (" + undone + "); check the model.");
                }
                // New documents have no group and must be discarded even without a DocumentChanged signal.
                // An existing model opened mid-run is closed only if the run changed it.
                var closed = new HashSet<Document>();
                foreach (var d in w.OpenedMidRun.Distinct().Where(d => created.Contains(d) || w.ChangedDocs.Contains(d)))
                {
                    try { if (d.Close(false)) closed.Add(d); }
                    catch (Exception ex) { _log("Effect check: closing " + d.Title + " unsaved failed: " + ex.Message); }
                }
                w.NotUndone.AddRange(w.ChangedDocs.Concat(created).Where(d => !closed.Contains(d) && !groups.Any(g => ReferenceEquals(g.Key, d)))
                    .Select(d => d.Title).Distinct());
                return HeldJson(active, w, codeSha, true);
            }
            finally
            {
                foreach (var g in groups)  // every early return still closes every group
                {
                    try { if (g.Value.GetStatus() == TransactionStatus.Started) g.Value.RollBack(); }
                    catch (Exception ex) { _log("Effect check: closing the group on " + g.Key?.Title + " failed: " + ex.Message); }
                    g.Value.Dispose();
                }
            }
        }

        // Called only after every protection group committed. The one-use authenticated receipt has already been
        // consumed by RunHeld. Plain Save and explicitly approved Sync need no destination. SaveAs and Close
        // stay manual (coordinator 39def846); never guess their arguments or rewrite the script.
        private static string DoApproved(Autodesk.Revit.ApplicationServices.Application app, List<SaveTarget> targets,
                                         List<SaveTarget> approvedTargets, Dictionary<Document, string> firstVersion, string answer)
        {
            var done = new List<object>();
            var leftToYou = new List<object>();
            var open = new List<Document>();
            foreach (Document d in app.Documents) open.Add(d);
            foreach (var t in targets.GroupBy(t => new { t.Kind, t.Path, t.Title }).Select(g => g.First()))
            {
                var approvedOne = approvedTargets.FirstOrDefault(t.Same);
                string reason =
                    t.Path == null ? "ArchHub could not tell which model the script saved; nothing was saved"
                    : approvedOne == null ? "this is not the model you approved; nothing was saved"
                    : !open.Any(d => ReferenceEquals(d, t.Doc)) ? "the model was closed; nothing was saved"
                    : approvedOne.Incarnation == null || approvedOne.Incarnation != t.Incarnation
                        ? "the model was closed and opened again since you were asked; nothing was saved"
                    : !VersionApi ? "this Revit cannot confirm the model is unchanged; nothing was saved"
                    : approvedOne.Version == null || t.Version == null ? "ArchHub could not read the model's version; nothing was saved"
                    : !SameVersion(approvedOne.Version, t.Version)
                        || !SameVersion(t.Version, firstVersion.TryGetValue(t.Doc, out var first) ? first : null)
                        || !SameVersion(t.Version, DocumentVersion(t.Doc)) ? "the model changed since you were asked; nothing was saved"
                    : t.Path != (t.Doc.PathName ?? "") || t.Title != t.Doc.Title || t.Incarnation != Incarnation(t.Doc)
                        ? "this is not the model you approved; nothing was saved"
                    : t.Kind != "save" && t.Kind != "sync" ? "ArchHub does not repeat a " + t.Kind + "; do it yourself" : null;
                if (reason == null)
                {
                    try
                    {
                        if (t.Kind == "save") t.Doc.Save();
                        else t.Doc.SynchronizeWithCentral(new TransactWithCentralOptions(), new SynchronizeWithCentralOptions());
                        done.Add(new { kind = t.Kind, title = t.Title });
                    }
                    catch (Exception ex) { reason = ex.GetType().Name + ": " + ex.Message; }
                }
                if (reason != null) leftToYou.Add(new { kind = t.Kind, title = t.Title, reason });
            }
            // The script's own status stays as it was (a script that did not catch the refused save reports that error).
            using (var parsed = JsonDocument.Parse(answer))
            {
                var root = parsed.RootElement;
                string Text(string key) => root.TryGetProperty(key, out var v) && v.ValueKind == JsonValueKind.String ? v.GetString() : null;
                return JsonSerializer.Serialize(new {
                    status = Text("status") ?? "error", error = Text("error"),
                    result = root.TryGetProperty("result", out var r) ? r.Clone() : default(JsonElement?),
                    approved_done = done, approved_left_to_you = leftToYou });
            }
        }

        // After the rollback the deleted elements exist again, so their categories can be named.
        public static string HeldJson(Document active, EffectWindow w, string codeSha, bool rolledBack)
        {
            var categories = w.Deleted
                .GroupBy(d => d.Value.ToString() + "@" + (d.Key?.PathName ?? "")).Select(g => g.First())
                .Select(d => (d.Key ?? active).GetElement(d.Value)?.Category?.Name ?? "Other")
                .GroupBy(name => name).OrderByDescending(g => g.Count()).ThenBy(g => g.Key)
                .Select(g => new { name = g.Key, count = g.Count() }).ToList();
            var others = w.Deleted.Where(d => d.Key != null && !ReferenceEquals(d.Key, active))
                .Select(d => d.Key.Title).Distinct().ToList();
            return JsonSerializer.Serialize(new {
                status = "held", held = "risky-action", host = "Revit", deleted_count = w.DeletedCount, categories,
                other_documents = others, attempted = w.Attempted.Distinct().ToList(), reason = w.Reason,
                targets = w.Targets.GroupBy(t => t.Kind + "|" + t.Path + "|" + t.Title).Select(g => g.First().Json()).ToList(),
                failures = w.Failures.Distinct().ToList(), dialogs = w.Dialogs.Distinct().ToList(),
                unverified = w.Unverified || w.State == 2, rolled_back = rolledBack, code_sha256 = codeSha,
                not_undone = w.NotUndone,
                // what an Approve binds to (sent back unchanged in the signed receipt): per model, the exact ids
                bound = new { deleted = w.Deleted.Where(d => d.Key != null).GroupBy(d => d.Key).Select(g => new {
                    path = g.Key.PathName ?? "", title = g.Key.Title, incarnation = Incarnation(g.Key),
                    version = w.FirstVersion.TryGetValue(g.Key, out var v) ? v : DocumentVersion(g.Key),
                    ids = g.Select(x => x.Value.ToString()).Distinct().OrderBy(x => x, StringComparer.Ordinal).ToList() }).ToList() },
                document = new { path = active.PathName ?? "", title = active.Title, version = DocumentVersion(active),
                                 incarnation = Incarnation(active) } });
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
