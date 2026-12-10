using System;
using System.Collections.Generic;
using System.Collections.ObjectModel;
using System.IO;
using System.Linq;
using Avalonia.Media.Imaging;
using Avalonia.Platform;
using PrimalEditor_Avalonia.Common;
using PrimalEditor_Avalonia.Content;
using PrimalEditor_Avalonia.Native;
using PrimalEditor_Avalonia.Ui;
using PrimalEditor_Avalonia.ViewModels;

namespace PrimalEditor_Avalonia.Editors.Ui;

public sealed class UiTreeNodeVm : ViewModelBase
{
    public UiNode Node { get; }
    public string Id => Node.Id;
    public string Type => Node.Type;
    public string Display => $"{Node.Type}  {Node.Id}";
    public ObservableCollection<UiTreeNodeVm> Children { get; } = new();
    public UiTreeNodeVm(UiNode node) { Node = node; }
}

/// <summary>runtime-ui S3/T3.2：.pui.json 可视化 Designer（C# 文档事实源 + Engine 软件栅格预览）。</summary>
public sealed class UiDesignerViewModel : AssetEditorViewModel
{
    private UiDocument _doc = new();
    private bool _dirty;
    private UiTreeNodeVm? _selected;
    private string _selectedPropKey = "text";
    private string _selectedPropValue = "";
    private string _bindingPath = "";
    private string _bindingProperty = "text";
    private string _status = "";
    private int _previewWidth = 1280;
    private int _previewHeight = 720;
    private float _contentScale = 1f;
    private string _themePath = "";
    private WriteableBitmap? _preview;
    private float _selX, _selY, _selW, _selH;
    private bool _hasSelectionRect;

    public override (int W, int H)? PreferredInitialSize => (1180, 780);
    public override bool IsDirty => _dirty;
    public override void MarkDirty() { _dirty = true; OnPropertyChanged(nameof(IsDirty)); }
    public override void ClearDirty() { _dirty = false; OnPropertyChanged(nameof(IsDirty)); }

    public ObservableCollection<UiTreeNodeVm> TreeRoots { get; } = new();
    public ObservableCollection<string> ThemeOptions { get; } = new();
    public ObservableCollection<string> PresetSizes { get; } = new() { "1280x720", "900x600", "1920x1080" };

    public UiDocument Document => _doc;

    public UiTreeNodeVm? SelectedNode
    {
        get => _selected;
        set
        {
            if (_selected == value) return;
            _selected = value;
            OnPropertyChanged();
            SyncSelectedPropFields();
            RefreshSelectionRect();
        }
    }

    public string SelectedPropKey
    {
        get => _selectedPropKey;
        set { _selectedPropKey = value; OnPropertyChanged(); }
    }

    public string SelectedPropValue
    {
        get => _selectedPropValue;
        set { _selectedPropValue = value; OnPropertyChanged(); }
    }

    public string BindingPath
    {
        get => _bindingPath;
        set { _bindingPath = value; OnPropertyChanged(); }
    }

    public string BindingProperty
    {
        get => _bindingProperty;
        set { _bindingProperty = value; OnPropertyChanged(); }
    }

    public string Status
    {
        get => _status;
        private set { _status = value; OnPropertyChanged(); }
    }

    public int PreviewWidth
    {
        get => _previewWidth;
        set { if (_previewWidth == value) return; _previewWidth = value; OnPropertyChanged(); RequestPreview(); }
    }

    public int PreviewHeight
    {
        get => _previewHeight;
        set { if (_previewHeight == value) return; _previewHeight = value; OnPropertyChanged(); RequestPreview(); }
    }

    public float ContentScale
    {
        get => _contentScale;
        set { if (Math.Abs(_contentScale - value) < 1e-4f) return; _contentScale = value; OnPropertyChanged(); RequestPreview(); }
    }

    public string SelectedThemePath
    {
        get => _themePath;
        set
        {
            if (_themePath == value) return;
            _themePath = value ?? "";
            OnPropertyChanged();
            ApplyThemeAndPreview();
        }
    }

    public WriteableBitmap? Preview
    {
        get => _preview;
        private set { _preview = value; OnPropertyChanged(); OnPropertyChanged(nameof(HasPreview)); }
    }

    public bool HasPreview => _preview != null;
    public bool HasSelectionRect => _hasSelectionRect;
    public float SelectionX => _selX;
    public float SelectionY => _selY;
    public float SelectionW => _selW;
    public float SelectionH => _selH;

    public override void SetAsset(AssetInfo info)
    {
        base.SetAsset(info);
        LoadFromDisk();
        DiscoverThemes();
        RequestPreview();
    }

