# Yutong Tools Showcase (`yutong-tools-showcase`)

一套由个人独立设计、开发并持续维护的实用效率工具合集（公开脱敏展示版），聚焦**小微运营团队的内容生产与复盘闭环**以及**线下多门店的客户就近推荐**。

本仓库整合了三个来自真实业务一线的独立工具项目，已按开源规范完成数据与配置脱敏（替换真实门店与账号数据、移除内部交接文档及本地大体积运行时缓存，仅保留完整可运行代码、合成示例数据与自动化测试）。

## 项目总览

| 子目录 | 工具名称 | 解决的真实问题 | 核心技术栈 | 自动化测试 |
|---|---|---|---|---|
| [`store-router/`](./store-router/) | 智能门店推荐工具 | 客服/顾问每天需手动查地图帮客户对比十余家线下门店的距离与通勤时间，易算错、回复慢。本工具输入位置后自动完成地点消歧、直线预筛与多交通方式路线规划，并一键生成接待话术。 | Next.js 16, React 19, TypeScript, Tailwind CSS 4, 腾讯位置服务 API / GL JS | ESLint + TypeScript + Next Build + 20 项 Playwright 端到端/单测 |
| [`content-review/`](./content-review/) | 内容数据复盘工具 | 运营矩阵多个自媒体账号时，人工整理笔记数据、补齐正文素材和写周报耗时且口径不统一。本工具打通「采集 → 导入预览 → 素材完整度管理 → 本地/AI 协同周报 → 单篇诊断」全流程。 | FastAPI, SQLite (v10 显式迁移治理), Argon2, React 19, Vite 6, Chart.js, 油猴脚本 | Python 单元测试 + 质量门禁 + ESLint + 420 项前端单测 + 34 项油猴脚本单测 |
| [`topic-radar/`](./topic-radar/) | 视频号选题雷达与工作台 | 自媒体团队找对标选题、批量下视频、粤语/普通话转写和领导审片分散在多个工具中。本工具集成关键词搜视频、批量链接解析、博主池、并发下载、本地 ASR 转写、AI 口播润色与手机扫码审片。 | Python 3.9+ 标准库 HTTP 服务与 CLI, 原生 HTML/CSS/JS SPA, `openpyxl`, SenseVoice / whisper.cpp, DeepSeek API | 360+ 项离线 Python `unittest`（含前端 JS 逻辑校验） |

## 真实使用场景与维护状态

- **日常使用情况**：这套工具目前服务于一个数人规模的自媒体内容与线下门店运营小团队（主要面向 K12 教育自媒体矩阵与本地门店咨询场景）：
  - `store-router`：供一线顾问在接待客户咨询时随手查询最近门店并复制路线话术。
  - `content-review`：每周用于汇总各账号小红书笔记表现、核对正文/封面完整度并输出复盘周报。
  - `topic-radar`：日常高频用于按关键词与对标博主追踪视频号热门内容、转写口播文稿以及团队内选题预选与移动端审批。
- **维护状态**：由 [@zyutong0228-maker](https://github.com/zyutong0228-maker) 作为主要维护者持续迭代，结合团队日常反馈修复边界问题、完善自动化测试与跨平台（macOS / Windows）兼容性。

## 快速验证与测试

所有子项目的单元测试与静态检查均已与外部私有接口解耦，可在本地或 CI 环境**完全离线**运行：

### 1. 智能门店推荐工具 (`store-router/`)

```bash
cd store-router
npm ci
npm run lint
npx tsc --noEmit
npm run build
npx playwright test --project=chromium
```

### 2. 内容数据复盘工具 (`content-review/`)

```bash
cd content-review
pip install -r backend/requirements.txt
python3 -m compileall -q backend
FUPAN_RUNTIME_FILE=/tmp/fupan-unused.json PYTHONPATH=backend python3 -m unittest discover -s backend/tests -t backend/tests -p 'test_*.py'
PYTHONPATH=backend:backend/tests python3 backend/verify_analysis_quality_gate.py
npm --prefix frontend ci && npm --prefix frontend run verify
node --test tools/userscripts/xhs-note-collector.test.cjs
```

### 3. 视频号选题雷达与工作台 (`topic-radar/`)

```bash
cd topic-radar
pip install openpyxl
python3 -m unittest discover -s 维护用/源码/tests -v
```

详细功能说明与本地启动方式请分别查看各子目录的 `README.md`。

## 开源脱敏说明

为保障个人隐私与运营数据安全，公开展示版本做了如下处理：
- 不包含任何真实 API Key、登录令牌、密码或 `.env` 文件（仅保留 `.env.example` / `ai_config.example.json` 配置模板）。
- `store-router` 中的门店列表已替换为虚构的示例门店数据。
- `content-review` 已移除内部文档、真实数据截图及内部示例库，只保留完整运行代码、油猴采集脚本与合成测试数据。
- `topic-radar` 已移除历史采集素材文件夹（`视频号素材/`）、内部交接文档及约 470MB 本地二进制运行缓存；首次运行工作台时外部工具链可按需从官方源安装，团队技能包可通过 `python3 维护用/源码/build.py` 重新生成。

## 许可证

本项目基于 [MIT License](./LICENSE) 开源。
