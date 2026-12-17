using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Headless;
using Avalonia.Input;
using Avalonia.Threading;
using Avalonia.VisualTree;
using PrimalEditor_Avalonia.Common;
using PrimalEditor_Avalonia.Editors.Fluid;
using PrimalEditor_Avalonia.Tests.ViewModels;
using Xunit;
using Xunit.Abstractions;

namespace PrimalEditor_Avalonia.Tests.Views;

[Collection("ThemeHeadlessSerial")]
public sealed class FluidWorkbenchTests
{
    private static readonly string[] NativePresets = { "smoke", "explosion", "pour", "dam-break", "fountain", "coupled", "float", "ocean" };

    private readonly ITestOutputHelper _output;

    public FluidWorkbenchTests(ITestOutputHelper output) => _output = output;

    private static IEnumerable<T> Descendants<T>(Visual root) where T : Visual =>
        root.GetVisualDescendants().OfType<T>();

    private static T RowControl<T>(FluidWorkbenchWindow window, string label) where T : Control
    {
        var row = Descendants<StackPanel>(window)
            .First(p => p.Children.OfType<TextBlock>().Any(t => t.Text == label));
        var index = -1;
        for (var i = 0; i < row.Children.Count; i++)
            if (row.Children[i] is TextBlock text && text.Text == label) { index = i; break; }
        Assert.True(index >= 0 && index + 1 < row.Children.Count, $"Could not find control next to {label}.");
        return Assert.IsType<T>(row.Children[index + 1]);
    }

    private static Button ButtonNamed(FluidWorkbenchWindow window, string title) =>
        Descendants<Button>(window).First(b => b.Content as string == title);

    private static void Click(Window window, Button button)
    {
        var transform = button.TransformToVisual(window)
            ?? throw new InvalidOperationException($"{button.Content} is not attached to the workbench window.");
        var point = transform.Transform(new Point(button.Bounds.Width / 2, button.Bounds.Height / 2));
        window.MouseDown(point, MouseButton.Left);
        window.MouseUp(point, MouseButton.Left);
        Dispatcher.UIThread.RunJobs();
        window.UpdateLayout();
    }

    private static FluidWorkbenchWindow ShowWorkbench()
    {
        var window = new FluidWorkbenchWindow();
        window.Show();
        Dispatcher.UIThread.RunJobs();
        window.UpdateLayout();
        return window;
    }

    [Fact]
    public async Task NativePresetsNeedNoCache_InvalidInputRecovers_AndConfigurationSupportsUndoRedo()
    {
        using var session = HeadlessUnitTestSession.StartNew(typeof(DockHeadlessTestApp));
        await session.Dispatch(() =>
        {
            var window = ShowWorkbench();
            try
            {
                var preset = RowControl<ComboBox>(window, "Preset");
                var cache = Descendants<TextBox>(window).Single(t => t.PlaceholderText == "Optional .pcache or .pgrid path");
                var frame = RowControl<TextBox>(window, "Frame");
                var fps = RowControl<TextBox>(window, "FPS");
                var flow = RowControl<TextBox>(window, "Flow X m/s");
                var status = Descendants<TextBlock>(window).Single(t => t.Text == "Choose a preset or cache, then run a frame.");

                foreach (var nativePreset in NativePresets)
                {
                    preset.SelectedItem = nativePreset;
                    Dispatcher.UIThread.RunJobs();
                    window.UpdateLayout();
                    Assert.Equal(nativePreset, preset.SelectedItem);
                    var solver = RowControl<ComboBox>(window, "Solver");
                    Assert.Equal(nativePreset != "float", solver.IsEnabled);
                    if (solver.IsEnabled)
                    {
                        solver.SelectedItem = "gpu";
                        Assert.Equal("gpu", solver.SelectedItem);
                        solver.SelectedItem = "cpu";
                    }
                    Assert.False(cache.IsEnabled);
                    Assert.True(string.IsNullOrWhiteSpace(cache.Text));
                }

                frame.Text = "-1";
                Click(window, ButtonNamed(window, "Run frame"));
                Assert.Contains("greater than or equal to zero", status.Text, StringComparison.OrdinalIgnoreCase);

                frame.Text = "2";
                fps.Text = "30";
                preset.SelectedItem = "ocean";
                flow.Text = "0.2";
                Dispatcher.UIThread.RunJobs();
                Assert.Equal("2", frame.Text);
                Assert.Equal("0.2", flow.Text);

                Click(window, ButtonNamed(window, "Undo"));
                Assert.Equal(0.15f, float.Parse(flow.Text!, CultureInfo.InvariantCulture), 5);
                Click(window, ButtonNamed(window, "Redo"));
                Assert.Equal(0.2f, float.Parse(flow.Text!, CultureInfo.InvariantCulture), 5);
            }
            finally { window.Close(); }
        }, CancellationToken.None);
    }

