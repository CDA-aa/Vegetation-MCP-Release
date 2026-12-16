# Vegetation MCP

本地运行的植被制作工具。通过两个 stdio 服务在授权的 SpeedTree Modeler 环境中进行文件检查、离线编辑与导出验证。Windows 视口导航属于可选实验功能。

## 组成

- **speedtree** 通过 speedtree_stdio.py 加载第三方 dcc-mcp-speedtree 的 22 个工具，处理已有生成器、标量属性和批量导出。
- **vegetation** 通过 VegetationMCP/service.py 提供 20 个扩展工具。接枝和工程检查 9 项，父级曲线编辑 2 项，单枝编辑与比较 3 项，离线选枝 3 项，Windows 视口工具 3 项。

本项目独立维护，未获 Unity 或 DCC-MCP 官方背书。第三方代码、商标和素材的权利归其各自所有者。请先确认适用的软件许可和集成授权。第三方声明见 THIRD_PARTY_NOTICES.md。

## 安装与自检

目标环境为 Windows、Python 3.13 和 SpeedTree Modeler 10.0.1。渲染需要 OpenGL 3.3。请在 PowerShell 中进入仓库根目录，用本机已授权的程序路径设置环境变量。Python 依赖按 requirements.txt 安装。如果软件源缺少 dcc-mcp-speedtree 0.1.6，可在同一虚拟环境中先从可信的上游发行包安装该版本。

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

## 数据与视口

服务参数使用本地绝对路径。文件内容、路径、生成的预览和视口画面可能经 MCP 返回客户端。仅在允许处理这些数据的客户端和工作区使用。使用前确认目标程序、工程和窗口。list_speedtree_windows 仅列窗，capture_speedtree_viewport 返回画面和帧标识，move_speedtree_camera 会激活前台并模拟输入。避免在他人使用桌面时运行相机操作。

仓库采用文件白名单。新增模块时请明确检查内容后再更新 .gitignore。不要提交模型、贴图、虚拟环境、用户配置、凭据或机器信息。
