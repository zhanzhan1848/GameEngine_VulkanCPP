using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text.Json;
using Avalonia.Media.Imaging;
using Avalonia.Platform;
using Primal.CliFramework;
using PrimalEditor_Avalonia.Editors;
using PrimalEditor_Avalonia.Editors.Ui;
using PrimalEditor_Avalonia.GameProject;
using PrimalEditor_Avalonia.Native;
using PrimalEditor_Avalonia.Ui;
using PrimalEditor_Avalonia.ViewModels;

namespace PrimalEditor_Avalonia.Cli;

/// <summary>
/// runtime-ui S3/T3.3：ui.* 命令面。文档事实源为 UiEditorState（.pui.json）；
/// 同路径 Designer 已打开时同步 ReplaceDocumentFromJson + Undo。
/// 几何校验与预览走 EngineDLL 软件栅格（与 Designer 同源）。
/// </summary>
public sealed class UiCommands
{
    private static WorldEditorViewModel RequireWorldEditor() =>
        EditorServices.WorldEditor
        ?? throw CliError.NotReady("编辑器视图中没有世界编辑器实例", "先在编辑器中打开项目");

    private static Project RequireProject() =>
        RequireWorldEditor().Project
        ?? throw CliError.NotReady("当前没有打开的项目", "先在编辑器中打开项目（editor.ping 查看 project 字段）");

    private static UiDocument RequireOpenDoc() =>
        UiEditorState.Current
        ?? throw CliError.NotReady("当前没有打开的 UI 文档", "先 ui.doc.create 或 ui.doc.open");

    // ===================================================================
    // 生命周期
    // ===================================================================

    [CliCommand("ui.doc.create",
        Description = "新建空 .pui.json 文档并打开（schemaVersion=2，root=Panel）。" +
                      "name 为文档名；path 可选（相对项目根或绝对），省略则仅内存（Dirty）。" +
                      "新建即替换当前打开文档。单位：逻辑布局键见节点 properties。",
        Example = """{"name":"hud","path":"Content/UI/hud.pui.json"}""")]
    public object DocCreate(string? name = null, string? path = null)
    {
        var project = RequireProject();
        var doc = new UiDocument
        {
            SchemaVersion = UiDocument.CurrentSchemaVersion,
            Name = string.IsNullOrWhiteSpace(name) ? "hud" : name!.Trim(),
            Root = new UiNode
            {
                Id = "root",
                Type = "Panel",
                Properties = new Dictionary<string, string>
                {
                    ["width"] = "1280",
                    ["height"] = "720",
                },
            },
        };
        string? resolved = null;
        if (!string.IsNullOrWhiteSpace(path))
        {
            resolved = ResolveUiPath(project, path!);
            var dir = Path.GetDirectoryName(resolved);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
        }
        UiEditorState.Open(doc, resolved, dirty: true);
        SyncDesignerFromState("ui.doc.create");
        return Describe(doc, created: true);
    }

    [CliCommand("ui.doc.open",
        Description = "打开 .pui.json（相对路径按项目根解析，也可绝对路径）。" +
                      "文件不存在/JSON 非法/schema 过高返回错误。打开即替换当前文档。",
        Example = """{"path":"Content/UI/hud.pui.json"}""")]
    public object DocOpen(string path)
    {
        if (string.IsNullOrWhiteSpace(path))
            throw CliError.InvalidParams("path 不能为空", @"示例: {""path"":""Content/UI/hud.pui.json""}");
        var project = RequireProject();
        var resolved = ResolveUiPath(project, path!);
        if (!File.Exists(resolved))
            throw CliError.NotFound($"UI 文档 '{path}'", "确认 .pui.json 在项目内或传绝对路径");
        var json = File.ReadAllText(resolved);
        var (doc, err) = UiDocument.Load(json);
        if (doc == null)
            throw new CliError(CliErrorCodes.EngineError, err ?? "加载失败", "检查 schemaVersion 与 JSON 语法");
        UiEditorState.Open(doc, resolved, dirty: false);
        SyncDesignerFromState("ui.doc.open");
        return Describe(doc, created: false);
    }

