# 智能门店推荐工具 (`store-router`)

基于 Next.js 与腾讯位置服务的移动端优先（H5）门店推荐工具。用户输入任意地址、地铁站、小区或学校名称后，系统先通过地点候选检索消歧，再结合直线距离预筛与驾车/公交/地铁实时路线规划，自动推荐最省时的门店并生成可直接发给客户的指引话术。

> **说明**：本开源展示版已对门店数据全面脱敏，当前 `data/stores.json` 中的门店名称、地址与坐标均为虚构示例数据，仅用于功能演示与自动化测试。

## 技术栈

| 模块 | 技术选型 |
|---|---|
| 前端框架 | Next.js 16 (App Router, `output: 'standalone'`), React 19, TypeScript 5 |
| 样式方案 | Tailwind CSS 4 |
| 地图与路线 | 腾讯位置服务 WebService API（地点搜索 / 搜索建议 / 地址解析 / 路线规划）+ 腾讯地图 GL JS |
| 质量保障 | ESLint 9 (`eslint-config-next`), TypeScript (`tsc --noEmit`), Playwright E2E / API 单测 |

## 主要功能

1. **地点消歧与候选补全**：输入关键词后调用 `POST /api/place-candidates`，按城市优先策略检索并去重地点候选，减少重名地点解析偏差。
2. **多交通方式路线推荐**：`POST /api/recommend` 先按 Haversine 直线距离筛选最近的门店，再并发请求驾车、综合公交（含地铁）与纯公交（不含地铁）路线，支持按综合、驾车、公交、地铁四种模式切换排序。
3. **一键复制接待话术**：自动拼接推荐门店名称、地址、参考地标、预计耗时与备选门店信息，一键复制发给客户或访客。
4. **地图预览与全部门店列表**：支持腾讯地图 GL JS 交互式标点与路线折线渲染；未配置前端地图 Key 时自动降级为提示占位，不影响核心推荐功能与离线测试。
5. **批量坐标补全脚本**：提供 `scripts/geocode-stores.mjs`，支持从 `data/stores.raw.json` 批量调用腾讯地址解析接口补全经纬度并做范围校验。

## 本地运行

### 环境要求

- Node.js >= 20
- npm >= 10
- 腾讯位置服务 WebService API Key（仅调用真实地图接口时需要；运行离线 Playwright 测试无需真实 Key）

### 启动步骤

1. 进入目录并安装依赖：

   ```bash
   cd store-router
   npm install
   ```

2. 复制环境变量模板：

   ```bash
   cp .env.example .env.local
   ```

3. 在 `.env.local` 中填入你的腾讯位置服务 Key：

   ```env
   TENCENT_MAP_KEY=你的WebService_Key
   NEXT_PUBLIC_TENCENT_MAP_JS_KEY=你的地图JS_API_Key
   ```

4. 启动开发服务器并访问 `http://localhost:3000`：

   ```bash
   npm run dev
   ```

### 导入自定义门店数据

1. 按 `data/stores.raw.json` 的结构填写真实门店（`id`、`name`、`address`、`nearbyReference`）。
2. 运行批量地理编码脚本生成带坐标的数据文件：

   ```bash
   node scripts/geocode-stores.mjs
   ```

3. 人工核对生成的 `data/stores.generated.json` 坐标无误后，覆盖为 `data/stores.json`。

## 本地验证与测试

所有核心校验均可**完全离线**运行，无需真实地图 API Key：

```bash
npm run lint
npx tsc --noEmit
npm run build
npx playwright test --project=chromium
```
