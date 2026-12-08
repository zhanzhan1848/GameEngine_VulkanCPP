using System;

namespace PrimalEditor_Avalonia.Ui;

/// <summary>
/// 当前打开的 UI 文档（CLI 与 Designer 共享的编辑态事实源；
/// CliHost 已把命令编组到 UI 线程，读写无锁）。
/// 修改类操作经 UiCommands 改 Current 文档；若同路径 Designer 已打开则同步画布 Undo。
/// </summary>
public static class UiEditorState
{
    public static UiDocument? Current { get; private set; }

    /// <summary>当前 .pui.json 落盘路径（create 未保存时可为 null）。</summary>
    public static string? CurrentPath { get; private set; }

    public static bool Dirty { get; private set; }

    public static event Action? Changed;

    public static void FireChanged() => Changed?.Invoke();

    public static bool IsOpen => Current != null;

    public static void Open(UiDocument doc, string? path, bool dirty = false)
    {
        Current = doc ?? throw new ArgumentNullException(nameof(doc));
        CurrentPath = path;
        Dirty = dirty;
        FireChanged();
    }

    public static void MarkDirty()
    {
        if (Current == null || Dirty) return;
        Dirty = true;
        FireChanged();
    }

    public static void ClearDirty()
    {
        if (!Dirty) return;
        Dirty = false;
        FireChanged();
    }

    public static void SetPath(string path)
    {
        CurrentPath = path ?? throw new ArgumentNullException(nameof(path));
        FireChanged();
    }

    /// <summary>关闭当前文档（返回被关闭的文档；null = 本来就没开）。</summary>
    public static UiDocument? Close()
    {
        var closed = Current;
        Current = null;
        CurrentPath = null;
        Dirty = false;
        if (closed != null) FireChanged();
        return closed;
    }
}
