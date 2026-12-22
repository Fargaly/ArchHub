// Fixture-only API doubles: no Autodesk runtime, model, share, or installation.
using System;
using System.Collections;
using System.Collections.Generic;
using System.Linq;
using RevitMCPCore;

namespace Autodesk.Revit.DB
{
    public class ElementId { public ElementId() { } public ElementId(int v) { IntegerValue = v; Value = v; } public ElementId(long v) { Value = v; } public int IntegerValue; public long Value;
        public override bool Equals(object o) => o is ElementId e && e.Value == Value; public override int GetHashCode() => Value.GetHashCode();
        public override string ToString() => Value.ToString(); }
    public class View { public string Name { get; set; } = "Default"; public bool IsTemplate; public ElementId Id = new ElementId();
        public int Unhides; public void UnhideElements(ICollection<ElementId> ids) { Unhides += ids.Count; } }
    public class PDFExportOptions { }
    public class Category { public string Name; }
    public class Element { public Category Category; }
    public class DocumentVersion { public string VersionGUID { get; set; } public int NumberOfSaves { get; set; } }
    public class TransactWithCentralOptions { }
    public class SynchronizeWithCentralOptions { }
    public class Document
    {
        public string Title = "Fixture"; public string PathName = ""; public bool IsWorkshared, IsLinked;
        public bool IsModifiable, IsModified; public List<View> Views = new List<View> {
            new View { Name = "Plan" }, new View { Name = "Template", IsTemplate = true },
            new View { Name = "Duplicate" }, new View { Name = "Duplicate" } };
        public int ImageExports;
        public void ExportImage(ImageExportOptions options) { ImageExports++; EmptyExportTransaction = true; }
        public int PdfExports;
        public bool EmptyExportTransaction;
        public bool Export(string folder, IList<ElementId> views, PDFExportOptions options) { PdfExports++; EmptyExportTransaction = true; return true; }
        // Effect doubles: the owning application raises the events a real Revit raises.
        public Autodesk.Revit.ApplicationServices.Application App;
        public List<ElementId> PendingDeletes = new List<ElementId>();
        public List<string> PendingWarnings = new List<string>();
        public Dictionary<long, string> Categories = new Dictionary<long, string> { [11] = "Walls", [12] = "Walls", [21] = "Doors" };
        public HashSet<long> Gone = new HashSet<long>();
        public int Saves, SavesAs, Syncs, Closes, OpenGroups;
        public string Version = "v1";
        public int NumberOfSaves;
        public bool RefuseGroup;
        public static bool ThrowVersion;
#if !REVIT_NO_VERSION_API
        public static DocumentVersion GetDocumentVersion(Document d) => ThrowVersion
            ? throw new InvalidOperationException("fixture: the version could not be read")
            : new DocumentVersion { VersionGUID = d.Version, NumberOfSaves = d.NumberOfSaves };
#endif
        public Element GetElement(ElementId id) => Gone.Contains(id.Value) || !Categories.ContainsKey(id.Value) ? null
            : new Element { Category = new Category { Name = Categories[id.Value] } };
        // Revit refuses a save, sync or close while a transaction group is open on the model (no event is raised);
        // otherwise the pre-event runs and a cancel surfaces as OperationCanceledException.
        private void Pre(string kind)
        {
            if (OpenGroups > 0)
                throw new InvalidOperationException("Operation is not permitted when there is any open sub-transaction, transaction, or transaction group.");
            if (App != null && App.Pre(kind, this)) throw new OperationCanceledException("cancelled by an API event callback");
        }
        public void Save()
        {
            Pre("save"); Saves++; NumberOfSaves++;
            var saved = Autodesk.Revit.ApplicationServices.Application.Saved;  // by model title, even after a close
            saved[Title] = (saved.TryGetValue(Title, out var n) ? n : 0) + 1;
        }
        public void SaveAs(string path) { Pre("save-as"); SavesAs++; }
        public void SynchronizeWithCentral() { Pre("sync"); Syncs++; }
        public void SynchronizeWithCentral(TransactWithCentralOptions t, SynchronizeWithCentralOptions s) => SynchronizeWithCentral();
        public bool Close(bool saveModified) => Close();  // the effect check closes a model unsaved
        public bool Close()
        {
            Pre("close"); Closes++; App?.Documents.Remove(this);
            var closed = Autodesk.Revit.ApplicationServices.Application.Closed;
            closed[Title] = (closed.TryGetValue(Title, out var n) ? n : 0) + 1;
            return true;
        }
    }
    public class TransactionGroup : IDisposable
    {
        public static int Starts, Assimilates, Rollbacks;
        public static bool ChangeVersionOnAssimilate;
        private Document doc; private bool started; private HashSet<long> before;
        public TransactionGroup(Document d, string name) { doc = d; }
        public TransactionStatus Start()
        {   // Revit refuses a group on some models (e.g. read-only): RefuseGroup models that
            if (doc.RefuseGroup) throw new InvalidOperationException("fixture: a transaction group cannot start on this model");
            Starts++; started = true; doc.OpenGroups++; before = new HashSet<long>(doc.Gone); return TransactionStatus.Started;
        }
        public TransactionStatus GetStatus() => started ? TransactionStatus.Started : TransactionStatus.Committed;
        public TransactionStatus Assimilate() { Assimilates++; End(); if (ChangeVersionOnAssimilate) doc.Version = "v2"; return TransactionStatus.Committed; }
        // Rolling the group back undoes only what was committed inside it: those elements exist again.
        public TransactionStatus RollBack() { Rollbacks++; End(); doc.Gone.IntersectWith(before ?? new HashSet<long>()); return TransactionStatus.RolledBack; }
        private void End() { if (started) doc.OpenGroups--; started = false; }
        public void Dispose() { if (started) RollBack(); }
    }
    public class ModelPath : IDisposable { public string Path; public void Dispose() { } }
    public static class ModelPathUtils
    {
        public static string LastPath;
        public static object CloudPath;
        public static ModelPath ConvertCloudGUIDsToCloudPath(string region, Guid project, Guid model)
        {
            CloudPath = new { region, project_guid = project.ToString(), model_guid = model.ToString() };
            return new ModelPath { Path = "cloud://" + region + "/" + project + "/" + model };
        }
        public static ModelPath ConvertUserVisiblePathToModelPath(string path)
        { LastPath = path; return new ModelPath { Path = path }; }
    }
    public class OpenOptions : IDisposable { public void Dispose() { } }
    public enum OpenConflictScenario { OutOfDate, VersionArchived, Relinquished, Rollback }
    public enum OpenConflictResult { KeepLocalChanges, Cancel }
    public interface IOpenFromCloudCallback { OpenConflictResult OnOpenConflict(OpenConflictScenario scenario); }
    public class FilteredElementCollector : IEnumerable<View>
    {
        private Document doc;
        public FilteredElementCollector(Document d) { doc = d; }
        public FilteredElementCollector OfClass(Type type) => this;
        public IEnumerator<View> GetEnumerator() => doc.Views.GetEnumerator();
        IEnumerator IEnumerable.GetEnumerator() => GetEnumerator();
    }
    public enum TransactionStatus { Started, Committed, RolledBack, Pending }
    public enum FailureProcessingResult { Continue, ProceedWithCommit, ProceedWithRollBack, WaitForUserInput }
    public class FailureHandlingOptions { public bool ClearAfterRollback; public void SetClearAfterRollback(bool v) { ClearAfterRollback = v; } }
    public class FailureMessageAccessor { public string Text; public string GetDescriptionText() => Text; }
    public class FailuresAccessor
    {
        public List<FailureMessageAccessor> Messages = new List<FailureMessageAccessor>();
        public FailureHandlingOptions Options = new FailureHandlingOptions();
        public IList<FailureMessageAccessor> GetFailureMessages() => Messages;
        public FailureHandlingOptions GetFailureHandlingOptions() => Options;
        public void SetFailureHandlingOptions(FailureHandlingOptions o) { Options = o; }
    }
    public class Transaction : IDisposable
    {
        public static int Starts, Commits, Rollbacks;
        public static bool RefuseStart;
        public static TransactionStatus StartResult = TransactionStatus.Started, CommitResult = TransactionStatus.Committed, RollbackResult = TransactionStatus.RolledBack;
        public static bool ThrowOnRollback, SilentCommit;
        private Document doc; private bool started;
        public Transaction(Document d, string name) { doc = d ?? throw new Exception("null transaction document"); }
        public TransactionStatus Start() { if (RefuseStart) throw new Exception("fixture start refused"); if (StartResult != TransactionStatus.Started) return StartResult; Starts++; started = doc.IsModifiable = true; return StartResult; }
        public bool HasStarted() => started;
        public TransactionStatus GetStatus() => started ? TransactionStatus.Started : TransactionStatus.Committed;
        public TransactionStatus Commit()
        {
            Commits++; started = doc.IsModifiable = false;
            if (doc.PendingWarnings.Count > 0)
            {   // Failures at the end of the transaction: a handler may roll back; with none, Revit shows a dialog.
                var warnings = doc.PendingWarnings.ToList(); doc.PendingWarnings.Clear();
                var result = doc.App?.Failures(doc, warnings) ?? FailureProcessingResult.Continue;
                if (result == FailureProcessingResult.ProceedWithRollBack) { doc.PendingDeletes.Clear(); return TransactionStatus.RolledBack; }
                if (doc.App != null) doc.App.ModalDialogs++;
            }
            if (CommitResult == TransactionStatus.Committed)
            {   // Revit raises DocumentChanged at the end of every committed transaction (SilentCommit: a run where
                // that signal never arrives, so the effect check cannot see what changed).
                var deleted = doc.PendingDeletes.ToList(); doc.PendingDeletes.Clear();
                foreach (var id in deleted) doc.Gone.Add(id.Value);
                // An export-only transaction commits no model changes and raises no DocumentChanged.
                if (!doc.EmptyExportTransaction || deleted.Count > 0)
                {
                    doc.IsModified = true;
                    if (!SilentCommit) doc.App?.Changed(doc, deleted);
                }
                doc.EmptyExportTransaction = false;
            }
            return CommitResult;
        }
        public TransactionStatus RollBack() { Rollbacks++; if (ThrowOnRollback) { started = false; throw new Exception("fixture rollback refused"); } started = doc.IsModifiable = false; return RollbackResult; }
        public void Dispose() { if (started) RollBack(); }
    }
    public enum ExportRange { SetOfViews }
    public enum ImageFileType { PNG }
    public enum ImageResolution { DPI_300 }
    public enum ZoomFitType { FitToPage }
    public class ImageExportOptions
    {
        public ExportRange ExportRange; public ImageFileType HLRandWFViewsFileType;
        public ImageResolution ImageResolution; public int PixelSize; public string FilePath; public ZoomFitType ZoomType;
        public void SetViewsAndSheets(List<ElementId> ids) { }
    }
}
namespace Autodesk.Revit.UI
{
    using Autodesk.Revit.DB;
    public interface IExternalEventHandler { void Execute(UIApplication app); string GetName(); }
    public class ExternalEvent : IDisposable { public void Raise() { } public void Dispose() { }
        public static ExternalEvent Create(IExternalEventHandler handler) => new ExternalEvent(); }
    public enum Result { Succeeded, Failed }
    public interface IExternalApplication { Result OnStartup(UIControlledApplication app); Result OnShutdown(UIControlledApplication app); }
    public class ControlledInfo { public string VersionNumber = "2025"; }
    public class UIControlledApplication {
        public ControlledInfo ControlledApplication = new ControlledInfo();
        public event EventHandler<Autodesk.Revit.UI.Events.DialogBoxShowingEventArgs> DialogBoxShowing;
        public void Show(Autodesk.Revit.UI.Events.DialogBoxShowingEventArgs args) => DialogBoxShowing?.Invoke(this, args);
    }
    public class UIDocument
    {
        public Document Document; private View view = new View();
        public View ActiveView { get => view; set { if (value.Name == "Invalid") throw new Exception("not activatable"); view = value; } }
    }
    public class UIApplication
    {
        public static bool InExternalEvent;
        public UIDocument ActiveUIDocument; public Autodesk.Revit.ApplicationServices.Application Application = new Autodesk.Revit.ApplicationServices.Application();
        public int Opens, CloudOpens; public bool FailOpen;
        public string[] CloudAnswers;
        public string OpenDialog;
        public int? OpenDialogAnswer;
        public UIDocument OpenAndActivateDocument(ModelPath path, OpenOptions options, bool detachAndPrompt, IOpenFromCloudCallback callback)
        {
            CloudAnswers = new[] { OpenConflictScenario.OutOfDate, OpenConflictScenario.VersionArchived,
                OpenConflictScenario.Relinquished, OpenConflictScenario.Rollback, (OpenConflictScenario)999 }
                .Select(s => callback.OnOpenConflict(s).ToString()).ToArray();
            CloudOpens++;
            return OpenAndActivateDocument(path, options, detachAndPrompt);
        }
        public event EventHandler<Autodesk.Revit.UI.Events.DialogBoxShowingEventArgs> DialogBoxShowing;
        public int DialogHandlers => DialogBoxShowing?.GetInvocationList().Length ?? 0;
        // A dialog Revit raises; an unanswered one stays open on his screen (counted as modal).
        public int? ShowDialog(string id)
        {
            var args = new Autodesk.Revit.UI.Events.DialogBoxShowingEventArgs { DialogId = id };
            DialogBoxShowing?.Invoke(this, args);
            if (args.Answer == null) Application.ModalDialogs++;
            return args.Answer;
        }
        public UIDocument OpenAndActivateDocument(ModelPath path, OpenOptions options, bool detachAndPrompt)
        {
            if (!InExternalEvent) throw new Exception("not in ExternalEvent");
            if (ActiveUIDocument?.Document.IsModifiable == true) throw new Exception("modifiable active document");
            if (FailOpen) throw new Exception("fixture open refused");
            if (detachAndPrompt) throw new Exception("user prompt forbidden");
            if (OpenDialog != null)
            {
                OpenDialogAnswer = ShowDialog(OpenDialog);
                if (OpenDialogAnswer != 1001) throw new OperationCanceledException("cloud open cancelled");
            }
            Application.Opening(path.Path);
            Opens++; ActiveUIDocument = new UIDocument { Document = new Document { PathName = path.Path, App = Application } };
            Application.Documents.Add(ActiveUIDocument.Document);
            ActiveUIDocument.Document.Views.Add(new View { Name = "Invalid" });
            return ActiveUIDocument;
        }
    }
}
namespace ArchHub.Generated_fixture
{
    using Autodesk.Revit.DB;
    // Stands in for the agent script's compiled code (ScriptCompiler wraps every script in ArchHub.Generated_*).
    public static class Script
    {
        public static void Effect(Document doc, string kind)
        {
            if (kind == "save") doc.Save(); else if (kind == "save-as") doc.SaveAs("C:/fixture/copy.rvt");
            else if (kind == "sync") doc.SynchronizeWithCentral(); else doc.Close();
        }
    }
}
namespace ArchHub.Shared
{
    using Autodesk.Revit.DB;
    public class ScriptResult { public string Status, Error; public object Result; public bool CacheHit; }
    public static class ScriptCompiler
    {
        public static int Calls;
        public static string ExternalPath = "fixture.rvt";
        // What "delete" removes and where (an approved run that deletes other elements, or in another model).
        public static long[] DeleteIds = { 11, 12, 21 };
        public static bool DeleteInOther;
        public static string ProbeCsc() => "fixture";
        public static (string, string) ProbeCscDetailed() => ("fixture", "ok");
        public static ScriptResult CompileAndRun(string userCode, object ctx, string scriptContextFullName,
            IEnumerable<string> references, IEnumerable<string> usings, string langVersion)
        {
            Calls++; var context = (ScriptContext)ctx;
            // Real caller text for the upfront-card E2E; execute the same fixture edit/save behaviour below.
            if (userCode == "Doc.Delete(new [] { new ElementId(11), new ElementId(12), new ElementId(21) }); try { Doc.Save(); } catch (Exception) { }")
                userCode = "delete-save";
            if (userCode == "throw") throw new Exception("fixture compiler crash");
            if (userCode == "fail") return new ScriptResult { Status = "runtime_error", Error = "fixture failure" };
            if (userCode.StartsWith("external-"))
            {
                Action open = () => {
                    if (userCode.Contains("file")) context.UIApp.Application.OpenDocumentFile(ExternalPath);
                    else context.UIApp.OpenAndActivateDocument(new ModelPath { Path = ExternalPath }, new OpenOptions(), false);
                };
                if (userCode.EndsWith("catch")) { try { open(); } catch { } }
                else open();
            }
            void Commit(Document doc) { if (!doc.IsModifiable) { var own = new Transaction(doc, "own"); own.Start(); own.Commit(); } }
            if (userCode == "unhide") context.Doc.Views[0].UnhideElements(new List<ElementId> { new ElementId(11) });
            if (userCode == "pdf-export") context.Doc.Export("fixture", new List<ElementId> { new ElementId(1) }, new PDFExportOptions());
            if (userCode == "image-export") context.Doc.ExportImage(new ImageExportOptions());
            if (userCode.StartsWith("create-new"))
            {
                var created = context.UIApp.Application.NewProjectDocument();
                if (userCode.EndsWith("-changed")) Commit(created);
            }
            if (userCode == "delete" || userCode == "delete-warning" || userCode == "delete-save")
            {   // Deletes two walls and a door; with transaction:false the script commits its own transaction.
                var target = DeleteInOther ? context.UIApp.Application.Documents.First(d => !ReferenceEquals(d, context.Doc)) : context.Doc;
                target.PendingDeletes.AddRange(DeleteIds.Select(i => new ElementId(i)));
                if (userCode == "delete-warning") target.PendingWarnings.Add("Elements will be deleted.");
                if (DeleteInOther) { var own = new Transaction(target, "own"); own.Start(); own.Commit(); } else Commit(context.Doc);
                if (userCode == "delete-save")
                {   // then saves (Revit refuses that inside the run's group; the script carries on)
                    try { ArchHub.Generated_fixture.Script.Effect(context.Doc, "save"); } catch (InvalidOperationException) { }
                }
            }
            if (userCode == "delete-other")
            {   // A deletion committed in another open model, by the script's own transaction there.
                var other = context.UIApp.Application.Documents.First(d => !ReferenceEquals(d, context.Doc));
                other.PendingDeletes.Add(new ElementId(11));
                var own = new Transaction(other, "own"); own.Start(); own.Commit();
            }
            if (userCode == "dialog") context.UIApp.ShowDialog("Dialog_Revit_Unknown");
            var kind = new[] { "save-as", "save", "sync", "close" }.FirstOrDefault(k => userCode.StartsWith(k));
            if (kind != null)
            {
                try
                {
                    if (userCode.Contains("-new") || userCode.Contains("-pump"))
                    {   // A model the script opened itself (no group): its pre-event runs.
                        var opened = context.UIApp.Application.OpenDocumentFile("C:/fixture/opened.rvt");
                        if (userCode.Contains("-pump")) { if (kind == "save") opened.Save(); else if (kind == "close") opened.Close(); }  // not the script's call site: his own, through a nested message pump
                        else if (userCode.EndsWith("-delete"))
                        {   // deletes a wall in B with its own transaction, then saves B
                            opened.PendingDeletes.Add(new ElementId(11));
                            var own = new Transaction(opened, "own"); own.Start(); own.Commit();
                            try { ArchHub.Generated_fixture.Script.Effect(opened, kind); } catch (OperationCanceledException) { }
                        }
                        else if (userCode.EndsWith("-gone"))
                        {   // the script's save of B is stopped; then B is closed by his own action before the run ends
                            try { ArchHub.Generated_fixture.Script.Effect(opened, kind); } catch (OperationCanceledException) { }
                            opened.Close();
                        }
                        else ArchHub.Generated_fixture.Script.Effect(opened, kind);
                    }
                    else ArchHub.Generated_fixture.Script.Effect(context.Doc, kind);
                }
                catch (Exception ex)
                {   // The real ScriptCompiler reports a script's exception as runtime_error.
                    if (!userCode.EndsWith("-catch")) return new ScriptResult { Status = "runtime_error", Error = ex.Message };
                }
            }
            if (userCode == "open")
                context.UIApp.OpenAndActivateDocument(new ModelPath { Path = "fixture" }, new OpenOptions(), false);
            context.result = new { doc_null = context.Doc == null, uidoc_null = context.UIDoc == null,
                modifiable = context.Doc?.IsModifiable == true };
            return new ScriptResult { Status = "ok" };
        }
    }
}

