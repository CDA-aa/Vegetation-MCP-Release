# Vegetation MCP

本地运行的植被制作工具。通过两个 stdio 服务在授权的 SpeedTree Modeler 环境中进行文件检查、离线编辑与导出验证。Windows 视口导航属于可选实验功能。

## 组成

- **speedtree** 通过 speedtree_stdio.py 加载第三方 dcc-mcp-speedtree 的 22 个工具，处理已有生成器、标量属性和批量导出。
- **vegetation** 通过 VegetationMCP/service.py 提供 34 个工具。原有接枝、曲线、单枝编辑、选枝和视口工具保留，新增 14 项原生工程编辑和验证工具。

本项目独立维护，未获 Unity 或 DCC-MCP 官方背书。第三方代码、商标和素材的权利归其各自所有者。请先确认适用的软件许可和集成授权。第三方声明见 THIRD_PARTY_NOTICES.md。

## 安装与自检

原版接枝环境为 Windows、Python 3.13 和 SpeedTree Modeler 10.0.1。原生棕榈工程在 Modeler 10.2.0 验证，依赖本机示例 Palm_Desktop.spm 和 Oak_Photogrammetry/Stitch.spm。渲染需要 OpenGL 3.3。请在 PowerShell 中进入仓库根目录，用本机已授权的程序路径设置环境变量。Python 依赖按 requirements.txt 安装。如果软件源缺少 dcc-mcp-speedtree 0.1.6，可在同一虚拟环境中先从可信的上游发行包安装该版本。

    $env:DCC_MCP_SPEEDTREE_EXECUTABLE = Read-Host 'Modeler 可执行文件的绝对路径'
    py -3.13 -m venv .venv
    $python = (Resolve-Path .\.venv\Scripts\python.exe).Path
    & $python -m pip install -r .\VegetationMCP\requirements.txt
    & $python -B -m unittest discover -s .\VegetationMCP
    & $python -B .\check_handoff.py

自检通过 stdio 验证两份工具清单和配方结构。若 Modeler 安装目录包含 Conifer 示例，还会只读检查生成器。自检生成 mcp.generated.toml 供本地使用。核对路径后按需合并相应服务段，重启客户端并重新列出工具。请勿提交生成的配置文件、日志、截图和导出物。

## 使用顺序

1. 先用 inspect_graph 和 inspect_properties 确认节点和属性。现有数值优先用 edit_graph。需要增删父级曲线内部点时，先调用 inspect_native_curve，再将 source_hash 作为 expected_hash 传给 edit_curve_points。索引从 1 开始。
2. 单枝偏移适用于已保存实例记录的原生 Branch。用 list_branch_instances 获取 ID 与哈希，edit_branch_instance 可以设置起始角、相对长度、重力和剪枝状态。修改保存到同目录的新文件。
3. 图形选枝依次调用 prepare_branch_map、export_batch、verify_export、render_branch_map 和 pick_branch。地图对应生成时的工程，源文件变化后重新生成。离线坐标与真实视口坐标不能混用。
4. 接枝先调用 inspect_trunk、recipe_schema、create_recipe 和 plan_grafts。核对锚点与贴图后用 build_tree 生成新目录。verify_tree、render_tree 和 compare_trees 依赖接枝构建目录。嵌入网格不支持原生逐枝偏移。
5. 文件编辑不会实时更新当前窗口。验证时重新打开副本，使用相同预设导出并检查几何、材质和多角度轮廓。compare_branch_edit 检查保留三角面的位置和材质，不覆盖法线、UV 或面绕序。

## 需要在 Modeler 里手调的棕榈树

这条流程使用已保存的标准接枝工程、原扫描 OBJ 和带 palm.layers 的配方。只写新文件。Modeler 中手动调整后先另存，后续编辑从该副本读取新的 source_hash。重新运行整树生成会重新分布叶片。

