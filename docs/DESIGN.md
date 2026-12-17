# DailyFit Design System (Material Design 3 · Scheme A)

DailyFit 采用**零构建纯 CSS Material Design 3** 体系，以品牌森林绿 `#1F7042` 为统一种子色（Seed Color），为深色与浅色模式提供同源色调阶梯与一致的交互规范。

## 1. 文件分层

- `app/static/m3-tokens.css`：单一真相源，定义全部 `--md-sys-color-*`、`--md-sys-shape-*`、`--md-sys-typescale-*`、`--md-sys-motion-*`、`--md-sys-state-*` 与 `--md-sys-elevation-*` 变量。
- `app/static/theme.css`：引入 `m3-tokens.css`，维护旧变量（`--bg`、`--acid`、`--line` 等）到 M3 Token 的兼容映射，以及 M3 Segmented Button 主题切换器。
- `app/static/m3-components.css`：统一的 M3 组件与自适应外壳层（Navigation Drawer、移动端底部 Navigation Bar、Buttons + State Layer、Cards、Chips、Outlined Text Fields、Basic Dialog、Modal Bottom Sheet、Snackbar、Login Gate）。
- 各业务样式表（`styles.css`、`library-import.css`、`accounts.css`、`muscles-viz.css`、`share-card.css`、`timer-widget.css`）：仅引用 CSS 变量，禁止写死主题色值。

## 2. 配色规范（Scheme A · 森林绿同源）

### 深色模式（默认）
- **Surface 5 级容器**：`#101411`（底色）→ `#171b18`（低层/侧栏）→ `#1c211d`（卡片）→ `#262b27`（抽屉/弹窗/内部块）→ `#313632`（进度轨/高对比槽位）。
- **文字与线条**：主文字 `#e1e3df`、次文字 `#c1c9bf`、分割线 `#414941`、控件描边 `#8b938a`。
- **主色与语义色**：
  - Primary：`#8bd6a4`（文字 `#00391d`），Container：`#00522b`（文字 `#a7f2bf`）
  - Secondary Container：`#394b3d`（导航选中胶囊、Tonal 按钮，文字 `#d3e8d5`）
  - Tertiary：`#a2cedb` / Container `#204d58`（加练、时长数据）
  - Error：`#ffb4ab`（文字 `#690005`）/ Container `#93000a`（仅用于报错与删除告警）

### 浅色模式（`[data-theme="light"]`）
- **Surface**：`#f4f7f2`（底色）、`#eff4ee`（侧栏/低层）、`#ffffff`（卡片）。
- **主色**：Primary `#1f7042`（文字 `#ffffff`），Container `#d7f2df`（文字 `#00210e`）。

### 深色模式红线
- 禁止添加全局噪点层（grain）与多色背景径向渐变。
- 深色模式卡片依靠 Surface 明度阶梯和 `outline-variant` 区分层级，不叠加厚重黑阴影。
- 高饱和 `primary` 仅用于每屏核心 CTA 与关键数据进度，导航高亮、标签、横幅使用 `*-container`。

## 3. 组件与交互规范

- **按钮分级**：`.btn.primary`（Filled 主行动）、`.btn.tonal`（Filled Tonal 次级常用）、`.btn`（Outlined 辅助）、`.btn.ghost`（Text 轻量）、`.btn.danger`（Error Container 危险操作）。所有按钮通过 `::after` 统一叠加 M3 State Layer（Hover 8% / Focus 10% / Pressed 12%）。
- **圆角阶梯**：Chip `8px`（`sm`）、输入框与日历格 `12px`（`md`）、卡片与侧边抽屉 `16px`（`lg`）、登录卡/Dialog/底部 Sheet `28px`（`xl`）、按钮与导航胶囊 `9999px`（`full`）。
- **动效**：统一使用 `--md-sys-motion-easing-standard` / `emphasized-decelerate`，并尊重 `prefers-reduced-motion: reduce`。
- **自适应导航与抽屉**：
  - 桌面端（`> 980px`）：左侧 Navigation Drawer + 右侧 Side Sheet。
  - 移动端（`<= 640px`）：底部固定 M3 Navigation Bar（图标胶囊指示器 + 标签），日详情 `.drawer` 转为底部弹出的 Modal Bottom Sheet（顶部拖拽把手 + 28px 顶圆角），Snackbar 与悬浮计时器自动避让底栏高度。
