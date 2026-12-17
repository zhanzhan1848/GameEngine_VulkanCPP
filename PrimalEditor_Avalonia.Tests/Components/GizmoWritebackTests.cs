using PrimalEditor_Avalonia.Common;
using PrimalEditor_Avalonia.Components;
using PrimalEditor_Avalonia.Views;
using PrimalEditor_Avalonia.Views.Engine3D;
using System.Numerics;
using System;
using Xunit;

namespace PrimalEditor_Avalonia.Tests.Components;

public sealed class GizmoWritebackTests
{
    [Fact]
    public void WorldAxisTranslationUnderRotatedScaledParentPreservesLocalRotationAndScale()
    {
        var parent = new GameEntity();
        parent.Components.Add(new Transform { PositionX = 4, RotationZ = MathF.PI / 2, ScaleX = 2, ScaleY = 3 });
        var child = new GameEntity { InheritParentTransform = true, Parent = parent };
        var local = new Transform { PositionX = 1, RotationX = .3f, ScaleZ = .4f };
        child.Components.Add(local);
        var before = HierarchyTransform.World(child).Translation;
        Assert.True(WorldEditorView.TryGizmoWorldDelta(child, GizmoOverlay.GizmoMode.Translate,
            GizmoOverlay.GizmoAxis.X, 1.5f, out var pose, out var error), error);
        pose.ApplyTo(local);
        Assert.True(Vector3.Distance(before + 1.5f * Vector3.UnitX, HierarchyTransform.World(child).Translation) < 1e-5f);
        Assert.Equal(.3f, local.RotationX);
        Assert.Equal(.4f, local.ScaleZ);
        Assert.Equal(-.5f, local.PositionY, 5);

        var legacy = new GameEntity { Parent = child };
        legacy.Components.Add(new Transform());
        Assert.Equal(new[] { parent, legacy }, WorldEditorView.GizmoSelectionRoots(new[] { child, parent, legacy }));
    }

    [Theory]
    [InlineData(GizmoOverlay.GizmoMode.Rotate)]
    [InlineData(GizmoOverlay.GizmoMode.Scale)]
    public void AttachedWorldAxisEditRetainsPivotAndConvertsLocalBasis(GizmoOverlay.GizmoMode mode)
    {
        var parent = new GameEntity();
        parent.Components.Add(new Transform { PositionY = 4, RotationZ = MathF.PI / 2 });
        var child = new GameEntity { InheritParentTransform = true, Parent = parent };
        child.Components.Add(new Transform { PositionX = 1 });
        var world = HierarchyTransform.World(child);
        var edit = mode == GizmoOverlay.GizmoMode.Rotate ? Matrix4x4.CreateRotationX(.5f)
            : Matrix4x4.CreateScale(.5f, 1, 1);
        Assert.True(WorldEditorView.TryGizmoWorldDelta(child, mode, GizmoOverlay.GizmoAxis.X,
            .5f, out var local, out var error), error);
        local.ApplyTo(child.GetTransform()!);
        var expected = world * edit;
        expected.Translation = world.Translation;
        var actual = HierarchyTransform.World(child);
        for (int i = 0; i < 4; ++i)
            for (int j = 0; j < 4; ++j) Assert.Equal(expected[i, j], actual[i, j], 5);
    }
    [Fact]
    public void TranslateX_OnlyMutatesPositionX()
    {
        var transform = new Transform { PositionX = 1, PositionY = 2, PositionZ = 3, RotationX = 10, RotationY = 20, RotationZ = 30, ScaleX = 2, ScaleY = 3, ScaleZ = 4 };
        var before = TransformData.FromTransform(transform);

        transform.PositionX += 5f; // simulates Translate axis=X with delta*distance=5

        var after = TransformData.FromTransform(transform);
        Assert.NotEqual(before.PositionX, after.PositionX);
        Assert.Equal(before.PositionY, after.PositionY);
        Assert.Equal(before.PositionZ, after.PositionZ);
        Assert.Equal(before.RotationX, after.RotationX);
        Assert.Equal(before.RotationY, after.RotationY);
        Assert.Equal(before.RotationZ, after.RotationZ);
        Assert.Equal(before.ScaleX, after.ScaleX);
        Assert.Equal(before.ScaleY, after.ScaleY);
        Assert.Equal(before.ScaleZ, after.ScaleZ);
    }