1. 用 `inspect_native_assets` 读取已保存 SPM 或 STT 的生成器、连接、材质、网格和哈希。node_starts 只包含文件已存的实例信息。
2. 用 `stitch_native_trunk` 处理保留默认变换的三网格接枝工程。选择匹配的直立 Z 向上、单位米的原始树干 OBJ。base_m 位于扫描段内，top_m 高于扫描段。新工程保留扫描下段，Wrap Stitch 裁切上口并生成 Extension。旧的合并树冠只从新副本中移除。
3. 用 `build_native_palm` 读取树干副本与配方。把上一步返回的 sha256 传给 expected_hash，并照传 parent_id、base_m、top_m、metres_per_unit。工程使用英尺时每单位为 0.3048 米。每一层生成一对 Branch / Frond。若已有校准过高度的标准三网格接枝工程，可省略 parent_id，使用隐藏导向枝，此模式不拆分树干。
4. 选中 Stems 改数量、长度、起始角和重力，选中 Fans 改扇叶宽度、折叠和材质。用 `edit_native_frond` 指定单个 Frond 的 ID，传入完整 width_profile 或新材质。曲线会替换全部控制点并重置切线。原生分布会保留分层和数量参数，无法由成品网格还原逐片位置、所有变形或旧的手调记录。
5. 重新打开副本，使用 speedtree 的 export_batch 验证。用 `render_native_obj` 读取 Modeler 的 OBJ 和同目录同名 PNG 贴图做多角度检查。视口截图另用 capture_speedtree_viewport。预览缩略图和缓存统计需 Modeler 实际保存后才会刷新。

| 工具 | 用途与边界 |
| --- | --- |
| `edit_native_assets` | 一次传入 1 到 128 个操作。支持 add_material、add_material_set、set_material、add_mesh、set_mesh、set_curve、set_view 和 draw_spine。材质先于网格绑定，外部纹理保持本地路径。 |
| `copy_native_subtree` | 同工程复制，或按 template_path 和 template_hash 跨工程复制。重建 ID、连接与支持的材质和网格引用。原实例偏移留在原工程，依赖外部力场或手绘骨架的分支有限制。 |
| `measure_spine_frames` | 单实例 Branch 的实验功能。需要 draw_spine 的 probe 模式、名为 Probe 加空格和父枝名称的子叶生成器，以及 Modeler 保存的至少 8 个探测实例。核对拟合误差后才能用于绘制。 |
| `build_leaf_cards` | 按透明度图生成带 UV 的平面 OBJ。默认保留整张扇叶。独立图块可用 split_islands 分开，叶根 pivot_uv 以左下为原点。 |
| `create_leaf_mesh`、`create_foliage_texture` | 生成放射状叶片 OBJ 或程序纹理 PNG。需要时通过 edit_native_assets 加入工程。 |
| `analyze_tree_views`、`compare_tree_views` | 从干净背景的单树图估算轮廓，或对齐树高后比较。街景中的遮挡需要先处理。 |
| `compare_foliage_masks` | 在同像素尺寸、同机位遮罩间比较交并比、分层宽度和下沿，不自动缩放。 |

## 三网格接枝模式与共用的扇叶配方

同一组工具支持两种配方。保留原有 `foliage` 可以生成分枝树，使用 `palm` 可以生成分层的扇叶棕榈。下例中的文件和连接点仅供说明，请换成实际资产。路径相对于配方所在目录，配方和输出目录在 MCP 调用时都使用绝对路径。

```json
{
  "trunk": "trunk.obj",
  "bark": "trunk_bc.png",
  "branch_bark": "petiole_BaseColor.jpg",
  "seed": 63,
  "palm": {
    "tile": 1024,
    "palette": {
      "green": {"color": "fan_BaseColor.jpg", "pivot": [0.55, 0.18]},
      "dry": {"color": "old_BaseColor.jpg", "pivot": [0.48, 0.15]}
    },
    "layers": [
      {"name": "upper", "leaves": ["green"], "count": 8, "heights": [0.94, 0.98],
       "stem": 0.42, "length": 1.1, "width": 1.0, "pitch": 45, "tilt": 36,
       "bend": 60, "fold": 0.3, "twist": 21, "droop": 0.15},
      {"name": "skirt", "leaves": ["dry"], "count": 16, "heights": [0.78, 0.93],
       "stem": 0.18, "length": 1.2, "width": 0.6, "pitch": -22, "tilt": -70,
       "bend": 27, "fold": 0.36, "phase": 15, "variation": 0.2}
    ]
  }
}
```

