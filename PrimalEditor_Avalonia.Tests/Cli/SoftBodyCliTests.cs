using PrimalEditor_Avalonia.Cli;
using Xunit;

namespace PrimalEditor_Avalonia.Tests.Cli;

/// <summary>SB3 — sim.soft.* CLI without requiring a live EngineDLL soft export.</summary>
public sealed class SoftBodyCliTests
{
    [Fact]
    public void SoftCapabilities_WhenEngineUnloaded_ReturnsAvailableFalse()
    {
        var cmds = new PhysicsCommands();
        var result = cmds.SoftCapabilities();
        var json = System.Text.Json.JsonSerializer.Serialize(result);
        Assert.Contains("\"available\":false", json);
        Assert.Contains("engine_not_loaded", json);
    }
}
