using System;

namespace PrimalEditor_Avalonia.Native;

// Stable clip order in scripts/robot_play_poses.py, including the four original slots.
internal enum RobotClip : uint { Walk, Idle, Airborne, Land, Wave, Scan, Cast, Run }

internal sealed class PlayRobotAnimation
{
    internal const float WalkSpeed = 2.4f;
    internal const float RunSpeed = 4.6f;
    internal const float MovingThreshold = .15f;
    internal bool HasActions { get; private set; }
    internal bool GestureStarted { get; private set; }
    private RobotClip? _request;
    private RobotClip _gesture;
    internal float LandingTime { get; private set; }
    internal float GestureRemaining { get; private set; }

    internal void Reset(uint clipCount, float landingTime = 0, RobotClip clip = RobotClip.Idle, float gestureRemaining = 0)
    {
        HasActions = clipCount > (uint)RobotClip.Run;
        LandingTime = landingTime;
        GestureStarted = false;
        _request = null;
        _gesture = clip;
        GestureRemaining = gestureRemaining;
    }

    internal void CancelGesture()
    {
        GestureStarted = false;
        _request = null;
        GestureRemaining = 0;
    }

    internal void Request(RobotClip clip)
    {
        if (HasActions && clip is RobotClip.Wave or RobotClip.Scan or RobotClip.Cast)
            _request = clip;
    }

    internal static bool Loops(RobotClip clip) => clip is RobotClip.Idle or RobotClip.Walk or RobotClip.Run;

    // Called after the capsule step. A blocked or airborne request must never
    // fire later, when the player releases the movement keys or lands.
    internal RobotClip Step(float seconds, bool wasGrounded, bool grounded, float speed, bool movingInput)
    {
        LandingTime = !grounded ? 0 : !wasGrounded ? .32f : MathF.Max(0, LandingTime - seconds);
        if (!grounded || LandingTime > 0 || speed >= MovingThreshold || movingInput)
        {
            CancelGesture();
            if (!grounded) return RobotClip.Airborne;
            if (LandingTime > 0) return RobotClip.Land;
            if (speed < MovingThreshold) return RobotClip.Idle;
            return HasActions && speed > WalkSpeed + .1f ? RobotClip.Run : RobotClip.Walk;
        }

        // Requests are edges. A second successful cast restarts its clip
        // even if the previous cast has not finished yet.
        GestureStarted = _request.HasValue;
        GestureRemaining = MathF.Max(0, GestureRemaining - seconds);
        if (_request is { } next)
        {
            _gesture = next;
            GestureRemaining = next switch
            {
                RobotClip.Wave => 1.8f,
                RobotClip.Scan => 2.4f,
                RobotClip.Cast => .65f,
                _ => 0
            };
        }
        _request = null;
        return GestureRemaining > 0 ? _gesture : RobotClip.Idle;
    }
}