    [CliCommand("ui.doc.save",
        Description = "保存当前 UI 文档。path 可选；省略时用 CurrentPath，" +
                      "首次保存缺省 <project>/Content/UI/<name>.pui.json。返回落盘路径。",
        Example = """{}""")]
    public object DocSave(string? path = null)
    {
        var doc = RequireOpenDoc();
        var project = RequireProject();
        string resolved;
        if (!string.IsNullOrWhiteSpace(path))
            resolved = ResolveUiPath(project, path!);
        else if (!string.IsNullOrWhiteSpace(UiEditorState.CurrentPath))
            resolved = UiEditorState.CurrentPath!;
        else
            resolved = ResolveUiPath(project, Path.Combine("Content", "UI", $"{SanitizeFileName(doc.Name)}.pui.json"));

        var dir = Path.GetDirectoryName(resolved);
        if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
        File.WriteAllText(resolved, doc.Serialize());
        UiEditorState.SetPath(resolved);
        UiEditorState.ClearDirty();
        SyncDesignerFromState("ui.doc.save", markDirty: false);
        return new { path = resolved, name = doc.Name, schemaVersion = doc.SchemaVersion };
    }

    [CliCommand("ui.doc.info",
        Description = "返回当前打开 UI 文档摘要：name/schemaVersion/path/dirty/nodeCount。" +
                      "未打开返回 NOT_READY。",
        Example = """{}""")]
    public object DocInfo()
    {
        var doc = RequireOpenDoc();
        return Describe(doc, created: false);
    }

    // ===================================================================
    // 节点 / 绑定 / 锚点
    // ===================================================================

    [CliCommand("ui.node.add",
        Description = "在 parentId 下新增子节点。type 须为 UiTypes.Supported 之一；" +
                      "id 可选（默认 type+序号）；propertiesJson 为 JSON 对象字符串（值均为字符串）。" +
                      "冲突/未知 type/缺父节点失败。前置：ui.doc.create|open。",
        Example = """{"parentId":"root","type":"Text","id":"title","propertiesJson":"{\"text\":\"你好\",\"width\":\"200\",\"height\":\"32\"}"}""")]
    public object NodeAdd(string parentId, string type, string? id = null, string? propertiesJson = null)
    {
        var doc = RequireOpenDoc();
        if (string.IsNullOrWhiteSpace(parentId))
            throw CliError.InvalidParams("parentId 不能为空");
        if (string.IsNullOrWhiteSpace(type) || !UiTypes.Supported.Contains(type))
            throw CliError.InvalidParams($"未知控件类型 '{type}'",
                "支持: " + string.Join(", ", UiTypes.Supported));
        var parent = FindNode(doc.Root, parentId)
            ?? throw CliError.NotFound($"父节点 '{parentId}'", "先 ui.doc.info / 树遍历核对 id");
        var newId = string.IsNullOrWhiteSpace(id) ? NextId(doc, type.ToLowerInvariant()) : id!.Trim();
        if (FindNode(doc.Root, newId) != null)
            throw CliError.InvalidParams($"节点 id '{newId}' 已存在", "换一个 id 或省略让系统生成");

        var props = ParsePropertiesJson(propertiesJson) ?? new Dictionary<string, string>
        {
            ["text"] = newId,
            ["width"] = "120",
            ["height"] = "32",
        };
        var before = doc.Serialize();
        var node = new UiNode { Id = newId, Type = type, Properties = props };
        parent.Children.Add(node);
        CommitMutation(doc, before, $"ui.node.add {newId}");
        return new { id = newId, type, parentId };
    }

    [CliCommand("ui.node.set",
        Description = "按 id 合并设置属性。propertiesJson 为 JSON 对象字符串（值均为字符串；" +
                      "layout 键如 width/height/anchor 亦写入 properties）。未传的键保留。节点不存在 → NOT_FOUND。",
        Example = """{"id":"title","propertiesJson":"{\"text\":\"新标题\",\"width\":\"240\"}"}""")]
    public object NodeSet(string id, string propertiesJson)
    {
        var doc = RequireOpenDoc();
        if (string.IsNullOrWhiteSpace(id))
            throw CliError.InvalidParams("id 不能为空");
        var node = FindNode(doc.Root, id)
            ?? throw CliError.NotFound($"节点 '{id}'", "核对 ui.doc 树中的 id");
        var map = ParsePropertiesJson(propertiesJson)
            ?? throw CliError.InvalidParams("propertiesJson 须为非空 JSON 对象",
                """示例: "{\"text\":\"x\"}" """.Trim());
        if (map.Count == 0)
            throw CliError.InvalidParams("propertiesJson 不能为空对象");

