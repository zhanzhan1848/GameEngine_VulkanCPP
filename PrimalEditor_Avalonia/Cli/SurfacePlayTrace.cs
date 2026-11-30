using System;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using PrimalEditor_Avalonia.Content;
using PrimalEditor_Avalonia.ViewModels;
using PrimalEditor_Avalonia.Views.Engine3D;

namespace PrimalEditor_Avalonia.Cli;

/// <summary>Opt-in observation of the in-process surface. Hooks run on the viewport thread.</summary>
internal sealed class SurfacePlayTrace : IDisposable
{
    internal const float StepSeconds = 1f / 60f;
    private readonly EngineViewport3D _viewport;
    private readonly string _directory;
    private readonly string _actor;
    private readonly string _task;
    private readonly int _limit;
    private uint _actorId, _playerId, _cursor;
    private int _lastStep, _lastPresent;
    private StreamWriter? _steps, _events, _presents;

    internal static SurfacePlayTrace? FromEnvironment(EngineViewport3D viewport)
    {
        var path = Environment.GetEnvironmentVariable("PRIMAL_S0_EDITOR_OUT");
        if (string.IsNullOrEmpty(path)) return null;
        return new SurfacePlayTrace(viewport, path);
    }

    private SurfacePlayTrace(EngineViewport3D viewport, string directory)
    {
        _viewport = viewport;
        _directory = Path.GetFullPath(directory);
        if (Marshal.SizeOf<TraceRecord>() != 120) throw new InvalidOperationException("Gameplay trace ABI size mismatch");
        _actor = RequiredName("PRIMAL_S0_EDITOR_ACTOR");
        _task = RequiredName("PRIMAL_S0_EDITOR_TASK");
        if (!int.TryParse(Environment.GetEnvironmentVariable("PRIMAL_S0_EDITOR_STEPS"), out _limit)
            || _limit < 1 || _limit > 100000)
            throw new ArgumentException("PRIMAL_S0_EDITOR_STEPS must be in [1, 100000].");
        if (Directory.EnumerateFileSystemEntries(_directory).Any())
            throw new IOException($"Play trace needs an empty directory: {_directory}");
        try
        {
            _steps = Open("steps.csv", "host_step,gameplay_frame,dt_s,entity,state,task_id,task_state,x,y,z,player_x,player_y,player_z");
            _events = Open("events.csv", "host_step,trace_index,trace_frame,kind,detail");
            _presents = Open("presents.csv", "host_step,render_ok,blit_ok,player_x,player_y,player_z");
            viewport.RuntimeStepCompleted += OnTick;
            viewport.RuntimeFramePresented += OnPresent;
            viewport.RuntimePreviewEnded += OnEnd;
        }
        catch { Dispose(); throw; }
    }

    private static string RequiredName(string variable)
    {
        var value = Environment.GetEnvironmentVariable(variable);
        return string.IsNullOrWhiteSpace(value) ? throw new ArgumentException($"{variable} is required.") : value;
    }

    private StreamWriter Open(string file, string header)
    {
        var writer = new StreamWriter(new FileStream(Path.Combine(_directory, file), FileMode.CreateNew,
            FileAccess.Write, FileShare.Read)) { AutoFlush = true };
        writer.WriteLine(header);
        return writer;
    }

    private static string Csv(string value) => "\"" + value.Replace("\"", "\"\"") + "\"";
    private static string Float(float value) => value.ToString("G9", CultureInfo.InvariantCulture);

    private static string Position(uint entity)
    {
        float[] xyz = new float[3];
        if (GetEntityPosition(entity, xyz) == 0) throw new InvalidDataException($"Missing native transform for {entity}");
        return string.Join(",", xyz.Select(Float));
    }

