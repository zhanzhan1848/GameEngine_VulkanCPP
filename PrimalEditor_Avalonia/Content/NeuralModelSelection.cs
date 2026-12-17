using System;
using PrimalEditor_Avalonia.Common;
using PrimalEditor_Avalonia.GameProject;

namespace PrimalEditor_Avalonia.Content;

public static class NeuralModelSelection
{
    public static void Set(Project project, UndoRedo undo, NeuralModelBinding? next)
    {
        ArgumentNullException.ThrowIfNull(project);
        if (next != null) NeuralModelStore.Resolve(project, next);
        var previous = project.NeuralModel;
        if (previous == next) return;
        void Apply(NeuralModelBinding? selection)
        {
            project.NeuralModel = selection;
            project.MarkDirty();
        }
        Apply(next);
        undo.Add(new DelegateAction("Select neural model", () => Apply(previous), () => Apply(next)));
    }
}
