using System.Collections.Generic;
using System.Linq;
using System.Text.Json.Nodes;
using PrimalEditor_Avalonia.Animation;
using Xunit;

namespace PrimalEditor_Avalonia.Tests.Cli;

// S4-B4.4：重导入修复的纯逻辑（请求校验 / 映射写入 / 序列化字节稳定）。不依赖原生库。
public sealed class AnimReimportRepairTests
{
    private static JsonNode Report(string[] missing, string[] extra) => new JsonObject
    {
        ["ok"] = false,
        ["missingJoints"] = new JsonArray(missing.Select(s => (JsonNode?)JsonValue.Create(s)).ToArray()),
        ["extraNodes"] = new JsonArray(extra.Select(s => (JsonNode?)JsonValue.Create(s)).ToArray()),
        ["layerRepairs"] = new JsonArray(),
    };

    private static Dictionary<string, string> Map(params (string Joint, string Node)[] pairs)
    {
        var d = new Dictionary<string, string>(System.StringComparer.Ordinal);
        foreach (var (j, n) in pairs) d[j] = n;
        return d;
    }

    [Fact]
    public void ValidateRequest_AcceptsMissingJointToExtraNodeMapping()
    {
        var report = Report(new[] { "upper_arm" }, new[] { "UpperArm_R" });
        Assert.Null(AnimReimportRepairPlanner.ValidateRequest(report, Map(("upper_arm", "UpperArm_R"))));
    }

    [Fact]
    public void ValidateRequest_RejectsJointThatIsNotMissing()
    {
        var report = Report(new[] { "upper_arm" }, new[] { "UpperArm_R" });
        var err = AnimReimportRepairPlanner.ValidateRequest(report, Map(("forearm", "UpperArm_R")));
        Assert.NotNull(err);
        Assert.Contains("missingJoints", err);
    }

    [Fact]
    public void ValidateRequest_RejectsNodeThatIsNotExtra()
    {
        // 目标节点不在 extraNodes（例如已被其他映射或与骨骼同名）→ 拒绝
        var report = Report(new[] { "upper_arm" }, new[] { "UpperArm_R" });
        var err = AnimReimportRepairPlanner.ValidateRequest(report, Map(("upper_arm", "ghost_node")));
        Assert.NotNull(err);
        Assert.Contains("extraNodes", err);
    }

    [Fact]
    public void ValidateRequest_RejectsOneNodeClaimedByTwoJoints()
    {
        var report = Report(new[] { "upper_arm", "forearm" }, new[] { "Arm_R" });
        var err = AnimReimportRepairPlanner.ValidateRequest(report, Map(("upper_arm", "Arm_R"), ("forearm", "Arm_R")));
        Assert.NotNull(err);
        Assert.Contains("多个骨骼", err);
    }

    [Fact]
    public void ValidateRequest_RejectsNodeAlreadyOwnedByAnotherExistingRename()
    {
        // 分层文件已把 forearm 映射到 Arm_R；再把 upper_arm 也指向 Arm_R 必须在写盘前拒绝
        var report = Report(new[] { "upper_arm" }, new[] { "Arm_R" });
        var existing = Map(("forearm", "Arm_R"));
        var err = AnimReimportRepairPlanner.ValidateRequest(report, Map(("upper_arm", "Arm_R")), existing);
        Assert.NotNull(err);
        Assert.Contains("forearm", err);
    }

    [Fact]
    public void Apply_WritesRenames_AndKeepsLayersByteForByte()
    {
        var doc = new AnimLayerDocument
        {
            SchemaVersion = AnimLayerDocument.CurrentSchemaVersion,
            Layers = new List<AnimLayerEntry>
            {
                new() { Name = "arm_override", ClipIndex = 1, Mode = "override", Weight = 0.5f, Mask = new List<string> { "upper_arm" } },
            },
            Events = new List<AnimEventEntry> { new() { Time = 0.5f, Name = "hand_apex" } },
        };
        var layersBefore = System.Text.Json.JsonSerializer.Serialize(doc.Layers);
        var eventsBefore = System.Text.Json.JsonSerializer.Serialize(doc.Events);

        AnimReimportRepairPlanner.Apply(doc, Map(("upper_arm", "UpperArm_R")));

        Assert.Equal("UpperArm_R", doc.JointRenames!["upper_arm"]);
        Assert.Equal(layersBefore, System.Text.Json.JsonSerializer.Serialize(doc.Layers));
        Assert.Equal(eventsBefore, System.Text.Json.JsonSerializer.Serialize(doc.Events));

        // 落盘再读回：映射与图层都保持
        var (reloaded, err) = AnimLayerDocument.Load(doc.Serialize());
        Assert.NotNull(reloaded);
        Assert.Null(err);
        Assert.Equal("UpperArm_R", reloaded!.JointRenames!["upper_arm"]);
        Assert.Equal(layersBefore, System.Text.Json.JsonSerializer.Serialize(reloaded.Layers));
    }

    [Fact]
    public void Apply_KeepsExistingMappingsForOtherJoints()
    {
        var doc = new AnimLayerDocument
        {
            JointRenames = new Dictionary<string, string> { ["forearm"] = "Forearm_R" },
        };
        AnimReimportRepairPlanner.Apply(doc, Map(("upper_arm", "UpperArm_R")));
        Assert.Equal("Forearm_R", doc.JointRenames!["forearm"]);
        Assert.Equal("UpperArm_R", doc.JointRenames!["upper_arm"]);
    }

    [Fact]
    public void Serialize_OmitsJointRenames_WhenAbsent()
    {
        // 无映射的文件字节级保持（与改动前一致，不引入空字段）
        var doc = new AnimLayerDocument();
        Assert.DoesNotContain("jointRenames", doc.Serialize());
    }

    [Fact]
    public void Validator_FlagsEmptyKeyEmptyValueAndDuplicateTarget()
    {
        var doc = new AnimLayerDocument
        {
            JointRenames = new Dictionary<string, string>
            {
                [""] = "X",
                ["upper_arm"] = "",
                ["forearm"] = "Same",
                ["hand"] = "Same",
            },
        };
        var codes = AnimValidator.Validate(doc).Select(i => i.Code).ToList();
        Assert.Contains("anim.rename_key", codes);
        Assert.Contains("anim.rename_value", codes);
        Assert.Contains("anim.rename_duplicate", codes);
    }

    [Fact]
    public void Validator_AcceptsWellFormedRenames()
    {
        var doc = new AnimLayerDocument
        {
            JointRenames = new Dictionary<string, string> { ["upper_arm"] = "UpperArm_R", ["forearm"] = "Forearm_R" },
        };
        Assert.Empty(AnimValidator.Validate(doc));
    }
}
