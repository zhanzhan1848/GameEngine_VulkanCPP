using System;
using System.IO;
using System.Linq;
using System.Numerics;
using PrimalEditor_Avalonia.Common;
using PrimalEditor_Avalonia.Components;
using PrimalEditor_Avalonia.GameProject;
using PrimalEditor_Avalonia.Tests.TestInfrastructure;
using PrimalEditor_Avalonia.ViewModels;
using Xunit;

namespace PrimalEditor_Avalonia.Tests.Common;

public sealed class KeepWorldHierarchyTests
{
    [Fact]
    public void InspectorToggle_PreservesWorldPoseAndRestoresExactAuthoredValues()
    {
        var door = Entity("Door", new Transform
        {
            PositionX = 3, RotationZ = MathF.PI / 2, ScaleX = 2, ScaleY = 3, ScaleZ = 4,
        });
        var handle = Entity("Handle", new Transform { PositionX = 3, PositionY = 4, RotationZ = MathF.PI / 2 }, door);
        var vm = Editor(door);
        vm.SelectedEntities = new[] { handle };
        var original = Pose(handle);
        var world = WorldBasis(handle);

        vm.Properties.InheritParentTransform = true;

        Assert.True(handle.InheritParentTransform);
        Assert.InRange(handle.GetTransform()!.PositionX, 1.9999f, 2.0001f);
        AssertWorld(world, handle);
        var relative = Pose(handle);
        Assert.Single(vm.UndoRedo.UndoStack);
        vm.UndoRedo.Undo();
        Assert.False(handle.InheritParentTransform);
        Assert.Equal(original, Pose(handle));
        vm.UndoRedo.Redo();
        Assert.True(handle.InheritParentTransform);
        Assert.Equal(relative, Pose(handle));

        vm.Properties.InheritParentTransform = false;

        Assert.False(handle.InheritParentTransform);
        AssertWorld(world, handle);
        var detached = Pose(handle);
        vm.UndoRedo.Undo();
        Assert.True(handle.InheritParentTransform);
        Assert.Equal(relative, Pose(handle));
        vm.UndoRedo.Redo();
        Assert.False(handle.InheritParentTransform);
        Assert.Equal(detached, Pose(handle));
    }

    [Theory]
    [InlineData(1)]
    [InlineData(-1)]
    public void ShiftedParent_EnablesInheritanceAtEulerGimbalLock(float sign)
    {
        var parent = Entity("Translated", new Transform { PositionX = 8 });
        var transform = new Transform { PositionY = -2, RotationX = 0.7f, RotationY = 0.35f, RotationZ = -0.4f };
        if (OperatingSystem.IsWindows()) transform.RotationX = sign * MathF.PI / 2;
        else transform.RotationY = sign * MathF.PI / 2;
        var child = Entity("Oriented", transform, parent);
        var vm = Editor(parent);
        vm.SelectedEntities = new[] { child };
        var world = WorldBasis(child);

        vm.Properties.InheritParentTransform = true;

        Assert.True(child.InheritParentTransform);
        AssertWorld(world, child);
        Assert.Equal(-8f, transform.PositionX);
    }

    [Fact]
    public void Reparent_PreservesDescendantWorldPosesAndRestoresSiblingOrder()
    {
        var group = Entity("Legacy group", new Transform { PositionZ = 900 });
        var door = Entity("Door", new Transform { PositionX = 3, RotationZ = 0.3f }, group);
        var before = Entity("Before", new Transform(), door);
        var handle = Entity("Handle", new Transform
        {
            PositionX = 2, PositionZ = 1, RotationX = -0.6f, RotationY = 0.4f, RotationZ = 0.25f,
            ScaleX = -2, ScaleY = 3, ScaleZ = 4,
        }, door, true);
        var tip = Entity("Tip", new Transform { PositionY = 1.25f }, handle, true);
        var after = Entity("After", new Transform(), door);
        var destination = Entity("New parent", new Transform
        {
            PositionX = -2, PositionY = 7, RotationX = 0.25f, RotationY = -0.5f,
            ScaleX = 2, ScaleY = 2, ScaleZ = 2,
        });
        var existing = Entity("Existing", new Transform(), destination);
        var vm = Editor(group, destination);
        var original = Pose(handle);
        var handleWorld = WorldBasis(handle);
        var tipWorld = WorldBasis(tip);

        Assert.True(vm.ReparentEntity(handle, destination));

        Assert.Same(destination, handle.Parent);
        Assert.Equal(new[] { existing, handle }, destination.Children.ToArray());
        AssertWorld(handleWorld, handle);
        AssertWorld(tipWorld, tip);
        var moved = Pose(handle);
        Assert.Single(vm.UndoRedo.UndoStack);
        vm.UndoRedo.Undo();
        Assert.Same(door, handle.Parent);
        Assert.Equal(new[] { before, handle, after }, door.Children.ToArray());
        Assert.Equal(new[] { existing }, destination.Children.ToArray());
        Assert.Equal(original, Pose(handle));
        vm.UndoRedo.Redo();
        Assert.Same(destination, handle.Parent);
        Assert.Equal(new[] { existing, handle }, destination.Children.ToArray());
        Assert.Equal(moved, Pose(handle));
        AssertWorld(tipWorld, tip);
    }

