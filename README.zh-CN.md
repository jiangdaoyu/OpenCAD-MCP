# OpenCAD-MCP

[English](README.md) · [建模接口](docs/api.md) · [基准与下载](bench/README.md) · [能力矩阵](docs/coverage.md)

本项目为 AI Agent 提供参数化机械建模、草图约束、装配、几何核验和制造文件导出。独立引擎使用 CadQuery 与 Open CASCADE 构造精确 B-Rep。无需安装 SolidWorks、虚拟机或 Wine。浏览器用的网格来自精确模型。

![本地 Viewer 中的九组件行星齿轮机构](docs/viewer.png)

**当前为 0.1.0a4 预览版。** [三平台 CI](https://github.com/jiangdaoyu/OpenCAD-MCP/actions/workflows/ci.yml)分别在 macOS ARM64、Windows x64 和 Linux x64 上测试独立引擎。查看某次提交的最终比较作业及[实测档案](docs/qualification.md)，可核对各平台几何差异。通过 FreeCADCmd 实测了[可编辑 FCStd 子集](docs/freecad.md)的保存、重开、改参和重算。Windows COM 适配器已完成离线测试，真实 SolidWorks 桌面和跨机联调仍需对应环境验收。未认定任何 SolidWorks 版本通过兼容性测试。

## 安装并生成第一个模型

先安装 [uv](https://docs.astral.sh/uv/)，终端进入仓库目录。脚本使用独立的 Python 3.13 环境，按锁文件和哈希安装依赖，并用边长 5 毫米的立方体验证几何内核。若需使用清华镜像，可先设置 `UV_DEFAULT_INDEX=https://pypi.tuna.tsinghua.edu.cn/simple`。在共享 Mac 上，可将 `OPENCAD_HOME` 和 `UV_CACHE_DIR` 指向工作 SSD 上本账户的专用目录。

```sh
./scripts/install.sh
.venv/bin/opencad build examples/plate.json --formats step brep viewer inspection
.venv/bin/opencad build bench/cases/L3_planetary.json --formats step brep viewer png
```

Windows 用户在 PowerShell 中运行以下命令。

```powershell
.\scripts\install.ps1
.\.venv\Scripts\opencad.exe build examples\plate.json --formats step brep viewer inspection
```

终端返回的 `directory` 是本次输出目录。打开 `inspection.csv` 可查阅六项[检验记录](docs/inspection.md)，包括目标值、实测值、偏差和公差。在 Viewer 中展开 Acceptance 面板，可定位相关组件。用浏览器打开其中的 `viewer.html` 可旋转、剖切、选择、量取和导出截图。安装板包含两个直径 10 毫米的通孔和四个半径 6 毫米的圆角。计划会检查外形尺寸、孔径、面间距和体积。保留 `plan.json` 以编辑参数，STEP 和 BREP 文件只携带几何。默认工作目录为 `~/.opencad`。

## 复现闭环机构

```sh
.venv/bin/python scripts/mcp_linkage.py --output artifacts/linkage
.venv/bin/opencad build examples/drawing_mount.json
```

第一条命令启动本地 MCP 客户端。它会诊断四连杆尺寸不符，在给定范围内调整杆长，求解五个输入角下的闭环位置，检查干涉，接收四张带标定的视图，并导出含旧版本叠加的交互模型。再次运行请更换输出目录。详见[配合与自由度](docs/mates.md)和[组件材料与质量重心](docs/materials.md)。

第二条命令导出带尺寸、公差、剖面、局部放大、孔表和上表面平面度标注的 [A3 工程图](docs/drawing.md)。图中的公差来自设计要求，实物合格性还需检测。

## 从图纸和参考图重建

```sh
.venv/bin/python scripts/mcp_reference.py --output artifacts/reference
.venv/bin/opencad build examples/bolted_mount.json
```

第一条命令通过 MCP 获取同一支座的顶视图和 DXF 剖面，先检查比例冲突，再分别按图纸公差验收[图像拟合结果](docs/photo.md)和 [DXF 解析轮廓](docs/dxf.md)。厚度需单独提供。第二条命令生成两层铝板、两套 M8 连接件的十组件装配，输出含牌号、规格和数量的采购清单。当前[公制连接件库](docs/fasteners.md)覆盖 6 个直径共 80 种长度组合，适用于名义包络与空间检查。

## 连接 MCP 客户端

脚本会打印绝对路径。macOS 与 Linux 用户可按所用客户端选择以下命令。

```sh
codex mcp add opencad -- "$PWD/.venv/bin/opencad-mcp"
claude mcp add --transport stdio opencad -- "$PWD/.venv/bin/opencad-mcp"
```

Claude Desktop 在设置中的开发者页面编辑配置。Cursor 使用可信项目内的 `.cursor/mcp.json`。将以下条目合并到已有配置，替换为实际路径后重启客户端。Windows 使用以 `.venv/Scripts/opencad-mcp.exe` 结尾的绝对路径。

```json
{"mcpServers":{"opencad":{"command":"/绝对路径/.venv/bin/opencad-mcp","args":[]}}}
```

可让 Agent 执行以下任务。

> 新建 reducer 项目，使用 planetary 参数化行星齿轮库。太阳轮和行星轮各 18 齿，3 个行星轮，端面模数 1.5 毫米。检查内齿圈轴向宽度 10±0.01 毫米，输出四视图和组件清单。分别检查输入角为 0° 与 42° 时的干涉，保存快照，导出 STEP、BREP 与本地 Viewer。列出假设和未通过的检查。

有视觉能力的客户端可结合图纸标注与校准线段估算尺寸。开放式需求理解由客户端完成。自动修复可逐个减小失败的常数圆角或倒角，也可在给定区间内求解一个参数以满足固定验收目标。所有原始检查通过后才会返回候选计划。未接入 FEM、热或流体求解器。简化机械结构、局部法向测量及离散运动采样的适用范围见[机械库](docs/mechanics.md)和[接口说明](docs/api.md)。

## 原生接入与复验

- [Windows 部署和安全桥接](docs/native.md)需要授权的专用桌面。使用 `-Native` 安装可选依赖。跨机连接只支持受控私网 HTTPS 或本机加密隧道，使用独立凭据。不要把凭据写入模型或公开配置。
- 可选本地 HTTP 使用 `opencad-mcp --http`，默认地址为 `http://127.0.0.1:8787/mcp`。先在宿主环境设置随机的 `OPENCAD_HTTP_TOKEN`，客户端通过 Bearer 头传入。每个使用者应有独立运行目录和凭据。
- [CAD-Bench](bench/README.md) 包含五个等级的 15 项案例。可用 `.venv/bin/python scripts/bench.py` 重建，检查真实拓扑、尺寸、运动关系、改参、干涉和文件回读。预览图不能替代几何验收。
- [跨平台复验](docs/qualification.md)说明如何在三种系统上分别安装并测试同一提交，打包实测记录和几何文件，再对比各项测量。SOLIDWORKS 桌面另行验收。
- [制造说明](docs/fabrication.md)涵盖孔表、机箱展开和管材下料。生产前须独立复核适用标准、材料和公差。
- [架构](ARCHITECTURE.md) · [开源调研](docs/research.md) · [接口清单](docs/signatures.md) · [贡献指南](CONTRIBUTING.md) · [安全说明](SECURITY.md) · [许可声明](THIRD_PARTY_NOTICES)

原创代码采用 [Apache-2.0](LICENSE) 许可。本项目与 SolidWorks 厂商无隶属或背书关系。
