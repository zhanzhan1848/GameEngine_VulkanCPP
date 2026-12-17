using Avalonia.Controls;
using PrimalEditor_Avalonia.ViewModels;

namespace PrimalEditor_Avalonia.Views;

public partial class AnimReimportRepairWindow : Window
{
    public AnimReimportRepairWindow()
    {
        InitializeComponent();
        DataContext = new AnimReimportRepairViewModel();
    }
}
