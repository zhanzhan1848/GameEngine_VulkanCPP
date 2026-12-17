using System;
using System.IO;
using PrimalEditor_Avalonia.Cli;
using Xunit;

namespace PrimalEditor_Avalonia.Tests.Cli;

/// <summary>
/// 项目根 .env 解析契约（aiasset provider key 的项目级配置面）：
/// KEY=VALUE / # 注释 / export 前缀 / 成对引号剥除 / 空白容忍 /
/// 无 '=' 行忽略 / 同键以最后一次出现为准 / TryRead 对缺失与损坏文件
/// 按无配置处理（不抛）。
/// </summary>
public sealed class ProjectEnvFileTests
{
    [Fact]
    public void Parse_BasicKeyValue()
    {
        var map = ProjectEnvFile.Parse("MESHY_API_KEY=abc123\n");
        Assert.Equal("abc123", map["MESHY_API_KEY"]);
    }

    [Fact]
    public void Parse_TrimsWhitespaceAroundKeyAndValue()
    {
        var map = ProjectEnvFile.Parse("  MESHY_API_KEY =  abc123  \r\n");
        Assert.Equal("abc123", map["MESHY_API_KEY"]);
    }

    [Fact]
    public void Parse_SkipsCommentsAndEmptyLines()
    {
        var map = ProjectEnvFile.Parse("# 注释\n\n   \nMESHY_API_KEY=v1\n# MESHY_API_KEY=v2\n");
        Assert.Equal("v1", map["MESHY_API_KEY"]);
        Assert.Single(map);
    }

    [Fact]
    public void Parse_StripsMatchingQuotes()
    {
        var map = ProjectEnvFile.Parse("A=\"quoted value\"\nB='single'\nC=\"unmatched\n");
        Assert.Equal("quoted value", map["A"]);
        Assert.Equal("single", map["B"]);
        Assert.Equal("\"unmatched", map["C"]);
    }

    [Fact]
    public void Parse_SupportsExportPrefix()
    {
        var map = ProjectEnvFile.Parse("export MESHY_API_KEY=abc123\n");
        Assert.Equal("abc123", map["MESHY_API_KEY"]);
    }

    [Fact]
    public void Parse_ValueMayContainEqualsSign()
    {
        var map = ProjectEnvFile.Parse("KEY=a=b=c\n");
        Assert.Equal("a=b=c", map["KEY"]);
    }

    [Fact]
    public void Parse_IgnoresLinesWithoutEqualsAndEmptyKeys_LastWins()
    {
        var map = ProjectEnvFile.Parse("NO_EQUAL_SIGN\n=v\nK=first\nK=second\n");
        Assert.False(map.ContainsKey("NO_EQUAL_SIGN"));
        Assert.False(map.ContainsKey(""));
        Assert.Equal("second", map["K"]);
    }

    [Fact]
    public void Parse_EmptyOrNullContent_YieldsEmpty()
    {
        Assert.Empty(ProjectEnvFile.Parse(""));
        Assert.Empty(ProjectEnvFile.Parse(null!));
    }

    [Fact]
    public void TryRead_ReadsProjectRootDotEnv()
    {
        var dir = Path.Combine(Path.GetTempPath(), "projectenv_tests_" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(dir);
        try
        {
            File.WriteAllText(Path.Combine(dir, ".env"),
                "# Meshy key\nMESHY_API_KEY=sk-test-42\nOTHER=x\n");
            Assert.True(ProjectEnvFile.TryRead(dir, "MESHY_API_KEY", out var value));
            Assert.Equal("sk-test-42", value);
            Assert.False(ProjectEnvFile.TryRead(dir, "MISSING_KEY", out _));
        }
        finally
        {
            Directory.Delete(dir, recursive: true);
        }
    }

    [Fact]
    public void TryRead_MissingFileOrBadRoot_ReturnsFalseWithoutThrow()
    {
        Assert.False(ProjectEnvFile.TryRead(Path.Combine(Path.GetTempPath(), "no_such_dir_xyz"), "K", out _));
        Assert.False(ProjectEnvFile.TryRead("", "K", out _));
        Assert.False(ProjectEnvFile.TryRead(null!, "K", out _));
    }
}
