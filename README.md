# Automated AI Research Paper Writing

面向 AI 科研论文全自动撰写的多智能体编排系统。系统可将原始研究思路（`idea_sparse.md` / `idea_dense.md`）、实验日志（`experimental_log.md`）与目标学术会议 LaTeX 模板（如 `cvpr2025`、`iclr2025`）端到端转化为结构完整、文献真实可查、图表丰富且可编译的投稿级 LaTeX 源码与 PDF 论文。

---

## 核心特性

- **多智能体协同编排**：由大纲规划、混合文献调研、图表生成、多模态章节撰写、内容评审与版面精修五大核心智能体接力协作，并支持 Stage 2 并行调度。
- **双源混合文献检索与防幻觉校核**：先通过 Kimi Search Pro 并发发现候选文献，再经 OpenAlex Works API 进行标题模糊匹配与元数据补全（作者、会议/期刊、卷页、摘要重建、引用量），并按 `research_cutoff` 严格过滤时间截止线，确保 `.bib` 与正文引用真实有效。
- **双通道图表自动生成与视觉 Critic 闭环**：`plot` 类型由 LLM 生成 Matplotlib 脚本在隔离进程中运行出图；`diagram` 类型通过火山方舟 Ark 图像模型渲染概念架构图；随后经多轮 VLM 视觉 Critic 审视修正并生成学术 Caption。
- **多模态全文撰写与双闭环精修**：结合真实生成的栅格图表图片、实验数据真值与引用库撰写完整论文草稿；再经 **内容评分门控闭环（AgentReview 9 维评分 + 劣质回滚）** 与 **VLM 版面精修闭环（对照会议格式规范检查图表溢出与排版）** 打磨成最终 PDF。
- **调用级磁盘缓存与断点续跑**：内置基于 SHA-256 与序列号槽位的 LLM/生图响应缓存（`llm_cache/`）以及各阶段产出检测，支持 `--resume true` 无缝恢复中断任务，避免重复消耗 Token。
- **交互式前端与多维自动评估**：提供基于 Streamlit 的 Web 可视化控制台，以及涵盖同伴评审模拟、引用 F1 校验、综述质量评分与双版本对比（SxS）的自动化评估套件。

---

## 整体系统架构图

```mermaid
flowchart TB
    subgraph Entry["交互入口层 (Entry Points)"]
        CLI["命令行入口\npaper_writing_cli.py"]
        UI["Streamlit Web 控制台\nfrontend/app.py\nstart_ui.bat / start_ui.ps1"]
    end

    subgraph Inputs["输入原料与模板层 (Inputs & Templates)"]
        Idea["研究思路\nidea_sparse.md / idea_dense.md"]
        ExpLog["实验日志\nexperimental_log.md"]
        UserFigs["可选预设插图\nraw_materials/figures/"]
        Template["会议 LaTeX 模板与规范\ntemplates/cvpr2025 | iclr2025\ntemplate.tex + guidelines.md"]
    end

    subgraph Orchestrator["核心多智能体编排层 (methods/paper_writer_with_plotting.py | paper_writer.py)"]
        S1["Stage 1: OutlineAgent\n融合材料生成全局结构规划\n产出 outline.json"]
        Fork{"是否启用自动绘图?\n--use_plotting"}
        S2A["Stage 2A: HybridLiteratureAgent\n混合检索 + 引文校核 + 引言与相关工作撰写\n产出 outline_v1.json / references.bib / citation_map.json / updated_template.tex"]
        S2B["Stage 2B: PlottingAgent\nFew-shot 规划 + 双通道渲染 + VLM Critic 闭环\n产出 figures/ + plotting_results.json + figures/info.json"]
        S3["Stage 3: SectionWritingAgent\n多模态融合正文、表格、图表与引用\n产出 raw_draft_paper.tex"]
        S4["Stage 4: ContentRefinementAgent\nLaTeX 编译 + 内容评分门控闭环 + VLM 版面精修闭环\n产出 final_paper.pdf"]
    end

    subgraph Infra["底层路由与基础设施层 (utils/)"]
        Router["统一模型路由\nllm_backend_utils.py"]
        Kimi["Kimi 接口与限流\nkimi_utils.py\nRPM 滑窗 + 并发信号量 + Search Pro"]
        OpenAI["OpenAI 备选接口\nopenai_utils.py"]
        Ark["火山方舟图像生成\nark_image_utils.py\ndoubao-seedream"]
        Scholar["OpenAlex 学术检索\nscholar_utils.py"]
        Cache["调用级持久化缓存\nllm_cache.py"]
        PDFUtil["LaTeX 编译与 PDF 渲染\npdf_utils.py"]
    end

    subgraph Eval["自动化评估层 (autoraters/)"]
        AgentRev["AgentReview 审稿评分\nagent_review.py"]
        CitF1["引用准确率评估\ncitation_f1.py"]
        LitQual["综述质量评分\nlit_review_quality.py"]
        SxS["双版本对比评估\nsxs_paper_quality.py\nsxs_lit_review_quality.py"]
    end

    UI -->|启动子进程| CLI
    CLI --> S1
    Inputs --> S1
    Inputs --> S2A
    Inputs --> S2B
    Inputs --> S3

    S1 --> Fork
    Fork -->|"并行分支 1"| S2A
    Fork -->|"并行分支 2 (--use_plotting true)"| S2B
    Fork -->|"--use_plotting false (仅用预设插图)"| S3
    S2A --> S3
    S2B --> S3
    S3 --> S4

    S1 --> Router
    S2A --> Router
    S2A --> Scholar
    S2B --> Router
    S3 --> Router
    S4 --> Router
    S4 --> PDFUtil
    S4 --> AgentRev

    Router --> Kimi
    Router --> OpenAI
    Router --> Ark
    Kimi --> Cache
    OpenAI --> Cache
    Ark --> Cache

    S4 -.->|"输出终稿可供独立评测"| CitF1
    S4 -.->|"输出终稿可供独立评测"| LitQual
    S4 -.->|"输出终稿可供独立评测"| SxS
```