    [Theory]
    [InlineData(0)]
    [InlineData(2)]
    public void InspectorAndReparent_RejectSingularOrShearedLocalWithoutHistory(float parentScaleX)
    {
        var parent = Entity("Stretched", new Transform { ScaleX = parentScaleX });
        var child = Entity("Handle", new Transform { PositionX = 7, RotationZ = MathF.PI / 4 }, parent);
        var other = Entity("Other", new Transform { RotationZ = MathF.PI / 4 }, inherit: true);
        var vm = Editor(parent, other);
        vm.SelectedEntities = new[] { child };
        var original = Pose(child);
        var otherOriginal = Pose(other);

        vm.Properties.InheritParentTransform = true;

        Assert.False(child.InheritParentTransform);
        Assert.False(string.IsNullOrWhiteSpace(vm.Properties.HierarchyTransformError));
        Assert.Equal(original, Pose(child));
        Assert.False(vm.ReparentEntity(other, parent));
        Assert.False(string.IsNullOrWhiteSpace(vm.HierarchyTransformError));
        Assert.Null(other.Parent);
        Assert.Equal(otherOriginal, Pose(other));
        Assert.Equal(new[] { parent, other }, vm.ActiveScene!.Entities.ToArray());
        Assert.Equal(new[] { child }, parent.Children.ToArray());
        Assert.Empty(vm.UndoRedo.UndoStack);
    }

    [Fact]
    public void UnparentAndDisable_RejectAWorldPoseThatContainsShear()
    {
        var parent = Entity("Stretched", new Transform { ScaleY = 3 });
        var child = Entity("Twisted", new Transform { RotationZ = MathF.PI / 4 }, parent, true);
        var vm = Editor(parent);
        vm.SelectedEntities = new[] { child };
        var original = Pose(child);

        vm.Properties.InheritParentTransform = false;

        Assert.True(child.InheritParentTransform);
        Assert.False(string.IsNullOrWhiteSpace(vm.Properties.HierarchyTransformError));
        Assert.False(vm.ReparentEntity(child, null));
        Assert.False(string.IsNullOrWhiteSpace(vm.HierarchyTransformError));
        Assert.Same(parent, child.Parent);
        Assert.Equal(original, Pose(child));
        Assert.Empty(vm.UndoRedo.UndoStack);
    }

    [Fact]
    public void Reparent_RejectsSelfAndDescendantWithoutChangingTree()
    {
        var root = Entity("Door", new Transform());
        var child = Entity("Handle", new Transform { PositionX = 2 }, root, true);
        var vm = Editor(root);

        Assert.False(vm.ReparentEntity(root, root));
        Assert.False(vm.ReparentEntity(root, child));

        Assert.Null(root.Parent);
        Assert.Same(child, Assert.Single(root.Children));
        Assert.Empty(child.Children);
        Assert.Empty(vm.UndoRedo.UndoStack);
    }

