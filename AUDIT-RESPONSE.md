# Repo Doctor v2：逐条审计回复

核验基准：随任务提供的 `AUDIT-round1.md`，审计日期 2026-12-06。下列路径均相对交付包根目录。对没有证据支持的部分明确标记为尚未完成，不以空值代替已实现。

## 高严重度问题

### 1. 数据集为空，核心交付缺席

**修复：** 数据采集从搜索 API 切换为三类种子名单，逐个读取 GitHub 公开仓库首页的 `stargazerCount` 和默认分支 commits 页的 `committedDate`。HTTP 失败、字段缺失的候选保留在采集日志并跳过，不生成估算值。构建后又核验大小写及 GitHub 重定向别名，移除两条项目迁移旧地址，并以同类新仓库页面实测替换，最终保留 300 个唯一项目键。数据构建器由实测记录生成 JSON/CSV。

**证据：** `data/seeds.json` 是候选清单；`data/collection-log.jsonl` 逐次记录尝试结果；`data/canonical-path-checks.json` 记录旧、新仓库 URL 的最终跳转目标；`data/alias-replacement-log.json` 保存替换记录及实测字段；`data/measured-rows.json` 保存成功抓取字段和来源 URL；`data/health.json` 元数据披露实测总数及类别计数；`data/health.csv` 是相同记录的表格导出。

### 2. CLI 总分永远为空，coverage 写死

**修复：** `repo_doctor/doctor.py::score_repo` 根据实际非空维度按原始权重折算 0–100 分，未测维度不视作 0。`coverage` 是已测维度个数，`coverage_weight` 是已测原始权重，`coverage_percent` 是权重覆盖率。分类随 manifest 传入并输出。`Client.get` 对 403/429 明确配额响应停止。

**证据：** `repo_doctor/doctor.py` 中 `WEIGHTS`、`score_repo` 和 `main`；`tests/test_doctor.py` 验证 issues 样本计分、无近期 issue 时不误罚响应、类别保留、得分折算和真实 coverage；`logs/cli-five.log` 与 `logs/cli-five-initial-network.log` 留有五仓 CLI 现场运行记录。

### 3. 六个维度缺失、README 指标死代码

**修复：** README 实际内容通过 readme 端点抓取并调用 `readme_metrics`；测试与 CI 由递归 Git tree 的测试路径及 `.github/workflows` 文件测量；contributors 从近 90 天周桶统计贡献者提交份额；issues 从近 90 天 issues/comments 与 open issue 页面计算首次维护者回复中位数和积压样本；PR 从最近 90 天 closed PR 样本测合并比例与合并时长中位数；releases 从近 1 年公开 release 日期测发行间隔。每个维度在 `evidence` 中写入窗口、样本和结果。

**剩余限制：** CLI issues 维度使用近 90 天 issue/comment 和最多 100 条的 open 列表样本；评论端点或样本缺失时维度为 `null`，并在 evidence 中披露分页上限。扩充的 300 条页面数据只测 stars、最近提交时间和活跃度维度，其他七项全部 null。CLI 的 API 端点采样仍受未认证限额与 API 返回样本上限约束。

**证据：** `repo_doctor/doctor.py::readme_metrics` 和 `score_repo`；`tests/test_doctor.py`；`data/health.json` 每条的 `dimensions`、`coverage` 与 `evidence`。

## 中严重度问题

### 4. 候选发现依赖 Search API，限流无恢复路径

**修复：** 本次数据集使用静态去重种子，不向 Search API 发现候选；逐个读取 GitHub 公开 HTML，不切换身份、出口或借用凭证。采集脚本对 403/429 遵循 Retry-After 或固定等待，不改变访问路径绕限流。CLI API 调用继续遵循遇到配额限制即停止并保留已写入结果的原则。

**证据：** `data/seeds.json`、`collect.py`、`data/collection-log.jsonl`、`repo_doctor/doctor.py::Client.get`。如页面方拒绝访问，记录对应失败状态，不会将失败转成分数。

### 5. 类别写死为 uncategorized

**修复：** 候选清单、采集行、JSON、CSV 和 CLI manifest 全程携带 `ai-tools`、`agent-frameworks`、`trading-quant` 类别。

**证据：** `data/seeds.json`、`data/health.json` 的 `category`、`repo_doctor/doctor.py::load_names` 与 `score_repo`、`tests/test_doctor.py`。

## 低严重度问题

### 6. 红旗逻辑未关联维护者集中度

**修复：** CLI 的近 90 天 contributors 样本若只有一位活跃贡献者，且最近推送超过 90 天，输出红旗“唯一近 90 天活跃贡献者且超过 90 天未推送”。无集中度样本时不推断唯一维护者。数据集本轮没有 contributors 数据，不生成该旗标。

**证据：** `repo_doctor/doctor.py::score_repo`；CLI 输出逐仓保存于 `logs/cli-five.log`。

### 7. 数据复核与页面交付

**修复：** 使用固定随机种子从 300 条数据中抽 20 条，重新访问各仓库公开首页和提交历史页，逐条比较 stars 与最新提交时间；不一致时修正主数据并重建导出。

**证据：** `recheck.py`、`data/recheck-20.jsonl`、`data/recheck-summary.json` 记录最终 300 条的随机抽查（20/20 完成，1 条 stars/提交时间不一致并当场修正）；迁移路径检查见 `data/canonical-path-checks.json`，两个确认别名的替换见 `data/alias-replacement-log.json`。结果页 `site/index.html` 由健康数据填充。浏览器截图位于 `screenshots/dashboard-v2.png`。

## 数据口径及剩余限制

300 条记录是一份 GitHub 公开页面快照，不等同于 300 条完整八维健康档案。为避免将“活跃度-only”分数误读为全面评分，`health.json` 明示 `score_scope`，每行的 `coverage_percent` 也反映真实覆盖度。CLI issues 维度已用近 90 天 issue/comment 样本测首次维护者回复中位数，并测当前 open issue 返回样本；comments 和 open issue 列表各有每页最多 100 条的 API 上限，证据文本披露返回条数，上限命中时采用保守积压分。端点失败或不可测时维度保持 `null`。MIT 许可证文本保持原样，见 `LICENSE`。