---

## 具体分块框架图

### 分块 1：大纲规划模块（`OutlineAgent`）

位于 `methods/agents/outline_agent.py` 与 `methods/prompts/outline_agent.py`。负责综合研究思路、实验日志、模板骨架与会议规则，在 `cutoff_date` 防时间泄漏约束下输出结构化的 `outline.json`。

```mermaid
flowchart LR
    subgraph RawIn["四源输入上下文"]
        I1["idea*.md\n核心方法与理论框架"]
        I2["experimental_log.md\n实验数据与消融结果"]
        I3["template.tex\n目标会议 LaTeX 章节骨架"]
        I4["guidelines.md\n会议页数与格式规范"]
    end

    subgraph Core["OutlineAgent 处理引擎"]
        Prompt["系统指令装配\n注入 cutoff_date 截止日期约束\n禁止检索与引用未来文献"]
        LLM["call_llm_with_text_prompt\n跨文档综合规划与结构化 JSON 解析"]
    end

    subgraph OutJSON["output: outline.json 三大核心规划"]
        P1["plotting_plan\nfigure_id / title / plot_type\ndata_source / objective / aspect_ratio"]
        P2["intro_related_work_plan\nIntroduction 宏观 Hook 与检索方向\nRelated Work 方法聚类、SOTA 与局限性 Bridge"]
        P3["section_plan\n完整章节层级与段落要点\n实验表格映射与 citation_hints"]
    end

    I1 --> Prompt
    I2 --> Prompt
    I3 --> Prompt
    I4 --> Prompt
    Prompt --> LLM
    LLM --> P1
    LLM --> P2
    LLM --> P3
```

**关键设计**：
- **防泄漏与严密落地**：所有宏观论述与公式规划严格锚定 `idea.md` 与 `experimental_log.md`，禁止凭空编造未实验的泛化结论或对比基线。
- **引用意图分离**：将 Introduction 的宏观背景文献与 Related Work 的微观技术竞品文献分层规划，并为每个数据集、优化器、指标与基础架构生成 `citation_hints`。

---

### 分块 2：混合文献调研与综述模块（`HybridLiteratureAgent`）

位于 `methods/agents/literature_review_agent.py` 与 `utils/scholar_utils.py`。采用“Web 广度发现 + 学术库精准校核”的四阶段混合架构，产出零幻觉的引用库与综述章节。