    [Fact]
    public void LegacyOrganizationalReparent_RetainsAuthoredWorldAndRootIndex()
    {
        var first = Entity("First", new Transform());
        var child = Entity("Child", new Transform { PositionX = -22.5f, RotationZ = 0.3f });
        var parent = Entity("Singular", new Transform { ScaleZ = 0 });
        var vm = Editor(first, child, parent);
        var original = Pose(child);

        Assert.True(vm.ReparentEntity(child, parent));

        Assert.False(child.InheritParentTransform);
        Assert.Equal(original, Pose(child));
        Assert.Equal(new[] { first, parent }, vm.Entities.ToArray());
        vm.UndoRedo.Undo();
        Assert.Null(child.Parent);
        Assert.Equal(new[] { first, child, parent }, vm.ActiveScene!.Entities.ToArray());
        Assert.Equal(new[] { first, child, parent }, vm.Entities.ToArray());
        Assert.Equal(original, Pose(child));
        vm.UndoRedo.Redo();
        Assert.Same(parent, child.Parent);
        Assert.Equal(original, Pose(child));
        Assert.Equal(new[] { first, parent }, vm.Entities.ToArray());
    }

    [Fact]
    public void EmptyChild_ToggleAddsCompensatingTransformAndUndoRestoresNoComponent()
    {
        var parent = Entity("Offset", new Transform { PositionX = 5 });
        var child = new GameEntity("Empty") { Parent = parent };
        parent.Children.Add(child);
        var vm = Editor(parent);
        vm.SelectedEntities = new[] { child };

        vm.Properties.InheritParentTransform = true;

        Assert.True(child.InheritParentTransform);
        Assert.Equal(-5f, child.GetTransform()!.PositionX);
        var relative = Pose(child);
        vm.UndoRedo.Undo();
        Assert.False(child.InheritParentTransform);
        Assert.Null(child.GetTransform());
        Assert.Null(vm.Properties.Transform);
        vm.UndoRedo.Redo();
        Assert.True(child.InheritParentTransform);
        Assert.Equal(relative, Pose(child));
    }

    [Fact]
    public void LoadingAuthoredLocalPose_DoesNotApplyInteractiveCompensation()
    {
        var door = Entity("Door", new Transform { PositionX = 11, RotationZ = MathF.PI / 2 });
        var child = Entity("Handle", new Transform { PositionX = 2.5f }, door, true);
        var vm = Editor(door);
        using var temp = new TemporaryProject();
        var sceneFile = Path.Combine(temp.ScenesPath, "Door" + Scene.Extension);
        Serializer.SaveScene(vm.ActiveScene!, sceneFile);

        var loaded = new WorldEditorViewModel { ActiveScene = Serializer.LoadScene(sceneFile) };
        var restored = Assert.Single(Assert.Single(loaded.Entities).Children);
        loaded.SelectedEntities = new[] { restored };

        Assert.True(loaded.Properties.InheritParentTransform);
        Assert.Equal(Pose(child), Pose(restored));
        AssertWorld(WorldBasis(child), restored);
        Assert.Empty(loaded.UndoRedo.UndoStack);
    }

    [Fact]
    public void ArrayDuplicate_OffsetsEveryLegacyAnchorAndEachInheritedBranchExactlyOnce()
    {
        var root = Entity("Root", new Transform { RotationZ = MathF.PI / 2, PositionY = 6 });
        var follower = Entity("Follower", new Transform { PositionX = 2 }, root, true);
        var anchor = Entity("World anchor", new Transform { PositionX = -5, ScaleX = 2 }, follower);
        var tip = Entity("Tip", new Transform { PositionY = 3 }, anchor, true);
        var vm = Editor(root);
        vm.SelectedEntities = new[] { root };
        Assert.Equal(2, vm.ArrayDuplicateSelected("X", 2, 4));

        for (int i = 1; i <= 2; i++)
        {
            var copy = vm.ActiveScene!.Entities[i];
            var copiedFollower = Assert.Single(copy.Children);
            var copiedAnchor = Assert.Single(copiedFollower.Children);
            var copiedTip = Assert.Single(copiedAnchor.Children);
            var offset = new Vector3(4 * i, 0, 0);
            AssertWorld(WorldBasis(root).Select(p => p + offset).ToArray(), copy);
            AssertWorld(WorldBasis(follower).Select(p => p + offset).ToArray(), copiedFollower);
            AssertWorld(WorldBasis(anchor).Select(p => p + offset).ToArray(), copiedAnchor);
            AssertWorld(WorldBasis(tip).Select(p => p + offset).ToArray(), copiedTip);
            Assert.Equal(Pose(follower), Pose(copiedFollower));
            Assert.Equal(Pose(tip), Pose(copiedTip));
        }
        Assert.Single(vm.UndoRedo.UndoStack);
        vm.UndoRedo.Undo();
        Assert.Same(root, Assert.Single(vm.ActiveScene!.Entities));
    }

