# DESIGN.md

## 1. 色彩系统

来源项目：Stitch 项目 `Visibility Checker`，对应复盘神器 v2 矩阵周报页。

主色使用高识别度蓝色，承担主操作、当前导航、关键数据高亮和左侧强调线。

```yaml
primary: "#0053cc"
primary-container: "#006aff"
primary-fixed: "#dae2ff"
primary-fixed-dim: "#b2c5ff"
surface-tint: "#0056d1"
```

页面底色采用冷调浅色，卡片和模块使用白色或接近白色的分层表面。

```yaml
background: "#faf8ff"
surface: "#faf8ff"
surface-container-lowest: "#ffffff"
surface-container-low: "#f2f3ff"
surface-container: "#ecedfa"
surface-container-high: "#e6e7f4"
surface-container-highest: "#e1e2ee"
surface-variant: "#e1e2ee"
```

文字系统以深色正文加灰蓝辅助文字为主。

```yaml
on-background: "#191b24"
on-surface: "#191b24"
on-surface-variant: "#424655"
secondary: "#505f76"
outline: "#727787"
outline-variant: "#c2c6d8"
```

语义色用于数据趋势、状态和风险提示。

```yaml
success: "#2fb344"
warning: "#f59f00"
error: "#ba1a1a"
error-container: "#ffdad6"
tertiary: "#a43700"
tertiary-container: "#cd4700"
```

用色规则：

1. 蓝色只用于主操作、选中状态、关键指标和核心数据强调。
2. 绿色只用于增长、完成、正向变化。
3. 橙色只用于提醒、中等优先级、待观察项。
4. 红色只用于下降、异常、风险。
5. 页面主体保持白色卡片加浅冷灰背景，避免大面积彩色底。

## 2. 字体层级

标题字体使用 `Manrope`，正文和界面文本使用 `Inter`，数据数字使用 `JetBrains Mono`。

```yaml
display-lg:
  fontFamily: Manrope
  fontSize: 36px
  fontWeight: 700
  lineHeight: 44px
  letterSpacing: -0.02em

headline-md:
  fontFamily: Manrope
  fontSize: 24px
  fontWeight: 600
  lineHeight: 32px
  letterSpacing: -0.01em

headline-sm:
  fontFamily: Manrope
  fontSize: 20px
  fontWeight: 600
  lineHeight: 28px

body-lg:
  fontFamily: Inter
  fontSize: 16px
  fontWeight: 400
  lineHeight: 24px

body-md:
  fontFamily: Inter
  fontSize: 14px
  fontWeight: 400
  lineHeight: 20px

label-caps:
  fontFamily: Inter
  fontSize: 12px
  fontWeight: 600
  lineHeight: 16px
  letterSpacing: 0.05em

data-mono:
  fontFamily: JetBrains Mono
  fontSize: 18px
  fontWeight: 500
  lineHeight: 24px
```

使用规则：

1. 页面主标题使用 `display-lg`。
2. 模块标题使用 `headline-md`。
3. 卡片标题使用 `headline-sm`。
4. 正文、筛选项、表格内容使用 `body-md`。
5. 标签、状态、字段名使用 `label-caps`。
6. 指标数字和可比对数值优先使用 `data-mono`。

## 3. 间距规则

整体采用 8px 节奏，关键页面结构来自 Stitch 的 spacing tokens。

```yaml
container-max: 1440px
sidebar-width: 260px
gutter: 24px
margin-desktop: 32px
margin-mobile: 16px
stack-sm: 8px
stack-md: 16px
stack-lg: 32px
```

布局规则：

1. 桌面端左侧导航宽度固定为 `260px`。
2. 主内容区左侧避让导航，使用 `margin-left: 260px`。
3. 主内容区页面内边距使用 `32px`。
4. 页面最大内容宽度为 `1440px`，居中显示。
5. 模块之间使用 `32px` 垂直间距。
6. 卡片网格间距使用 `24px`。
7. 卡片内部常规内边距使用 `16px` 到 `24px`。
8. 表单控件、筛选器、按钮组内部间距使用 `8px` 到 `16px`。

响应式规则：

1. 移动端页面边距降为 `16px`。
2. 多列卡片在移动端改为单列。
3. 桌面 12 栅格中，指标卡常用 4 列布局，图表或分析模块常用 6 列或 8 列跨度。

## 4. 卡片圆角、阴影、边框

圆角系统：

```yaml
sm: 4px
default: 8px
md: 12px
lg: 16px
xl: 24px
full: 9999px
```

卡片规则：

1. 普通按钮、输入框、导航项使用 `8px` 圆角。
2. 主内容卡片使用 `12px` 圆角。
3. 大型数据模块可使用 `16px` 圆角。
4. 标签、头像、悬浮按钮使用圆形或胶囊圆角。

边框规则：

```yaml
card-border: 1px solid #c2c6d8
subtle-border: 1px solid rgba(194, 198, 216, 0.3)
active-border-left: 3px solid #0053cc
metric-accent-left: 4px solid #006aff
```

阴影规则：

```css
card-shadow: 0 4px 6px -1px rgba(0, 0, 0, 0.05), 0 2px 4px -1px rgba(0, 0, 0, 0.03);
hover-shadow: 0 10px 15px -3px rgba(0, 0, 0, 0.08), 0 4px 6px -2px rgba(0, 0, 0, 0.04);
floating-shadow: 0 20px 25px -5px rgba(0, 0, 0, 0.12), 0 10px 10px -5px rgba(0, 0, 0, 0.04);
```