```mermaid
flowchart TB
    OutlineIn["outline.json\n读取 Intro / Related Work / Section 任务"] --> CacheCheck{"检查断点缓存\ncollected_papers.json"}
    CacheCheck -->|"命中且有效"| P2
    CacheCheck -->|"未命中"| P1A

    subgraph P1["Phase 1: 发现与校核"]
        P1A["Phase 1a: 任务提取与并发检索\n提取 Intro 宏观方向 + RW 聚类与局限性 + citation_hints\nThreadPoolExecutor(max_workers=10) 调用 Kimi Search Pro"]
        P1B["Phase 1b: OpenAlex 学术库校核与补全\n按 0.15s 间隔限速调用 openalex_title_search\nfuzzy 标题匹配 + 年份/摘要加权 + cutoff_date 过滤\n从倒排索引重建摘要并去重注册至 registry"]
        P1A --> P1B
    end

    P1B --> SaveCache["持久化 collected_papers.json"] --> P2

    subgraph P2["Phase 2: 资产构建与回注"]
        Bib["生成 BibTeX 文献库\nreferences.bib"]
        CitMap["生成结构化引用映射\ncitation_map.json"]
        Inject["回注真实 Citation Key\n产出 outline_v1.json"]
    end

    subgraph P3["Phase 3 & 4: 综述撰写与落盘"]
        Synth["多上下文综合撰写\n基于 outline_v1.json + 验证文献摘要 + template.tex\n生成 Introduction 与 Related Work"]
        UpdatedTex["解析 LaTeX 并写入\nupdated_template.tex"]
    end

    P2 --> Synth --> UpdatedTex
```

**关键设计**：
- **双重过滤机制**：Kimi Search Pro 负责高召回候选发现，OpenAlex Works API 负责核验论文真实存在性、补全精确书目字段并拦截晚于 `cutoff_date` 的文献。
- **阶段级缓存**：Phase 1 完成后即保存 `collected_papers.json`，开启 `--resume true` 时可直接跳过耗时的全网检索。

---

### 分块 3：图表自动生成模块（`PlottingAgent`）

位于 `methods/agents/plotting_agent.py`、`utils/paper_banana_utils.py` 与 `utils/ark_image_utils.py`。依据 `plotting_plan` 多线程并发处理每张图表，并内置多轮 VLM 视觉 Critic 自修正闭环。

```mermaid
flowchart TB
    Plan["读取 outline.json 中的 plotting_plan"] --> ResumeChk{"resume=True?\n跳过 plotting_results.json 已完成项"}
    ResumeChk --> Pool["ThreadPoolExecutor(max_workers=5)\n逐图并发调用 process_single_figure"]

    subgraph SingleFig["单图六步流水线 (process_single_figure)"]
        S1["1. 上下文匹配与示例检索\n按 data_source 加载 .md 材料\nretrieve_few_shot_examples"]
        S2["2. 内容细粒度规划\npredict_figure_content\n输出坐标/数据点/结构布局描述"]
        S3["3. 顶会风格审美润色\nstyle_figure_content\n应用色彩、字体与排布规范"]
        Route{"4. 任务类型路由\ntask_name"}
        PlotExec["plot 分支: 统计图表\nLLM 生成 Matplotlib 代码\n子进程执行绘图输出图像"]
        DiagExec["diagram 分支: 概念架构图\n调用火山方舟 Ark (doubao-seedream)\n按 aspect_ratio 渲染图像"]
        Critic["5. VLM 视觉 Critic 迭代\ncritique_and_revise_figure\n最多 max_critic_rounds 轮"]
        CheckCrit{"suggestions ==\nNo changes needed.?"}
        Caption["6. 生成学术图注\ngenerate_figure_caption"]

        S1 --> S2 --> S3 --> Route
        Route -->|"plot"| PlotExec
        Route -->|"diagram"| DiagExec
        PlotExec --> Critic
        DiagExec --> Critic
        Critic --> CheckCrit
        CheckCrit -->|"否: 依据修改建议更新描述并重绘"| Route
        CheckCrit -->|"是 或 达到最大轮次"| Caption
    end

    Pool --> SingleFig --> SaveOut["输出图像至 figures/\n汇总 plotting_results.json 与 figures/info.json"]
```