    [Fact]
    public void ArrayDuplicate_InheritedSelectionBecomesRootAtOffsetWorldPose()
    {
        var parent = Entity("Door", new Transform { PositionX = 8, RotationZ = MathF.PI / 2, ScaleX = 3 });
        var handle = Entity("Handle", new Transform { PositionX = 2 }, parent, true);
        var tip = Entity("Tip", new Transform { PositionZ = 1 }, handle, true);
        var vm = Editor(parent);
        vm.SelectedEntities = new[] { handle };

        Assert.Equal(1, vm.ArrayDuplicateSelected("Y", 1, -2));

        var copy = vm.ActiveScene!.Entities[1];
        Assert.Null(copy.Parent);
        var offset = new Vector3(0, -2, 0);
        AssertWorld(WorldBasis(handle).Select(p => p + offset).ToArray(), copy);
        AssertWorld(WorldBasis(tip).Select(p => p + offset).ToArray(), Assert.Single(copy.Children));
        Assert.Same(handle, Assert.Single(parent.Children));
        Assert.Single(vm.UndoRedo.UndoStack);
    }

    [Fact]
    public void ArrayDuplicate_RejectsEntireSelectionIfARequiredRootPoseIsSheared()
    {
        var ordinary = Entity("Ordinary", new Transform());
        var parent = Entity("Stretched", new Transform { ScaleX = 2 });
        var child = Entity("Twisted", new Transform { RotationZ = 0.6f }, parent, true);
        var vm = Editor(ordinary, parent);
        vm.SelectedEntities = new[] { ordinary, child };

        Assert.Equal(0, vm.ArrayDuplicateSelected("X", 2, 3));

        Assert.Equal(new[] { ordinary, parent }, vm.ActiveScene!.Entities.ToArray());
        Assert.Empty(vm.UndoRedo.UndoStack);
        Assert.False(string.IsNullOrWhiteSpace(vm.HierarchyTransformError));
    }

    private static GameEntity Entity(string name, Transform transform, GameEntity? parent = null, bool inherit = false)
    {
        var entity = new GameEntity(name) { Parent = parent, InheritParentTransform = inherit };
        entity.Components.Add(transform);
        parent?.Children.Add(entity);
        return entity;
    }

    private static WorldEditorViewModel Editor(params GameEntity[] roots)
    {
        var scene = new Scene("Main");
        foreach (var root in roots) scene.Entities.Add(root);
        return new WorldEditorViewModel { ActiveScene = scene };
    }

    private static TransformData Pose(GameEntity entity) => TransformData.FromTransform(entity.GetTransform()!);

    // The origin and three unit axes capture translation and the complete linear transform.
    private static Vector3[] WorldBasis(GameEntity entity)
    {
        var points = new[] { Vector3.Zero, Vector3.UnitX, Vector3.UnitY, Vector3.UnitZ };
        for (GameEntity? node = entity; node != null; node = node.InheritParentTransform ? node.Parent : null)
        {
            var t = node.GetTransform()!;
            var rotation = OperatingSystem.IsWindows()
                ? Quaternion.CreateFromYawPitchRoll(t.RotationY, t.RotationX, t.RotationZ)
                : Quaternion.CreateFromAxisAngle(Vector3.UnitZ, t.RotationZ) *
                  Quaternion.CreateFromAxisAngle(Vector3.UnitY, t.RotationY) *
                  Quaternion.CreateFromAxisAngle(Vector3.UnitX, t.RotationX);
            for (int i = 0; i < points.Length; i++)
            {
                var scaled = points[i] * new Vector3(t.ScaleX, t.ScaleY, t.ScaleZ);
                points[i] = Vector3.Transform(scaled, rotation) + new Vector3(t.PositionX, t.PositionY, t.PositionZ);
            }
        }
        return points;
    }

    private static void AssertWorld(Vector3[] expected, GameEntity entity)
    {
        var actual = WorldBasis(entity);
        for (int i = 0; i < expected.Length; i++)
            Assert.InRange(Vector3.Distance(expected[i], actual[i]), 0, 1e-4f);
    }
}
