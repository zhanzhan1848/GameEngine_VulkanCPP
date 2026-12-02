using System;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Headless;
using Avalonia.Input;
using Avalonia.Threading;
using Avalonia.VisualTree;
using PrimalEditor_Avalonia.Components;
using PrimalEditor_Avalonia.Tests.ViewModels;
using PrimalEditor_Avalonia.ViewModels;
using PrimalEditor_Avalonia.Views;
using Xunit;

namespace PrimalEditor_Avalonia.Tests.Views;

[Collection("ThemeHeadlessSerial")]
public sealed class InspectorHierarchyInteractionTests
{
    [Theory]
    [InlineData(0f, "singular")]
    [InlineData(2f, "shear")]
    public async Task ClickingParentRelativeCheckbox_ReflectsRejectedAndAcceptedPose(float scaleX, string reason)
    {
        using var session = HeadlessUnitTestSession.StartNew(typeof(DockHeadlessTestApp));
        await session.Dispatch(() =>
        {
            var parentTransform = new Transform { PositionX = 5, ScaleX = scaleX };
            var parent = new GameEntity("Door");
            parent.Components.Add(parentTransform);
            var handle = new GameEntity("Handle") { Parent = parent };
            handle.Components.Add(new Transform { RotationZ = MathF.PI / 4 });
            parent.Children.Add(handle);
            var editor = new WorldEditorViewModel { SelectedEntities = new[] { handle } };
            var view = new PropertiesView { DataContext = editor.Properties };
            var window = new Window { Content = view, Width = 480, Height = 800 };
            window.Show();
            try
            {
                Dispatcher.UIThread.RunJobs();
                window.UpdateLayout();
                var check = view.GetVisualDescendants().OfType<CheckBox>()
                    .Single(c => c.Content as string == "Use parent-relative transform");
                Assert.False(check.IsChecked);

                void Click()
                {
                    var point = check.TranslatePoint(new Point(check.Bounds.Width / 2, check.Bounds.Height / 2), window)!.Value;
                    window.MouseDown(point, MouseButton.Left);
                    window.MouseUp(point, MouseButton.Left);
                    Dispatcher.UIThread.RunJobs();
                    window.UpdateLayout();
                }

                Click();

                Assert.False(handle.InheritParentTransform);
                var error = view.GetVisualDescendants().OfType<TextBlock>()
                    .Single(t => t.Text?.Contains(reason, StringComparison.OrdinalIgnoreCase) == true);
                Assert.True(error.IsEffectivelyVisible);
                Assert.False(check.IsChecked);
                Assert.Empty(editor.UndoRedo.UndoStack);

                parentTransform.ScaleX = 1;
                Click();

                Assert.True(check.IsChecked);
                Assert.True(handle.InheritParentTransform);
                Assert.Equal(-5f, handle.GetTransform()!.PositionX);
                Assert.False(error.IsEffectivelyVisible);
                Assert.Single(editor.UndoRedo.UndoStack);

                editor.UndoRedo.Undo();
                Dispatcher.UIThread.RunJobs();
                Assert.False(check.IsChecked);
                Assert.False(handle.InheritParentTransform);
            }
            finally
            {
                window.Close();
            }
        }, CancellationToken.None);
    }
}
