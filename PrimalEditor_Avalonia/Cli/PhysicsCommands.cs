using System;
using Primal.CliFramework;
using PrimalEditor_Avalonia.Common;
using PrimalEditor_Avalonia.Components;
using PrimalEditor_Avalonia.Native;
using PrimalEditor_Avalonia.ViewModels;

namespace PrimalEditor_Avalonia.Cli;

/// <summary>
/// sim.* 命令族（M3）：物理世界的播放控制与刚体查询。
/// 单位：米、秒；坐标：右手系 Y 上（与 Transform 一致）。
/// 前置：编辑器已打开场景；sim.play 前实体需有 Collider/RigidBody
///（Add-Component 面板或 sim.body.add）。
/// 失败语义：抛 CliError（NotReady/NotFound/InvalidParams）。
/// </summary>
public sealed class PhysicsCommands
{
    private static int _lastMaterialized;

    private static WorldEditorViewModel RequireWorldEditor() =>
        EditorServices.WorldEditor
        ?? throw CliError.NotReady("编辑器视图中没有世界编辑器实例", "先在编辑器中打开项目");

    private static GameEntity RequireEntity(Guid entityGuid)
    {
        var scene = EditorServices.ActiveScene
            ?? throw CliError.NotReady("当前没有激活场景", "先在编辑器中打开项目");
        var entity = FindEntity(scene.Entities, entityGuid)
            ?? throw CliError.NotFound(
                $"实体 {entityGuid.ToString().ToLowerInvariant()}",
                "先用 scene.tree 查询有效 guid（实体可能已被删除）");
        return entity;
    }

    private static GameEntity? FindEntity(System.Collections.Generic.IEnumerable<GameEntity> entities, Guid guid)
    {
        foreach (var entity in entities)
        {
            if (entity.EntityGuid.Value == guid) return entity;
            var inChildren = FindEntity(entity.Children, guid);
            if (inChildren != null) return inChildren;
        }
        return null;
    }

    [CliCommand("sim.play",
        Description = "启动物理仿真，按 60 Hz 逻辑时间推进刚体并回写实体 Transform，呈现帧率独立。无参数。须已打开项目；首次调用按默认参数初始化物理世界，初始化失败返回 NotReady。",
        Example = """{}""")]
    public object Play()
    {
        RequireWorldEditor();
        if (!NativeEngineBridge.PhysicsIsInitialized())
        {
            if (!NativeEngineBridge.PhysicsInitialize())
                throw CliError.NotReady("物理世界初始化失败", "确认引擎已加载（editor.ping）");
            // 物理世界就绪后补物化：sim.body.add 可能发生在初始化之前（组件已入
            // ECS 但物化被跳过）——遍历全部存活实体补建物理体（幂等）
            _lastMaterialized = (int)NativeEngineBridge.PhysicsMaterializeAll();
        }
        var softCreated = RequireWorldEditor().SceneSynchronizer.MaterializeSoftBodies();
        EngineTick.SetPhysicsRunning(true);
        return new { running = true, tick_hz = 60, materialized_on_init = _lastMaterialized, soft_materialized = softCreated };
    }

    [CliCommand("sim.materialize",
        Description = "为所有带 Collider 的存活实体补建物理体（幂等；sim.play 会自动调用）。返回本次新建数量。调试用。",
        Example = """{}""")]
    public object Materialize()
    {
        RequireWorldEditor();
        if (!NativeEngineBridge.PhysicsIsInitialized())
            throw CliError.NotReady("物理世界未初始化", "先 sim.play 或确认引擎加载");
        var created = NativeEngineBridge.PhysicsMaterializeAll();
        return new { created };
    }

    [CliCommand("sim.pause",
        Description = "暂停物理仿真（保留当前状态；sim.step 仍可单步推进）。无参数。",
        Example = """{}""")]
    public object Pause()
    {
        RequireWorldEditor();
        EngineTick.SetPhysicsRunning(false);
        return new { running = false };
    }