    [Fact]
    public async Task ExplosionStyleUsesLegacyDefaultAndRoundTripsThroughTheWorkbench()
    {
        var path = Path.Combine(Path.GetTempPath(), $"primal-plume-{Guid.NewGuid():N}.fluid");
        try
        {
            File.WriteAllText(path, """{"schemaVersion":1,"id":"smoke","preset":"explosion","fps":30}""");
            using var session = HeadlessUnitTestSession.StartNew(typeof(DockHeadlessTestApp));
            await session.Dispatch(() =>
            {
                var window = ShowWorkbench();
                try
                {
                    window.LoadCaseFromPath(path);
                    var style = RowControl<ComboBox>(window, "Explosion style");
                    Assert.Equal("mushroom", style.SelectedItem);
                    foreach (var name in new[] { "trail-burst", "cluster-bloom" })
                    {
                        style.SelectedItem = name;
                        window.SaveCaseToPath(path);
                        using var saved = JsonDocument.Parse(File.ReadAllText(path));
                        Assert.Equal(name, saved.RootElement.GetProperty("smokeStyle").GetString());
                        style.SelectedItem = "mushroom";
                        window.LoadCaseFromPath(path);
                        Assert.Equal(name, style.SelectedItem);
                    }
                    File.WriteAllText(path, """{"schemaVersion":1,"id":"bad","preset":"explosion","smokeStyle":"invalid"}""");
                    Assert.Throws<InvalidDataException>(() => window.LoadCaseFromPath(path));
                    Assert.Equal("cluster-bloom", style.SelectedItem);
                }
                finally { window.Close(); }
            }, CancellationToken.None);
        }
        finally { File.Delete(path); }
    }