**关键设计**：
- **双引擎差异化渲染**：数据密集型统计图（折线图、柱状图、雷达图等）走代码执行路径以保证数值精确；方法框架图与流程图走图像生成路径以提升视觉表现力。
- **容错保护**：若 `diagram` 首次生图返回空结果，自动跳过 Critic 轮次避免无效 Token 消耗；支持单图断点续跑。

---

### 分块 4：多模态章节撰写模块（`SectionWritingAgent`）

位于 `methods/agents/section_writing_agent.py` 与 `methods/prompts/section_writing_agent.py`。以多模态方式将已有图表的真实视觉图像连同文本真值一并喂入模型，完成其余主体章节的撰写。

```mermaid
flowchart LR
    subgraph Context["七类多模态上下文装配"]
        C1["outline.json / outline_v1.json\n完整章节结构与写作计划"]
        C2["updated_template.tex\n已含 Intro & Related Work 的模板"]
        C3["idea*.md\n方法原理与公式细节"]
        C4["experimental_log.md\n表格构建原始实验数据"]
        C5["citation_map.json\n仅保留摘要与 Key 的引用库"]
        C6["figures/info.json + 栅格图片\nPNG/JPG 图像直接作为视觉输入"]
        C7["guidelines.md\n格式与排版要求"]
    end

    subgraph Writer["SectionWritingAgent 执行"]
        PromptAsm["构建 Multimodal User Prompt\n锁定已有章节禁止修改\n仅补全缺失章节与图表引用"]
        VLM["call_llm_with_images\n视觉语言模型联合理解图表与数据"]
        Parse["parse_latex_results\n提取并清洗完整 LaTeX 源码"]
    end

    Out["raw_draft_paper.tex\n完整可编译论文初稿"]

    C1 --> PromptAsm
    C2 --> PromptAsm
    C3 --> PromptAsm
    C4 --> PromptAsm
    C5 --> PromptAsm
    C6 --> VLM
    C7 --> PromptAsm
    PromptAsm --> VLM --> Parse --> Out
```

**关键设计**：
- **所见即所得的图表引用**：将 `figures/` 下的栅格图像（过滤 PDF，仅传 PNG/JPG）直接输入多模态模型，使模型在撰写 Experimental Analysis 与 Method 描述时能与图像中的图例、曲线趋势和模块命名保持一致。

---

### 分块 5：内容评审与版面精修双闭环模块（`ContentRefinementAgent`）

位于 `methods/agents/content_refinement_agent.py`、`autoraters/agent_review.py` 与 `utils/pdf_utils.py`。采用“先内容后排版”的严格双闭环，保障每一次修改都经编译验证与评分门控。

```mermaid
flowchart TB
    DraftIn["raw_draft_paper.tex"] --> BaseCompile["pdflatex/bibtex 编译 V0\n生成 initial_draft.pdf 与网格截图"]
    BaseCompile --> BaseReview["AgentReview 9 维基线打分\n产出 review_v0.json 与 initial_score"]

    subgraph LoopA["闭环 A: 内容反思与评分门控 (最多 max_reflections=3 轮)"]
        RevInput["组装审稿上下文\n历史 worklog + 上轮编译错误 + 审稿意见\n+ 实验日志真值 + 引用真值 + PDF 网格图"]
        RefineLLM["call_llm_with_images\n输出修改计划 JSON + 修订版 .tex"]
        CompileA{"LaTeX 编译是否成功?"}
        FailCnt{"连续编译失败 >= 2 次?"}
        GridA["生成候选版网格截图\nAgentReview 重新打分"]
        Gate{"评分门控对比 (Score Gate)"}
        Accept["采纳新版本作为当前最优\n更新 worklog (ACCEPTED_*)"]
        Reject["拒绝修改并回滚至上一最优版本\n记录 REJECTED_* 并终止内容闭环"]

        RevInput --> RefineLLM --> CompileA
        CompileA -->|"失败: 记录 compile_err"| FailCnt
        FailCnt -->|"否"| RevInput
        FailCnt -->|"是: 提前中止内容闭环"| LoopBStart
        CompileA -->|"成功"| GridA --> Gate
        Gate -->|"Overall 提升 或 持平且 Gain >= Drop"| Accept
        Accept -->|"进入下一轮或达到上限"| LoopBStart
        Gate -->|"Overall 下降 或 Drop > Gain"| Reject --> LoopBStart
    end

    BaseReview --> RevInput

    subgraph LoopB["闭环 B: VLM 版面格式精修 (max_formatting_loops=1)"]
        LoopBStart["输入最优版本 PDF\n生成 format_refinement 网格截图"]
        VLMFmt["VLM 对照 guidelines.md 检查版面\n逐一核查 Figure/Table 溢出与页面布局"]
        HasIssue{"存在排版或溢出问题?"}
        FixFmt["LLM 仅做格式/间距/缩放修复\n严禁改动正文文本、数据与引用"]
        CompileB{"修改后能否编译通过?"}
        KeepFmt["采纳版面修订版"]
        KeepPrev["保留版面前版本"]

        LoopBStart --> VLMFmt --> HasIssue
        HasIssue -->|"无问题"| FinalOut
        HasIssue -->|"存在问题"| FixFmt --> CompileB
        CompileB -->|"成功"| KeepFmt --> FinalOut
        CompileB -->|"失败"| KeepPrev --> FinalOut
    end

    FinalOut["输出 final_refined_paper.pdf\n复制为 final_paper.pdf"]
```

