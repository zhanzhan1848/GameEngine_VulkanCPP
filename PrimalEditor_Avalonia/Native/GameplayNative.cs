using System;
using System.Globalization;
using System.Runtime.InteropServices;
using System.Text;
using PrimalEditor_Avalonia.Components;

namespace PrimalEditor_Avalonia.Native;

/// <summary>Surface Play uses the same builders and interpreter as PrimalPlayer (GameplayAPI.h).</summary>
internal static class GameplayNative
{
    private const string Library = "PrimalEngine";
    private const CallingConvention Cdecl = CallingConvention.Cdecl;

    [DllImport(Library, CallingConvention = Cdecl)] internal static extern void GameplayClear();
    [DllImport(Library, CallingConvention = Cdecl)] internal static extern void ScriptEndPlaySession();
    [DllImport(Library, CallingConvention = Cdecl)] internal static extern void ScriptEmitEntityEvent([MarshalAs(UnmanagedType.LPUTF8Str)] string name, uint entity);
    [DllImport(Library, CallingConvention = Cdecl)] private static extern uint ScriptStateTryGetPath([MarshalAs(UnmanagedType.LPUTF8Str)] string path, [Out] byte[] output, uint capacity);

    [DllImport(Library, CallingConvention = Cdecl)] internal static extern uint GetEntityAnimationState(
        ulong entity, out float time, out float speed, out uint playing, out uint loop);
    [DllImport(Library, CallingConvention = Cdecl)] internal static extern uint GetEntityAnimationCachedMatrices(
        ulong entity, out IntPtr matrices);
    [DllImport(Library, CallingConvention = Cdecl)] internal static extern IntPtr WorldPlayOpen(
        [MarshalAs(UnmanagedType.LPUTF8Str)] string project,
        [MarshalAs(UnmanagedType.LPArray, ArraySubType = UnmanagedType.LPStr)] string[] scenes, uint count,
        [MarshalAs(UnmanagedType.LPUTF8Str)] string slot, int load);
    [DllImport(Library, CallingConvention = Cdecl)] internal static extern void WorldPlayClose(IntPtr session);
    [DllImport(Library, CallingConvention = Cdecl)] internal static extern IntPtr WorldPlayActive(IntPtr session);
    [DllImport(Library, CallingConvention = Cdecl)] internal static extern int WorldPlayCapture(IntPtr session, string scene,
        uint[] handles, [MarshalAs(UnmanagedType.LPArray, ArraySubType = UnmanagedType.LPStr)] string[] ids, uint count,
        ulong steps, [MarshalAs(UnmanagedType.LPUTF8Str)] string instances, int checkpoint);
    [DllImport(Library, CallingConvention = Cdecl)] internal static extern int WorldPlaySave(IntPtr session);
    [DllImport(Library, CallingConvention = Cdecl)] internal static extern IntPtr WorldPlaySnapshot(IntPtr session,
        string scene, string player, [Out] float[] playerTransform, out ulong steps);
    [DllImport(Library, CallingConvention = Cdecl)] internal static extern int WorldPlayRestore(IntPtr session, string scene,
        uint[] handles, [MarshalAs(UnmanagedType.LPArray, ArraySubType = UnmanagedType.LPStr)] string[] ids, uint count, int mana);
    [DllImport(Library, CallingConvention = Cdecl)] internal static extern void WorldDiscardPendingState();
    [DllImport(Library, CallingConvention = Cdecl)] internal static extern void WorldSetRestoringScripts(int active);
    [DllImport(Library, CallingConvention = Cdecl)] private static extern IntPtr WorldStateLastError();
    internal static string WorldError => Marshal.PtrToStringUTF8(WorldStateLastError()) ?? "无法恢复世界状态";