    [Fact]
    public async Task SavedCaseClosesAndReopensWithIdentityRelativeCacheFractionalFpsAndExtensionFields()
    {
        var root = Path.Combine(Path.GetTempPath(), $"primal-fluid-roundtrip-{Guid.NewGuid():N}");
        var sourceDirectory = Path.Combine(root, "项目 流体");
        var cacheDirectory = Path.Combine(root, "缓存资源");
        var saveAsDirectory = Path.Combine(root, "另存", "版本二");
        Directory.CreateDirectory(sourceDirectory);
        Directory.CreateDirectory(cacheDirectory);
        Directory.CreateDirectory(saveAsDirectory);
        var cachePath = Path.Combine(cacheDirectory, "液体 点缓存.pcache");
        var sourcePath = Path.Combine(sourceDirectory, "场景 流体.fluid");
        var saveAsPath = Path.Combine(saveAsDirectory, "场景 另存.fluid");
        File.WriteAllBytes(cachePath, new byte[] { 0x50, 0x43, 0x48, 0x31 });
        File.WriteAllText(sourcePath, """
            {
              "schemaVersion": 1,
              "id": "自定义-液体-007",
              "solverBackend": "cpu",
              "preset": "points",
              "fps": 29.97,
              "cache": "../缓存资源/液体 点缓存.pcache",
              "upAxis": "Z",
              "metersPerUnit": 0.025,
              "obstacle": false,
              "densityRatio": 0.375,
              "smokeExtinctionM2PerKg": 8,
              "smokeTimeScale": 0.5,
              "waterTimeScale": 2,
              "flowMetersPerSecond": 0.275,
              "fieldName": "",
              "fieldUnit": "",
              "liquidSeedLayout": "drop-impact",
              "liquidSurfaceCellSizeMeters": 0.021,
              "liquidDropRadiusMeters": 0.19,
              "flowMap": {
                "name": "涡流扩展",
                "version": 7,
                "vectors": [[0.25, 0.0, -0.5], [0.0, 1.25, 0.0]]
              }
            }
            """);

        try
        {
            using var session = HeadlessUnitTestSession.StartNew(typeof(DockHeadlessTestApp));
            await session.Dispatch(() =>
            {
                var first = ShowWorkbench();
                try
                {
                    first.LoadCaseFromPath(sourcePath);
                    AssertLoadedRoundTripFields(first, cachePath);
                    first.SaveCaseToPath(sourcePath);
                }
                finally { first.Close(); } // Exercise persistence across a closed workbench instance.

                using (var sourceJson = JsonDocument.Parse(File.ReadAllText(sourcePath)))
                    AssertPersistedRoundTripFields(sourceJson.RootElement, "../缓存资源/液体 点缓存.pcache");

                var reopened = ShowWorkbench();
                try
                {
                    reopened.LoadCaseFromPath(sourcePath);
                    AssertLoadedRoundTripFields(reopened, cachePath);
                    reopened.SaveCaseToPath(saveAsPath);

                    // Load the Save As copy through the real reader. The source case has
                    // already completed a full close/reopen above.
                    reopened.LoadCaseFromPath(saveAsPath);
                    AssertLoadedRoundTripFields(reopened, cachePath);
                }
                finally { reopened.Close(); }
            }, CancellationToken.None);

            using (var saveAsJson = JsonDocument.Parse(File.ReadAllText(saveAsPath)))
                AssertPersistedRoundTripFields(saveAsJson.RootElement, "../../缓存资源/液体 点缓存.pcache");
            Assert.Equal(cachePath, Path.GetFullPath(Path.Combine(saveAsDirectory, "../../缓存资源/液体 点缓存.pcache")));

        }
        finally
        {
            if (Directory.Exists(root)) Directory.Delete(root, recursive: true);
        }
    }

    private static void AssertLoadedRoundTripFields(FluidWorkbenchWindow window, string cachePath)
    {
        Assert.Equal("points", RowControl<ComboBox>(window, "Preset").SelectedItem);
        Assert.Equal("29.97", RowControl<TextBox>(window, "FPS").Text);
        Assert.Equal("Z", RowControl<ComboBox>(window, "Up axis").SelectedItem);
        Assert.Equal("0.025", RowControl<TextBox>(window, "Meters / unit").Text);
        Assert.Equal("0.5", RowControl<TextBox>(window, "Smoke simulation speed (×)").Text);
        Assert.Equal("2", RowControl<TextBox>(window, "Water simulation speed (×)").Text);
        Assert.Equal(cachePath, Descendants<TextBox>(window).Single(t => t.PlaceholderText == "Optional .pcache or .pgrid path").Text);
    }

    private static void AssertPersistedRoundTripFields(JsonElement value, string relativeCache)
    {
        Assert.Equal(1, value.GetProperty("schemaVersion").GetInt32());
        Assert.Equal("自定义-液体-007", value.GetProperty("id").GetString());
        Assert.Equal("points", value.GetProperty("preset").GetString());
        Assert.Equal(29.97, value.GetProperty("fps").GetDouble(), 5);
        Assert.Equal(relativeCache, value.GetProperty("cache").GetString());
        Assert.Equal("Z", value.GetProperty("upAxis").GetString());
        Assert.Equal(0.025, value.GetProperty("metersPerUnit").GetDouble(), 6);
        Assert.Equal(0.5, value.GetProperty("smokeTimeScale").GetDouble(), 6);
        Assert.Equal(2, value.GetProperty("waterTimeScale").GetDouble(), 6);
        Assert.Equal("drop-impact", value.GetProperty("liquidSeedLayout").GetString());
        Assert.Equal(0.021, value.GetProperty("liquidSurfaceCellSizeMeters").GetDouble(), 6);
        Assert.Equal(0.19, value.GetProperty("liquidDropRadiusMeters").GetDouble(), 6);
        var flowMap = value.GetProperty("flowMap");
        Assert.Equal("涡流扩展", flowMap.GetProperty("name").GetString());
        Assert.Equal(7, flowMap.GetProperty("version").GetInt32());
        Assert.Equal(-0.5, flowMap.GetProperty("vectors")[0][2].GetDouble(), 6);
        Assert.Equal(1.25, flowMap.GetProperty("vectors")[1][1].GetDouble(), 6);
    }

