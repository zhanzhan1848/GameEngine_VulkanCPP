using System;
using System.Collections.Generic;
using PrimalEditor_Avalonia.Common;
using PrimalEditor_Avalonia.Ui;

namespace PrimalEditor_Avalonia.Editors.Ui;

public static class UiDesignerUndoActions
{
    public sealed class SetPropertyAction : IUndoRedoAction
    {
        private readonly UiNode _node;
        private readonly string _key;
        private readonly string? _old;
        private readonly string _neu;
        private readonly Action _after;
        public string Name => $"UI Set {_node.Id}.{_key}";
        public SetPropertyAction(UiNode node, string key, string? old, string neu, Action after)
        {
            _node = node; _key = key; _old = old; _neu = neu; _after = after;
        }
        public void Undo()
        {
            if (_old == null) _node.Properties.Remove(_key);
            else _node.Properties[_key] = _old;
            _after();
        }
        public void Redo()
        {
            _node.Properties[_key] = _neu;
            _after();
        }
    }

    public sealed class ReplaceDocumentAction : IUndoRedoAction
    {
        private readonly UiDesignerViewModel _vm;
        private readonly string _beforeJson;
        private readonly string _afterJson;
        public string Name { get; }
        public ReplaceDocumentAction(UiDesignerViewModel vm, string name, string beforeJson, string afterJson)
        {
            _vm = vm; Name = name; _beforeJson = beforeJson; _afterJson = afterJson;
        }
        public void Undo() => _vm.ReplaceDocumentFromJson(_beforeJson, markDirty: true);
        public void Redo() => _vm.ReplaceDocumentFromJson(_afterJson, markDirty: true);
    }

    public sealed class SetBindingsAction : IUndoRedoAction
    {
        private readonly UiNode _node;
        private readonly List<UiBinding> _old;
        private readonly List<UiBinding> _neu;
        private readonly Action _after;
        public string Name => $"UI Bindings {_node.Id}";
        public SetBindingsAction(UiNode node, List<UiBinding> old, List<UiBinding> neu, Action after)
        {
            _node = node;
            _old = Clone(old);
            _neu = Clone(neu);
            _after = after;
        }
        public void Undo() { _node.Bindings = Clone(_old); _after(); }
        public void Redo() { _node.Bindings = Clone(_neu); _after(); }
        private static List<UiBinding> Clone(List<UiBinding> src)
        {
            var list = new List<UiBinding>(src.Count);
            foreach (var b in src)
                list.Add(new UiBinding { Path = b.Path, Property = b.Property });
            return list;
        }
    }
}
