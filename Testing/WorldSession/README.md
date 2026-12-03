# 运行多场景项目与动态 Prefab

在编辑器工具栏选 **Project World** 后点 **Run**。Player 从编辑器当前场景开始。macOS 独立窗口的 **World** 菜单列出可切换的场景，**Save Game** 和 **Continue** 使用 `quick` 槽，**New Game** 重新进入包的入口。场景可通过编辑器添加，项目中的 `.prefab` 和它们引用的运行资源会一起导出。

## 导出和运行

在仓库根目录运行下列命令。把 `MyGame.primal` 换成项目文件，离线导出时项目的默认场景作为入口。

```sh
dotnet build Tools/PrimalBuild -c DebugEditor
cmake --build Darwin/Debug --target PrimalPlayer -j8
Darwin/PrimalBuild/DebugEditor/PrimalBuild /path/to/MyGame.primal --export-world /tmp/my-game
Darwin/Debug/PrimalPlayer --world /tmp/my-game/project.primalworld --save-dir /tmp/my-saves
```

将整个 `/tmp/my-game` 目录移交给 Player。运行依赖位于清单相对路径下。编辑器命令 `run.world.export` 将当前工程写入 `<工程>/.Primal/runtime/world`，`run.launch` 的 `world` 模式会导出并启动。单场景包可继续通过 `--scene` 打开。

要从上述窗口保存的 `quick` 槽启动独立进程，执行下列命令。`--logic-steps` 指本次运行的步数，可用于自动化回放。

```sh
Darwin/Debug/PrimalPlayer --headless --world /tmp/my-game/project.primalworld \
  --save-dir /tmp/my-saves --load-slot quick --logic-steps 5
```

同一槽再次保存时会保留上一版。在窗口中选择 **Recover Previous Quick Save**，或启动时使用 `--load-previous quick`，可显式恢复该版本。

## Lua 与恢复

| 调用 | 行为 |
|---|---|
| `world.switch(scene)` | 以场景 GUID 或唯一显示名切场。返回时各场景继续自己的活动步。 |
| `world.spawn(prefab, x, y, z)` | 以模板 GUID 或唯一名称生成实例，返回可持久化的实例 ID。三个偏移可一并省略。 |
| `world.destroy(instance)` | 销毁该实例及其子实体。 |
| `world.reference()` | 解析当前实体编写的跨场景引用。目标未驻留时返回 `nil, "scene not resident"`。 |
| `world.resolve(sceneGuid, entityId)` | 在当前驻留场景解析句柄。动态实体使用 `instance .. "/" .. templateEntityGuid`。跨步切场后需要重新解析。 |
| `world.save(slot)`、`world.load(slot)`、`world.new()` | 将保存、读档或新游戏请求排到逻辑步边界。槽名为 1 至 128 个 ASCII 字母、数字、短横线或下划线。 |
| `world.error()` | 读取最近一次已处理世界操作的错误，成功时为空字符串。查询和请求校验失败会直接返回 `nil, reason`。 |

脚本把巡逻进度等字段写入 `state.entities[entity_id]`。持久引用保存 GUID 或实例 ID，恢复后重新解析实体句柄。在 `begin_play` 注册的总线订阅也应在 `on_restore` 注册，恢复期间仅可查询世界。`save` 成功入队与磁盘写入完成是两个时点，后续读档及正常退出会等待写入。当前承诺限于支持的运行态字段。包含动态或运动学刚体、角色控制器、关节的场景会明确报告求解器状态无法保存。

## 复验

```sh
python3 Testing/WorldSession/verify.py Darwin/Debug/PrimalPlayer
python3 Testing/WorldSession/exported_project.py \
  --builder Darwin/PrimalBuild/DebugEditor/PrimalBuild --player Darwin/Debug/PrimalPlayer
```

第一项检查双场景往返、事件、两份实例、删除、跨进程续跑和损坏的槽。macOS 可为第一项添加 `--window` 验证窗口 Player。第二项从 `.primal`、两个场景和一个带子实体的 Prefab 开始，使用正式离线打包工具导出，移动包并移走源工程，然后比较连续运行与独立进程续跑的两个存档字节。传入 `--work-dir <空目录>` 可保留产物。