    public override void OnEditorClosed()
    {
        UiRuntimeNative.UnloadDocument();
        base.OnEditorClosed();
    }

    public override void Save()
    {
        if (Asset == null) return;
        File.WriteAllText(Asset.FullPath, _doc.Serialize());
        ClearDirty();
        Status = $"Saved {Asset.FileName}";
    }

    public override void Discard()
    {
        LoadFromDisk();
        ClearDirty();
        UndoRedo.Reset();
        Status = "Discarded changes";
        RequestPreview();
    }

    public void ReplaceDocumentFromJson(string json, bool markDirty)
    {
        var (doc, err) = UiDocument.Load(json);
        if (doc == null)
        {
            Status = err ?? "load failed";
            return;
        }
        _doc = doc;
        RebuildTree();
        if (markDirty) MarkDirty();
        RequestPreview();
    }

    public void ApplySelectedProperty()
    {
        if (SelectedNode == null || string.IsNullOrWhiteSpace(SelectedPropKey)) return;
        var node = SelectedNode.Node;
        node.Properties.TryGetValue(SelectedPropKey, out var old);
        var neu = SelectedPropValue ?? "";
        if (old == neu) return;
        node.Properties[SelectedPropKey] = neu;
        RecordChange(new UiDesignerUndoActions.SetPropertyAction(node, SelectedPropKey, old, neu, AfterMutate));
        AfterMutate();
    }

    public void ApplyBinding()
    {
        if (SelectedNode == null || string.IsNullOrWhiteSpace(BindingPath) || string.IsNullOrWhiteSpace(BindingProperty))
            return;
        var node = SelectedNode.Node;
        var old = node.Bindings.Select(b => new UiBinding { Path = b.Path, Property = b.Property }).ToList();
        var neu = old.ToList();
        var existing = neu.FindIndex(b => b.Property == BindingProperty);
        if (existing >= 0) neu[existing] = new UiBinding { Path = BindingPath, Property = BindingProperty };
        else neu.Add(new UiBinding { Path = BindingPath, Property = BindingProperty });
        node.Bindings = neu;
        RecordChange(new UiDesignerUndoActions.SetBindingsAction(node, old, neu, AfterMutate));
        AfterMutate();
    }

    public void AddChildNode(string type)
    {
        if (SelectedNode == null) return;
        var before = _doc.Serialize();
        var parent = SelectedNode.Node;
        var id = NextId(type.ToLowerInvariant());
        parent.Children.Add(new UiNode
        {
            Id = id,
            Type = type,
            Properties = new Dictionary<string, string>
            {
                ["text"] = id,
                ["width"] = "120",
                ["height"] = "32",
            },
        });
        var after = _doc.Serialize();
        RecordChange(new UiDesignerUndoActions.ReplaceDocumentAction(this, $"Add {type}", before, after));
        RebuildTree(selectId: id);
        MarkDirty();
        RequestPreview();
    }

    public void InsertStatusCardInstance()
    {
        if (SelectedNode == null) return;
        var before = _doc.Serialize();
        var id = NextId("card");
        SelectedNode.Node.Children.Add(new UiNode
        {
            Id = id,
            Type = "ComponentInstance",
            Properties = new Dictionary<string, string>
            {
                ["component"] = "StatusCard",
                ["title.text"] = "标题",
                ["width"] = "200",
                ["height"] = "88",
            },
        });
        var after = _doc.Serialize();
        RecordChange(new UiDesignerUndoActions.ReplaceDocumentAction(this, "Add StatusCard", before, after));
        RebuildTree(selectId: id);
        MarkDirty();
        RequestPreview();
    }

    public void SelectPresetSize(string preset)
    {
        var parts = (preset ?? "").Split('x', 'X');
        if (parts.Length != 2) return;
        if (!int.TryParse(parts[0], out var w) || !int.TryParse(parts[1], out var h)) return;
        PreviewWidth = w;
        PreviewHeight = h;
    }

    public void SelectAt(float x, float y)
    {
        var id = UiRuntimeNative.HitTest(x, y);
        if (string.IsNullOrEmpty(id))
        {
            // 无原生时：按文档树粗略跳过
            return;
        }
        SelectById(id);
    }

    public void NudgeSelectedOffset(float dx, float dy)
    {
        if (SelectedNode == null) return;
        var node = SelectedNode.Node;
        node.Properties.TryGetValue("offset", out var oldRaw);
        ParseOffset(oldRaw, out var ox, out var oy);
        var neu = $"{ox + dx},{oy + dy}";
        node.Properties.TryGetValue("offset", out var old);
        node.Properties["offset"] = neu;
        RecordChange(new UiDesignerUndoActions.SetPropertyAction(node, "offset", old, neu, AfterMutate));
        SelectedPropKey = "offset";
        SelectedPropValue = neu;
        AfterMutate();
    }