    [Fact]
    public async Task DomainSpeedsDefaultIndependentlyPersistAndValidateTheirOwnRange()
    {
        using var session = HeadlessUnitTestSession.StartNew(typeof(DockHeadlessTestApp));
        await session.Dispatch(() =>
        {
            var window = ShowWorkbench();
            var path = Path.Combine(Path.GetTempPath(), $"primal-fluid-time-{Guid.NewGuid():N}.fluid");
            var legacyPath = Path.Combine(Path.GetTempPath(), $"primal-fluid-legacy-{Guid.NewGuid():N}.fluid");
            try
            {
                var smoke = RowControl<TextBox>(window, "Smoke simulation speed (×)");
                var water = RowControl<TextBox>(window, "Water simulation speed (×)");
                Assert.Equal("1", smoke.Text);
                Assert.Equal("1", water.Text);

                File.WriteAllText(legacyPath, "{\"schemaVersion\":1,\"solverBackend\":\"cpu\",\"preset\":\"smoke\"}");
                window.LoadCaseFromPath(legacyPath);
                Assert.Equal("1", smoke.Text);
                Assert.Equal("1", water.Text);

                var preset = RowControl<ComboBox>(window, "Preset");
                smoke.Text = "0"; // Pause smoke while water and game time remain normal.
                water.Text = "1";
                preset.SelectedItem = "pour";
                Assert.Equal("0", smoke.Text);
                Assert.Equal("1", water.Text);

                smoke.Text = "0.5";
                water.Text = "2";
                window.SaveCaseToPath(path);
                using var saved = JsonDocument.Parse(File.ReadAllText(path));
                Assert.Equal(0.5, saved.RootElement.GetProperty("smokeTimeScale").GetDouble(), 6);
                Assert.Equal(2, saved.RootElement.GetProperty("waterTimeScale").GetDouble(), 6);

                smoke.Text = "4.01";
                Assert.Throws<InvalidDataException>(() => window.SaveCaseToPath(path));
                smoke.Text = "1";
                water.Text = "-0.01";
                Assert.Throws<InvalidDataException>(() => window.SaveCaseToPath(path));
            }
            finally
            {
                window.Close();
                if (File.Exists(path)) File.Delete(path);
                if (File.Exists(legacyPath)) File.Delete(legacyPath);
            }
        }, CancellationToken.None);
    }

