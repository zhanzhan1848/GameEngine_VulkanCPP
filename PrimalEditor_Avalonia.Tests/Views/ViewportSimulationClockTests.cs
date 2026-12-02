using PrimalEditor_Avalonia.Native;
using Xunit;

namespace PrimalEditor_Avalonia.Tests.Views;

public sealed class ViewportSimulationClockTests
{
    [Theory]
    [InlineData(30)]
    [InlineData(60)]
    [InlineData(120)]
    public void FourSecondsOfPresentationsCommitTheSame240LogicSteps(int renderHz)
    {
        const long frequency = 1_000_000_000;
        var clock = new EditorSimulationClock(frequency);
        var viewport = new object();
        clock.BeginPlay(viewport);
        clock.Reset(0);
        int committed = 0;
        for (int presentation = 1; presentation <= 4 * renderHz; ++presentation)
        {
            long timestamp = presentation * frequency / renderHz;
            committed += clock.StepsDue(viewport, timestamp);
            Assert.Equal(0, clock.StepsDue(null, timestamp));
            Assert.Equal((int)(timestamp * 60 / frequency), committed);
        }
        Assert.Equal(240, committed);
    }

    [Fact]
    public void CatchUpDiscardsWholeStepsAndRetainsOnlyUnspentFraction()
    {
        var clock = new EditorSimulationClock(120);
        Assert.Equal(0, clock.Advance(1));
        Assert.Equal(5, clock.Advance(120));
        Assert.Equal(1, clock.Advance(1));
        Assert.Equal(0, clock.Advance(1));
        clock.Reset(0);
        Assert.Equal(0, clock.Advance(1));
    }

    [Fact]
    public void ApplicationClockOwnsSimRegardlessOfVisibleOrSilentEditingViewports()
    {
        var clock = new EditorSimulationClock(120);
        var first = new object();
        var second = new object();
        clock.Reset(0);
        Assert.Equal(0, clock.StepsDue(null, 1)); // Half a fixed step.
        Assert.Equal(0, clock.StepsDue(second, 2));
        Assert.Equal(0, clock.StepsDue(first, 2));
        Assert.Equal(1, clock.StepsDue(null, 2));
        Assert.Equal(1, clock.StepsDue(null, 4)); // Neither viewport renders this interval.
        clock.BeginPlay(second);
        Assert.Equal(0, clock.StepsDue(first, 6));
        Assert.Equal(0, clock.StepsDue(null, 6));
        Assert.Equal(1, clock.StepsDue(second, 6));
        clock.EndPlay(first);
        Assert.True(clock.HasPlayViewport);
        clock.EndPlay(second);
        Assert.False(clock.HasPlayViewport);
        Assert.Equal(0, clock.StepsDue(first, 8));
        Assert.Equal(1, clock.StepsDue(null, 8));
    }

    [Theory]
    [InlineData(1, 60, 0)]
    [InlineData(2, 60, 1)]
    [InlineData(2, 30, 0)]
    [InlineData(31, 30, 15)]
    [InlineData(2, 120, 2)]
    [InlineData(400, 30, 60)]
    public void SequenceUsesItsAuthoredFrameRateAtTheLogicBoundary(int step, int fps, int frame)
    {
        Assert.Equal(frame, EditorSimulationClock.SequenceFrame(step, fps, 61));
    }
}
