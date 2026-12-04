"""Audit software GI commands submitted in a complete GFXReconstruct Vulkan capture."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile


EXTENSIONS = {
    "VK_KHR_swapchain", "VK_KHR_portability_subset", "VK_KHR_shader_float_controls",
    "VK_EXT_shader_viewport_index_layer", "VK_EXT_memory_budget", "VK_EXT_descriptor_indexing",
    "VK_GOOGLE_display_timing",
}
FEATURE_STRUCTS = {
    "VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_2_FEATURES",
    "VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_DESCRIPTOR_INDEXING_FEATURES",
}
# This capture profile accepts the ordinary capabilities used by the software renderer.
# New capabilities/extensions need review against this profile before they can pass.
CAPABILITIES = {"Shader", "ImageQuery", "StorageImageExtendedFormats"}
SPIRV_EXTENSIONS = {"SPV_KHR_storage_buffer_storage_class"}
TARGETS = {
    "deferred": ("Forward/DeferredLighting_world.frag.spv", "Forward/DeferredLighting_world_atlas.frag.spv"),
    "surface": ("Lumen/SurfaceCacheLightEval_world.comp.spv", "Lumen/SurfaceCacheLightEval_world_atlas.comp.spv"),
    "bounce": ("Lumen/WorldBounceReference.comp.spv",),
    "probes": ("Lumen/DDGITraceSDF.comp.spv",),
}
# World-light SSBO, TLAS, BLAS, triangles and instances in set zero.
BINDINGS = {"deferred": range(20, 25), "surface": range(17, 22), "bounce": range(9, 14)}
FORBIDDEN_COMMAND = re.compile(r"TraceRays|RayTracing|AccelerationStructure|Micromap|CreateShadersEXT|"
                               r"CmdBindShadersEXT|ExecuteGeneratedCommands|CmdExecuteCommands|CmdBindPipelineShaderGroup")
COMPUTE = "VK_PIPELINE_BIND_POINT_COMPUTE"
GRAPHICS = "VK_PIPELINE_BIND_POINT_GRAPHICS"


def require(value, reason):
    if not value:
        raise ValueError(reason)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def inspect_shader(path):
    subprocess.run(["spirv-val", "--target-env", "vulkan1.2", path], check=True, capture_output=True)
    assembly = subprocess.check_output(["spirv-dis", "--no-header", path], text=True)
    caps = set(re.findall(r"^\s*OpCapability (\w+)", assembly, re.M))
    extensions = set(re.findall(r'^\s*OpExtension "([^"]+)"', assembly, re.M))
    imports = set(re.findall(r'OpExtInstImport "([^"]+)"', assembly))
    stages = set(re.findall(r"^\s*OpEntryPoint (\w+)", assembly, re.M))
    require(caps and caps <= CAPABILITIES, f"{path.name}: unapproved capabilities {caps - CAPABILITIES}")
    require(extensions <= SPIRV_EXTENSIONS and imports <= {"GLSL.std.450"}, f"{path.name}: unapproved extension/import")
    require(stages and stages <= {"Vertex", "Fragment", "GLCompute"}, f"{path.name}: unapproved execution model")
    require(not re.search(r"^\s*(?:%\S+\s*=\s*)?Op(?:TraceRay|RayQuery|TypeRay|TypeAccelerationStructure|"
                          r"ConvertUToAccelerationStructure|ExecuteCallable|ReportIntersection|IgnoreIntersection|"
                          r"TerminateRay|HitObject|ReorderThread)", assembly, re.M), f"{path.name}: RT instruction")
    return dict(capabilities=sorted(caps), extensions=sorted(extensions), imports=sorted(imports), stages=sorted(stages))


def device_features(info):
    extensions = info["ppEnabledExtensionNames"] or []
    require(len(extensions) == info["enabledExtensionCount"] and set(extensions) <= EXTENSIONS,
            f"unapproved or incomplete enabled extension list: {extensions}")
    features = info["pEnabledFeatures"] or {}
    enabled = {"core": sorted(key for key, value in features.items() if value)}
    link = info["pNext"]
    while link:
        kind = link["sType"]
        require(kind in FEATURE_STRUCTS and kind not in enabled, f"unapproved feature chain: {kind}")
        enabled[kind] = sorted(k for k, v in link.items() if k not in {"sType", "pNext"} and v)
        link = link["pNext"]
    for keys in enabled.values():
        require(not any(re.search("rayQuery|rayTracing|accelerationStructure|micromap", k, re.I) for k in keys),
                "hardware acceleration feature enabled")
    return {"extensions": extensions, "features": enabled}


def audit(jsonl, modules, shader_dir, mode, minimum):
    needed = ("deferred", "surface") if mode == "lighting" else ("deferred", "surface", mode)
    expected = {}
    for target in needed:
        for name in TARGETS[target]:
            file = shader_dir / name
            if file.is_file():
                expected[sha(file)] = (target, name)
        require(any(tag == target for tag, name in expected.values()), f"missing frozen {target} shader")
    devices, physical, queues, buffers, descriptor, pipelines = {}, {}, {}, {}, {}, {}
    shaders, disassembly, command_buffers, command_pools, pending = {}, {}, {}, {}, []
    executions = {k: [] for k in needed}
    loaded_digest, cb_count, submits = {}, 0, 0
    for line in jsonl.open(encoding="utf-8"):
        record = json.loads(line)
        if record.get("meta", {}).get("name") == "SetDevicePropertiesCommand":
            props = record["meta"]["args"]
            physical[props["physical_device_id"]] = props
        if "function" not in record:
            continue
        fn = record["function"]
        args, name, idx = fn["args"], fn["name"], record["index"]
        require(not FORBIDDEN_COMMAND.search(name), f"unsupported execution path: {name} at {idx}")
        if fn.get("return", "VK_SUCCESS") != "VK_SUCCESS":
            continue
        cb = args.get("commandBuffer")
        if name == "vkCreateDevice":
            props = physical.get(args["physicalDevice"])
            require(props, "missing selected physical-device metadata")
            devices[args["pDevice"]] = dict(physical=props, **device_features(args["pCreateInfo"]))
        elif name in ("vkGetDeviceQueue", "vkGetDeviceQueue2"):
            require(args["device"] in devices, "queue from unknown device")
            queues[args["pQueue"]] = args["device"]
        elif name == "vkCreateShaderModule":
            handle = args["pShaderModule"]
            path = modules / f"sh{handle}"
            require(path.stat().st_size == args["pCreateInfo"]["codeSize"], f"shader size mismatch: {handle}")
            digest = sha(path)
            if digest not in disassembly:
                disassembly[digest] = inspect_shader(path)
            shaders[handle] = loaded_digest[handle] = digest
        elif name == "vkDestroyShaderModule":
            shaders.pop(args["shaderModule"], None)
        elif name in ("vkCreateGraphicsPipelines", "vkCreateComputePipelines"):
            require(len(args["pPipelines"]) == len(args["pCreateInfos"]), "incomplete pipeline trace")
            for handle, info in zip(args["pPipelines"], args["pCreateInfos"]):
                stages = info["pStages"] if "pStages" in info else [info["stage"]]
                digest_list = [shaders[s["module"]] for s in stages]
                pipelines[handle] = (info["layout"], [h for h in digest_list if h in expected])
        elif name == "vkDestroyPipeline":
            pipelines.pop(args["pipeline"], None)
        elif name == "vkCreateBuffer":
            buffers[args["pBuffer"]] = args["pCreateInfo"]["size"]
        elif name == "vkDestroyBuffer":
            buffers.pop(args["buffer"], None)
        elif name == "vkUpdateDescriptorSets":
            require(not args["descriptorCopyCount"], "descriptor-copy replay unsupported")
            for write in args["pDescriptorWrites"] or []:
                key = write["dstSet"], write["dstBinding"]
                if write["dstArrayElement"] == 0:
                    descriptor[key] = (write["pBufferInfo"][0] if write["descriptorType"] ==
                                       "VK_DESCRIPTOR_TYPE_STORAGE_BUFFER" else None)
        elif name == "vkAllocateCommandBuffers":
            info = args["pAllocateInfo"]
            require(info["level"] == "VK_COMMAND_BUFFER_LEVEL_PRIMARY", "secondary command buffers unsupported")
            for handle in args["pCommandBuffers"]:
                command_pools[handle] = info["commandPool"]
        elif name in ("vkFreeCommandBuffers", "vkDestroyCommandPool", "vkResetCommandPool"):
            handles = args.get("pCommandBuffers")
            if handles is None:
                handles = [h for h, pool in command_pools.items() if pool == args["commandPool"]]
            for handle in handles:
                command_buffers.pop(handle, None)
                if name != "vkResetCommandPool":
                    command_pools.pop(handle, None)
        elif name == "vkBeginCommandBuffer":
            require(cb in command_pools, "recording an unallocated command buffer")
            cb_count += 1
            command_buffers[cb] = {"recording": True, "bound": {}, "sets": {}, "work": []}
        elif name == "vkEndCommandBuffer":
            command_buffers[cb]["recording"] = False
        elif name == "vkResetCommandBuffer":
            command_buffers.pop(cb, None)
        elif name == "vkCmdBindPipeline":
            command_buffers[cb]["bound"][args["pipelineBindPoint"]] = args["pipeline"]
        elif name == "vkCmdBindDescriptorSets" and args["firstSet"] == 0:
            command_buffers[cb]["sets"][args["pipelineBindPoint"]] = (args["layout"], args["pDescriptorSets"][0])
        elif name.startswith(("vkCmdDraw", "vkCmdDispatch")):
            state = command_buffers[cb]
            point = GRAPHICS if name.startswith("vkCmdDraw") else COMPUTE
            pipe = state["bound"][point]
            layout, candidates = pipelines[pipe]
            for digest in candidates:
                tag, file = expected[digest]
                require(state["recording"] and state["sets"][point][0] == layout, "unrecorded work or mismatched set layout")
                if point == COMPUTE:
                    require(name == "vkCmdDispatch", "target uses indirect dispatch dimensions")
                    size = [args["groupCount"+axis] for axis in "XYZ"]
                else:
                    require(name == "vkCmdDraw", "target uses indirect draw dimensions")
                    size = [args["vertexCount"], args["instanceCount"]]
                if not all(size):
                    continue  # An empty optional far-probe dispatch provides no execution evidence.
                state["work"].append((tag, dict(command=name, command_index=idx, command_buffer=cb, pipeline=pipe,
                    dimensions=size, descriptor_set=state["sets"][point][1], loaded_sha256=digest, shader=file)))
        elif name in ("vkQueueSubmit", "vkQueueSubmit2", "vkQueueSubmit2KHR"):
            queue = args["queue"]
            require(queue in queues, "submission to unknown queue")
            for batch in args["pSubmits"] or []:
                ids = batch.get("pCommandBuffers") or [item["commandBuffer"] for item in batch.get("pCommandBufferInfos") or []]
                for handle in ids:
                    state = command_buffers[handle]
                    require(not state["recording"], "submitted incomplete command buffer")
                    for tag, event in state["work"]:
                        bound = []
                        for binding in BINDINGS.get(tag, []):
                            info = descriptor[event["descriptor_set"], binding]
                            require(info and info["buffer"] in buffers, f"{tag}: missing live SSBO at binding {binding}")
                            size = buffers[info["buffer"]] - info["offset"]
                            require(size > 0 and info["range"] > 0, f"{tag}: empty SSBO")
                            bound.append(dict(binding=binding, buffer=info["buffer"], offset=info["offset"],
                                              bytes=min(size,info["range"])))
                        pending.append((queue, args["fence"], tag, dict(event, submit_index=idx, queue=queue, ssbos=bound)))
            submits += 1
        elif name in ("vkQueueWaitIdle", "vkDeviceWaitIdle", "vkWaitForFences"):
            remaining = []
            for queue, fence, tag, event in pending:
                done = ((name == "vkQueueWaitIdle" and args["queue"] == queue) or
                        (name == "vkDeviceWaitIdle" and args["device"] == queues[queue]) or
                        (name == "vkWaitForFences" and fence and fence in args["pFences"] and
                         (args["waitAll"] or len(args["pFences"]) == 1)))
                if done:
                    executions[tag].append(dict(event, completion=name, completion_index=idx))
                else:
                    remaining.append((queue, fence, tag, event))
            pending = remaining
    require(len(devices) == 1 and submits > 0 and loaded_digest, "capture lacks a complete single-device execution")
    common = None
    for tag, events in executions.items():
        submitted = {e["submit_index"] for e in events}
        require(len(submitted) >= minimum,
                f"{tag}: fewer than {minimum} successful, completed submissions")
        common = submitted if common is None else common & submitted
    require(len(common) >= minimum, "required consumers did not execute in the same submissions")
    for index in common:
        resources = {
            tuple((slot["buffer"], slot["offset"], slot["bytes"]) for slot in e["ssbos"])
            for events in executions.values() for e in events if e["submit_index"] == index and e["ssbos"]
        }
        require(len(resources) == 1, f"world-light and BVH bindings differ in submission {index}")
    return dict(device=next(iter(devices.values())), module_count=len(loaded_digest), modules=loaded_digest,
                unique_module_capabilities=disassembly, begun_command_buffers=cb_count, queue_submissions=submits,
                completed_targets=executions, shared_submissions=sorted(common), required_distinct_submissions=minimum)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path)
    parser.add_argument("--shader-dir", type=Path, required=True, help="trusted frozen shader tree containing Forward/ and Lumen/")
    parser.add_argument("--mode", choices=("lighting", "probes", "bounce"), required=True,
                        help="always require world deferred and card lighting; optionally require nonempty probe or bounce dispatch")
    parser.add_argument("--min-submissions", type=int, default=2)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if args.min_submissions < 1: parser.error("minimum submissions must be positive")
    trace = args.trace.resolve()
    report = {"trace": str(trace), "mode": args.mode, "shader_dir": str(args.shader_dir.resolve()), "passed": False}
    try:
        report["trace_sha256"] = sha(trace)
        with tempfile.TemporaryDirectory(prefix="dynamic-gi-software-audit-") as tmp:
            directory = Path(tmp)
            jsonl, modules = directory / "calls.jsonl", directory / "modules"
            subprocess.run(["gfxrecon-convert", "--format", "jsonl", "--output", jsonl, trace], check=True)
            subprocess.run(["gfxrecon-extract", "--dir", modules, trace], check=True)
            report.update(jsonl_sha256=sha(jsonl), temporary_directory=str(directory))
            report.update(audit(jsonl, modules, args.shader_dir, args.mode, args.min_submissions))
            report["passed"] = True
    except (ValueError, KeyError, IndexError, TypeError, OSError, subprocess.CalledProcessError) as error:
        report["error"] = str(error)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"{'PASS' if report['passed'] else 'FAIL'} {args.output}: {report.get('error','complete')}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
