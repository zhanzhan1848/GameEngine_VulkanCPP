using PrimalEditor_Avalonia.ViewModels;
using Xunit;

namespace PrimalEditor_Avalonia.Tests.Cli;

/// <summary>character-animation S4-B4.4/D3：只读重导入修复表 ViewModel 单元测试（跨平台无 GUI 依赖）。</summary>
public sealed class AnimReimportRepairViewModelTests
{
    [Fact]
    public void LoadReportJson_PopulatesMismatchListsAndStatus()
    {
        var vm = new AnimReimportRepairViewModel();
        const string json = """
        {
          "ok": false,
          "nodeCount": 3,
          "eventCount": 2,
          "maxError": 0.0001,
          "missingJoints": ["joint_tip"],
          "extraNodes": ["tip_renamed"],
          "layerRepairs": [
            { "layer": "upper_body", "joint": "joint_tip", "action": "preserved_pending_rename" }
          ]
        }
        """;

        Assert.True(vm.LoadReportJson(json));
        Assert.False(vm.Ok);
        Assert.Equal(3, vm.NodeCount);
        Assert.Equal(2, vm.EventCount);
        Assert.Single(vm.MissingJoints);
        Assert.Equal("joint_tip", vm.MissingJoints[0]);
        Assert.Single(vm.ExtraNodes);
        Assert.Equal("tip_renamed", vm.ExtraNodes[0]);
        Assert.Single(vm.LayerRepairs);
        Assert.Contains("upper_body", vm.LayerRepairs[0]);
        Assert.Contains("joint_tip", vm.LayerRepairs[0]);
        Assert.Contains("存在失配", vm.StatusSummary);
        Assert.Equal(string.Empty, vm.ErrorMessage);
    }

    [Fact]
    public void LoadReportJson_OkReportClearsLists()
    {
        var vm = new AnimReimportRepairViewModel();
        vm.LoadReportJson("""{"ok":false,"missingJoints":["a"],"extraNodes":["b"],"layerRepairs":["c"]}""");

        Assert.True(vm.LoadReportJson("""{"ok":true,"nodeCount":4,"eventCount":1,"maxError":0.0}"""));
        Assert.True(vm.Ok);
        Assert.Empty(vm.MissingJoints);
        Assert.Empty(vm.ExtraNodes);
        Assert.Empty(vm.LayerRepairs);
        Assert.Contains("通过", vm.StatusSummary);
    }

    [Theory]
    [InlineData("")]
    [InlineData("not-json")]
    [InlineData("[]")]
    public void LoadReportJson_InvalidInputSetsErrorMessage(string input)
    {
        var vm = new AnimReimportRepairViewModel();
        Assert.False(vm.LoadReportJson(input));
        Assert.False(vm.Ok);
        Assert.NotEmpty(vm.ErrorMessage);
    }
}
