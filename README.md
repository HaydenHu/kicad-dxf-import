# KiCad DXF/DWG Import Plugin

将 DXF 文件（AutoCAD R12-R2018+）和 DWG 文件导入 KiCad PCB 编辑器。支持 LINE、CIRCLE、ARC、LWPOLYLINE、POLYLINE、TEXT、MTEXT、ELLIPSE、SPLINE、DIMENSION、LEADER 等实体。

基于 **KiCad IPC API**（`kipy`，KiCad 11 自带），通过 NNG socket 连接运行中的 KiCad 实例。

> 上游仓库：https://github.com/HaydenHu/kicad-dxf-import （本目录为 KiCad 11 适配版，并新增 DWG 支持）
>
> 当前版本：**v2.2.0**（跨平台 ezdwg DWG 转换，不再捆绑 Windows 专用二进制）

---

## 功能特性

- **纯 Python DXF 解析器** — 无需第三方 CAD 库
- **跨平台 DWG 支持** — 通过 `ezdwg[dxf]` 在 Python 层转换为 DXF（Win/Linux/macOS 开箱可用），可选 ODA / LibreDWG 兜底
- **丰富的实体支持**（见下方表格）
- **原生 KiCad 标注** — DXF DIMENSION/LEADER 转换为 KiCad `PCB_DIM` 对象
- **中文/CJK 支持** — 自动检测 DXF 编码（`$DWGCODEPAGE`），支持 GBK/BIG5/SHIFT-JIS 等
- **弧形折线插值** — 含凸度（bulge）的 LWPOLYLINE/POLYLINE 转换为圆弧段
- **B 样条逼近** — 基于 de Boor 算法
- **智能坐标转换** — DXF Y 向上 → KiCad Y 向下，自动翻转
- **wx 设置对话框** — 图层、比例、线宽、标注选项可视化配置

### 支持的 DXF 实体

| 实体类型 | KiCad 对象 | 说明 |
|----------|-----------|------|
| `LINE` | `BoardSegment` | 直线段 |
| `CIRCLE` | `BoardCircle` | 圆 |
| `ARC` | `BoardArc` | 圆弧 |
| `LWPOLYLINE` | `BoardSegment` (多个) | 轻量多段线，含凸度弧 |
| `POLYLINE` | `BoardSegment` (多个) | 2D 多段线 |
| `TEXT` | `BoardText` | 单行文字 |
| `MTEXT` | `BoardText` | 多行文字（自动行距） |
| `ELLIPSE` | `BoardArc` / `BoardSegment` | 椭圆 / 椭圆弧 |
| `SPLINE` | `BoardSegment` (多个) | B 样条曲线 |
| `DIMENSION` | `AlignedDimension` / `OrthogonalDimension` / `RadialDimension` | 对齐/正交/直径标注 |
| `LEADER` | `LeaderDimension` | 引线标注 |

---

## DWG 支持

DWG 是二进制专有格式，不直接解析：选中 `.dwg` 文件后先转换为临时 `.dxf`（R2010），再走与 DXF 完全相同的解析/配置/导入流程。转换器按以下优先级自动尝试，若某个失败会自动回退到下一个：

1. **`ezdwg[dxf]`**（默认，跨平台）— Rust 内核 + Python API（MIT），由 `requirements.txt` 自动安装，wheel 覆盖 **Windows x64 / Linux x86_64 + aarch64 / macOS x86_64 + arm64**，支持 R13–R2018（R11/R12 重建读取），无需系统级 CAD 软件或捆绑二进制。
2. **ODA File Converter**（可选兜底，复杂图纸质量最好）— ODA 提供的免费转换器
   https://www.opendesign.com/guestfiles/oda_file_converter
   查找顺序：环境变量 `DWG_ODA_CONVERTER`（exe 或目录）→ `PATH` → 常见安装目录（Windows / Linux / macOS）。
3. **LibreDWG `dwg2dxf`**（可选兜底）— `PATH` 上的 `dwg2dxf`，或用户自行放入插件目录的 `libredwg/` 子目录；输出 R2000 DXF（`--as r2000`）。本插件自 v2.2.0 起**不再捆绑** 50 MB 的 Windows 专用 `libredwg-0.dll` / `dwg2dxf.exe`。

> 说明：目前没有成熟稳定的「纯 Python」DWG 解析器，`ezdwg` 是 Rust 内核 + Python 接口，这是跨平台安装最省事的方案。若遇到 `ezdwg` 暂不支持的复杂 DWG（动态块、复杂标注块等），安装 ODA File Converter 后会自动作为兜底参与转换。