    [Fact]
    public async Task LivePlayerRatesUpdateAsOneValidPairAndFollowUndoRedo()
    {
        using var session = HeadlessUnitTestSession.StartNew(typeof(DockHeadlessTestApp));
        await session.Dispatch(() =>
        {
            var window = ShowWorkbench();
            var path = Path.Combine(Path.GetTempPath(), $"primal-fluid-live-{Guid.NewGuid():N}.rates");
            try
            {
                File.WriteAllText(path, "1 1\n");
                typeof(FluidWorkbenchWindow).GetField("_activePlayerRatesPath", BindingFlags.Instance | BindingFlags.NonPublic)!
                    .SetValue(window, path);
                var smoke = RowControl<TextBox>(window, "Smoke simulation speed (×)");
                var water = RowControl<TextBox>(window, "Water simulation speed (×)");

                smoke.Text = "0.5";
                Dispatcher.UIThread.RunJobs();
                Assert.Equal("0.5 1\n", File.ReadAllText(path));
                Click(window, ButtonNamed(window, "Undo"));
                Assert.Equal("1 1\n", File.ReadAllText(path));
                Click(window, ButtonNamed(window, "Redo"));
                Assert.Equal("0.5 1\n", File.ReadAllText(path));

                smoke.Text = "4.01";
                Dispatcher.UIThread.RunJobs();
                Assert.Equal("0.5 1\n", File.ReadAllText(path));
                water.Text = "2"; // The invalid smoke value must not partially update water.
                Dispatcher.UIThread.RunJobs();
                Assert.Equal("0.5 1\n", File.ReadAllText(path));
                smoke.Text = "0.25";
                Dispatcher.UIThread.RunJobs();
                Assert.Equal("0.25 2\n", File.ReadAllText(path));

                File.WriteAllText(path + ".tmp", "unfinished");
                typeof(FluidWorkbenchWindow).GetMethod("CleanupPlayerRatesFile", BindingFlags.Instance | BindingFlags.NonPublic)!
                    .Invoke(window, new object[] { path });
                Assert.False(File.Exists(path));
                Assert.False(File.Exists(path + ".tmp"));
                Assert.Null(typeof(FluidWorkbenchWindow).GetField("_activePlayerRatesPath", BindingFlags.Instance | BindingFlags.NonPublic)!
                    .GetValue(window));
            }
            finally
            {
                typeof(FluidWorkbenchWindow).GetField("_activePlayerRatesPath", BindingFlags.Instance | BindingFlags.NonPublic)!
                    .SetValue(window, null);
                window.Close();
                if (File.Exists(path)) File.Delete(path);
            }
        }, CancellationToken.None);
    }

    [Theory]
    [InlineData("smoke", "cpu")]
    [InlineData("ocean", "gpu")]
    [Trait("Category", "FluidCliE2E")]
    public async Task RunFrameUsesVisibleWorkbenchActionAndShowsRealCliDataForNativePresets(string presetName, string requestedBackend)
    {
        if (Environment.GetEnvironmentVariable("PRIMAL_SKIP_FLUID_UI_E2E") == "1")
        {
            _output.WriteLine("SKIP: PRIMAL_SKIP_FLUID_UI_E2E=1; Python fluid E2E remains the independent CLI coverage.");
            return;
        }

        var root = RuntimeLauncher.ResolveRepoRoot();
        var executable = FindPrimalEngine(root);
        if (root == null || executable == null)
        {
            _output.WriteLine("SKIP: no local primal-engine binary; this headless UI suite does not depend on CLI availability (see independent Python fluid E2E).");
            return;
        }

        using var session = HeadlessUnitTestSession.StartNew(typeof(DockHeadlessTestApp));
        FluidWorkbenchWindow? window = null;
        await session.Dispatch(() =>
        {
            window = ShowWorkbench();
            try
            {
                var preset = RowControl<ComboBox>(window, "Preset");
                var cache = Descendants<TextBox>(window).Single(t => t.PlaceholderText == "Optional .pcache or .pgrid path");
                var frame = RowControl<TextBox>(window, "Frame");
                var status = Descendants<TextBlock>(window).Single(t => t.Text == "Choose a preset or cache, then run a frame.");

                frame.Text = "-2";
                Click(window, ButtonNamed(window, "Run frame"));
                Assert.Contains("greater than or equal to zero", status.Text, StringComparison.OrdinalIgnoreCase);
                frame.Text = "2";
                preset.SelectedItem = presetName;
                RowControl<ComboBox>(window, "Solver").SelectedItem = requestedBackend;
                cache.Text = "";
                Dispatcher.UIThread.RunJobs();
                window.UpdateLayout();
                Assert.False(cache.IsEnabled);
                Assert.True(string.IsNullOrWhiteSpace(cache.Text));
                Click(window, ButtonNamed(window, "Run frame"));
                Assert.StartsWith("Running frame", status.Text, StringComparison.Ordinal);
                _output.WriteLine($"Running {presetName} on {requestedBackend} at frame 2.");

                var timer = Stopwatch.StartNew();
                while (timer.Elapsed < TimeSpan.FromSeconds(20) && status.Text.StartsWith("Running frame", StringComparison.Ordinal))
                {
                    Dispatcher.UIThread.RunJobs();
                    Thread.Sleep(20);
                }

                Assert.Contains($"preset: {presetName}", status.Text, StringComparison.Ordinal);
                if (requestedBackend == "gpu" && status.Text.Contains("solverBackend: cpu", StringComparison.Ordinal))
                    Assert.Contains("solverFallbackReason:", status.Text, StringComparison.Ordinal);
                else
                {
                    Assert.Contains($"solverBackend: {requestedBackend}", status.Text, StringComparison.Ordinal);
                    if (requestedBackend == "gpu") Assert.Contains("solverDevice:", status.Text, StringComparison.Ordinal);
                }
                Assert.Contains("count:", status.Text, StringComparison.Ordinal);
                var preview = Descendants<ListBox>(window).Single();
                Assert.NotEmpty(preview.Items);
                _output.WriteLine($"{presetName}: {status.Text}; visible preview rows={preview.Items.Count}.");
            }
            finally { window.Close(); }
        }, CancellationToken.None);
    }

