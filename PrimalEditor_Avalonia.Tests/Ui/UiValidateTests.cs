using System.Collections.Generic;
using System.Linq;
using PrimalEditor_Avalonia.Ui;
using Xunit;

namespace PrimalEditor_Avalonia.Tests.Ui;

public sealed class UiValidateTests
{
    [Fact]
    public void Structure_DuplicateId_ReportsStructure()
    {
        var doc = new UiDocument
        {
            Root = new UiNode
            {
                Id = "root",
                Type = "Panel",
                Children =
                {
                    new UiNode { Id = "a", Type = "Text" },
                    new UiNode { Id = "a", Type = "Button" },
                },
            },
        };
        var issues = UiValidate.Run(doc);
        Assert.Contains(issues, i => i.Code == "structure" && i.Message.Contains("重复"));
    }

    [Fact]
    public void MissingBinding_WithNullContext_ReportsPath()
    {
        var doc = new UiDocument
        {
            Root = new UiNode
            {
                Id = "root",
                Type = "Panel",
                Children =
                {
                    new UiNode
                    {
                        Id = "hp",
                        Type = "Text",
                        Properties = { ["text"] = "?" },
                        Bindings = { new UiBinding { Path = "player.health", Property = "text" } },
                    },
                },
            },
        };
        var issues = UiValidate.Run(doc);
        Assert.Contains(issues, i => i.Code == "missing_binding" && i.NodeId == "hp"
            && i.Message.Contains("player.health"));
    }

    [Fact]
    public void Overlap_And_OutOfBounds_FromInjectedRects()
    {
        var doc = new UiDocument
        {
            Root = new UiNode
            {
                Id = "root",
                Type = "Panel",
                Children =
                {
                    new UiNode { Id = "a", Type = "Text", Properties = { ["text"] = "hi" } },
                    new UiNode { Id = "b", Type = "Text", Properties = { ["text"] = "there" } },
                    new UiNode { Id = "c", Type = "Text", Properties = { ["text"] = "outside" } },
                },
            },
        };
        var rects = new Dictionary<string, (float, float, float, float)>
        {
            ["root"] = (0, 0, 100, 100),
            ["a"] = (10, 10, 50, 20),
            ["b"] = (40, 15, 50, 20), // overlaps a
            ["c"] = (200, 10, 40, 20), // outside 100x100
        };
        var issues = UiValidate.Run(doc, new UiValidate.Options
        {
            WidthPx = 100,
            HeightPx = 100,
            GetRect = id => rects.TryGetValue(id, out var r) ? r : null,
        });
        Assert.Contains(issues, i => i.Code == "overlap" && i.NodeId == "a" && i.OtherNodeId == "b");
        Assert.Contains(issues, i => i.Code == "out_of_bounds" && i.NodeId == "c");
    }

    [Fact]
    public void TruncateHeuristic_LongTextInNarrowRect()
    {
        var doc = new UiDocument
        {
            Root = new UiNode
            {
                Id = "root",
                Type = "Panel",
                Children =
                {
                    new UiNode
                    {
                        Id = "label",
                        Type = "Text",
                        Properties = { ["text"] = "一二三四五六七八九十" },
                    },
                },
            },
        };
        var issues = UiValidate.Run(doc, new UiValidate.Options
        {
            WidthPx = 200,
            HeightPx = 100,
            ApproxCharWidthPx = 8f,
            GetRect = id => id == "label" ? (0f, 0f, 20f, 16f) : (0f, 0f, 200f, 100f),
        });
        Assert.Contains(issues, i => i.Code == "truncate" && i.NodeId == "label");
    }

    [Fact]
    public void SafeArea_UsesDistinctCode()
    {
        var doc = new UiDocument
        {
            Root = new UiNode
            {
                Id = "root",
                Type = "Panel",
                Children = { new UiNode { Id = "edge", Type = "Text", Properties = { ["text"] = "x" } } },
            },
        };
        var issues = UiValidate.Run(doc, new UiValidate.Options
        {
            WidthPx = 100,
            HeightPx = 100,
            SafeLeft = 10,
            SafeTop = 10,
            SafeRight = 10,
            SafeBottom = 10,
            GetRect = id => id == "edge" ? (0f, 0f, 20f, 20f) : (0f, 0f, 100f, 100f),
        });
        Assert.Contains(issues, i => i.Code == "safe_area" && i.NodeId == "edge");
        Assert.DoesNotContain(issues, i => i.Code == "out_of_bounds");
    }
}