    public void ResizeSelected(float dw, float dh)
    {
        if (SelectedNode == null) return;
        var node = SelectedNode.Node;
        float w = 120, h = 32;
        if (node.Properties.TryGetValue("width", out var ws)) float.TryParse(ws, out w);
        if (node.Properties.TryGetValue("height", out var hs)) float.TryParse(hs, out h);
        w = Math.Max(8, w + dw);
        h = Math.Max(8, h + dh);
        var before = _doc.Serialize();
        node.Properties["width"] = w.ToString("0.###");
        node.Properties["height"] = h.ToString("0.###");
        var after = _doc.Serialize();
        RecordChange(new UiDesignerUndoActions.ReplaceDocumentAction(this, "Resize", before, after));
        AfterMutate();
    }

    private void AfterMutate()
    {
        MarkDirty();
        RebuildTree(selectId: SelectedNode?.Id);
        RequestPreview();
    }

    private void LoadFromDisk()
    {
        if (Asset == null || !File.Exists(Asset.FullPath))
        {
            _doc = new UiDocument { Name = "hud", Root = new UiNode { Id = "root", Type = "Panel" } };
            RebuildTree();
            Status = "New empty document";
            return;
        }
        var (doc, err) = UiDocument.Load(File.ReadAllText(Asset.FullPath));
        if (doc == null)
        {
            Status = err ?? "parse failed";
            return;
        }
        _doc = doc;
        RebuildTree();
        Status = $"Loaded {_doc.Name}";
    }

    private void RebuildTree(string? selectId = null)
    {
        TreeRoots.Clear();
        if (_doc.Root != null)
        {
            var rootVm = BuildTree(_doc.Root);
            TreeRoots.Add(rootVm);
        }
        OnPropertyChanged(nameof(TreeRoots));
        if (!string.IsNullOrEmpty(selectId))
            SelectById(selectId);
        else if (TreeRoots.Count > 0)
            SelectedNode = TreeRoots[0];
    }

    private static UiTreeNodeVm BuildTree(UiNode n)
    {
        var vm = new UiTreeNodeVm(n);
        foreach (var c in n.Children)
            vm.Children.Add(BuildTree(c));
        return vm;
    }

    private void SelectById(string id)
    {
        foreach (var r in TreeRoots)
        {
            var hit = Find(r, id);
            if (hit != null) { SelectedNode = hit; return; }
        }
    }

    private static UiTreeNodeVm? Find(UiTreeNodeVm n, string id)
    {
        if (n.Id == id) return n;
        foreach (var c in n.Children)
        {
            var f = Find(c, id);
            if (f != null) return f;
        }
        return null;
    }

    private void SyncSelectedPropFields()
    {
        if (SelectedNode == null) return;
        var props = SelectedNode.Node.Properties;
        if (props.TryGetValue(SelectedPropKey, out var v))
            SelectedPropValue = v;
        else if (props.Count > 0)
        {
            var first = props.First();
            SelectedPropKey = first.Key;
            SelectedPropValue = first.Value;
        }
        else
            SelectedPropValue = "";
        var bind = SelectedNode.Node.Bindings.FirstOrDefault();
        BindingPath = bind?.Path ?? "";
        BindingProperty = bind?.Property ?? "text";
    }

    private void DiscoverThemes()
    {
        ThemeOptions.Clear();
        ThemeOptions.Add("(none)");
        var candidates = new List<string>();
        void AddDir(string dir)
        {
            if (!Directory.Exists(dir)) return;
            foreach (var f in Directory.EnumerateFiles(dir, "*.ptheme.json"))
                candidates.Add(f);
        }
        if (Asset != null)
        {
            var project = FindProjectRoot(Asset.FullPath);
            if (project != null)
                AddDir(Path.Combine(project, "Content", "UI", "themes"));
        }
        // 仓库夹具（开发）
        var repo = FindRepoThemes();
        if (repo != null) AddDir(repo);
        foreach (var c in candidates.Distinct(StringComparer.OrdinalIgnoreCase))
            ThemeOptions.Add(c);
        SelectedThemePath = ThemeOptions.FirstOrDefault() ?? "(none)";
    }

    private static string? FindRepoThemes()
    {
        var dir = new DirectoryInfo(Directory.GetCurrentDirectory());
        for (var i = 0; i < 10 && dir != null; ++i, dir = dir.Parent)
        {
            var cand = Path.Combine(dir.FullName, "Testing", "RuntimeUI", "themes");
            if (Directory.Exists(cand)) return cand;
        }
        return null;
    }