    [CliCommand("sim.step",
        Description = "手动推进 N 个刚体求解步（默认每步 1/60 秒，N∈[1,600]）。运行中先暂停，完成后保持暂停。物理世界须先初始化，否则返回 NotReady；N 越界返回 InvalidParams。",
        Example = """{"frames":1}""")]
    public object Step(int? frames = 1)
    {
        RequireWorldEditor();
        int n = frames ?? 1;
        if (n < 1 || n > 600) throw CliError.InvalidParams("frames 须在 [1,600] 范围内");
        if (!NativeEngineBridge.PhysicsIsInitialized())
            throw CliError.NotReady("物理世界未初始化", "先 sim.play");
        EngineTick.SetPhysicsRunning(false);
        for (int i = 0; i < n; ++i) NativeEngineBridge.PhysicsStepOnce();
        return new { stepped_frames = n, running = false };
    }

    [CliCommand("sim.status",
        Description = "查询物理世界状态：initialized（物理世界是否存在）、running（是否在推进）。无参数。",
        Example = """{}""")]
    public object Status()
    {
        return new
        {
            initialized = NativeEngineBridge.PhysicsIsInitialized(),
            running = NativeEngineBridge.PhysicsIsRunning(),
        };
    }

    [CliCommand("sim.body.add",
        Description = "为实体添加 Collider + RigidBody 组件并物化物理体。" +
            "shape: box|sphere（缺省 box）；mode: static|dynamic|kinematic（缺省 dynamic）；" +
            "half: box 半尺寸或 sphere 半径（米，'s' 或 'x,y,z'，缺省 0.5,0.5,0.5）；" +
            "mass 千克（缺省 1）；restitution/friction ∈[0,1]（缺省 0.1/0.5）。" +
            "失败：实体不存在 → NotFound，参数非法 → InvalidParams。",
        Example = """{"entityGuid":"0c9a1d2e-1111-2222-3333-444455556666","shape":"box","mode":"dynamic","mass":1.0}""")]
    public object BodyAdd(Guid entityGuid, string? shape = null, string? mode = null,
                           string? half = null, double? mass = null,
                           double? restitution = null, double? friction = null)
    {
        var entity = RequireEntity(entityGuid);

        var collider = new ColliderComponent();
        if (string.Equals(shape, "sphere", StringComparison.OrdinalIgnoreCase))
            collider.Shape = ColliderShape.Sphere;
        else if (!string.IsNullOrEmpty(shape) &&
                 !string.Equals(shape, "box", StringComparison.OrdinalIgnoreCase))
            throw CliError.InvalidParams($"shape '{shape}' 不支持（box|sphere）");
        if (!string.IsNullOrWhiteSpace(half))
        {
            var parts = half.Split(',');
            if (parts.Length == 1)
            {
                collider.HalfX = collider.HalfY = collider.HalfZ = float.Parse(parts[0]);
            }
            else if (parts.Length == 3)
            {
                collider.HalfX = float.Parse(parts[0]);
                collider.HalfY = float.Parse(parts[1]);
                collider.HalfZ = float.Parse(parts[2]);
            }
            else throw CliError.InvalidParams("half 应为 's' 或 'x,y,z'");
        }

        var rigidBody = new RigidBodyComponent();
        if (string.Equals(mode, "static", StringComparison.OrdinalIgnoreCase)) rigidBody.Mode = RigidBodyMode.Static;
        else if (string.Equals(mode, "kinematic", StringComparison.OrdinalIgnoreCase)) rigidBody.Mode = RigidBodyMode.Kinematic;
        else if (string.IsNullOrEmpty(mode) || string.Equals(mode, "dynamic", StringComparison.OrdinalIgnoreCase))
            rigidBody.Mode = RigidBodyMode.Dynamic;
        else throw CliError.InvalidParams($"mode '{mode}' 不支持（static|dynamic|kinematic）");
        if (mass.HasValue) rigidBody.Mass = (float)mass;
        if (restitution.HasValue) rigidBody.Restitution = (float)restitution;
        if (friction.HasValue) rigidBody.Friction = (float)friction;

        // 文档模型：组件进序列化路径；原生侧物化沿同步器语义（collider 先于 rigidbody）
        entity.Components.Add(collider);
        entity.Components.Add(rigidBody);
        var worldEditor = RequireWorldEditor();
        var nativeId = worldEditor.GetNativeEntityId(entity);
        if (nativeId != 0 && NativeEngineBridge.IsLoaded)
        {
            NativeEngineBridge.AddEntityCollider(nativeId,
                (uint)collider.Shape,
                new[] { collider.HalfX, collider.HalfY, collider.HalfZ },
                new[] { 0f, 0f, 0f },
                collider.IsTrigger,
                (uint)collider.Layer);
            NativeEngineBridge.AddEntityRigidBody(nativeId,
                (uint)rigidBody.Mode,
                rigidBody.Mass,
                rigidBody.Restitution,
                rigidBody.Friction,
                new[] { rigidBody.VelocityX, rigidBody.VelocityY, rigidBody.VelocityZ });
        }
        worldEditor.MarkProjectDirty();

        return new
        {
            entityGuid = entityGuid,
            collider = new { shape = collider.Shape.ToString(), half = $"{collider.HalfX},{collider.HalfY},{collider.HalfZ}" },
            rigid_body = new { mode = rigidBody.Mode.ToString(), mass = rigidBody.Mass },
        };
    }

