using System;
using System.Linq;
using System.Net;
using System.Reflection;
using System.Text.Json;
using System.Threading.Tasks;
using ArchHub.Shared;
using Autodesk.Revit.DB;
using Autodesk.Revit.UI;
using RevitMCP;
using RevitMCPCore;

internal static class Program
{
    private static CoreEntry Create(UIApplication app)
    {
        var core = new CoreEntry();
        var handler = new RevitEventHandler();
        handler.AttachEvent(new ExternalEvent());
        Func<Func<object, string>, Task<string>> submit = fn => {
            var pending = handler.SubmitAsync(fn);
            UIApplication.InExternalEvent = true;
            try { handler.Execute(app); } finally { UIApplication.InExternalEvent = false; }
            return pending;
        };
        typeof(CoreEntry).GetField("_submit", BindingFlags.NonPublic | BindingFlags.Instance).SetValue(core, submit);
        return core;
    }

    private static async Task Main(string[] args)
    {
        var app = new UIApplication();
        BridgeAuth.SecretReader = () => "revit-open-fixture-only-not-a-credential";  // every mode: the receipt MAC key
        if (args.Length > 0 && args[0] == "dialogs")
        {
            var handler = new RevitEventHandler();
            var shim = new RevitMCPApp();
            typeof(RevitMCPApp).GetField("_handler", BindingFlags.NonPublic | BindingFlags.Instance).SetValue(shim, handler);
            var show = typeof(RevitMCPApp).GetMethod("OnDialogShowing", BindingFlags.NonPublic | BindingFlags.Instance);
            Autodesk.Revit.UI.Events.DialogBoxShowingEventArgs Dialog(string id) {
                var dialog = new Autodesk.Revit.UI.Events.DialogBoxShowingEventArgs { DialogId = id };
                show.Invoke(shim, new object[] { null, dialog });
                return dialog;
            }
            int? running = null, unknown = null;
            bool runningObserved = false;
            var pending = handler.SubmitAsync(_ => {
                runningObserved = handler.IsRunning;
                running = Dialog("Dialog_Revit_DocWarnDialog").Answer;
                unknown = Dialog("Unknown_Addin_Dialog").Answer;
                return "{}";
            });
            var queued = Dialog("Dialog_Revit_DocWarnDialog").Answer;
            handler.Execute(app);
            await pending;
            var completed = Dialog("Dialog_Revit_DocWarnDialog").Answer;
            Console.WriteLine(JsonSerializer.Serialize(new { queued, running, unknown, completed, active = runningObserved,
                finished = handler.IsRunning, pending = handler.HasWork }));
            return;
        }
        if (args.Length > 0 && args[0] == "stall")
        {
            var handler = new RevitEventHandler();
            var calls = 0;
            var pending = handler.SubmitAsync(_ => { calls++; return "{}"; });
            var shim = new RevitMCPApp();
            typeof(RevitMCPApp).GetField("_handler", BindingFlags.NonPublic | BindingFlags.Instance).SetValue(shim, handler);
            var show = typeof(RevitMCPApp).GetMethod("OnDialogShowing", BindingFlags.NonPublic | BindingFlags.Instance);
            var known = new Autodesk.Revit.UI.Events.DialogBoxShowingEventArgs { DialogId = "Dialog_Revit_DocWarnDialog" };
            var unknown = new Autodesk.Revit.UI.Events.DialogBoxShowingEventArgs { DialogId = "Unknown_Addin_Dialog" };
            show.Invoke(shim, new object[] { null, known });
            show.Invoke(shim, new object[] { null, unknown });
            var timedOut = await pending;
            handler.Execute(app);
            Console.WriteLine(JsonSerializer.Serialize(new { known = known.Answer, unknown = unknown.Answer,
                calls, pending = handler.HasWork, timeout = JsonDocument.Parse(timedOut).RootElement,
                running = JsonDocument.Parse(RevitEventHandler.StallResult("Unknown add-in \"dialog\"", true)).RootElement }));
            return;
        }
        if (args.Length > 0)
        {
            // Real Core.HandleAsync + BridgeAuth, on a court-owned random port.
            BridgeAuth.SecretReader = () => "revit-open-fixture-only-not-a-credential";
            // args[1] (end-to-end court): one open model across requests, its state written to that file after each
            // request; a "<state>.reload" file reloads the models from disk (changed) before the next request.
            var stateFile = args.Length > 1 ? args[1] : null;
            if (stateFile != null)
            {
                app.ActiveUIDocument = new UIDocument { Document = new Document { App = app.Application } };
                if (args.Length > 2) app.ActiveUIDocument.Document.PathName = args[2];
                app.Application.Documents.Add(app.ActiveUIDocument.Document);
            }
            var core = Create(app);
            var listener = new HttpListener();
            listener.Prefixes.Add("http://localhost:" + args[0] + "/"); listener.Start();
            Console.WriteLine("READY");
            var handle = typeof(CoreEntry).GetMethod("HandleAsync", BindingFlags.NonPublic | BindingFlags.Instance);
            _ = Task.Run(async () => {
                while (listener.IsListening)
                {
                    HttpListenerContext request;
                    try { request = await listener.GetContextAsync(); } catch { break; }
                    if (stateFile != null && System.IO.File.Exists(stateFile + ".reload"))
                    {
                        System.IO.File.Delete(stateFile + ".reload");
                        foreach (var d in app.Application.Documents) d.Version = "v2";
                        Autodesk.Revit.ApplicationServices.Application.OpenedVersion = "v2";
                    }
                    if (stateFile != null && System.IO.File.Exists(stateFile + ".switch"))
                    {
                        System.IO.File.Delete(stateFile + ".switch");
                        var other = new Document { App = app.Application, Title = "Other", PathName = "C:/fixture/other.rvt" };
                        app.Application.Documents.Add(other);
                        app.ActiveUIDocument = new UIDocument { Document = other };
                    }
                    if (stateFile != null && System.IO.File.Exists(stateFile + ".reopen"))
                    {
                        System.IO.File.Delete(stateFile + ".reopen");
                        var old = app.ActiveUIDocument.Document;
                        app.Application.Documents.Remove(old);
                        var reopened = new Document { App = app.Application, Title = old.Title, PathName = old.PathName };
                        app.Application.Documents.Add(reopened);
                        app.ActiveUIDocument = new UIDocument { Document = reopened };
                    }
                    await (Task)handle.Invoke(core, new object[] { request });
                    if (stateFile != null)
                        System.IO.File.WriteAllText(stateFile, JsonSerializer.Serialize(new {
                            saved_by_title = Autodesk.Revit.ApplicationServices.Application.Saved,
                            active_saves = app.ActiveUIDocument.Document.Saves,
                            gone = app.ActiveUIDocument.Document.Gone.Count,
                            other_gone = app.Application.Documents.Where(d => !ReferenceEquals(d, app.ActiveUIDocument.Document)).Sum(d => d.Gone.Count),
                            path = app.ActiveUIDocument.Document.PathName, ScriptCompiler.Calls }));
                }
            });
            await Console.In.ReadToEndAsync(); listener.Stop(); return;
        }
        var input = JsonDocument.Parse(await Console.In.ReadToEndAsync()).RootElement;
        if (input.TryGetProperty("active", out var active) && active.GetBoolean())
        {
            app.ActiveUIDocument = new UIDocument { Document = new Document { App = app.Application } };
            app.Application.Documents.Add(app.ActiveUIDocument.Document);
            if (input.TryGetProperty("reload", out var reload) && reload.GetBoolean())
            {   // the models were reloaded from disk (changed) between the card and his Approve
                app.ActiveUIDocument.Document.Version = "v2";
                Autodesk.Revit.ApplicationServices.Application.OpenedVersion = "v2";
            }
            if (input.TryGetProperty("reload_b", out var reloadB) && reloadB.GetBoolean())
                Autodesk.Revit.ApplicationServices.Application.OpenedVersion = "v2";  // only model B changed on disk
            if (input.TryGetProperty("second_doc", out var second) && second.GetBoolean())
                app.Application.Documents.Add(new Document { Title = "Other", PathName = "C:/fixture/other.rvt", App = app.Application,
                    RefuseGroup = input.TryGetProperty("second_refuses_group", out var refuses) && refuses.GetBoolean() });
        }
        if (input.TryGetProperty("modifiable", out var modifiable) && app.ActiveUIDocument != null)
            app.ActiveUIDocument.Document.IsModifiable = modifiable.GetBoolean();
        if (input.TryGetProperty("dirty_active", out var dirtyActive) && app.ActiveUIDocument != null)
            app.ActiveUIDocument.Document.IsModified = dirtyActive.GetBoolean();
        if (input.TryGetProperty("dirty_second", out var dirtySecond) && dirtySecond.GetBoolean())
            app.Application.Documents.First(d => !ReferenceEquals(d, app.ActiveUIDocument.Document)).IsModified = true;
        if (input.TryGetProperty("model_path", out var modelPath) && app.ActiveUIDocument != null)
            app.ActiveUIDocument.Document.PathName = modelPath.GetString();
        app.FailOpen = input.TryGetProperty("fail_open", out var fail) && fail.GetBoolean();
        app.OpenDialog = input.TryGetProperty("open_dialog", out var openDialog) ? openDialog.GetString() : null;
        Transaction.RefuseStart = input.TryGetProperty("fail_start", out var start) && start.GetBoolean();
        Transaction.StartResult = input.TryGetProperty("start_status", out var ss) ? Enum.Parse<TransactionStatus>(ss.GetString()) : TransactionStatus.Started;
        Transaction.CommitResult = input.TryGetProperty("commit_status", out var cs) ? Enum.Parse<TransactionStatus>(cs.GetString()) : TransactionStatus.Committed;
        Transaction.RollbackResult = input.TryGetProperty("rollback_status", out var rs) ? Enum.Parse<TransactionStatus>(rs.GetString()) : TransactionStatus.RolledBack;
        Transaction.ThrowOnRollback = input.TryGetProperty("fail_rollback", out var fr) && fr.GetBoolean();
        Transaction.SilentCommit = input.TryGetProperty("silent_commit", out var sc) && sc.GetBoolean();
        if (input.TryGetProperty("external_path", out var externalPath)) ScriptCompiler.ExternalPath = externalPath.GetString();
        var route = typeof(CoreEntry).GetMethod("RouteAsync", BindingFlags.NonPublic | BindingFlags.Instance);
        var routed = Create(app);
        // busy: another agent run's window is open. stall: the 30 s watchdog answers before the script returns.
        var effectRun = typeof(CoreEntry).GetField("_effectRun", BindingFlags.NonPublic | BindingFlags.Static);
        effectRun.SetValue(null, input.TryGetProperty("busy", out var busy) && busy.GetBoolean() ? "another-run" : null);
        Func<object, string> lateRun = null;
        if (input.TryGetProperty("stall", out var stall) && stall.GetBoolean())
            typeof(CoreEntry).GetField("_submit", BindingFlags.NonPublic | BindingFlags.Instance).SetValue(routed,
                (Func<Func<object, string>, Task<string>>)(fn => { lateRun = fn; return Task.FromResult(
                    RevitEventHandler.StallResult("Unknown add-in dialog", true)); }));
        var routeName = input.GetProperty("route").GetString();
        var verb = input.TryGetProperty("method", out var method) ? method.GetString() : "POST";
        async Task<JsonElement> Route(string body, string selectedRoute = null) =>
            JsonDocument.Parse(await (Task<string>)route.Invoke(routed, new object[] { selectedRoute ?? routeName, body, verb })).RootElement;
        bool upfront = input.TryGetProperty("upfront", out var up) && up.GetBoolean();
        var initialBody = System.Text.Json.Nodes.JsonNode.Parse(input.GetProperty("body").GetRawText()).AsObject();
        var answer = await Route(initialBody.ToJsonString(), upfront ? "/exec-binding" : null);
        // approve: the held run, his card's receipt (the fields ArchHub's effect_facts sends, plus its approval id),
        // what happened between the card and his Approve, the approved run, and optionally a third run reusing it.
        JsonElement? first = null, third = null;
        if (input.TryGetProperty("approve", out var approve))
        {
            first = answer;
            var receipt = new System.Text.Json.Nodes.JsonObject();
            var facts = upfront && answer.TryGetProperty("effects", out var effects) ? effects : answer;
            foreach (var key in new[] { "code_sha256", "document", "deleted_count", "attempted", "targets", "bound", "script_scope", "transaction" })
                if (facts.TryGetProperty(key, out var value)) receipt[key] = System.Text.Json.Nodes.JsonNode.Parse(value.GetRawText());
            receipt["approval_id"] = "card-1";
            if (approve.TryGetProperty("receipt", out var overrides))
                foreach (var field in overrides.EnumerateObject())
                {   // an object override changes only the fields it names (e.g. the document's title), keeping the rest
                    var value = System.Text.Json.Nodes.JsonNode.Parse(field.Value.GetRawText());
                    if (value is System.Text.Json.Nodes.JsonObject part && receipt[field.Name] is System.Text.Json.Nodes.JsonObject whole)
                        foreach (var inner in part.ToList()) whole[inner.Key] = inner.Value?.DeepClone();
                    else receipt[field.Name] = value;
                }
            var docs = app.Application.Documents;
            var opened = docs.FirstOrDefault(d => d.Title == "Opened");
            if (approve.TryGetProperty("between", out var between))
                foreach (var step in between.EnumerateArray().Select(s => s.GetString()))
                {
                    if (step == "reload") { foreach (var d in docs) d.Version = "v2"; Autodesk.Revit.ApplicationServices.Application.OpenedVersion = "v2"; }
                    else if (step == "change_b") opened.Version = "v2";              // B edited and synced: a new GUID
                    else if (step == "saves_b") opened.NumberOfSaves++;              // B saved since the card, same GUID
                    else if (step == "saves_a") app.ActiveUIDocument.Document.NumberOfSaves++;  // A saved since, same GUID
                    else if (step == "b_no_group") opened.RefuseGroup = true;        // B takes no group: its pre-event names it
                    else if (step == "reopen_b") docs.Remove(opened);                // B closed; the approved run reopens it
                    else if (step == "version_error") Document.ThrowVersion = true;  // Revit's version lookup fails
                    else if (step == "change_on_assimilate") TransactionGroup.ChangeVersionOnAssimilate = true;
                    else if (step == "other_ids") ScriptCompiler.DeleteIds = new long[] { 11, 12, 13 };  // a different element
                    else if (step == "other_model") ScriptCompiler.DeleteInOther = true;  // the same ids, in another model
                }
            var body = System.Text.Json.Nodes.JsonNode.Parse(input.GetProperty("body").GetRawText()).AsObject();
            // ArchHub's receipt: exact JSON text + HMAC with the bridge secret (host_brokers.signed_receipt).
            // "forged": a caller-made receipt, sent as a plain object, as text with no MAC, or with a wrong MAC.
            var receiptText = receipt.ToJsonString();
            string ReceiptMac(string key)
            {
                using var hmac = new System.Security.Cryptography.HMACSHA256(System.Text.Encoding.UTF8.GetBytes(key));
                return string.Concat(hmac.ComputeHash(System.Text.Encoding.UTF8.GetBytes("archhub-effects-receipt|" + receiptText))
                    .Select(b => b.ToString("x2")));
            }
            var forged = approve.TryGetProperty("forged", out var how) ? how.GetString() : null;
            if (forged == "object") body["effects_receipt"] = receipt;
            else body["effects_receipt"] = receiptText;
            if (forged == null) body["effects_receipt_mac"] = ReceiptMac("revit-open-fixture-only-not-a-credential");
            else if (forged == "wrong_key") body["effects_receipt_mac"] = ReceiptMac("a-key-archhub-never-issued-0123456789");
            answer = await Route(body.ToJsonString());
            if (approve.TryGetProperty("again", out var again) && again.GetBoolean())
                third = await Route(body.ToJsonString());
        }
        JsonElement? late = null;
        if (lateRun != null)
        {   // the stalled script finally returns on Revit's thread
            UIApplication.InExternalEvent = true;
            try { late = JsonDocument.Parse(lateRun(app)).RootElement; } finally { UIApplication.InExternalEvent = false; }
        }
        var model = app.ActiveUIDocument?.Document;
        // His own save, sync or close after the run: outside every agent window.
        if (input.TryGetProperty("his_after", out var after) && model != null)
            foreach (var kind in after.EnumerateArray().Select(k => k.GetString()))
            {
                if (kind == "save") model.Save(); else if (kind == "save-as") model.SaveAs("C:/fixture/his.rvt");
                else if (kind == "sync") model.SynchronizeWithCentral(); else model.Close();
            }
        Console.WriteLine(JsonSerializer.Serialize(new { answer, app.Opens, ModelPathUtils.LastPath,
            unhides = model?.Views[0].Unhides ?? 0, pdf_exports = model?.PdfExports ?? 0, image_exports = model?.ImageExports ?? 0,
            cloud_path = ModelPathUtils.CloudPath, cloud_answers = app.CloudAnswers, cloud_opens = app.CloudOpens,
            open_dialog_answer = app.OpenDialogAnswer,
            Transaction.Starts, Transaction.Commits, Transaction.Rollbacks, ScriptCompiler.Calls,
            opening_handlers = app.Application.OpeningHandlers, file_opens = app.Application.Opens,
            group_starts = TransactionGroup.Starts, group_assimilates = TransactionGroup.Assimilates,
            group_rollbacks = TransactionGroup.Rollbacks, effect_handlers = app.Application.EffectHandlers + app.DialogHandlers,
            saves = model?.Saves, saves_as = model?.SavesAs, syncs = model?.Syncs, closes = model?.Closes,
            gone = model?.Gone.Count, modal_dialogs = app.Application.ModalDialogs, open_groups = app.Application.Documents.Sum(d => d.OpenGroups),
            other_gone = app.Application.Documents.Where(d => !ReferenceEquals(d, model)).Sum(d => d.Gone.Count),
            modified = model?.IsModified,
            other_modified = app.Application.Documents.Where(d => !ReferenceEquals(d, model)).Any(d => d.IsModified),
            created_open = app.Application.Documents.Count(d => d.Title == "Created"),
            created_closes = Autodesk.Revit.ApplicationServices.Application.Closed.TryGetValue("Created", out var cc) ? cc : 0,
            opened_saves = (Autodesk.Revit.ApplicationServices.Application.Saved.TryGetValue("Opened", out var os) ? os : 0)
                + (Autodesk.Revit.ApplicationServices.Application.Closed.TryGetValue("Opened", out var oc) ? oc : 0),
            saved_by_title = Autodesk.Revit.ApplicationServices.Application.Saved, late, first, third }));
    }
}