namespace Autodesk.Revit.UI.Events
{
    public class DialogBoxShowingEventArgs : EventArgs {
        public string DialogId;
        public int? Answer;
        public bool OverrideResult(int result) { Answer = result; return true; }
    }
}

namespace Autodesk.Revit.DB.Events
{
    public class RevitAPIPreEventArgs : EventArgs {
        public bool Cancellable = true;
        public bool Cancelled;
        public void Cancel() { if (!Cancellable) throw new InvalidOperationException("not cancellable"); Cancelled = true; }
    }
    public class DocumentOpeningEventArgs : RevitAPIPreEventArgs { public string PathName; }
    public class DocumentCreatedEventArgs : EventArgs { public Document Document; }
    public class DocumentSavingEventArgs : RevitAPIPreEventArgs { public Document Document; }
    public class DocumentSavingAsEventArgs : RevitAPIPreEventArgs { public Document Document; }
    public class DocumentSynchronizingWithCentralEventArgs : RevitAPIPreEventArgs { public Document Document; }
    public class DocumentClosingEventArgs : RevitAPIPreEventArgs { public Document Document; }
    public class DocumentSavedEventArgs : EventArgs { public Document Document; }
    public class DocumentOpenedEventArgs : EventArgs { public Document Document; }
    public class DocumentSynchronizedWithCentralEventArgs : EventArgs { public Document Document; }
    public enum UndoOperation { TransactionCommitted, TransactionUndone, TransactionRedone, TransactionRolledBack, TransactionGroupRolledBack }
    public class DocumentChangedEventArgs : EventArgs {
        public UndoOperation Operation; public List<ElementId> Deleted = new List<ElementId>(); public Document Document;
        public ICollection<ElementId> GetDeletedElementIds() => Deleted;
        public Document GetDocument() => Document;
    }
    public class FailuresProcessingEventArgs : EventArgs {
        public FailuresAccessor Accessor; public FailureProcessingResult Result = FailureProcessingResult.Continue;
        public FailuresAccessor GetFailuresAccessor() => Accessor;
        public void SetProcessingResult(FailureProcessingResult r) { Result = r; }
    }
}