    [Fact]
    public async Task TwentyVisibleConfigurationEditsReportSyntheticUiLatencyPercentiles()
    {
        using var session = HeadlessUnitTestSession.StartNew(typeof(DockHeadlessTestApp));
        await session.Dispatch(() =>
        {
            var window = ShowWorkbench();
            try
            {
                var preset = RowControl<ComboBox>(window, "Preset");
                var flow = RowControl<TextBox>(window, "Flow X m/s");
                var density = RowControl<TextBox>(window, "Density ratio");
                var durations = new List<double>(20);
                for (var i = 0; i < 20; i++)
                {
                    var timer = Stopwatch.StartNew();
                    if ((i & 1) == 0)
                    {
                        preset.SelectedItem = "ocean";
                        flow.Text = (0.1f + i * 0.01f).ToString("0.00", CultureInfo.InvariantCulture);
                    }
                    else
                    {
                        preset.SelectedItem = "float";
                        density.Text = (0.4f + i * 0.005f).ToString("0.000", CultureInfo.InvariantCulture);
                    }
                    Dispatcher.UIThread.RunJobs();
                    window.UpdateLayout();
                    timer.Stop();
                    durations.Add(timer.Elapsed.TotalMilliseconds);
                }

                var sorted = durations.OrderBy(x => x).ToArray();
                var p50 = sorted[(int)Math.Ceiling(0.50 * sorted.Length) - 1];
                var p95 = sorted[(int)Math.Ceiling(0.95 * sorted.Length) - 1];
                _output.WriteLine("Synthetic visible-control configuration edit latency, 20 operations (selection/text update + Dispatcher.RunJobs + layout): " +
                                  string.Join(", ", durations.Select(x => x.ToString("F3", CultureInfo.InvariantCulture))) + " ms");
                _output.WriteLine($"P50={p50:F3} ms; P95={p95:F3} ms. Synthetic UI operation timings only; not user latency or a multi-user measurement.");
                Assert.Equal(20, durations.Count);
                Assert.True(durations.All(double.IsFinite));
            }
            finally { window.Close(); }
        }, CancellationToken.None);
    }