        var before = doc.Serialize();
        foreach (var (k, v) in map)
            node.Properties[k] = v ?? "";
        CommitMutation(doc, before, $"ui.node.set {id}");
        return new { id, properties = node.Properties };
    }

    [CliCommand("ui.node.remove",
        Description = "按 id 删除节点（禁止删除 root）。子树一并删除。",
        Example = """{"id":"title"}""")]
    public object NodeRemove(string id)
    {
        var doc = RequireOpenDoc();
        if (string.IsNullOrWhiteSpace(id))
            throw CliError.InvalidParams("id 不能为空");
        if (string.Equals(id, doc.Root.Id, StringComparison.Ordinal))
            throw CliError.InvalidParams("不能删除 root", "改 root 属性用 ui.node.set");
        var before = doc.Serialize();
        if (!RemoveNode(doc.Root, id))
            throw CliError.NotFound($"节点 '{id}'", "核对树中 id");
        CommitMutation(doc, before, $"ui.node.remove {id}");
        return new { removed = id };
    }

    [CliCommand("ui.bind.set",
        Description = "为节点设置/覆盖一条绑定：UI property ← 数据上下文 path（点分层）。" +
                      "同 property 覆盖；不校验路径是否存在（由 ui.validate 报 missing_binding）。",
        Example = """{"id":"hp","path":"player.health","property":"text"}""")]
    public object BindSet(string id, string path, string property = "text")
    {
        var doc = RequireOpenDoc();
        if (string.IsNullOrWhiteSpace(id))
            throw CliError.InvalidParams("id 不能为空");
        if (string.IsNullOrWhiteSpace(path))
            throw CliError.InvalidParams("path 不能为空", @"示例: ""player.health""");
        if (string.IsNullOrWhiteSpace(property))
            throw CliError.InvalidParams("property 不能为空", @"常用: text/value/isVisible");
        var node = FindNode(doc.Root, id)
            ?? throw CliError.NotFound($"节点 '{id}'", "核对树中 id");

        var before = doc.Serialize();
        var list = node.Bindings.Select(b => new UiBinding { Path = b.Path, Property = b.Property }).ToList();
        var idx = list.FindIndex(b => b.Property == property);
        var neu = new UiBinding { Path = path.Trim(), Property = property.Trim() };
        if (idx >= 0) list[idx] = neu;
        else list.Add(neu);
        node.Bindings = list;
        CommitMutation(doc, before, $"ui.bind.set {id}.{property}");
        return new { id, path = neu.Path, property = neu.Property };
    }

    [CliCommand("ui.anchor3d.attach",
        Description = "将节点标为 WorldAnchor（若尚不是）并写入 3D 锚点属性：" +
                      "entityGuid（文档元数据）、socket、worldX/Y/Z（米，右手系）、avoidGroup。" +
                      "运行时世界位姿仍可由引擎 SetWorldAnchorPose 注入；缺实体不崩溃，validate 可另报。",
        Example = """{"id":"tag1","entityGuid":"00000000-0000-0000-0000-000000000001","worldX":0,"worldY":1.5,"worldZ":0}""")]
    public object Anchor3dAttach(
        string id,
        string? entityGuid = null,
        string? socket = null,
        double worldX = 0,
        double worldY = 0,
        double worldZ = 0,
        int avoidGroup = 0)
    {
        var doc = RequireOpenDoc();
        if (string.IsNullOrWhiteSpace(id))
            throw CliError.InvalidParams("id 不能为空");
        var node = FindNode(doc.Root, id)
            ?? throw CliError.NotFound($"节点 '{id}'", "核对树中 id");

        var before = doc.Serialize();
        node.Type = "WorldAnchor";
        if (!string.IsNullOrWhiteSpace(entityGuid))
            node.Properties["entityGuid"] = entityGuid!.Trim();
        if (!string.IsNullOrWhiteSpace(socket))
            node.Properties["socket"] = socket!.Trim();
        node.Properties["worldX"] = worldX.ToString(CultureInfo.InvariantCulture);
        node.Properties["worldY"] = worldY.ToString(CultureInfo.InvariantCulture);
        node.Properties["worldZ"] = worldZ.ToString(CultureInfo.InvariantCulture);
        node.Properties["avoidGroup"] = avoidGroup.ToString(CultureInfo.InvariantCulture);
        if (!node.Properties.ContainsKey("width")) node.Properties["width"] = "120";
        if (!node.Properties.ContainsKey("height")) node.Properties["height"] = "32";
        CommitMutation(doc, before, $"ui.anchor3d.attach {id}");
        return new
        {
            id,
            type = node.Type,
            entityGuid = node.Properties.GetValueOrDefault("entityGuid"),
            socket = node.Properties.GetValueOrDefault("socket"),
            worldX,
            worldY,
            worldZ,
            avoidGroup,
        };
    }