- 在 `recipe_schema` 中查看限制。棕榈模式使用 `palm.layers` 代替通用的分枝参数，不要同时传 `anchors` 或 `foliage`。每层名称唯一。改动某一层的数量不会改变其他层的随机序列。重复叶片键可增加出现频率。
- 使用带 UV 的三角化 OBJ。长宽和叶柄长度跟随模型单位，示例适合以米为单位的树干。`heights` 为树干高度比例。`plan_grafts` 沿水平截面找着生点。遇到斜切开口时仅在层内向下寻找，最多移动树高的 4%，偏移量记录在 `snap`。若找不到，请降低该层高度或检查树干截面。
- 叶片必须有同尺寸的配套 `_Opacity`、`_Mask` 或 `_Alpha`。每张图放一片向上展开的叶子。`pivot` 为叶柄连接处的 UV，左下角为原点，不能在透明处。`gain` 可设置三个颜色通道的倍率，只改变输出图集。`stem_uv` 是叶柄在 `branch_bark` 中的矩形范围，顺序为左、下、右、上。
- `pitch` 和 `tilt` 分别控制叶柄和叶片起始仰角。`bend` 为向下弯曲的角度，`twist` 为随机扭转角上限，`phase` 为绕树干的起始方位，单位均为度。`fold` 控制横向折叠，`droop` 控制外缘额外下垂，`thickness` 是叶柄半径与叶片长度之比。`variation` 调节尺寸和角度的随机幅度。
- 用 `build_tree` 写入新目录，再用 `verify_tree` 回读。图集按配方顺序打包颜色、透明度和可选的法线、光泽度。最多 16 套素材、16 层、256 片叶，仍受三角面预算约束。`render_tree` 的 `crown_only=true` 会按叶片范围取景，不能同时设置 `wood_only=true`。
- `build_tree` 的接枝工程包含树干、叶柄和扇叶三组嵌入网格。保留工程旁边的 Maps 目录。原生工程请按上节流程另行生成。

## UE5 导出与尺寸检查

在 Modeler 10.2.0 的 Windows 命令行测试中，单独传入安装目录的 Games 预设时，曾得到 Unity 贴图打包和按英尺数值写入的坐标。文件可以导入 UE，但实测高度缩小了 30.48 倍。下面的 PowerShell 从本机预设生成一份供 MCP 使用的副本，保留 `[General]`，将相同设置再写入 `[Options]`。原始预设和模型均保持不变。

    $root = Split-Path (Split-Path $env:DCC_MCP_SPEEDTREE_EXECUTABLE)
    $source = Join-Path $root 'export_presets\Games\__UnrealEngine (ST9).ini'
    $preset = Join-Path (Get-Location) 'Unreal_ST9_Modeler10_MCP.ini'
    if (Test-Path -LiteralPath $preset) { throw '请指定未使用的预设文件名' }
    $text = [IO.File]::ReadAllText($source)
    if (!$text.StartsWith('[General]') -or $text.Contains('[Options]')) { throw '请先核对当前版本的预设结构' }
    [IO.File]::WriteAllText($preset, $text + "`r`n" + $text.Replace('[General]', '[Options]'), [Text.UTF8Encoding]::new($false))

用 `speedtree.export_batch` 指定 `format="st9"`、上面生成的 `preset_path`、源工程路径列表和新输出目录。用 `verify_export` 核对文件后，保留同目录的配套贴图，在 UE 内容浏览器的独立目录只导入 .st9。核对 UnrealEngine 贴图打包、默认缩放下的厘米尺寸、材质通道和各级 LOD，保存后重开验证。静态导入通过后仍需另测风动、碰撞和实景效果。

## 数据与视口

服务参数使用本地绝对路径。文件内容、路径、生成的预览和视口画面可能经 MCP 返回客户端。仅在允许处理这些数据的客户端和工作区使用。使用前确认目标程序、工程和窗口。list_speedtree_windows 仅列窗，capture_speedtree_viewport 返回画面和帧标识，move_speedtree_camera 会激活前台并模拟输入。避免在他人使用桌面时运行相机操作。

仓库采用文件白名单。新增模块时请明确检查内容后再更新 .gitignore。不要提交模型、贴图、虚拟环境、用户配置、凭据或机器信息。
