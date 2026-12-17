using System;
using System.IO;
using Primal.CliFramework;
using PrimalEditor_Avalonia.Content;
using PrimalEditor_Avalonia.GameProject;
using PrimalEditor_Avalonia.ViewModels;

namespace PrimalEditor_Avalonia.Cli;

public sealed class NeuralCommands
{
    [CliCommand("neural.model.import",
        Description = "把本机 .pnn 文件导入当前项目的不可变版本。revision 为正整数，featureSchema 与 outputSchema 声明轴序和单位，source 与 license 必填。需要打开项目。文件、格式或版本冲突返回 INVALID_PARAMS。导入后需单独选择版本。",
        Example = """{"path":"/project/plane_channel.pnn","assetGuid":"00000000-0000-0000-0000-000000000001","revision":1,"featureSchema":"channel.xy.normalized.v1","outputSchema":"channel.velocity-pressure.normalized.v1","source":"plane-channel seed 37","license":"GPL-3.0-only"}""")]
    public object Import(string path, Guid assetGuid, int revision, string featureSchema,
        string outputSchema, string source, string license)
    {
        var project = RequireEditor().Project!;
        try
        {
            return NeuralModelStore.Import(project, path, assetGuid, revision, featureSchema, outputSchema, source, license);
        }
        catch (Exception error) when (error is InvalidDataException or IOException or UnauthorizedAccessException)
        {
            throw CliError.InvalidParams(error.Message);
        }
    }

    [CliCommand("neural.model.select",
        Description = "选择当前项目已导入的模型版本并登记撤销。revision 为正整数，required 决定启动时校验失败是拒绝切换还是继续原生路径。省略 assetGuid 时清空绑定。无项目返回 NOT_READY，模型缺失或摘要不符返回 INVALID_PARAMS。",
        Example = """{"assetGuid":"00000000-0000-0000-0000-000000000001","revision":1,"required":false}""")]
    public object Select(Guid? assetGuid = null, int revision = 1, bool required = false)
    {
        var editor = RequireEditor();
        try
        {
            NeuralModelSelection.Set(editor.Project!, editor.UndoRedo,
                assetGuid.HasValue ? new NeuralModelBinding(assetGuid.Value, revision, required) : null);
            return Status();
        }
        catch (Exception error) when (error is InvalidDataException or IOException or UnauthorizedAccessException
                                          or System.Text.Json.JsonException)
        {
            throw CliError.InvalidParams(error.Message);
        }
    }

    [CliCommand("neural.model.status",
        Description = "只读查询当前项目的模型绑定、轴序与单位语义、来源、许可和实际 CPU 载荷摘要。缺少模型或校验失败时返回原因。无项目返回 NOT_READY。",
        Example = "{}")]
    public object Status()
    {
        var project = RequireEditor().Project!;
        if (project.NeuralModel is not { } binding)
            return new { project = project.Guid.Value, status = "unbound" };
        try
        {
            var model = NeuralModelStore.Resolve(project, binding);
            return new { project = project.Guid.Value, status = "selected", binding, model };
        }
        catch (Exception error) when (error is InvalidDataException or IOException or UnauthorizedAccessException
                                          or System.Text.Json.JsonException)
        {
            return new { project = project.Guid.Value, status = "unavailable", binding, reason = error.Message };
        }
    }

    [CliCommand("neural.job.submit",
        Description = "在当前项目私有工作区登记外部训练作业。inputRevision 是输入快照标识。指定 parentRunId 时要求同一项目、同一输入版本及可读检查点。返回作业目录及标识供训练进程使用。无项目返回 NOT_READY，输入无效返回 INVALID_PARAMS。",
        Example = """{"inputRevision":"plane-channel-v1"}""")]
    public object Submit(string inputRevision, Guid? parentRunId = null)
    {
        var project = RequireEditor().Project!;
        try
        {
            var (job, directory) = NeuralTrainingJobs.Submit(project, inputRevision, parentRunId);
            return new { job, directory };
        }
        catch (Exception error) when (error is InvalidDataException or IOException or UnauthorizedAccessException)
        {
            throw CliError.InvalidParams(error.Message);
        }
    }

    [CliCommand("neural.job.status",
        Description = "按 runId 查询当前项目的训练作业。只读取项目私有记录。无项目返回 NOT_READY，作业缺失或属于其他项目返回 INVALID_PARAMS。",
        Example = """{"runId":"00000000-0000-0000-0000-000000000001"}""")]
    public object TrainingStatus(Guid runId) => ReadJob(runId, NeuralTrainingJobs.Read);

    [CliCommand("neural.job.cancel",
        Description = "按 runId 取消当前项目中等待训练结果的作业。保留已有检查点和诊断。重复调用返回现有状态。无项目返回 NOT_READY，作业无效返回 INVALID_PARAMS。",
        Example = """{"runId":"00000000-0000-0000-0000-000000000001"}""")]
    public object Cancel(Guid runId) => ReadJob(runId, NeuralTrainingJobs.Cancel);

    [CliCommand("neural.job.complete",
        Description = "外部训练进程按 runId 登记当前项目的 plane_channel.pnn 候选结果。已取消作业保持取消状态。无项目返回 NOT_READY，作业或载荷无效返回 INVALID_PARAMS。",
        Example = """{"runId":"00000000-0000-0000-0000-000000000001"}""")]
    public object Complete(Guid runId) => ReadJob(runId, NeuralTrainingJobs.Complete);

    private static NeuralTrainingJob ReadJob(Guid runId,
        Func<Project, Guid, NeuralTrainingJob> operation)
    {
        var project = RequireEditor().Project!;
        try
        {
            return operation(project, runId);
        }
        catch (Exception error) when (error is InvalidDataException or IOException or UnauthorizedAccessException
                                          or System.Text.Json.JsonException)
        {
            throw CliError.InvalidParams(error.Message);
        }
    }

    private static WorldEditorViewModel RequireEditor()
    {
        var editor = EditorServices.WorldEditor;
        return editor?.Project == null
            ? throw CliError.NotReady("项目未加载", "先在编辑器中打开项目")
            : editor;
    }
}