**关键设计**：
- **防退化门控**：`AgentReview` 从 Originality、Quality、Clarity、Significance、Soundness、Presentation、Contribution、Overall、Confidence 九个维度打分，只有综合得分提升或平分且子维度净收益非负（`Gain >= Drop`）时才采纳改稿，杜绝越改越差。
- **职责隔离**：内容闭环不限制微调表述以回应审稿意见；版面闭环则严格锁死正文语义，只调整图片宽度、浮动体参数与间距。

---

### 分块 6：底层模型路由、限流缓存与评估/前端基础设施

涵盖 `utils/` 公共层、`frontend/app.py` 交互界面及 `autoraters/` 离线评测体系。

```mermaid
flowchart TB
    subgraph Callers["上层调用方"]
        Agents["五大写作智能体\nmethods/agents/*"]
        Raters["自动评估套件\nautoraters/*"]
        Frontend["Streamlit Web UI\nfrontend/app.py"]
    end

    subgraph Backend["统一路由与限流层 (utils/llm_backend_utils.py)"]
        Dispatch{"model_name 路由判断"}
        KimiAPI["kimi_utils.py\n文本 / 多模态 / Kimi Search Pro\n滑窗 RPM 限流 (KIMI_RPM_LIMIT)\n并发信号量 (KIMI_MAX_CONCURRENCY)"]
        OpenAIAPI["openai_utils.py\nGPT / o1 / o3 文本与多模态适配"]
        ArkAPI["ark_image_utils.py\nVolcengine Ark 图像生成\ndoubao-seedream-5-5-261028"]
        OpenAlexAPI["scholar_utils.py\nOpenAlex Works API 检索与重试"]
    end

    subgraph CacheLayer["调用级持久化缓存 (utils/llm_cache.py)"]
        Slot["allocate_cache_slot\nSHA-256(call_type + payload) + seq 槽位"]
        Disk[("llm_cache/\n*.json + index.jsonl")]
    end

    subgraph RuntimeSupport["运行时与前端支撑"]
        PDFTools["pdf_utils.py\npdflatex/bibtex 编译 + PyMuPDF 网格截图"]
        UIProc["frontend/app.py\n子进程启动 paper_writing_cli.py\n实时状态轮询 + 产物打包 + SMTP 通知"]
    end

    Agents --> Dispatch
    Raters --> Dispatch
    Frontend --> UIProc
    UIProc -->|"CLI 调用与断点续跑"| Agents

    Dispatch -->|"Kimi 系列 / Search"| KimiAPI
    Dispatch -->|"GPT / o1 / o3 系列"| OpenAIAPI
    Dispatch -->|"generate_image"| ArkAPI
    Agents --> OpenAlexAPI
    Agents --> PDFTools

    KimiAPI <--> Slot
    OpenAIAPI <--> Slot
    ArkAPI <--> Slot
    Slot <--> Disk
```

---

## 环境安装与配置

### 1. 前置环境要求