namespace Autodesk.Revit.ApplicationServices
{
    using Autodesk.Revit.DB;
    using Autodesk.Revit.DB.Events;
    public class Application {
        public string VersionName = "fixture"; public string Username = "fixture";
        public List<Document> Documents = new List<Document>();
        public int ModalDialogs;
        public event EventHandler<DocumentOpeningEventArgs> DocumentOpening;
        public event EventHandler<DocumentCreatedEventArgs> DocumentCreated;
        public event EventHandler<DocumentSavedEventArgs> DocumentSaved;
        public event EventHandler<DocumentSynchronizedWithCentralEventArgs> DocumentSynchronizedWithCentral;
        public event EventHandler<DocumentChangedEventArgs> DocumentChanged;
        public event EventHandler<DocumentSavingEventArgs> DocumentSaving;
        public event EventHandler<DocumentSavingAsEventArgs> DocumentSavingAs;
        public event EventHandler<DocumentSynchronizingWithCentralEventArgs> DocumentSynchronizingWithCentral;
        public event EventHandler<DocumentClosingEventArgs> DocumentClosing;
        public event EventHandler<FailuresProcessingEventArgs> FailuresProcessing;
        public int OpeningHandlers => DocumentOpening?.GetInvocationList().Length ?? 0;
        // Every effect handler still attached; the window guard must leave this at 0 after a run.
        public int EffectHandlers => (DocumentChanged?.GetInvocationList().Length ?? 0) + (DocumentSaving?.GetInvocationList().Length ?? 0)
            + (DocumentSavingAs?.GetInvocationList().Length ?? 0) + (DocumentSynchronizingWithCentral?.GetInvocationList().Length ?? 0)
            + (DocumentClosing?.GetInvocationList().Length ?? 0) + (FailuresProcessing?.GetInvocationList().Length ?? 0)
            + (DocumentCreated?.GetInvocationList().Length ?? 0);
        public int Opens;
        public void Opening(string path) {
            var args = new DocumentOpeningEventArgs { PathName = path };
            DocumentOpening?.Invoke(this, args);
            if (args.Cancelled) throw new Exception("document opening cancelled");
        }
        public event EventHandler<DocumentOpenedEventArgs> DocumentOpened;
        public static string OpenedVersion = "v1";  // the version a model opened from disk has
        public static Dictionary<string, int> Saved = new Dictionary<string, int>(), Closed = new Dictionary<string, int>();
        public Document NewProjectDocument()
        {
            var created = new Document { Title = "Created", App = this };
            Documents.Add(created);
            DocumentCreated?.Invoke(this, new DocumentCreatedEventArgs { Document = created });
            return created;
        }
        public Document OpenDocumentFile(string path)
        {
            var already = Documents.FirstOrDefault(d => d.PathName == path);
            if (already != null) return already;  // an open model is returned as it is (the same model object)
            Opening(path); Opens++;
            var opened = new Document { PathName = path, Title = "Opened", App = this, Version = OpenedVersion };
            Documents.Add(opened);
            DocumentOpened?.Invoke(this, new DocumentOpenedEventArgs { Document = opened });
            return opened;
        }
        public void Changed(Document doc, List<ElementId> deleted) =>
            DocumentChanged?.Invoke(this, new DocumentChangedEventArgs { Operation = UndoOperation.TransactionCommitted, Deleted = deleted, Document = doc });
        public FailureProcessingResult Failures(Document doc, List<string> warnings)
        {
            var args = new FailuresProcessingEventArgs { Accessor = new FailuresAccessor {
                Messages = warnings.Select(w => new FailureMessageAccessor { Text = w }).ToList() } };
            FailuresProcessing?.Invoke(this, args);
            return args.Result;
        }
        // Raises the pre-event for kind; true when a handler cancelled it.
        public bool Pre(string kind, Document doc)
        {
            RevitAPIPreEventArgs args;
            switch (kind)
            {
                case "save": { var a = new DocumentSavingEventArgs { Document = doc }; DocumentSaving?.Invoke(this, a); args = a; break; }
                case "save-as": { var a = new DocumentSavingAsEventArgs { Document = doc }; DocumentSavingAs?.Invoke(this, a); args = a; break; }
                case "sync": { var a = new DocumentSynchronizingWithCentralEventArgs { Document = doc }; DocumentSynchronizingWithCentral?.Invoke(this, a); args = a; break; }
                default: { var a = new DocumentClosingEventArgs { Document = doc }; DocumentClosing?.Invoke(this, a); args = a; break; }
            }
            return args.Cancelled;
        }
    }
}