    [CliCommand("sim.body.status",
        Description = "查询实体物理体的实时状态：position（米）、sleeping。" +
            "前置：实体已物化物理体（sim.body.add 或同步器推送）。" +
            "实体不存在 → NotFound；未物化 → materialized:false（非失败）。",
        Example = """{"entityGuid":"0c9a1d2e-1111-2222-3333-444455556666"}""")]
    public object BodyStatus(Guid entityGuid)
    {
        var entity = RequireEntity(entityGuid);
        var worldEditor = RequireWorldEditor();
        var nativeId = worldEditor.GetNativeEntityId(entity);
        var bodyId = nativeId != 0 ? NativeEngineBridge.PhysicsEntityBody(nativeId) : 0;
        if (bodyId == 0) return new { entityGuid = entityGuid, materialized = false };

        var t = NativeEngineBridge.PhysicsBodyGetTransform(bodyId);
        return new
        {
            entityGuid = entityGuid,
            materialized = true,
            position = t.HasValue ? new[] { t.Value.X, t.Value.Y, t.Value.Z } : Array.Empty<float>(),
            sleeping = t.HasValue && t.Value.Sleeping,
        };
    }

    [CliCommand("sim.soft.capabilities",
        Description = "查询柔体能力位（无需启动物理世界）：abi_version、format_version、" +
            "backend（0=none 1=jolt_cpu_xpbd）、modes（bit0=cloth）、contact_support（bit0=rigid-soft）、" +
            "max_instances/max_vertices/max_constraints、flags（bit0=compile_enabled）。" +
            "引擎未加载或旧 DLL 缺符号时 available=false（非失败）。无参数。",
        Example = """{}""")]
    public object SoftCapabilities()
    {
        var caps = SoftBodyNative.TryGetCaps();
        if (caps is null)
        {
            return new
            {
                available = false,
                reason = NativeEngineBridge.IsLoaded
                    ? "soft_body_export_missing_or_disabled"
                    : "engine_not_loaded",
            };
        }

        return new
        {
            available = true,
            abi_version = caps.Value.AbiVersion,
            format_version = caps.Value.FormatVersion,
            backend = caps.Value.Backend,
            modes = caps.Value.Modes,
            contact_support = caps.Value.ContactSupport,
            max_instances = caps.Value.MaxInstances,
            max_vertices = caps.Value.MaxVertices,
            max_constraints = caps.Value.MaxConstraints,
            flags = caps.Value.Flags,
            compile_enabled = (caps.Value.Flags & 1u) != 0,
            cloth = (caps.Value.Modes & 1u) != 0,
        };
    }

    [CliCommand("sim.soft.add",
        Description = "为实体添加 SoftBody 文档组件（SB3）。preset: hanging_sheet|catch_net|custom（缺省 hanging_sheet）。" +
            "单位：米/秒；写入场景文档并入 UndoRedo（单条 undo），原生物化随后续同步器/SIM。" +
            "失败：实体不存在 → NotFound；已有 SoftBody → InvalidParams（冲突）；未知 preset → InvalidParams。" +
            "返回 component version 与 preset。",
        Example = """{"entityGuid":"0c9a1d2e-1111-2222-3333-444455556666","preset":"hanging_sheet"}""")]
    public object SoftAdd(Guid entityGuid, string? preset = null)
    {
        var entity = RequireEntity(entityGuid);
        if (entity.GetComponent<SoftBodyComponent>() != null)
            throw CliError.InvalidParams($"实体已有 SoftBody 组件（guid={entityGuid.ToString().ToLowerInvariant()}）");