    private void OnTick(int step, float dt, WorldEditorViewModel vm)
    {
        try
        {
            if (step != _lastPresent + 1 || step != _lastStep + 1)
                throw new InvalidDataException($"Unexpected step {step} after tick {_lastStep} / present {_lastPresent}");
            if (step == 1)
            {
                var entities = RuntimeSceneExporter.Enumerate(vm.ActiveScene!.Entities);
                _actorId = vm.GetNativeEntityId(entities.Single(e => e.Name == _actor));
                _playerId = vm.GetNativeEntityId(entities.Single(e => e.Name == "Player"));
            }
            var state = new StringBuilder(64);
            if (GameplayGetState(_actorId, state, 64) != 0 || GameplayTaskGetState(_actorId, _task, out uint taskState) != 0)
                throw new InvalidDataException($"Cannot query {_actor} / {_task} at step {step}");
            _steps!.WriteLine($"{step},{GameplayFrameCount()},{Float(dt)},{Csv(_actor)},{Csv(state.ToString())},{Csv(_task)},{taskState},{Position(_actorId)},{Position(_playerId)}");
            uint count = GameplayTraceRecordCount();
            for (; _cursor < count; _cursor++)
            {
                if (GameplayTraceGetRecord(_cursor, out var record) != 0)
                    throw new InvalidDataException($"Missing native event {_cursor} at step {step}");
                _events!.WriteLine($"{step},{_cursor},{record.Frame},{record.Kind},{Csv(record.Detail)}");
            }
            _lastStep = step;
        }
        catch (Exception ex) { Fail(ex); }
    }

    private void OnPresent(int step, float dt, WorldEditorViewModel vm)
    {
        try
        {
            if (step != _lastStep || step != _lastPresent + 1)
                throw new InvalidDataException($"Unexpected present {step} after {_lastPresent}");
            _presents!.WriteLine($"{step},1,1,{Position(_playerId)}");
            _lastPresent = step;
            if (step != _limit) return;
            Dispose();
            Console.Out.WriteLine("PRIMAL_CLOCK_S0_EDITOR_COMPLETE");
            Console.Out.Flush();
            File.WriteAllText(Path.Combine(_directory, "complete"), step.ToString(CultureInfo.InvariantCulture));
        }
        catch (Exception ex) { Fail(ex); }
    }

    private void OnEnd(object? sender, EventArgs args) =>
        Fail(new InvalidDataException($"Surface Play stopped at step {_lastStep}, present {_lastPresent}, expected {_limit}"));

    private void Fail(Exception ex)
    {
        Dispose();
        File.WriteAllText(Path.Combine(_directory, "error.txt"), ex.ToString());
    }

    public void Dispose()
    {
        _viewport.RuntimeStepCompleted -= OnTick;
        _viewport.RuntimeFramePresented -= OnPresent;
        _viewport.RuntimePreviewEnded -= OnEnd;
        _steps?.Dispose();
        _events?.Dispose();
        _presents?.Dispose();
    }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Ansi)]
    private struct TraceRecord
    {
        internal uint Frame, Kind;
        internal ulong Entity;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 104)] internal string Detail;
    }

    [DllImport("PrimalEngine", CallingConvention = CallingConvention.Cdecl)]
    private static extern uint GetEntityPosition(uint entity, [Out] float[] xyz);
    [DllImport("PrimalEngine", CallingConvention = CallingConvention.Cdecl)]
    private static extern uint GameplayFrameCount();
    [DllImport("PrimalEngine", CallingConvention = CallingConvention.Cdecl)]
    private static extern uint GameplayTraceRecordCount();
    [DllImport("PrimalEngine", CallingConvention = CallingConvention.Cdecl)]
    private static extern uint GameplayTraceGetRecord(uint index, out TraceRecord record);
    [DllImport("PrimalEngine", CallingConvention = CallingConvention.Cdecl)]
    private static extern uint GameplayGetState(ulong entity, [Out] StringBuilder state, uint capacity);
    [DllImport("PrimalEngine", CallingConvention = CallingConvention.Cdecl)]
    private static extern uint GameplayTaskGetState(ulong entity, string task, out uint state);
}
