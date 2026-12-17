using System;
using System.Numerics;
using PrimalEditor_Avalonia.Components;

namespace PrimalEditor_Avalonia.Common;

internal static class HierarchyTransform
{
    internal static TransformData? Capture(GameEntity entity) =>
        entity.GetTransform() is { } transform ? TransformData.FromTransform(transform) : null;

    internal static void Restore(GameEntity entity, TransformData? pose)
    {
        var transform = entity.GetTransform();
        if (pose is not { } data)
        {
            if (transform != null) entity.Components.Remove(transform);
            return;
        }
        if (transform == null)
        {
            transform = new Transform();
            entity.Components.Add(transform);
        }
        data.ApplyTo(transform);
    }

    // System.Numerics uses row vectors: world = local * parentWorld. Mirror the
    // native Euler-to-quaternion convention in EngineDLL/EntityAPI.cpp on each host.
    private static Matrix4x4 Matrix(TransformData? pose)
    {
        if (pose is not { } p) return Matrix4x4.Identity;
        var x = Matrix4x4.CreateRotationX(p.RotationX);
        var y = Matrix4x4.CreateRotationY(p.RotationY);
        var z = Matrix4x4.CreateRotationZ(p.RotationZ);
        var rotation = OperatingSystem.IsWindows() ? z * x * y : x * y * z;
        return Matrix4x4.CreateScale(p.ScaleX, p.ScaleY, p.ScaleZ) * rotation *
               Matrix4x4.CreateTranslation(p.PositionX, p.PositionY, p.PositionZ);
    }

    internal static Matrix4x4 World(GameEntity? entity)
    {
        var result = Matrix4x4.Identity;
        for (; entity != null; entity = entity.InheritParentTransform ? entity.Parent : null)
            result *= Matrix(Capture(entity));
        return result;
    }

    private static Vector3 Euler(Quaternion rotation)
    {
        var r = Matrix4x4.CreateFromQuaternion(rotation);
        if (OperatingSystem.IsWindows())
        {
            float cx = MathF.Sqrt(r.M31 * r.M31 + r.M33 * r.M33);
            return new Vector3(MathF.Atan2(-r.M32, cx),
                cx > 1e-6f ? MathF.Atan2(r.M31, r.M33) : MathF.Atan2(-r.M13, r.M11),
                cx > 1e-6f ? MathF.Atan2(r.M12, r.M22) : 0);
        }
        float cy = MathF.Sqrt(r.M11 * r.M11 + r.M12 * r.M12);
        return new Vector3(cy > 1e-6f ? MathF.Atan2(r.M23, r.M33) : MathF.Atan2(-r.M32, r.M22),
            MathF.Atan2(-r.M13, cy), cy > 1e-6f ? MathF.Atan2(r.M12, r.M11) : 0);
    }

    private static bool Matches(Matrix4x4 a, Matrix4x4 b)
    {
        for (int row = 0; row < 4; ++row)
        {
            // Each basis vector has its own scale. An absolute world-unit
            // epsilon could otherwise erase genuine shear on a very small mesh.
            float basis = 0;
            for (int col = 0; col < 3; ++col)
                basis = MathF.Max(basis, MathF.Max(MathF.Abs(a[row, col]), MathF.Abs(b[row, col])));
            for (int col = 0; col < 4; ++col)
            {
                float x = a[row, col], y = b[row, col];
                float magnitude = row < 3 && col < 3 ? basis : MathF.Max(1, MathF.Max(MathF.Abs(x), MathF.Abs(y)));
                if (!float.IsFinite(x) || !float.IsFinite(y) || MathF.Abs(x - y) > 2e-5f * magnitude)
                    return false;
            }
        }
        return true;
    }

    private static bool HasZeroScale(GameEntity? parent)
    {
        for (; parent != null; parent = parent.InheritParentTransform ? parent.Parent : null)
            if (parent.GetTransform() is { } t && (t.ScaleX == 0 || t.ScaleY == 0 || t.ScaleZ == 0))
                return true;
        return false;
    }

    internal static bool TryKeepWorld(GameEntity entity, GameEntity? effectiveParent,
        out TransformData? local, out string error)
    {
        error = string.Empty;
        local = Capture(entity);
        var previousParent = entity.InheritParentTransform ? entity.Parent : null;
        if (ReferenceEquals(previousParent, effectiveParent)) return true;

        return TryWorldToLocal(entity, Matrix(local) * World(previousParent), effectiveParent, out local, out error);
    }

    internal static bool TryWorldToLocal(GameEntity entity, Matrix4x4 currentWorld, GameEntity? effectiveParent,
        out TransformData? local, out string error)
    {
        error = string.Empty;
        local = Capture(entity);
        var parentWorld = World(effectiveParent);
        if (HasZeroScale(effectiveParent) || !Matrix4x4.Invert(parentWorld, out var inverse))
        {
            error = $"Cannot keep the world transform of '{entity.Name}'. The transform of '{effectiveParent?.Name}' is singular.";
            return false;
        }
        var candidate = currentWorld * inverse;
        if (local == null && candidate.Translation == Vector3.Zero &&
            Matches(candidate, Matrix4x4.Identity) && Matches(parentWorld, currentWorld)) return true;
        // A translation alone should preserve the author's Euler representation
        // and the signs of mirrored scales, including at gimbal lock.
        if (local is { } translated)
        {
            translated.PositionX = candidate.M41;
            translated.PositionY = candidate.M42;
            translated.PositionZ = candidate.M43;
            var moved = Matrix(translated);
            if (Matches(moved, candidate) && Matches(moved * parentWorld, currentWorld))
            {
                local = translated;
                return true;
            }
        }
        if (Matrix4x4.Decompose(candidate, out var scale, out var rotation, out var position))
        {
            var euler = Euler(rotation);
            var pose = new TransformData {
                PositionX = position.X, PositionY = position.Y, PositionZ = position.Z,
                RotationX = euler.X, RotationY = euler.Y, RotationZ = euler.Z,
                ScaleX = scale.X, ScaleY = scale.Y, ScaleZ = scale.Z
            };
            var composed = Matrix(pose);
            if (Matches(composed, candidate) && Matches(composed * parentWorld, currentWorld))
            {
                local = pose;
                return true;
            }
        }
        error = $"Cannot keep the world transform of '{entity.Name}'. The required local transform contains shear or exceeds the precision of position, rotation and scale.";
        return false;
    }
}
