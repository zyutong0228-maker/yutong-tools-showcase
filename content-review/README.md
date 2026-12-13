# 内容数据复盘工具 (`content-review`)

面向多账号内容运营的本地数据复盘与诊断工作台。支持导入多账号的笔记表现数据与正文素材，结合本地规则引擎与可选的大模型分析，输出单账号复盘周报、矩阵对比周报、单篇内容诊断与下周可执行改进动作。

> **说明**：本开源展示版已移除所有内部文档、真实截图、内部运营记录及真实账号示例，仅保留可运行的完整前后端代码、采集脚本与合成测试数据（`tests/fixtures/`）。

## 技术栈

| 模块 | 技术选型 |
|---|---|
| 后端 | Python 3.9+, FastAPI (`0.128.8`), Uvicorn, SQLite（v10 显式迁移治理）, Argon2 (`argon2-cffi`), Pandas, OpenPyXL |
| 前端 | React 19, Vite 6, React Router 7, Chart.js 4, Tailwind CSS 3, ESLint 9 |
| AI 接入 | OpenAI Python SDK（兼容 DeepSeek / Kimi），附带事实校验层 (`ai_output_trust.py`) |
| 采集辅助 | 小红书笔记采集油猴脚本 (`tools/userscripts/xhs-note-collector.user.js`) |

## 主要功能

1. **单账号与矩阵复盘看板**：展示发布篇数、阅读量、互动率、赞藏评转分布、趋势曲线及 TOP 笔记排行，支持多账号横向对比与分层诊断。
2. **多格式数据导入与预览校验**：支持导入 Excel 表格、油猴脚本提取的结构化文本以及本地截图 OCR（macOS Vision），入库前提供预览会话与去重比对。
3. **内容库与素材完整度管理**：管理笔记正文、封面及多图信息，区分数据表现与内容素材完整度（正文/封面证据等级）。
4. **本地规则 + AI 协同周报**：支持纯本地确定性规则生成周报，也可接入 DeepSeek / Kimi 生成结构化诊断，并通过 `ai_output_trust.py` 核对 AI 引用事实与样本数据是否一致；生成后支持二次编辑、另存与导出。
5. **单篇内容深度诊断**：针对单篇重点笔记执行结构拆解与优化建议（支持异步任务队列 `generation_worker.py`）。
6. **多空间隔离与安全防护**：基于 Argon2 的工作空间登录隔离，以及针对外链图片拉取的 SSRF 防护与路径脱敏。

## 本地运行

### 环境要求

- Python >= 3.9
- Node.js >= 21

### 启动步骤

1. 安装前后端依赖：

   ```bash
   cd content-review
   ./scripts/install.sh
   ```

2. 配置 AI 密钥（可选，如仅体验本地规则复盘可跳过）：
   - 参考 `backend/ai_config.example.json` 和 `.env.example`，在环境变量或本机配置文件中配置 `DEEPSEEK_API_KEY` / `KIMI_API_KEY`。
3. 使用 `./scripts/phase3_admin.py` 与 `./scripts/db_admin.py` 初始化并激活本地 v10 SQLite 数据库后，启动前后端服务：

   ```bash
   ./启动.command
   ```

   服务默认运行在前端 `http://127.0.0.1:5173` 与后端 `http://127.0.0.1:8000`。

## 本地验证与测试

仓库自带完整的离线测试套件，无需真实数据库或 AI Key 即可运行：

```bash
cd content-review
./scripts/verify.sh
```

`./scripts/verify.sh` 依次执行：
1. 后端语法编译检查 (`python -m compileall backend`)
2. 后端单元测试（`backend/tests/test_*.py`）与分析质量门禁 (`backend/verify_analysis_quality_gate.py`)
3. 前端依赖校验：`eslint`、`node --test 'src/**/*.test.mjs'` 与 `vite build`
4. 油猴采集脚本单元测试：`node --test tools/userscripts/xhs-note-collector.test.cjs`
