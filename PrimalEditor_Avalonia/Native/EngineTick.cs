using System;
using System.Diagnostics;
using Avalonia.Threading;
using PrimalEditor_Avalonia.Common;

namespace PrimalEditor_Avalonia.Native;

/// <summary>
/// Application dispatcher timer for asset uploads. It also advances the shared
/// simulation clock during standalone SIM, with or without a visible viewport.
/// </summary>
public static class EngineTick
{
    private static DispatcherTimer? _timer;
    private static int _lastPendingCount;
    internal static EditorSimulationClock Simulation { get; private set; } = new(Stopwatch.Frequency);

    internal static void SetPhysicsRunning(bool running)
    {
        if (NativeEngineBridge.PhysicsIsRunning() == running) return;
        if (!Simulation.HasPlayViewport)
        {
            long now = Stopwatch.GetTimestamp();
            if (!running) AdvanceStandaloneSimulation(now);
            Simulation.Reset(now);
        }
        NativeEngineBridge.PhysicsSetRunning(running);
    }

    private static void AdvanceStandaloneSimulation(long now)
    {
        int steps = Simulation.StepsDue(null, now);
        for (int i = 0; i < steps; ++i)
            NativeEngineBridge.PipelineTick(EditorSimulationClock.StepSeconds);
    }

    public static void Start()
    {
        if (_timer != null) return;
        Simulation.Reset(Stopwatch.GetTimestamp());
        _timer = new DispatcherTimer(DispatcherPriority.Normal)
        {
            Interval = TimeSpan.FromMilliseconds(16),
        };
        _timer.Tick += OnTick;
        _timer.Start();
        Logger.Info("Engine tick started (16ms interval)");
    }

    public static void Stop()
    {
        _timer?.Stop();
        _timer = null;
        Simulation = new EditorSimulationClock(Stopwatch.Frequency);
        Logger.Info("Engine tick stopped");
    }

    private static void OnTick(object? sender, EventArgs e)
    {
        if (!NativeEngineBridge.IsLoaded) return;

        try
        {
            if (!Simulation.HasPlayViewport && NativeEngineBridge.PhysicsIsRunning())
                AdvanceStandaloneSimulation(Stopwatch.GetTimestamp());
            NativeEngineBridge.TickAssetSystem();

            var pending = (int)NativeEngineBridge.GetPendingUploadCount();
            if (pending != _lastPendingCount)
            {
                _lastPendingCount = pending;
                if (pending > 0)
                {
                    Logger.Debug($"Pending asset uploads: {pending}");
                }
            }
        }
        catch (Exception ex)
        {
            Logger.Error("Engine tick failed", ex);
        }
    }
}
