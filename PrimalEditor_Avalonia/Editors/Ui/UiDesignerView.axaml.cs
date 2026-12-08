using Avalonia.Controls;
using Avalonia.Interactivity;
using Avalonia.Markup.Xaml;

namespace PrimalEditor_Avalonia.Editors.Ui;

public partial class UiDesignerView : UserControl
{
    public UiDesignerView()
    {
        InitializeComponent();
    }

    private void InitializeComponent() => AvaloniaXamlLoader.Load(this);

    private UiDesignerViewModel? Vm => DataContext as UiDesignerViewModel;

    private void OnRefreshClick(object? sender, RoutedEventArgs e) => Vm?.RequestPreview();

    private void OnApplyProp(object? sender, RoutedEventArgs e) => Vm?.ApplySelectedProperty();

    private void OnApplyBinding(object? sender, RoutedEventArgs e) => Vm?.ApplyBinding();

    private void OnAddText(object? sender, RoutedEventArgs e) => Vm?.AddChildNode("Text");

    private void OnAddButton(object? sender, RoutedEventArgs e) => Vm?.AddChildNode("Button");

    private void OnAddCard(object? sender, RoutedEventArgs e) => Vm?.InsertStatusCardInstance();

    private void OnPresetSizeChanged(object? sender, SelectionChangedEventArgs e)
    {
        if (sender is ComboBox { SelectedItem: string preset })
            Vm?.SelectPresetSize(preset);
    }

    private void OnScaleChanged(object? sender, SelectionChangedEventArgs e)
    {
        if (sender is ComboBox { SelectedItem: ComboBoxItem { Tag: string tag } }
            && float.TryParse(tag, out var s))
            if (Vm != null) Vm.ContentScale = s;
    }
}
