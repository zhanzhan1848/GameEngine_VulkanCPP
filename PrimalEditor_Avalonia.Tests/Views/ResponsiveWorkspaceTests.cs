using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Controls.Primitives;
using Avalonia.Headless;
using Avalonia.Threading;
using Avalonia.VisualTree;
using PrimalEditor_Avalonia.Tests.ViewModels;
using PrimalEditor_Avalonia.ViewModels;
using PrimalEditor_Avalonia.Views;
using PrimalEditor_Avalonia.Views.Engine3D;
using Xunit;

namespace PrimalEditor_Avalonia.Tests.Views;

[Collection("ThemeHeadlessSerial")]
public sealed class ResponsiveWorkspaceTests
{
    [Fact]
    public async Task ResizingWorkspace_KeepsPanelsAndActionsReachable()
    {
        using var session = HeadlessUnitTestSession.StartNew(typeof(DockHeadlessTestApp));
        await session.Dispatch(() =>
        {
            var world = new WorldEditorView { DataContext = new WorldEditorViewModel() };
            var window = new Window { Content = world };
            var viewport = world.FindControl<EngineViewport3D>("WorldViewport")!;
            var bottom = world.FindControl<TabControl>("BottomPanelTabs")!;
            window.Show();
            try
            {
                double compactHeight = 0;
                var scenarios = new (Size Size, double Scale)[]
                {
                    (new Size(900, 510), 1),
                    (new Size(1280, 630), 1.5),
                    (new Size(1440, 790), 2),
                    (new Size(1920, 960), 1),
                    (new Size(900, 510), 1.25),
                };
                foreach (var (size, scale) in scenarios)
                {
                    window.SetRenderScaling(scale);
                    window.Width = size.Width;
                    window.Height = size.Height;
                    Dispatcher.UIThread.RunJobs();
                    window.UpdateLayout();

                    var options = world.FindControl<ToggleButton>("ToolbarOptions")!;
                    var viewMode = world.FindControl<ComboBox>("ViewModeCombo")!;
                    if (size.Width == 900)
                    {
                        Assert.True(options.IsEffectivelyVisible);
                        Assert.False(viewMode.IsEffectivelyVisible);
                        var create = world.FindControl<Button>("CreateEntityMenu")!;
                        AssertInside(create, world);
                        var palette = Assert.IsType<Flyout>(create.Flyout);
                        palette.ShowAt(create);
                        Dispatcher.UIThread.RunJobs();
                        var paletteContent = Assert.IsType<ContentControl>(palette.Content);
                        Assert.Contains(paletteContent.GetVisualDescendants().OfType<Button>(),
                            b => b.Tag is PrimalEditor_Avalonia.Entities.EntityFactoryDescriptor);
                        palette.Hide();
                        options.IsChecked = true;
                        window.UpdateLayout();
                        Assert.True(viewMode.IsEffectivelyVisible);
                        options.IsChecked = false;
                        window.UpdateLayout();
                    }
                    else if (size.Width == 1920)
                    {
                        Assert.False(options.IsEffectivelyVisible);
                        Assert.True(viewMode.IsEffectivelyVisible);
                    }
                    var hierarchy = world.FindControl<TreeView>("HierarchyTree")!;
                    Assert.True(hierarchy.Bounds.Height >= 30);
                    Assert.InRange(world.Bounds.Width, size.Width - 1, size.Width + 1);
                    Assert.InRange(world.Bounds.Height, size.Height - 1, size.Height + 1);
                    Assert.True(viewport.Bounds.Width >= size.Width * 0.45);
                    Assert.True(viewport.Bounds.Height >= 200);
                    Assert.True(viewport.TranslatePoint(new Point(0, viewport.Bounds.Height), world)!.Value.Y
                                <= bottom.TranslatePoint(default, world)!.Value.Y);
                    Assert.True(bottom.Bounds.Height >= 120);
                    if (size.Width == 900) compactHeight = bottom.Bounds.Height;
                    if (size.Width == 1920) Assert.True(bottom.Bounds.Height > compactHeight + 60);

                    var content = world.FindControl<ContentBrowserView>("ContentBrowserBottomView")!;
                    var import = content.GetVisualDescendants().OfType<Button>().Single(b => Equals(b.Content, "⬇"));
                    var clear = world.FindControl<LoggerView>("LoggerTabView")!.GetVisualDescendants()
                        .OfType<Button>().Single(b => Equals(b.Content, "Clear"));
                    AssertInside(import, content);
                    AssertInside(clear, bottom);
                    Assert.True(world.FindControl<LoggerView>("LoggerTabView")!.FindControl<ListBox>("LogList")!.Bounds.Height > 16);
                    AssertInside(bottom, world);
                }
            }
            finally { window.Close(); }
        }, CancellationToken.None);
    }

    [Fact]
    public async Task AssetEditor_UsesExtraWidthForThePreviewAndFitsRestoredWindow()
    {
        using var session = HeadlessUnitTestSession.StartNew(typeof(DockHeadlessTestApp));
        await session.Dispatch(() =>
        {
            var view = new PrimalEditor_Avalonia.Editors.MeshAssetInspector.MeshAssetInspectorView();
            var window = new Window { Content = view, Width = 4000, Height = 3000 };
            var screen = window.Screens.Primary!;
            var outside = new PixelPoint(screen.WorkingArea.Right + 100, screen.WorkingArea.Bottom + 100);
            PrimalEditor_Avalonia.Common.EditorWindowPlacement.Fit(window, outside);
            Assert.Equal(WindowStartupLocation.CenterScreen, window.WindowStartupLocation);
            Assert.InRange(window.Width, 1, screen.WorkingArea.Width);
            Assert.InRange(window.Height, 1, screen.WorkingArea.Height);
            window.Show();
            try
            {
                var columns = view.GetVisualDescendants().OfType<Grid>()
                    .Single(g => g.ColumnDefinitions.Count == 3 && g.ColumnDefinitions[0].Width.IsStar)
                    .ColumnDefinitions;
                window.Width = 900;
                Dispatcher.UIThread.RunJobs();
                window.UpdateLayout();
                var compact = columns[1].ActualWidth;
                Assert.True(compact > 300);
                window.Width = 1920;
                Dispatcher.UIThread.RunJobs();
                window.UpdateLayout();
                Assert.True(columns[1].ActualWidth > compact + 500, $"Preview width {compact} → {columns[1].ActualWidth}");
                Assert.True(columns[2].ActualWidth <= 441);
            }
            finally { window.Close(); }
        }, CancellationToken.None);
    }

    private static void AssertInside(Control control, Control container)
    {
        Assert.True(control.IsEffectivelyVisible);
        Assert.True(control.Bounds.Width > 0 && control.Bounds.Height > 0);
        var origin = control.TranslatePoint(default, container)!.Value;
        Assert.InRange(origin.X, -1, container.Bounds.Width - control.Bounds.Width + 1);
        Assert.True(origin.Y >= -1 && origin.Y + control.Bounds.Height <= container.Bounds.Height + 1,
            $"{control} at {origin} outside {container.Bounds}. " + string.Join(" / ",
                control.GetVisualAncestors().OfType<Control>().Select(c => $"{c.GetType().Name} {c.Bounds}")));
    }
}