- **Python**：3.11 或以上版本
- **LaTeX 编译工具链**：系统 `PATH` 中需包含 `pdflatex` 与 `bibtex`（例如 Windows 安装 MiKTeX 或 TeX Live，Linux 安装 `texlive-full`），否则 Stage 4 内容与版面精修阶段将无法编译 PDF。

### 2. 创建虚拟环境并安装依赖

推荐使用 Conda 或 Python 标准虚拟环境 `.venv`：

```bash
# 方式 A：使用 Conda
conda create -n ai_paper_writer python=3.11 -y
conda activate ai_paper_writer
pip install -r requirements.txt

# 方式 B：使用 venv (Windows PowerShell)
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 3. 配置环境变量（`.env`）

在项目根目录创建或编辑 `.env` 文件，按需填入对应服务的 API Key：

```env
# 默认文本、多模态及联网检索模型：Kimi (kimi-k3.1-pro)
MOONSHOT_API_KEY=your_moonshot_api_key
# 可选：Kimi 全局每分钟请求上限与最大并发数（设为 0 表示不限制）
KIMI_RPM_LIMIT=90
KIMI_MAX_CONCURRENCY=12

# 默认概念图/架构图生成模型：火山方舟 Ark (doubao-seedream-5-5-261028)
ARK_API_KEY=your_volcengine_ark_api_key

# 文献检索与元数据校验：OpenAlex Works API（无需 Key 即可调用，配置后可进入礼貌池提高稳定性）
OPENALEX_API_KEY=your_optional_openalex_api_key
OPENALEX_MAILTO=your_optional_email

# 可选：当指定 GPT / o1 / o3 系列模型时使用
OPENAI_API_KEY=your_optional_openai_api_key

# 可选：在 Streamlit 前端开启完成后自动邮件提醒
SMTP_EMAIL=your_email
SMTP_PASSWORD=your_password
```

---

## 快速开始与使用指南

### 1. 准备输入目录结构

在运行流水线前，请准备好研究材料目录（`--raw_materials_dir`），标准结构如下：

```text
your_raw_materials/
├── idea_sparse.md          # 研究思路、核心方法与公式描述（默认读取文件名）
├── experimental_log.md     # 原始实验日志、对比基线结果与消融实验数据
└── figures/                # 可选：若不使用 --use_plotting true，可在此放置预设插图 (.png/.jpg/.pdf)
```

### 2. 命令行模式（CLI）

#### 运行示例（开启自动图表生成）

```bash
python paper_writing_cli.py \
  --raw_materials_dir datasets/tacl_net/raw_materials \
  --latex_template_dir templates/cvpr2025 \
  --output_dir ./paper_output_demo \
  --use_plotting true
```

#### 从中断处断点续跑

当任务意外中断时，只需保持相同的 `--output_dir` 并追加 `--resume true`，系统会自动跳过已完成阶段并命中 `llm_cache/` 中的历史调用：

```bash
python paper_writing_cli.py \
  --raw_materials_dir datasets/tacl_net/raw_materials \
  --latex_template_dir templates/cvpr2025 \
  --output_dir ./paper_output_demo \
  --use_plotting true \
  --resume true