交互规则：

1. 卡片默认白底、细边框、轻阴影。
2. 悬停时边框转为蓝色低透明度，阴影略加深。
3. 当前导航项使用浅蓝底、蓝色文字、左侧 3px 蓝色竖线。
4. 指标卡使用左侧 4px 语义色竖线标记类型。
5. 表格只保留轻量横向分隔线，避免重边框。

## 5. 总览页布局结构

总览页采用后台数据产品结构，桌面端以固定侧边栏、顶部工具栏、主内容看板组成。

页面骨架：

1. 左侧固定导航，宽 `260px`，包含产品标识和功能入口。
2. 顶部工具栏，高 `64px`，包含搜索、通知、设置、用户入口。
3. 主内容区使用 `margin-left: 260px`，内边距 `32px`，最大宽度 `1440px`。
4. 主标题区展示页面标题、账号名、报告周期和操作按钮。
5. 首屏上方放核心指标卡，桌面端四列，移动端单列。
6. 中段放趋势、分布、内容洞察和账号对比。
7. 底部放行动项、下周重点动作和导出入口。

总览页信息层级：

1. 页面标题：全景复盘看板。
2. 报告对象：`{{account_name}}` 和 `{{report_period}}`。
3. 核心指标：粉丝、互动率、曝光、内容表现等。
4. 内容深度分析：承接爆款分布、内容机会、账号对比。
5. 行动区：用卡片列出待执行动作。

## 6. 周报模块页面结构

### 6.1 爆款分布

模块目标：展示本周高表现内容的分布情况，帮助判断爆款集中在哪些账号、话题、内容形式和发布时间段。

结构：

1. 模块标题区：标题、说明文字、时间范围或账号筛选。
2. 分布总览卡：展示爆款数量、平均互动率、最高曝光、最高涨粉。
3. 分布图表区：使用柱状图或横向条形图展示内容类型、账号、话题标签的占比。
4. 爆款列表区：表格或卡片列表展示排名、笔记标题、账号、互动率、热度分。
5. 结论提示区：用浅色提示卡输出本周爆款特征。

视觉规则：

1. 图表容器使用白底、12px 圆角、轻阴影。
2. 排名数字使用 `data-mono`。
3. 高表现标签使用蓝色或绿色胶囊标签。
4. 榜单表头使用浅色背景和 `label-caps`。

### 6.2 内容机会

模块目标：从选题洞察和内容表现中提取可复用机会，帮助下周选题和内容排期。

结构：

1. 筛选区：账号、时间范围、排序方式。
2. 机会卡片网格：桌面三列，移动端单列。
3. 单张机会卡包含标题、账号、日期、曝光、点击率、互动、涨粉。
4. 标签区展示高潜力、平稳、需改进、核心资产等状态。
5. 底部可放更多分析中的占位卡。

视觉规则：

1. 机会卡白底、12px 圆角、细边框、轻阴影。
2. 卡片左侧使用 4px 蓝色竖线强调。
3. 状态标签使用小字号胶囊样式。
4. 指标采用四列紧凑布局，字段名小号灰色，数值加粗。

### 6.3 账号对比

模块目标：比较矩阵账号之间的增长效率、互动效率、内容质量和选题稳定性。

结构：

1. 模块标题区：标题、统计周期、账号筛选。
2. 横向对比表：账号名称、笔记数、曝光、互动率、涨粉、爆款数。
3. 账号卡片区：每个账号一张卡，包含头像、定位、核心指标和趋势标记。
4. 对比图表区：可用雷达图、柱状图或多指标条形图。
5. 结论区：指出领先账号、落后项和可迁移打法。

视觉规则：

1. 表格使用横向分隔线，行悬停使用浅蓝底。
2. 账号名称和头像保持左对齐。
3. 正向变化用绿色，负向变化用红色。
4. 关键差异用蓝色强调，避免整表高亮。

### 6.4 下周重点动作

模块目标：把复盘结论转成可执行任务，减少只看数据不落地的问题。

结构：

1. 模块标题区：标题、说明、优先级筛选。
2. 行动卡片网格：桌面三列或四列，移动端单列。
3. 单张行动卡包含动作标题、动作说明、责任账号、优先级、预计收益。
4. 状态标签包含待执行、进行中、已完成。
5. 底部保留导出或复制到微信、飞书的操作入口。

视觉规则：

1. 行动卡使用白底、12px 圆角、左侧语义色竖线。
2. 高优先级使用橙色或红色标签。
3. 已完成使用绿色标签。
4. 操作按钮使用蓝色主按钮，次级操作使用白底描边按钮。

## 7. 页面结构补充

导航入口保持以下顺序：

1. 数据总览
2. 录入数据
3. 笔记分析
4. 选题洞察
5. 素材库
6. 选题预测
7. 深度分析
8. 账号管理
9. 导出报表

常用筛选器结构：

1. 账号选择。
2. 时间范围。
3. 排序方式。
4. 应用筛选按钮。

常用表格结构：

1. 排名。
2. 笔记内容。
3. 账号。
4. 互动率。
5. 热度分。

