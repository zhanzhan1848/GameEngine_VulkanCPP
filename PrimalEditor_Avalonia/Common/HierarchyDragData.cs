using PrimalEditor_Avalonia.Components;

namespace PrimalEditor_Avalonia.Common;

/// <summary>Drag payload for hierarchy reparent drags (same-process
/// DragDrop; no serialization involved).</summary>
public sealed class HierarchyDragData
{
    public GameEntity[] Entities { get; }
    public HierarchyDragData(GameEntity[] entities) => Entities = entities;
}