    [Fact]
    public async Task S1S2S3LayoutsAt900x600RemainReachableAt100150And200Percent()
    {
        using var session = HeadlessUnitTestSession.StartNew(typeof(DockHeadlessTestApp));
        await session.Dispatch(() =>
        {
            var window = ShowWorkbench();
            try
            {
                var scales = new[] { 1.0, 1.5, 2.0 };
                var runFeedbackMs = new List<double>(20);
                var preset = RowControl<ComboBox>(window, "Preset");
                var frame = RowControl<TextBox>(window, "Frame");
                var cache = Descendants<TextBox>(window).Single(t => t.PlaceholderText == "Optional .pcache or .pgrid path");
                var status = Descendants<TextBlock>(window).Single(t => t.Text == "Choose a preset or cache, then run a frame.");

                foreach (var scale in scales)
                {
                    window.Width = 900;
                    window.Height = 600;
                    window.SetRenderScaling(scale);
                    Dispatcher.UIThread.RunJobs();
                    window.UpdateLayout();

                    Assert.True(preset.IsEffectivelyVisible, $"Preset must be visible at {scale:P0}.");
                    Assert.True(frame.IsEffectivelyVisible, $"Frame input must be visible at {scale:P0}.");
                    Assert.True(cache.IsEffectivelyVisible, $"Cache input must remain reachable at {scale:P0}.");
                    foreach (var action in new[] { "Run frame", "Cancel", "Save case", "Save As…", "Undo", "Redo" })
                        Assert.True(ButtonNamed(window, action).IsEffectivelyVisible, $"{action} must be visible at {scale:P0}.");

                    var run = ButtonNamed(window, "Run frame");
                    var runTransform = run.TransformToVisual(window)
                        ?? throw new InvalidOperationException("Run frame is detached from its workbench window.");
                    var runRect = new Rect(runTransform.Transform(new Point(0, 0)),
                        runTransform.Transform(new Point(run.Bounds.Width, run.Bounds.Height)));
                    Assert.True(runRect.Left >= 0 && runRect.Top >= 0 && runRect.Right <= window.Bounds.Width && runRect.Bottom <= window.Bounds.Height,
                        $"Run frame bounds must fit the 900x600 window at {scale:P0}: {runRect}.");

                    for (var i = 0; i < 20; i++)
                    {
                        var timer = Stopwatch.StartNew();
                        frame.Text = (i & 1) == 0 ? "invalid" : "-1";
                        Click(window, run);
                        timer.Stop();
                        runFeedbackMs.Add(timer.Elapsed.TotalMilliseconds);
                        Assert.Contains("frame number", status.Text, StringComparison.OrdinalIgnoreCase);
                    }
                    _output.WriteLine($"S1/S2/S3 layout {900}x{600} at {scale:P0}: preset/frame/cache and Save/Undo/Redo/Run/Cancel visible; Run bounds={runRect}.");
                }

                var sorted = runFeedbackMs.OrderBy(x => x).ToArray();
                var p50 = sorted[(int)Math.Ceiling(0.50 * sorted.Length) - 1];
                var p95 = sorted[(int)Math.Ceiling(0.95 * sorted.Length) - 1];
                _output.WriteLine("Input-to-visible invalid Run feedback, 60 interactions across 100/150/200%: " +
                                  string.Join(", ", runFeedbackMs.Select(x => x.ToString("F3", CultureInfo.InvariantCulture))) + " ms");
                _output.WriteLine($"Run feedback P50={p50:F3} ms; P95={p95:F3} ms.");
                Assert.Equal(60, runFeedbackMs.Count);
                Assert.True(runFeedbackMs.All(double.IsFinite));
            }
            finally { window.Close(); }
        }, CancellationToken.None);
    }