        SoftBodyComponent soft;
        try
        {
            soft = SoftBodyComponent.FromPreset(preset ?? "hanging_sheet");
        }
        catch (ArgumentOutOfRangeException ex)
        {
            throw CliError.InvalidParams(ex.Message);
        }
        if (!soft.TryValidateTopology(out var topologyReason))
            throw CliError.InvalidParams(topologyReason);

        var worldEditor = RequireWorldEditor();
        entity.Components.Add(soft);
        var materialized = false;
        if (NativeEngineBridge.PhysicsIsInitialized())
            materialized = worldEditor.SceneSynchronizer.MaterializeSoftBodies() > 0
                           || worldEditor.SceneSynchronizer.TryGetSoftHandle(entityGuid, out _);

        worldEditor.UndoRedo.Add(new DelegateAction("sim.soft.add",
            () =>
            {
                worldEditor.SceneSynchronizer.DematerializeSoftBody(entityGuid);
                entity.Components.Remove(soft);
                worldEditor.MarkProjectDirty();
            },
            () =>
            {
                if (!entity.Components.Contains(soft))
                    entity.Components.Add(soft);
                if (NativeEngineBridge.PhysicsIsInitialized())
                    worldEditor.SceneSynchronizer.MaterializeSoftBodies();
                worldEditor.MarkProjectDirty();
            }));
        worldEditor.MarkProjectDirty();

        return new
        {
            entityGuid = entityGuid,
            version = soft.Version,
            preset = soft.Preset,
            mode = soft.Mode,
            config_version = soft.ConfigVersion,
            materialized = materialized,
        };
    }

    [CliCommand("sim.soft.remove",
        Description = "移除实体 SoftBody 文档组件（SB3）。不改其他组件。实体不存在 → NotFound；无 SoftBody → InvalidParams。" +
            "同步拆除原生 soft 实例（若已物化）。入 UndoRedo（单条 undo 可恢复组件）。",
        Example = """{"entityGuid":"0c9a1d2e-1111-2222-3333-444455556666"}""")]
    public object SoftRemove(Guid entityGuid)
    {
        var entity = RequireEntity(entityGuid);
        var soft = entity.GetComponent<SoftBodyComponent>()
            ?? throw CliError.InvalidParams($"实体无 SoftBody 组件（guid={entityGuid.ToString().ToLowerInvariant()}）");
        var worldEditor = RequireWorldEditor();
        worldEditor.SceneSynchronizer.DematerializeSoftBody(entityGuid);
        entity.Components.Remove(soft);

        worldEditor.UndoRedo.Add(new DelegateAction("sim.soft.remove",
            () =>
            {
                if (!entity.Components.Contains(soft))
                    entity.Components.Add(soft);
                if (NativeEngineBridge.PhysicsIsInitialized())
                    worldEditor.SceneSynchronizer.MaterializeSoftBodies();
                worldEditor.MarkProjectDirty();
            },
            () =>
            {
                worldEditor.SceneSynchronizer.DematerializeSoftBody(entityGuid);
                entity.Components.Remove(soft);
                worldEditor.MarkProjectDirty();
            }));
        worldEditor.MarkProjectDirty();
        return new { entityGuid = entityGuid, removed = true };
    }