    // ===================================================================
    // validate / preview
    // ===================================================================

    [CliCommand("ui.validate",
        Description = "校验当前 UI 文档：结构错误、断绑、重叠、越界/安全区、文本截断启发式。" +
                      "width/height 为预览视口物理像素（默认 1280×720）；safe* 为安全区 inset。" +
                      "themePath/componentLibraryPath 可选（与 Designer 同源加载）。" +
                      "有 issue 仍 ok（issueCount>0），便于 LLM 自修；未打开文档 → NOT_READY。" +
                      "几何项需 EngineDLL 已加载，否则仅返回结构+绑定。",
        Example = """{"width":1280,"height":720,"themePath":"Testing/RuntimeUI/themes/game_dark_hud.ptheme.json"}""")]
    public object Validate(
        int width = 1280,
        int height = 720,
        float safeLeft = 0,
        float safeTop = 0,
        float safeRight = 0,
        float safeBottom = 0,
        float contentScale = 1f,
        string? themePath = null,
        string? componentLibraryPath = null)
    {
        var doc = RequireOpenDoc();
        if (width < 1 || height < 1)
            throw CliError.InvalidParams("width/height 须 ≥ 1");
        if (contentScale <= 0)
            throw CliError.InvalidParams("contentScale 须 > 0");

        Func<string, (float X, float Y, float W, float H)?>? getRect = null;
        string? engineNote = null;
        if (UiRuntimeNative.Available)
        {
            if (!UiRuntimeNative.LoadDocumentJson(doc.Serialize()))
                engineNote = "Engine 加载文档失败，跳过几何检查";
            else
            {
                ApplyThemeAndComponents(themePath, componentLibraryPath);
                UiRuntimeNative.Layout(width, height, contentScale);
                getRect = id =>
                {
                    if (!UiRuntimeNative.TryGetNodeRect(id, out var x, out var y, out var w, out var h))
                        return null;
                    return (x, y, w, h);
                };
            }
        }
        else
        {
            engineNote = "EngineDLL 未加载，跳过几何检查";
        }

        var issues = UiValidate.Run(doc, new UiValidate.Options
        {
            WidthPx = width,
            HeightPx = height,
            SafeLeft = safeLeft,
            SafeTop = safeTop,
            SafeRight = safeRight,
            SafeBottom = safeBottom,
            GetRect = getRect,
            BindingContext = null,
        });

        return new
        {
            issueCount = issues.Count,
            engineNote,
            viewport = new { width, height, contentScale, safeLeft, safeTop, safeRight, safeBottom },
            issues = issues.Select(i => new
            {
                code = i.Code,
                nodeId = i.NodeId,
                otherNodeId = i.OtherNodeId,
                message = i.Message,
                rect = i.Rect,
            }).ToArray(),
        };
    }