```

#### CLI 完整参数说明

| 参数名 | 是否必填 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `--raw_materials_dir` | 是 | - | 包含研究思路、实验日志及可选插图的目录路径 |
| `--latex_template_dir` | 是 | - | 目标会议模板目录路径（如 `templates/cvpr2025`、`templates/iclr2025`） |
| `--output_dir` | 否 | `./paper_output_<时间戳>` | 结果输出根目录 |
| `--idea_filename` | 否 | `idea_sparse.md` | `raw_materials_dir` 下研究思路文件名称 |
| `--experimental_log_filename` | 否 | `experimental_log.md` | `raw_materials_dir` 下实验日志文件名称 |
| `--writer_model_name` | 否 | `kimi-k3.1-pro` | 用于大纲、文献综述与章节撰写的模型名称 |
| `--reflection_model_name` | 否 | `kimi-k3.1-pro` | 用于内容评审、改稿与版面精修的模型名称 |
| `--research_cutoff` | 否 | 当前年月 (`YYYY-MM`) | 文献检索时间截止线（如 `2024-11`），防止引入未来论文 |
| `--use_plotting` | 否 | `False` | 是否启用 `PlottingAgent` 自动生成统计图与概念架构图 |
| `--plotting_model_name` | 否 | `kimi-k3.1-pro` | 图表规划、代码生成与视觉 Critic 使用的模型名称 |
| `--image_model_name` | 否 | `doubao-seedream-5-5-261028` | `diagram` 概念图渲染使用的图像生成模型名称 |
| `--plotting_max_critic_rounds` | 否 | `3` | 单张图表视觉 Critic 闭环的最大自我修正轮数 |
| `--resume` | 否 | `False` | 是否从 `--output_dir` 已有断点与缓存继续执行 |

### 3. 交互式 Web 控制台（Streamlit）

- **Windows 一键启动**：双击 [start_ui.bat](start_ui.bat)，或在 PowerShell 中运行 `.\start_ui.ps1`（自动探测 `.venv` 或 Conda 环境并监听 8501 端口）。
- **通用手动启动**：
  ```bash
  python -m streamlit run frontend/app.py
  ```
- 前端支持在线输入/上传材料、示例一键加载、多阶段时间线日志监控、图表画廊预览、大纲与引用表检查、精修版本对比、历史中断任务恢复以及最终 PDF / LaTeX 源码打包下载。更多操作说明请参阅 [frontend/README.md](frontend/README.md)。

### 4. 自动化评估套件（`autoraters/`）

| 模块路径 | 核心功能 |
| --- | --- |
| `autoraters/agent_review.py` | 模拟多维度审稿人（Originality、Quality、Clarity、Soundness、Overall 等），为内容精修闭环提供量化打分与修改建议 |
| `autoraters/citation_f1.py` | 抽取论文引用并结合 OpenAlex 核验核心参考文献（P0/P1）的召回率、准确率与 F1 |
| `autoraters/lit_review_quality.py` | 从清晰度、技术深度、连贯性与呈现质量评估综述部分的单篇质量 |
| `autoraters/sxs_paper_quality.py` | 基于 PDF 页面图像与全文对两篇完整论文进行 Side-by-Side 对比评测 |
| `autoraters/sxs_lit_review_quality.py` | 对两篇论文的 Introduction 与 Related Work 进行 Side-by-Side 对比评测 |

---

## 项目目录结构与输出产物

### 仓库目录结构

```text
.
├── autoraters/                  # 自动审稿、引用 F1 与质量评估脚本及提示词
├── datasets/                    # 研究材料数据集与示例材料
├── frontend/                    # Streamlit 交互式 Web 前端与说明文档
├── methods/
│   ├── agents/                  # Outline / Literature / Plotting / Section / ContentRefinement 智能体
│   ├── prompts/                 # 各智能体系统提示词模板
│   ├── paper_writer.py          # 标准写作编排流水线（不含自动绘图）
│   └── paper_writer_with_plotting.py  # 完整写作编排流水线（含并行文献与自动绘图）
├── templates/                   # 会议 LaTeX 模板（cvpr2025、iclr2025，支持扩展自定义模板）
├── utils/                       # 模型路由、Kimi/OpenAI/Ark 封装、OpenAlex 检索、缓存与 PDF 工具
├── paper_writing_cli.py         # 命令行主入口
├── paper_writing_cli.sh         # Linux/macOS 后台运行示例脚本
├── start_ui.bat / start_ui.ps1  # Windows 前端一键启动脚本
└── requirements.txt             # Python 依赖清单
```

### 单次运行输出目录结构（`--output_dir`）

```text
<output_dir>/
├── raw_materials/               # 本次任务拷贝的原始研究材料快照
├── outline.json                 # 大纲规划与回注 Citation Key 后的完整结构文件
├── literature_agent_output/     # collected_papers.json、citation_map.json、references.bib、updated_template.tex
├── plotting_results.json        # 自动绘图元数据、描述历史与图注记录（启用绘图时生成）
├── latex_writeup/               # figures/、template.tex、references.bib 与 raw_draft_paper.tex
├── content_refinement_workdir/  # 各轮评审 JSON、网格截图、worklog 与 final_refined_paper.pdf
├── llm_cache/                   # 调用级 JSON 缓存与 index.jsonl 索引（用于断点续跑）
└── final_paper.pdf              # 最终交付的投稿级 PDF 论文
```