    [Fact]
    [Trait("Category", "FluidCliE2E")]
    public async Task RunFrameThenCancelShowsImmediateStatusFeedback()
    {
        if (Environment.GetEnvironmentVariable("PRIMAL_SKIP_FLUID_UI_E2E") == "1")
        {
            _output.WriteLine("SKIP: PRIMAL_SKIP_FLUID_UI_E2E=1.");
            return;
        }
        var root = RuntimeLauncher.ResolveRepoRoot();
        var executable = FindPrimalEngine(root);
        if (root == null || executable == null)
        {
            _output.WriteLine("SKIP: no local primal-engine binary; native process cancellation requires the independent Python E2E or a local CLI build.");
            return;
        }

        using var session = HeadlessUnitTestSession.StartNew(typeof(DockHeadlessTestApp));
        await session.Dispatch(() =>
        {
            var window = ShowWorkbench();
            try
            {
                window.Width = 900;
                window.Height = 600;
                window.SetRenderScaling(1.0);
                Dispatcher.UIThread.RunJobs();
                window.UpdateLayout();

                var preset = RowControl<ComboBox>(window, "Preset");
                var frame = RowControl<TextBox>(window, "Frame");
                var cache = Descendants<TextBox>(window).Single(t => t.PlaceholderText == "Optional .pcache or .pgrid path");
                var status = Descendants<TextBlock>(window).Single(t => t.Text == "Choose a preset or cache, then run a frame.");
                preset.SelectedItem = "smoke";
                cache.Text = "";
                Dispatcher.UIThread.RunJobs();

                var runLatencies = new List<double>(20);
                var cancelLatencies = new List<double>(20);
                for (var i = 0; i < 20; ++i)
                {
                    frame.Text = "1200";
                    var runWatch = Stopwatch.StartNew();
                    Click(window, ButtonNamed(window, "Run frame"));
                    runWatch.Stop();
                    var runMs = runWatch.Elapsed.TotalMilliseconds;
                    var runFeedbackVisible = status.Text.StartsWith("Running frame", StringComparison.Ordinal);
                    Assert.True(runFeedbackVisible, $"Run feedback was not visible on attempt {i}: {status.Text}");
                    runLatencies.Add(runMs);

                    var cancelWatch = Stopwatch.StartNew();
                    Click(window, ButtonNamed(window, "Cancel"));
                    cancelWatch.Stop();
                    var cancelMs = cancelWatch.Elapsed.TotalMilliseconds;
                    Assert.True(status.Text is "Cancellation requested." or "Fluid task cancelled.",
                        $"Cancel should become visible immediately on attempt {i}, actual status: {status.Text}");
                    cancelLatencies.Add(cancelMs);

                    // Pump until the async process waiter has observed cancellation,
                    // so no child process is left behind before the next iteration.
                    var wait = Stopwatch.StartNew();
                    while (wait.Elapsed < TimeSpan.FromSeconds(5) && status.Text != "Fluid task cancelled.")
                    {
                        Dispatcher.UIThread.RunJobs();
                        Thread.Sleep(20);
                    }
                    Assert.Equal("Fluid task cancelled.", status.Text);
                }

                var runSorted = runLatencies.OrderBy(x => x).ToArray();
                var cancelSorted = cancelLatencies.OrderBy(x => x).ToArray();
                var runP95 = runSorted[(int)Math.Ceiling(0.95 * runSorted.Length) - 1];
                var cancelP95 = cancelSorted[(int)Math.Ceiling(0.95 * cancelSorted.Length) - 1];
                _output.WriteLine("Input-to-visible Run feedback, 20 real starts (ms): " +
                                  string.Join(", ", runLatencies.Select(x => x.ToString("F3", CultureInfo.InvariantCulture))));
                _output.WriteLine("Input-to-visible Cancel feedback, 20 real cancellations (ms): " +
                                  string.Join(", ", cancelLatencies.Select(x => x.ToString("F3", CultureInfo.InvariantCulture))));
                _output.WriteLine($"Run P95={runP95:F3} ms; Cancel P95={cancelP95:F3} ms.");
                Assert.Equal(20, runLatencies.Count);
                Assert.Equal(20, cancelLatencies.Count);
                Assert.True(runLatencies.All(x => x < 500));
                Assert.True(cancelLatencies.All(x => x < 500));
            }
            finally { window.Close(); }
        }, CancellationToken.None);
    }

    private static string? FindPrimalEngine(string? root)
    {
        if (root == null) return null;
        var name = OperatingSystem.IsWindows() ? "primal-engine.exe" : "primal-engine";
        foreach (var folder in new[]
                 {
                     "Darwin/Debug", "Darwin/DebugEditor", "Darwin/DebugVulkan", "Darwin/Release", "Darwin/ReleaseEditor",
                     "Windows/Debug", "Windows/DebugEditor", "Windows/Release", "Linux/Debug", "Linux/DebugEditor", "Linux/Release",
                 })
        {
            var candidate = Path.Combine(root, folder, name);
            if (File.Exists(candidate)) return candidate;
        }
        return null;
    }

}