    [CliCommand("ui.preview.capture",
        Description = "用 Engine 软件栅格导出当前 UI 文档预览 PNG（与 Designer 同源）。" +
                      "path 为目标文件；width/height 物理像素；contentScale 为 DPI 倍率。" +
                      "themePath/componentLibraryPath 可选（与 Designer RequestPreview 对齐）。" +
                      "需 EngineDLL；失败 → ENGINE_ERROR。",
        Example = """{"path":"/tmp/ui_preview.png","width":1280,"height":720,"themePath":"Testing/RuntimeUI/themes/game_dark_hud.ptheme.json","componentLibraryPath":"Testing/RuntimeUI/components/status_card.pui.comp.json"}""")]
    public object PreviewCapture(
        string path,
        int width = 1280,
        int height = 720,
        float contentScale = 1f,
        string? themePath = null,
        string? componentLibraryPath = null)
    {
        var doc = RequireOpenDoc();
        if (string.IsNullOrWhiteSpace(path))
            throw CliError.InvalidParams("path 不能为空", @"示例: {""path"":""/tmp/ui_preview.png""}");
        if (width < 1 || height < 1)
            throw CliError.InvalidParams("width/height 须 ≥ 1");
        if (contentScale <= 0)
            throw CliError.InvalidParams("contentScale 须 > 0");
        if (!UiRuntimeNative.Available)
            throw CliError.NotReady("EngineDLL 未加载", "在编辑器进程内调用；确认原生桥已初始化");

        if (!UiRuntimeNative.LoadDocumentJson(doc.Serialize()))
            throw new CliError(CliErrorCodes.EngineError, "UiLoadDocumentJson 失败", "检查 .pui.json 是否可被引擎解析");
        ApplyThemeAndComponents(themePath, componentLibraryPath);
        UiRuntimeNative.Layout(width, height, contentScale);
        var bytes = new byte[width * height * 4];
        if (!UiRuntimeNative.TryCopyRaster(bytes, out var w, out var h) || w <= 0 || h <= 0)
            throw new CliError(CliErrorCodes.EngineError, "UiCopyRasterRgba 失败", "缩小分辨率后重试");

        var resolved = Path.GetFullPath(path!);
        var dir = Path.GetDirectoryName(resolved);
        if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);

        var bmp = new WriteableBitmap(new Avalonia.PixelSize(w, h), new Avalonia.Vector(96, 96),
            PixelFormat.Rgba8888, AlphaFormat.Unpremul);
        using (var fb = bmp.Lock())
        {
            System.Runtime.InteropServices.Marshal.Copy(bytes, 0, fb.Address, w * h * 4);
        }
        bmp.Save(resolved);

