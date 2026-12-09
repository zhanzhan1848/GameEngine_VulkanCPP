using System;
using System.Collections.Generic;
using System.IO;

namespace PrimalEditor_Avalonia.Cli;

/// <summary>
/// 项目根 .env 文件读取（AI 服务 API key 的项目级配置面，2026-12-09）。
/// 用途：aiasset 的 provider key 最初只读进程环境变量 MESHY_API_KEY——但
/// 编辑器进程的 env 取自启动它的 shell，换终端/IDE 启动就丢。项目根 .env
/// （与 .primal 同目录）给 key 一个随项目走的位置。
/// 约定：
///   - 每行 KEY=VALUE；支持行首可选 `export `；# 开头为注释
///   - 键值两侧空白剥除；值两侧成对引号（" 或 '）剥除
///   - 读取方应保持"进程环境变量优先"的覆盖语义（见 AiAssetCommands）
///   - .env 含密钥绝不入库（projects_test/ 整目录已 gitignore；其他位置
///     使用前先确认 ignore 规则）
/// </summary>
public static class ProjectEnvFile
{
    /// <summary>解析 .env 文本；无 '=' 的行按注释忽略，键以最后一次出现为准。</summary>
    public static IReadOnlyDictionary<string, string> Parse(string content)
    {
        var map = new Dictionary<string, string>(StringComparer.Ordinal);
        if (string.IsNullOrEmpty(content))
            return map;
        foreach (var rawLine in content.Split('\n'))
        {
            var line = rawLine.Trim().TrimEnd('\r');
            if (line.Length == 0 || line.StartsWith("#", StringComparison.Ordinal))
                continue;
            if (line.StartsWith("export ", StringComparison.Ordinal))
                line = line["export ".Length..].TrimStart();
            var eq = line.IndexOf('=');
            if (eq <= 0)
                continue;
            var key = line[..eq].Trim();
            var value = line[(eq + 1)..].Trim();
            if (value.Length >= 2 &&
                ((value[0] == '"' && value[^1] == '"') ||
                 (value[0] == '\'' && value[^1] == '\'')))
                value = value[1..^1];
            if (key.Length == 0)
                continue;
            map[key] = value;
        }
        return map;
    }

    /// <summary>读 &lt;projectRoot&gt;/.env 中的单个键；文件缺失/损坏返回 false。</summary>
    public static bool TryRead(string projectRootPath, string key, out string value)
    {
        value = string.Empty;
        if (string.IsNullOrWhiteSpace(projectRootPath) || string.IsNullOrWhiteSpace(key))
            return false;
        try
        {
            var path = Path.Combine(projectRootPath, ".env");
            if (!File.Exists(path))
                return false;
            return Parse(File.ReadAllText(path)).TryGetValue(key, out value);
        }
        catch (Exception)
        {
            // .env 读取失败按无配置处理——导入/生成路径不能因可选配置中断。
            return false;
        }
    }
}
