# Repo Doctor

Repo Doctor 是一个 Python 命令行工具，使用 GitHub **公开 REST API**（未认证或可选 token）给仓库的维护健康度打分。它接受单个 `owner/repo`、一个清单文件（TXT 或 JSON），逐个仓库测量八个维度，输出 JSON（可选 CSV）结果。所有 HTTP 响应按 URL 的 SHA-256 键缓存在 `--cache` 目录（默认 `data/cache/`），重复运行优先读取缓存；遇到 GitHub 明确的限流响应（403/429）立即停止，不更换身份、不绕过限额。

## 安装

```bash
python -m pip install requests
```

仅依赖 Python 标准库和 `requests`，无需其他第三方包。

## 用法

```bash
# 单个仓库
python repo_doctor/doctor.py pallets/flask --output health.json

# 清单文件（TXT：每行 owner/repo，或 owner/repo,category）
python repo_doctor/doctor.py repositories.txt --output health.json --csv health.csv

# 清单文件（JSON：仓库名字符串数组，或 {"repo":..,"category":..} 对象数组）
python repo_doctor/doctor.py repositories.json --output health.json
```

可选参数：

- `--cache PATH`：指定缓存目录（默认 `data/cache`）。缓存不会自动过期；要刷新某个仓库的数据，需由操作者手动删除对应的缓存文件。
- `--delay SECONDS`：每次实际 HTTP 请求前的等待间隔（默认 1.0 秒），用于主动避免触发限流。
- `--csv PATH`：额外输出一份扁平化的 CSV（每行一个仓库的汇总字段）。

### 速率限制与 Token

GitHub 的公开 REST API 对**未认证**请求限制为每小时每 IP 60 次；对**认证**请求（设置环境变量 `GITHUB_TOKEN`）限制提升到每小时 5000 次。本工具：

- 不要求 token——不设置 `GITHUB_TOKEN` 时按未认证限额运行，完全可用，只是测量更多仓库需要更长时间（本仓库自带的 40 个样本仓库数据集正是在未认证限额下、历时数小时分批采集的，见 `BUILD-REPORT.md`）。
- 若设置了 `GITHUB_TOKEN` 环境变量，`Client` 会在请求头带上该凭证，自动享受更高限额（代码未演示具体用法时，token 只用环境变量占位，不在任何输出中出现明文）。
- 遇到 GitHub 返回明确限流响应（403/429 且响应体或限流头表明额度用尽）时立即抛出 `RateLimited` 并停止——不重试、不更换身份、不绕过。CLI 顶层捕获后把已完成部分写入输出文件，并在汇总里标明 `stopped: true` 和原因。
- 由于缓存按 URL 精确键入磁盘，**同一限流窗口内多次运行该命令会先消耗缓存**，不会重复消耗限额；等到限额重置后再运行，会从断点继续测量尚未缓存的仓库/维度。

## 评分口径

总分满分 100，由八个维度按权重折算：

| 维度 | 权重 | 衡量方式 |
|---|---:|---|
| 近期活跃度 | 20 | 最近一次提交（`pushed_at`）距今天数，越新分越高 |
| 文档 | 14 | README 实际字数、是否含示例/快速开始、是否含文档链接 |
| issue 响应与积压 | 14 | 近 90 天 issue/comment 测维护者首次回复中位数；当前 open 列表测积压规模 |
| 贡献者集中度 | 12 | 近 90 天贡献者提交份额（`stats/contributors` 周桶统计），份额越分散分越高 |
| PR 合并节奏 | 12 | 近 90 天 closed PR 样本的合并比例与合并时长中位数 |
| 发版规律 | 10 | 近 1 年发行（release）次数与间隔中位数 |
| 测试与 CI | 10 | 仓库树中是否有测试目录/文件、是否有 GitHub Actions workflow |
| 许可证 | 8 | SPDX 许可证标识是否明确、是否为常见开源许可证 |

**覆盖率与缺失维度**：任何维度在数据不可取（接口失败、字段缺失、限流中断）时都标为 `null`，绝不用 0 或估算值填充。总分只在"已测维度"的原始权重范围内折算到 0–100——`coverage` 是已测维度个数，`coverage_weight` 是已测维度的原始权重总和，`coverage_percent` 是权重覆盖率（`coverage_weight / 100`）。例如只测出活跃度和许可证（权重 20+8=28）时，`coverage_percent` 为 28%，总分仅反映这两个维度的归一化结果，不代表完整八维评估。

**红旗/黄旗示例**：唯一近 90 天活跃贡献者且超过 90 天未推送（红旗）；超过 90 天未推送（视严重程度为黄旗或红旗）；未声明许可证（黄旗）。所有旗标都由实测字段触发，不做主观判断。

**分数衡量维护健康，不衡量项目价值。** 它不代表软件质量、安全性、功能适配度或商业可持续性，不应替代人工评审。CLI 的 API 样本受未认证配额、分页上限（issues/comments 每页最多 100 条）、已删除或私有仓库、以及各接口自身的时间窗口限制；一次测量是快照，不是趋势。使用者应查看每个维度的 `evidence` 字段，而不要只看总分或星标数。

## 仓库结构

```
repo_doctor/doctor.py   命令行工具（评分逻辑、HTTP 客户端、缓存）
tests/test_doctor.py    离线单元测试（用 FakeClient 模拟 API 响应，不触网）
data/
  seeds.json            三类（ai-tools / agent-frameworks / trading-quant）候选仓库清单
  sample-health.json    sample-dataset.zip 中样本数据集的 JSON 版本
  sample-health.csv     同上的 CSV 扁平版本
site/index.html         仪表盘：仓库健康总览，支持类别/最低分/名称筛选
screenshots/dashboard-v3.png  仪表盘截图（实测 40 仓库数据）
BUILD-REPORT.md         本轮（v3）实测范围、总分复核记录、数据集规模与采集方式、已知限制
AUDIT-RESPONSE.md       对第一轮审计的逐项回应（历史记录，供追溯）
LICENSE                 MIT
.gitignore              忽略缓存目录、Python 字节码等
```

## 开发与测试

```bash
python -m unittest discover -s tests -v
python -m py_compile repo_doctor/doctor.py
```

测试使用内存中的 `FakeClient` 模拟八个维度的 API 响应，验证评分折算、coverage 计算、类别保留、"近 90 天无 issue 不算响应慢"等边界逻辑，不发起真实网络请求。

## 许可证

MIT，见 `LICENSE`。