    internal static int PlayerInteger(uint entity, string key)
    {
        var path = $"entities.{entity}.{key}";
        var value = new byte[32];
        if (ScriptStateTryGetPath(path, value, (uint)value.Length) != 0 &&
            int.TryParse(Encoding.UTF8.GetString(value, 0, Array.IndexOf(value, (byte)0)),
                NumberStyles.Integer, CultureInfo.InvariantCulture, out int number))
            return number;
        throw new InvalidOperationException($"试玩 Lua 规则缺少整数属性 {path}");
    }
    [DllImport(Library, CallingConvention = Cdecl)] private static extern IntPtr GameplayLastError();
    [DllImport(Library, CallingConvention = Cdecl)] private static extern uint GameplayRegisterNamedEntity(ulong entity, [MarshalAs(UnmanagedType.LPUTF8Str)] string name);
    [DllImport(Library, CallingConvention = Cdecl)] private static extern uint GameplayMachineBegin(ulong entity, [MarshalAs(UnmanagedType.LPUTF8Str)] string initial);
    [DllImport(Library, CallingConvention = Cdecl)] private static extern uint GameplayMachineAddState([MarshalAs(UnmanagedType.LPUTF8Str)] string state);
    [DllImport(Library, CallingConvention = Cdecl)] private static extern uint GameplayMachineAddTransition(
        [MarshalAs(UnmanagedType.LPUTF8Str)] string from, [MarshalAs(UnmanagedType.LPUTF8Str)] string to,
        [MarshalAs(UnmanagedType.LPUTF8Str)] string? ev, uint manual);
    [DllImport(Library, CallingConvention = Cdecl)] private static extern uint GameplayMachineAddGuard(uint index, in Predicate pod);
    [DllImport(Library, CallingConvention = Cdecl)] private static extern uint GameplayMachineEnd();
    [DllImport(Library, CallingConvention = Cdecl)] private static extern uint GameplayTriggerAdd(
        ulong entity, in Predicate pod, [MarshalAs(UnmanagedType.LPUTF8Str)] string ev, uint mode);
    [DllImport(Library, CallingConvention = Cdecl)] private static extern uint GameplayTaskBegin(ulong entity, [MarshalAs(UnmanagedType.LPUTF8Str)] string id);
    [DllImport(Library, CallingConvention = Cdecl)] private static extern uint GameplayTaskAddCondition(uint kind, in Predicate pod);
    [DllImport(Library, CallingConvention = Cdecl)] private static extern uint GameplayTaskEnd();

    [StructLayout(LayoutKind.Sequential)]
    internal struct Predicate
    {
        public byte Kind, Op;
        public ushort Reserved;
        [MarshalAs(UnmanagedType.ByValArray, SizeConst = 32)] public byte[] EntityA;
        [MarshalAs(UnmanagedType.ByValArray, SizeConst = 32)] public byte[] EntityB;
        [MarshalAs(UnmanagedType.ByValArray, SizeConst = 64)] public byte[] Key;
        public float Value, Spare;

        internal static Predicate From(GameplayPredicate source) => new()
        {
            Kind = source.Kind switch
            {
                "prop" => 0, "dist" => 1, "timer" => 2, "count" => 3,
                _ => throw new ArgumentException($"Unknown gameplay predicate '{source.Kind}'")
            },
            Op = source.Op switch
            {
                "lt" => 0, "lte" => 1, "gt" => 2, "gte" => 3, "eq" => 4, "neq" => 5,
                _ => throw new ArgumentException($"Unknown gameplay comparison '{source.Op}'")
            },
            EntityA = Utf8Field(source.EntityA, 32),
            EntityB = Utf8Field(source.EntityB, 32),
            Key = Utf8Field(source.Key, 64),
            Value = source.Value
        };

        private static byte[] Utf8Field(string value, int size)
        {
            var result = new byte[size];
            Encoding.UTF8.GetEncoder().Convert(value.AsSpan(), result.AsSpan(0, size - 1), true,
                out _, out _, out bool complete);
            if (!complete) throw new ArgumentException($"Gameplay field '{value}' exceeds {size - 1} UTF-8 bytes");
            return result;
        }
    }

    internal static void RegisterName(uint id, string name)
    {
        if (!string.IsNullOrEmpty(name)) Check(GameplayRegisterNamedEntity(id, name), name);
    }

    internal static void RegisterRules(uint id, GameEntity entity)
    {
        if (entity.GetComponent<GameplayRulesComponent>() is not { } rules) return;
        void Bind(uint result) => Check(result, entity.Name);

        if (rules.States.Count > 0)
        {
            Bind(GameplayMachineBegin(id, rules.InitialState));
            foreach (var state in rules.States) Bind(GameplayMachineAddState(state));
            for (int i = 0; i < rules.Transitions.Count; ++i)
            {
                var t = rules.Transitions[i];
                Bind(GameplayMachineAddTransition(t.From, t.To, string.IsNullOrEmpty(t.Event) ? null : t.Event, t.Manual ? 1u : 0u));
                foreach (var guard in t.Guards)
                    Bind(GameplayMachineAddGuard((uint)i, Predicate.From(guard)));
            }
            Bind(GameplayMachineEnd());
        }
        foreach (var trigger in rules.Triggers)
            Bind(GameplayTriggerAdd(id, Predicate.From(trigger.Predicate), trigger.Event, trigger.Mode == "refire" ? 1u : 0u));
        foreach (var task in rules.Tasks)
        {
            if (task.Complete.Count == 0 && task.Fail.Count == 0) continue;
            Bind(GameplayTaskBegin(id, task.Id));
            foreach (var condition in task.Complete) Bind(GameplayTaskAddCondition(0, Predicate.From(condition)));
            foreach (var condition in task.Fail) Bind(GameplayTaskAddCondition(1, Predicate.From(condition)));
            Bind(GameplayTaskEnd());
        }
    }

    private static void Check(uint result, string entity)
    {
        if (result != 0)
            throw new InvalidOperationException($"Gameplay setup for '{entity}' failed ({result}): {Marshal.PtrToStringUTF8(GameplayLastError())}");
    }
}