        return new { path = resolved, width = w, height = h, contentScale, bytes = w * h * 4 };
    }

    // ===================================================================
    // helpers
    // ===================================================================

    private static object Describe(UiDocument doc, bool created)
    {
        var count = 0;
        void Walk(UiNode n) { count++; foreach (var c in n.Children) Walk(c); }
        Walk(doc.Root);
        return new
        {
            created,
            name = doc.Name,
            schemaVersion = doc.SchemaVersion,
            path = UiEditorState.CurrentPath,
            dirty = UiEditorState.Dirty,
            rootId = doc.Root.Id,
            nodeCount = count,
        };
    }

    private static string ResolveUiPath(Project project, string path)
    {
        if (Path.IsPathRooted(path)) return Path.GetFullPath(path);
        return Path.GetFullPath(Path.Combine(project.Path, path));
    }

    private static string SanitizeFileName(string name)
    {
        var invalid = Path.GetInvalidFileNameChars();
        var chars = name.Select(c => invalid.Contains(c) ? '_' : c).ToArray();
        var s = new string(chars).Trim();
        return string.IsNullOrEmpty(s) ? "hud" : s;
    }

    private static void ApplyThemeAndComponents(string? themePath, string? componentLibraryPath)
    {
        if (!string.IsNullOrWhiteSpace(themePath))
        {
            var resolved = ResolveMaybeRelative(themePath!);
            if (!File.Exists(resolved))
                throw CliError.NotFound($"主题文件 '{themePath}'", "传仓库相对或绝对 .ptheme.json 路径");
            if (!UiRuntimeNative.LoadThemeFile(resolved))
                throw new CliError(CliErrorCodes.EngineError, $"UiLoadThemeFile 失败: {resolved}",
                    "检查 .ptheme.json schema");
        }
        if (!string.IsNullOrWhiteSpace(componentLibraryPath))
        {
            var resolved = ResolveMaybeRelative(componentLibraryPath!);
            if (!File.Exists(resolved))
                throw CliError.NotFound($"组件库 '{componentLibraryPath}'", "传 .pui.comp.json 路径");
            if (!UiRuntimeNative.LoadComponentLibraryFile(resolved))
                throw new CliError(CliErrorCodes.EngineError, $"UiLoadComponentLibraryFile 失败: {resolved}",
                    "检查组件库 JSON");
        }
    }

    private static string ResolveMaybeRelative(string path)
    {
        if (Path.IsPathRooted(path)) return Path.GetFullPath(path);
        // 优先项目根，否则仓库 cwd（CI / 冒烟脚本常用 Testing/RuntimeUI/...）
        try
        {
            var project = EditorServices.WorldEditor?.Project;
            if (project != null)
            {
                var underProject = Path.GetFullPath(Path.Combine(project.Path, path));
                if (File.Exists(underProject)) return underProject;
            }
        }
        catch { /* ignore */ }
        return Path.GetFullPath(path);
    }

    private static Dictionary<string, string>? ParsePropertiesJson(string? propertiesJson)
    {
        if (string.IsNullOrWhiteSpace(propertiesJson)) return null;
        try
        {
            return JsonSerializer.Deserialize<Dictionary<string, string>>(propertiesJson!);
        }
        catch (JsonException ex)
        {
            throw CliError.InvalidParams($"propertiesJson 不是合法的 JSON 对象：{ex.Message}",
                """示例: "{\"text\":\"你好\",\"width\":\"200\"}" """.Trim());
        }
    }

    private static UiNode? FindNode(UiNode node, string id)
    {
        if (string.Equals(node.Id, id, StringComparison.Ordinal)) return node;
        foreach (var c in node.Children)
        {
            var f = FindNode(c, id);
            if (f != null) return f;
        }
        return null;
    }

    private static bool RemoveNode(UiNode parent, string id)
    {
        for (var i = 0; i < parent.Children.Count; i++)
        {
            if (string.Equals(parent.Children[i].Id, id, StringComparison.Ordinal))
            {
                parent.Children.RemoveAt(i);
                return true;
            }
            if (RemoveNode(parent.Children[i], id)) return true;
        }
        return false;
    }

    private static string NextId(UiDocument doc, string prefix)
    {
        var used = new HashSet<string>(StringComparer.Ordinal);
        void Walk(UiNode n)
        {
            used.Add(n.Id);
            foreach (var c in n.Children) Walk(c);
        }
        Walk(doc.Root);
        for (var i = 1; i < 10000; i++)
        {
            var id = $"{prefix}{i}";
            if (!used.Contains(id)) return id;
        }
        return $"{prefix}_{Guid.NewGuid():N}"[..16];
    }

    private static void CommitMutation(UiDocument doc, string beforeJson, string undoName)
    {
        UiEditorState.MarkDirty();
        var after = doc.Serialize();
        var designer = FindOpenDesigner(UiEditorState.CurrentPath);
        if (designer != null)
        {
            designer.ReplaceDocumentFromJson(after, markDirty: true);
            // 与画布同 Undo 栈：整文档替换
            designer.UndoRedo.Add(new UiDesignerUndoActions.ReplaceDocumentAction(
                designer, undoName, beforeJson, after));
            // ReplaceDocumentFromJson 已用 after；但 State.Current 仍是同一引用树——
            // Designer 内部另有一份 _doc。把 State 指到 Designer.Document 保持单一事实源。
            UiEditorState.Open(designer.Document, UiEditorState.CurrentPath, dirty: true);
        }
        else
        {
            // 无 Designer：State.Current 已是变异后的同一实例
            _ = after;
        }
        UiEditorState.FireChanged();
    }

    private static void SyncDesignerFromState(string reason, bool markDirty = true)
    {
        var designer = FindOpenDesigner(UiEditorState.CurrentPath);
        if (designer == null || UiEditorState.Current == null) return;
        designer.ReplaceDocumentFromJson(UiEditorState.Current.Serialize(), markDirty);
        _ = reason;
    }

    private static UiDesignerViewModel? FindOpenDesigner(string? path)
    {
        if (string.IsNullOrWhiteSpace(path)) return null;
        string full;
        try { full = Path.GetFullPath(path); }
        catch { full = path!; }
        foreach (var host in AssetEditorRegistry.OpenHosts)
        {
            if (host.ViewModel is not UiDesignerViewModel vm || vm.Asset == null) continue;
            string existing;
            try { existing = Path.GetFullPath(vm.Asset.FullPath); }
            catch { existing = vm.Asset.FullPath; }
            if (string.Equals(existing, full, StringComparison.OrdinalIgnoreCase))
                return vm;
        }
        return null;
    }
}
