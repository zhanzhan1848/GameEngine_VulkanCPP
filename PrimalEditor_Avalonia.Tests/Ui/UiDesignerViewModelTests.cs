using System.IO;
using PrimalEditor_Avalonia.Content;
using PrimalEditor_Avalonia.Editors.Ui;
using PrimalEditor_Avalonia.Native;
using PrimalEditor_Avalonia.Ui;
using Xunit;

namespace PrimalEditor_Avalonia.Tests.UiNs;

public sealed class UiDesignerViewModelTests
{
    private static string? FindFixture(string relative)
    {
        var dir = new DirectoryInfo(Directory.GetCurrentDirectory());
        for (var i = 0; i < 10 && dir != null; ++i, dir = dir.Parent)
        {
            var cand = Path.Combine(dir.FullName, relative);
            if (File.Exists(cand)) return cand;
        }
        return null;
    }

    [Fact]
    public void ContentHelper_DetectsPuiJson()
    {
        Assert.Equal(AssetType.UiDocument, ContentHelper.GetAssetType("/x/hud_s2_game.pui.json"));
    }

    [Fact]
    public void LoadFixture_EditProperty_Undo_SaveRoundTrip()
    {
        var path = FindFixture(Path.Combine("Testing", "RuntimeUI", "fixtures", "hud_s2_game.pui.json"));
        Assert.NotNull(path);
        var tmp = Path.Combine(Path.GetTempPath(), "primal_ui_designer_test.pui.json");
        File.Copy(path!, tmp, overwrite: true);
        try
        {
            var vm = new UiDesignerViewModel();
            vm.SetAsset(new AssetInfo
            {
                FullPath = tmp,
                Type = AssetType.UiDocument,
            });
            Assert.True(vm.TreeRoots.Count >= 1);
            // 选中带 text 的按钮
            UiTreeNodeVm? btn = null;
            void Walk(UiTreeNodeVm n)
            {
                if (n.Type == "Button" && btn == null) btn = n;
                foreach (var c in n.Children) Walk(c);
            }
            Walk(vm.TreeRoots[0]);
            Assert.NotNull(btn);
            vm.SelectedNode = btn;
            vm.SelectedPropKey = "text";
            var old = btn!.Node.Properties.TryGetValue("text", out var t) ? t : "";
            vm.SelectedPropValue = "测试攻击";
            vm.ApplySelectedProperty();
            Assert.Equal("测试攻击", btn.Node.Properties["text"]);
            Assert.True(vm.IsDirty);
            vm.UndoRedo.Undo();
            Assert.Equal(old, btn.Node.Properties["text"]);
            vm.UndoRedo.Redo();
            Assert.Equal("测试攻击", btn.Node.Properties["text"]);
            vm.Save();
            Assert.False(vm.IsDirty);
            var (reloaded, err) = UiDocument.Load(File.ReadAllText(tmp));
            Assert.Null(err);
            Assert.NotNull(reloaded);
            bool found = false;
            void WalkDoc(UiNode n)
            {
                if (n.Id == btn.Id && n.Properties.TryGetValue("text", out var v) && v == "测试攻击")
                    found = true;
                foreach (var c in n.Children) WalkDoc(c);
            }
            WalkDoc(reloaded!.Root);
            Assert.True(found);
        }
        finally
        {
            try { File.Delete(tmp); } catch { /* ignore */ }
        }
    }

    [Fact]
    public void ThemeOptions_DiscoverFixtures()
    {
        var path = FindFixture(Path.Combine("Testing", "RuntimeUI", "fixtures", "hud_s2_game.pui.json"));
        Assert.NotNull(path);
        var vm = new UiDesignerViewModel();
        vm.SetAsset(new AssetInfo
        {
            FullPath = path!,
            Type = AssetType.UiDocument,
        });
        Assert.Contains(vm.ThemeOptions, t => t.Contains("game_dark_hud") || t == "(none)");
        Assert.True(vm.ThemeOptions.Count >= 1);
    }
}