    [CliCommand("sim.soft.set",
        Description = "更新 SoftBody 文档字段（SB3）。单位：米/秒。" +
            "可选 windWorldMps:[x,y,z]、dampingPerS、friction、iterations、fallbackPolicy（0=strict/1=static_pose/2=cached_replay）、config bump。" +
            "结构字段（damping/friction/iterations）变更会 bump ConfigVersion 并 RematerializeStaleSoftBodies；" +
            "fallbackPolicy 仅文档/导出标记，不触发 rematerialize；运行中仅 wind 即时写入原生。" +
            "返回 rematerialize_removed/created 与 soft_instance_count。" +
            "单次编辑入 UndoRedo 一条。实体不存在 → NotFound；无 SoftBody → InvalidParams；fallbackPolicy 越界 → InvalidParams。",
        Example = """{"entityGuid":"0c9a1d2e-1111-2222-3333-444455556666","windWorldMps":[0,0,3]}""")]
    public object SoftSet(Guid entityGuid,
        double[]? windWorldMps = null,
        double? dampingPerS = null,
        double? friction = null,
        int? iterations = null,
        uint? fallbackPolicy = null)
    {
        var entity = RequireEntity(entityGuid);
        var soft = entity.GetComponent<SoftBodyComponent>()
            ?? throw CliError.InvalidParams($"实体无 SoftBody 组件（guid={entityGuid.ToString().ToLowerInvariant()}）");

        var oldWx = soft.WindWorldMpsX; var oldWy = soft.WindWorldMpsY; var oldWz = soft.WindWorldMpsZ;
        var oldDamping = soft.DampingPerS;
        var oldFriction = soft.Friction;
        var oldIter = soft.Iterations;
        var oldFallback = soft.FallbackPolicy;
        var oldConfig = soft.ConfigVersion;

        var rebuild = false;
        if (windWorldMps != null)
        {
            if (windWorldMps.Length != 3)
                throw CliError.InvalidParams("windWorldMps 须为长度 3 的 [x,y,z]（米/秒）");
            soft.WindWorldMpsX = (float)windWorldMps[0];
            soft.WindWorldMpsY = (float)windWorldMps[1];
            soft.WindWorldMpsZ = (float)windWorldMps[2];
        }
        if (dampingPerS.HasValue)
        {
            soft.DampingPerS = (float)dampingPerS.Value;
            rebuild = true;
        }
        if (friction.HasValue)
        {
            soft.Friction = (float)friction.Value;
            rebuild = true;
        }
        if (iterations.HasValue)
        {
            if (iterations.Value < 1)
                throw CliError.InvalidParams("iterations 须 ≥ 1");
            soft.Iterations = (uint)iterations.Value;
            rebuild = true;
        }
        if (fallbackPolicy.HasValue)
        {
            if (fallbackPolicy.Value > 2)
                throw CliError.InvalidParams("fallbackPolicy 须为 0|1|2（strict|static_pose|cached_replay）");
            soft.FallbackPolicy = fallbackPolicy.Value;
        }

        if (rebuild)
            soft.ConfigVersion++;

        var newWx = soft.WindWorldMpsX; var newWy = soft.WindWorldMpsY; var newWz = soft.WindWorldMpsZ;
        var newDamping = soft.DampingPerS;
        var newFriction = soft.Friction;
        var newIter = soft.Iterations;
        var newFallback = soft.FallbackPolicy;
        var newConfig = soft.ConfigVersion;

        var worldEditor = RequireWorldEditor();
        void ApplyWind(float x, float y, float z)
        {
            if (worldEditor.SceneSynchronizer.TryGetSoftHandle(entityGuid, out var softId))
                SoftBodyNative.TrySetWind(softId, x, y, z);
        }

        var windApplied = false;
        if (windWorldMps != null
            && worldEditor.SceneSynchronizer.TryGetSoftHandle(entityGuid, out var softId))
        {
            windApplied = SoftBodyNative.TrySetWind(
                softId, soft.WindWorldMpsX, soft.WindWorldMpsY, soft.WindWorldMpsZ);
        }

        var rematerialized = (removed: 0, created: 0, instanceCount: worldEditor.SceneSynchronizer.SoftInstanceCount);
        if (rebuild)
            rematerialized = worldEditor.SceneSynchronizer.RematerializeStaleSoftBodies();

        worldEditor.UndoRedo.Add(new DelegateAction("sim.soft.set",
            () =>
            {
                soft.WindWorldMpsX = oldWx; soft.WindWorldMpsY = oldWy; soft.WindWorldMpsZ = oldWz;
                soft.DampingPerS = oldDamping;
                soft.Friction = oldFriction;
                soft.Iterations = oldIter;
                soft.FallbackPolicy = oldFallback;
                soft.ConfigVersion = oldConfig;
                if (rebuild)
                    worldEditor.SceneSynchronizer.RematerializeStaleSoftBodies();
                else
                    ApplyWind(oldWx, oldWy, oldWz);
                worldEditor.MarkProjectDirty();
            },
            () =>
            {
                soft.WindWorldMpsX = newWx; soft.WindWorldMpsY = newWy; soft.WindWorldMpsZ = newWz;
                soft.DampingPerS = newDamping;
                soft.Friction = newFriction;
                soft.Iterations = newIter;
                soft.FallbackPolicy = newFallback;
                soft.ConfigVersion = newConfig;
                if (rebuild)
                    worldEditor.SceneSynchronizer.RematerializeStaleSoftBodies();
                else
                    ApplyWind(newWx, newWy, newWz);
                worldEditor.MarkProjectDirty();
            }));

        worldEditor.MarkProjectDirty();
        return new
        {
            entityGuid = entityGuid,
            config_version = soft.ConfigVersion,
            rebuild_required = rebuild,
            rematerialize_removed = rematerialized.removed,
            rematerialize_created = rematerialized.created,
            soft_instance_count = rematerialized.instanceCount,
            wind_applied = windApplied,
            wind_world_mps = new[] { soft.WindWorldMpsX, soft.WindWorldMpsY, soft.WindWorldMpsZ },
            damping_per_s = soft.DampingPerS,
            friction = soft.Friction,
            iterations = soft.Iterations,
            fallback_policy = soft.FallbackPolicy,
        };
    }

