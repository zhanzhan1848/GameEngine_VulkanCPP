using Primal.CliFramework;

// 用法: PngDiff <a.png> <b.png> [--threshold N] [--heatmap out.png]
// 退出码: 0=within-threshold/identical；1=different；2=参数/IO 错
if (args.Length < 2)
{
    Console.Error.WriteLine("用法: PngDiff <a.png> <b.png> [--threshold N] [--heatmap out.png]");
    return 2;
}

var a = args[0];
var b = args[1];
var threshold = ImageDiff.DefaultThreshold;
string? heatmap = null;
for (var i = 2; i < args.Length; i++)
{
    if (args[i] == "--threshold" && i + 1 < args.Length && int.TryParse(args[++i], out var t))
        threshold = t;
    else if (args[i] == "--heatmap" && i + 1 < args.Length)
        heatmap = args[++i];
}

if (!File.Exists(a) || !File.Exists(b))
{
    Console.Error.WriteLine($"缺少文件: a={File.Exists(a)} b={File.Exists(b)}");
    return 2;
}

var diff = ImageDiff.Compare(a, b, heatmap, threshold);
var verdict = !diff.SameSize ? "different-size"
    : diff.Identical ? "identical"
    : diff.ChangedPixelRatio == 0 ? "within-threshold"
    : "different";

Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
{
    verdict,
    sameSize = diff.SameSize,
    identical = diff.Identical,
    meanAbsDelta = diff.MeanAbsDelta,
    maxAbsDelta = diff.MaxAbsDelta,
    changedPixelRatio = diff.ChangedPixelRatio,
    changedPixelCount = diff.ChangedPixelCount,
    threshold,
}));

return verdict is "identical" or "within-threshold" ? 0 : 1;