---

## 环境要求（KiCad 11）

- **KiCad 11.0+**（`kipy` 已由 KiCad 自带，**不要**在 requirements.txt 中声明 `kicad-python`，PyPI 0.9.3 版本存在缺陷）
- **Python 依赖**（见 `requirements.txt`）：`protobuf`、`pynng`、`zstandard`、`wxPython>=4.3.0`、`ezdwg[dxf]>=0.24.0`（跨平台 DWG 转换）

KiCad 启动 IPC 插件时自动创建虚拟环境（`%LOCALAPPDATA%/kicad/11.0/python-environments/com.github.haydenhu.dxf-import/`）并安装依赖。网络异常时手动安装一次：

```bash
"<venv>\Scripts\python.exe" -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt
```

---

## 安装

将整个插件目录复制到 KiCad 的第三方插件目录：

```
D:/Documents/KiCad/11.0/3rdparty/plugins/com_github_haydenhu_dxf-import/
```

目录结构：

```
com_github_haydenhu_dxf-import/
├── dxf_import_action.py  # KiCad 11 动作插件入口（依赖检查、热重载）
├── dxf_import.py         # 主逻辑：DxfImport 类 + main() 入口
├── dxf_reader.py         # DXF 解析器（纯 Python，无依赖）
├── dwg_convert.py        # DWG → DXF 转换（ezdwg[dxf] 优先，ODA / LibreDWG 兜底）
├── kipy_bootstrap.py     # kipy 损坏版本检测
├── icons/                # 24/48px 浅色/深色图标
├── plugin.json           # KiCad 插件描述符
├── requirements.txt      # Python 依赖
└── README.md             # 本文档
```

---

## 使用方法

### 从 KiCad GUI 启动

1. KiCad 中打开一个 PCB 文件（Pcbnew）
2. 菜单 **Tools → External Plugins → Import DXF/DWG**（或工具栏按钮）
3. 在弹出的文件对话框中选择 DXF 或 DWG 文件
4. 配置导入参数：

| 参数 | 说明 |
|------|------|
| 单位 | 1 DXF 单位 = 1mm / 1inch / 1mil / 1cm / 1µm |
| 比例因子 | 自定义缩放（DXF 单位 → mm） |
| 目标层 | 图形元素放置的层 |
| 文本层 | 文字元素放置的层 |
| 线宽 | 图形线段线宽（mm） |
| 原生标注 | 勾选则 DIMENSION/LEADER 转为 KiCad 原生标注对象 |

5. 点击 **Import** 完成导入

### 命令行独立运行

```bash
# DXF
python dxf_import.py 电路板边框.dxf

# DWG（自动转换为临时 DXF 后导入）
python dxf_import.py 结构图.dwg --layer Edge.Cuts --no-dialog
```

### 完整命令行参数

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `dxf_file` | — | DXF 或 DWG 文件路径（省略则弹出文件选择对话框） |
| `--layer` | `Edge.Cuts` | 图形目标层 |
| `--text-layer` | `Eco1.User` | 文字目标层 |
| `--dim-layer` | `Cmts.User` | 标注目标层 |
| `--scale` | `1.0` | DXF 单位 → mm 缩放系数 |
| `--line-width` | `0.1` | 线宽（mm） |
| `--no-native-dims` | — | 关闭原生标注转换（DIMENSION/LEADER 转为普通线段） |
| `--no-dialog` | — | 跳过设置对话框，使用命令行参数 |
| `--socket` | `KICAD_API_SOCKET` 环境变量 | IPC API socket 路径 |
| `--token` | `KICAD_API_TOKEN` 环境变量 | IPC API 令牌 |
| `--timeout` | `5000` | IPC API 超时（ms） |

---

## 开发

### 本地运行测试

```bash
# 确保 KiCad 正在运行且打开了 PCB 文件
python dxf_import.py test.dxf --no-dialog
python dxf_import.py test.dwg --no-dialog
```

### 核心类 `DxfImport`

```python
from dxf_import import DxfImport
import kipy

kicad = kipy.KiCad()
board = kicad.get_board()
importer = DxfImport(board=board, line_width_nm=100000)
importer.import_entities(dxf_entities)
```

---

## 许可

上游插件代码：MIT / GPL-3.0（见 `dxf_import.py` 头部）。
DWG 转换依赖：`ezdwg`（MIT）与 `ezdxf`（MIT）；可选外部兜底工具 ODA File Converter（专有免费软件）、LibreDWG（GPL-3.0-or-later）均由用户自行安装，不再随插件分发。
