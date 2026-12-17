using System;

namespace PrimalEditor_Avalonia.Native;

internal sealed class EditorSimulationClock(long timestampFrequency)
{
    internal const int StepsPerSecond = 60;
    internal const float StepSeconds = 1f / StepsPerSecond;
    private const int MaxCatchUpSteps = 5;
    private long _phase;
    private long _lastTimestamp;
    private object? _playViewport;

    internal bool HasPlayViewport => _playViewport != null;

    internal void BeginPlay(object viewport) => _playViewport = viewport;

    internal void EndPlay(object viewport)
    {
        if (ReferenceEquals(viewport, _playViewport)) _playViewport = null;
    }

    // The application timer (null) owns SIM even while a scene viewport is
    // visible. Only an explicit game Play session transfers ownership.
    internal bool IsOwner(object? viewport) =>
        ReferenceEquals(viewport, _playViewport);

    internal void Reset(long timestamp)
    {
        _phase = 0;
        _lastTimestamp = timestamp;
    }

    internal int StepsDue(object? viewport, long timestamp)
    {
        if (!IsOwner(viewport)) return 0;
        long elapsed = timestamp - _lastTimestamp;
        _lastTimestamp = timestamp;
        return Advance(elapsed);
    }

    internal int Advance(long elapsedTicks)
    {
        if (elapsedTicks <= 0) return 0;
        // Split off long stalls before multiplying. Carry the fractional step
        // across callbacks even when the catch-up limit discards whole steps.
        long seconds = Math.DivRem(elapsedTicks, timestampFrequency, out long remainder);
        long due = Math.DivRem(remainder * StepsPerSecond + _phase, timestampFrequency, out _phase);
        return seconds > 0 ? MaxCatchUpSteps : (int)Math.Min(due, MaxCatchUpSteps);
    }

    internal static int SequenceFrame(int logicStep, int fps, int durationFrames)
    {
        long frame = (long)(logicStep - 1) * fps / StepsPerSecond;
        return (int)Math.Clamp(frame, 0L, Math.Max(0, durationFrames - 1));
    }
}