    [CliCommand("sim.soft.status",
        Description = "查询实体 SoftBody：configured（文档组件）、materialized（原生 soft_id）、" +
            "fallback_policy/runtime_mode/realtime_solve（A04 回放标记；非 live 时 realtime_solve=false）、" +
            "config_version/applied_config_version、soft_instance_count、" +
            "reset_epoch/completed_step/vertex_count（已物化时）。实体不存在 → NotFound；无组件 → configured:false。",
        Example = """{"entityGuid":"0c9a1d2e-1111-2222-3333-444455556666"}""")]
    public object SoftStatus(Guid entityGuid)
    {
        var entity = RequireEntity(entityGuid);
        var soft = entity.GetComponent<SoftBodyComponent>();
        if (soft is null)
            return new { entityGuid = entityGuid, configured = false, materialized = false };

        var worldEditor = RequireWorldEditor();
        var sync = worldEditor.SceneSynchronizer;
        var materialized = sync.TryGetSoftHandle(entityGuid, out var softId);
        sync.TryGetSoftConfigVersion(entityGuid, out var appliedConfig);
        var runtimeMode = SoftBodyComponent.ResolveRuntimeMode(materialized, soft.FallbackPolicy);
        var realtimeSolve = materialized && runtimeMode == "live";
        if (!materialized || !SoftBodyNative.TryGetState(softId, out var st))
        {
            return new
            {
                entityGuid = entityGuid,
                configured = true,
                materialized = false,
                version = soft.Version,
                preset = soft.Preset,
                fallback_policy = soft.FallbackPolicy,
                runtime_mode = SoftBodyComponent.ResolveRuntimeMode(false, soft.FallbackPolicy),
                realtime_solve = false,
                config_version = soft.ConfigVersion,
                applied_config_version = appliedConfig,
                soft_instance_count = sync.SoftInstanceCount,
            };
        }

        return new
        {
            entityGuid = entityGuid,
            configured = true,
            materialized = true,
            soft_id = softId,
            version = soft.Version,
            preset = soft.Preset,
            fallback_policy = soft.FallbackPolicy,
            runtime_mode = runtimeMode,
            realtime_solve = realtimeSolve,
            config_version = soft.ConfigVersion,
            applied_config_version = appliedConfig,
            soft_instance_count = sync.SoftInstanceCount,
            reset_epoch = st.ResetEpoch,
            completed_step = st.CompletedStep,
            vertex_count = st.VertexCount,
            triangle_count = st.TriangleCount,
            flags = st.Flags,
        };
    }

    [CliCommand("sim.soft.reset",
        Description = "重置已物化 SoftBody 运行态（保留文档配置）。须物理已初始化且已物化；" +
            "实体不存在 → NotFound；未配置/未物化 → NotReady。返回新 reset_epoch。",
        Example = """{"entityGuid":"0c9a1d2e-1111-2222-3333-444455556666"}""")]
    public object SoftReset(Guid entityGuid)
    {
        RequireEntity(entityGuid);
        var worldEditor = RequireWorldEditor();
        if (!NativeEngineBridge.PhysicsIsInitialized())
            throw CliError.NotReady("物理世界未初始化", "先 sim.play");
        if (!worldEditor.SceneSynchronizer.TryGetSoftHandle(entityGuid, out var softId))
            throw CliError.NotReady("SoftBody 尚未物化", "先 sim.soft.add 后 sim.play");
        if (!SoftBodyNative.TryReset(softId))
            throw CliError.NotReady("SoftBody reset 失败", "检查 soft handle 是否仍有效");
        SoftBodyNative.TryGetState(softId, out var st);
        return new { entityGuid = entityGuid, soft_id = softId, reset_epoch = st.ResetEpoch, completed_step = st.CompletedStep };
    }

}
