# 金刚云客户接入 SOP

用于沉淀金刚云客户接入、网关部署、兼容性评估、容量评估及持续运营的标准流程与工作文档。

## 文档与工具

- [金刚云客户接入与网关部署工作指导手册](docs/金刚云客户接入与网关部署工作指导手册.md)
- [CSC 诊断能力对照与缺口清单](docs/CSC诊断能力对照与缺口清单.md)
- [客户接入步骤框架（HTML）](docs/index.html)
- [完整工作指导页（HTML）](docs/guide.html)

## HTML 页面与内容维护

直接用浏览器打开 `docs/index.html` 即可查看完整 SOP（所有样式与交互已内联，无需启动 Web 服务或安装依赖）。

- 总览页：`docs/index.html`（汇总 5 个阶段、28 个步骤与跨阶段角色分工）
- 阶段页：`docs/stage-01.html` ～ `docs/stage-05.html`（部署、诊断、改进、持续运营、结束）
- 完整工作指导：`docs/guide.html`

### 修改页面文案（推荐流程）

`docs/index.html` 与 `docs/stage-01.html` ～ `docs/stage-05.html` 由结构化内容文件与共享样式自动生成，**请勿直接手改生成的 HTML**：

```text
content/
├── site.json              # 品牌导航、6 类角色字典、全局执行原则、总览页文案
├── stage-01.json          # 01 部署（10 步）
├── stage-02.json          # 02 诊断（4 步）
├── stage-03.json          # 03 改进（5 步）
├── stage-04.json          # 04 持续运营（5 步）
├── stage-05.json          # 05 结束（4 步）
└── schema/                # JSON Schema（VS Code / Cursor 自动提示与字段校验）
templates/
├── base.css               # 公共主题色板、导航栏与页头样式
├── index.css              # 总览页专属样式
└── stage.css              # 阶段页路线图、步骤手风琴、CSC 条与出口门禁样式
scripts/
└── build.py               # 零依赖构建与校验脚本（Python 3.9+ 标准库）
```

修改文案后，在仓库根目录运行：

```bash
# 校验 JSON 并重新生成 docs/index.html 与 docs/stage-01..05.html
python3 scripts/build.py

# 仅检查 docs/*.html 是否与 content/、templates/ 同步（不写入文件）
python3 scripts/build.py --check

# 仅校验 content/*.json 合法性
python3 scripts/build.py --validate-only
```

文案字段支持以下轻量行内格式（请勿直接写 HTML 标签）：

- `**加粗文本**` → 渲染为 `<strong>`
- `` `路径或字段` `` → 渲染为 `<code>`（如 `` `/monitoring/data` ``、`` `log_type` ``）
- `==标题高亮==` → 仅用于 Hero 主标题，渲染为青色强调词

总览页的阶段数、总步骤数、各阶段步骤数及全部 28 个步骤目录均由 `content/stage-01..05.json` 自动汇总，无需重复维护。

### GitHub Pages 在线发布

仓库已配置 [`.github/workflows/pages.yml`](.github/workflows/pages.yml)（基于 GitHub Actions 自动构建发布）：

1. 推送到 GitHub 仓库后，进入 **Settings → Pages → Build and deployment → Source**，选择 **GitHub Actions**。
2. 每次向 `main` 分支推送 `content/`、`templates/` 或 `scripts/build.py` 的变更（或手动触发 **Actions → Build and Deploy GitHub Pages → Run workflow**），工作流会自动校验 JSON、构建独立的 `_site/` 站点（仅包含 6 个 SOP 页面，不暴露 `docs/` 内的内部 Markdown 与旧版页面）并发布到 GitHub Pages。
3. 同事也可以直接在 GitHub 网页修改 `content/*.json` 提 PR；PR 阶段会自动执行结构校验与试构建，合并到 `main` 后自动更新线上页面。
4. 本地离线打开 `docs/index.html` 的方式仍然保留；本地修改后可运行 `python3 scripts/build.py` 同步更新 `docs/*.html`。

> **权限提示**：GitHub 免费公有仓的 Pages 页面为全网公开，若仅限内部使用请确认托管在启用了访问控制的私有仓或内网 Pages 平台。

## 维护约定

- 本仓库只维护流程、规范、模板和工作文档。
- 客户敏感信息、凭据、Token、真实资产清单不得提交。
- 在本地修改 `content/*.json` 或 `templates/*.css` 后，建议运行 `python3 scripts/build.py` 同步更新离线版 `docs/*.html` 并确保 `python3 scripts/build.py --check` 通过。
- 涉及客户接入流程或网关部署方案调整时，同步更新指导手册。