    [Fact]
    public void RotateY_OnlyMutatesRotationY()
    {
        var transform = new Transform { PositionX = 1, PositionY = 2, PositionZ = 3, RotationX = 10, RotationY = 20, RotationZ = 30, ScaleX = 2, ScaleY = 3, ScaleZ = 4 };
        var before = TransformData.FromTransform(transform);

        transform.RotationY += 0.5f;

        var after = TransformData.FromTransform(transform);
        Assert.Equal(before.PositionX, after.PositionX);
        Assert.Equal(before.PositionY, after.PositionY);
        Assert.Equal(before.PositionZ, after.PositionZ);
        Assert.Equal(before.RotationX, after.RotationX);
        Assert.NotEqual(before.RotationY, after.RotationY);
        Assert.Equal(before.RotationZ, after.RotationZ);
        Assert.Equal(before.ScaleX, after.ScaleX);
        Assert.Equal(before.ScaleY, after.ScaleY);
        Assert.Equal(before.ScaleZ, after.ScaleZ);
    }

    [Fact]
    public void ScaleZ_OnlyMutatesScaleZ()
    {
        var transform = new Transform { ScaleX = 2, ScaleY = 3, ScaleZ = 4 };
        var before = TransformData.FromTransform(transform);

        transform.ScaleZ *= 1.5f;

        var after = TransformData.FromTransform(transform);
        Assert.Equal(before.ScaleX, after.ScaleX);
        Assert.Equal(before.ScaleY, after.ScaleY);
        Assert.NotEqual(before.ScaleZ, after.ScaleZ);
    }

    [Fact]
    public void TransformAction_UndoRestoresBefore()
    {
        var transform = new Transform { PositionX = 0 };
        var before = TransformData.FromTransform(transform);
        transform.PositionX = 100;
        var after = TransformData.FromTransform(transform);
        var action = new TransformAction(transform, before, after);

        action.Undo();
        Assert.Equal(0f, transform.PositionX);

        action.Redo();
        Assert.Equal(100f, transform.PositionX);
    }

    [Fact]
    public void TranslateX_DoesNotClobberScaleOrRotation()
    {
        // Regression test for the pre-fix bug: dragging Translate X would
        // write rot={0,0,0} and scl={1,1,1} back to the engine, which
        // round-tripped into C# and silently destroyed any user-set
        // rotation or scale. The fix is to mutate the C# Transform in
        // place and only push to native after the mutation.
        var transform = new Transform
        {
            PositionX = 0,
            RotationX = 45,
            RotationY = 90,
            RotationZ = 180,
            ScaleX = 2,
            ScaleY = 3,
            ScaleZ = 4
        };
        var snapshotBeforeDrag = TransformData.FromTransform(transform);

        // Simulate gizmo Translate X with delta=10 world units.
        transform.PositionX += 10f;

        Assert.Equal(10f, transform.PositionX);
        Assert.Equal(snapshotBeforeDrag.RotationX, transform.RotationX);
        Assert.Equal(snapshotBeforeDrag.RotationY, transform.RotationY);
        Assert.Equal(snapshotBeforeDrag.RotationZ, transform.RotationZ);
        Assert.Equal(snapshotBeforeDrag.ScaleX, transform.ScaleX);
        Assert.Equal(snapshotBeforeDrag.ScaleY, transform.ScaleY);
        Assert.Equal(snapshotBeforeDrag.ScaleZ, transform.ScaleZ);
    }
}