    private static string? FindProjectRoot(string assetPath)
    {
        var dir = new DirectoryInfo(Path.GetDirectoryName(assetPath) ?? ".");
        for (var i = 0; i < 8 && dir != null; ++i, dir = dir.Parent)
        {
            if (Directory.EnumerateFiles(dir.FullName, "*.primal").Any())
                return dir.FullName;
        }
        return null;
    }

    private void ApplyThemeAndPreview()
    {
        if (!UiRuntimeNative.Available)
        {
            RequestPreview();
            return;
        }
        if (string.IsNullOrEmpty(_themePath) || _themePath == "(none)")
            UiRuntimeNative.ClearTheme();
        else
            UiRuntimeNative.LoadThemeFile(_themePath);
        RequestPreview();
    }

    public void RequestPreview()
    {
        if (!UiRuntimeNative.Available)
        {
            Preview = null;
            Status = string.IsNullOrEmpty(Status) ? "EngineDLL not loaded — document edit only" : Status;
            _hasSelectionRect = false;
            OnPropertyChanged(nameof(HasSelectionRect));
            return;
        }

        var json = _doc.Serialize();
        if (!UiRuntimeNative.LoadDocumentJson(json))
        {
            Status = "Native load failed (see stderr)";
            return;
        }
        // 相对 image 路径以 .pui.json 所在目录为搜索根
        if (Asset != null && !string.IsNullOrEmpty(Asset.FullPath))
        {
            var dir = Path.GetDirectoryName(Asset.FullPath);
            if (!string.IsNullOrEmpty(dir)) UiRuntimeNative.AddImageSearchRoot(dir);
        }
        // 组件库（可选）
        var repoComp = FindRepoThemes()?.Replace("themes", "components");
        if (repoComp != null)
        {
            var card = Path.Combine(repoComp, "status_card.pui.comp.json");
            if (File.Exists(card)) UiRuntimeNative.LoadComponentLibraryFile(card);
        }
        if (!string.IsNullOrEmpty(_themePath) && _themePath != "(none)")
            UiRuntimeNative.LoadThemeFile(_themePath);

        UiRuntimeNative.Layout(PreviewWidth, PreviewHeight, ContentScale);
        var bytes = new byte[PreviewWidth * PreviewHeight * 4];
        if (!UiRuntimeNative.TryCopyRaster(bytes, out var w, out var h) || w <= 0 || h <= 0)
        {
            Status = "Raster failed";
            Preview = null;
            return;
        }
        var bmp = new WriteableBitmap(new Avalonia.PixelSize(w, h), new Avalonia.Vector(96, 96),
            PixelFormat.Rgba8888, AlphaFormat.Unpremul);
        using (var fb = bmp.Lock())
        {
            System.Runtime.InteropServices.Marshal.Copy(bytes, 0, fb.Address, w * h * 4);
        }
        Preview = bmp;
        RefreshSelectionRect();
        Status = $"Preview {w}x{h} @{ContentScale:0.##}x";
    }

    private void RefreshSelectionRect()
    {
        _hasSelectionRect = false;
        if (SelectedNode != null && UiRuntimeNative.TryGetNodeRect(SelectedNode.Id, out _selX, out _selY, out _selW, out _selH))
            _hasSelectionRect = _selW > 0 && _selH > 0;
        OnPropertyChanged(nameof(HasSelectionRect));
        OnPropertyChanged(nameof(SelectionX));
        OnPropertyChanged(nameof(SelectionY));
        OnPropertyChanged(nameof(SelectionW));
        OnPropertyChanged(nameof(SelectionH));
    }

    private string NextId(string prefix)
    {
        var ids = new HashSet<string>(StringComparer.Ordinal);
        void Walk(UiNode n)
        {
            ids.Add(n.Id);
            foreach (var c in n.Children) Walk(c);
        }
        Walk(_doc.Root);
        for (var i = 1; i < 10000; ++i)
        {
            var id = $"{prefix}{i}";
            if (!ids.Contains(id)) return id;
        }
        return prefix + Guid.NewGuid().ToString("N")[..6];
    }

    private static void ParseOffset(string? raw, out float x, out float y)
    {
        x = y = 0;
        if (string.IsNullOrWhiteSpace(raw)) return;
        var parts = raw.Split(',');
        if (parts.Length >= 1) float.TryParse(parts[0].Trim(), out x);
        if (parts.Length >= 2) float.TryParse(parts[1].Trim(), out y);
    }
}
