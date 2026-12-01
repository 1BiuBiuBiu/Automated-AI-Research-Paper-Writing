# 交互式 Web 前端说明（Streamlit）

本目录包含面向 **Automated AI Research Paper Writing** 的 Streamlit 交互式控制台，用于通过浏览器完成研究材料提交、全流程运行监控、阶段产物查看与最终论文下载。

## 核心功能

- **材料输入与配置**：支持在线输入或上传研究思路（`.md`/`.txt`）、实验日志（`.md`/`.txt`）及预设图表（`.png`/`.jpg`/`.jpeg`/`.pdf`），并支持在侧边栏选择模型、目标会议模板（`cvpr2025` / `iclr2025`）、是否开启自动图表生成，以及可选的邮件完成通知。
- **实时进度与多维视图**：提供 6 个可视化标签页——进度时间线与实时日志（Progress Timeline）、输入快照（Inputs）、图表画廊（Figures Gallery）、结构大纲（Outline）、引文映射表（Citation Map）以及内容/版面精修评分对比与页图预览（Refinement Progress）。
- **断点续跑与产物导出**：支持在侧边栏选择历史运行记录查看各阶段检查点及 LLM 缓存状态并恢复输入；运行完成后可一键下载最终 `final_paper.pdf` 或打包下载完整 `latex_source.zip`。

## 本地启动方式

### 方式一：Windows 一键启动（推荐）

在项目根目录直接运行以下任意脚本，脚本会自动检测 `.venv` 或 Conda 环境、校验依赖、清理占用 `8501` 端口的旧前端进程并启动应用：

- 双击根目录下的 `start_ui.bat`
- 或在 PowerShell 中执行：
  ```powershell
  .\start_ui.ps1
  ```

### 方式二：手动命令行启动

在激活对应的 Python 3.11+ 环境并安装 `requirements.txt` 后，于项目根目录运行：

```bash
python -m streamlit run frontend/app.py
```

启动后在浏览器访问终端输出的地址（通常为 `http://localhost:8501`）。

## 清理未完成的后台写作进程

前端会拉起后台子进程执行 `paper_writing_cli.py`。若前端异常退出或页面断开导致后台任务仍在运行，可按以下方式手动清理。

### 自动清理

在启动 Streamlit 的终端中按 **Ctrl+C** 终止前端服务时，系统会尝试自动结束关联的后台写作进程。

### 手动清理

#### Windows（PowerShell）

查看正在运行的写作进程：

```powershell
Get-CimInstance Win32_Process -Filter "Name LIKE 'python%'" | Where-Object { $_.CommandLine -like '*paper_writing_cli.py*' } | Select-Object ProcessId, CommandLine
```

终止对应进程（或按命令行关键字批量终止）：

```powershell
Get-CimInstance Win32_Process -Filter "Name LIKE 'python%'" | Where-Object { $_.CommandLine -like '*paper_writing_cli.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
```

#### Linux / macOS

查找进程 PID 或直接按命令行匹配终止：

```bash
pgrep -f paper_writing_cli.py
pkill -f paper_writing_cli.py
```
