# codex-model-audit

一个用于比较“声称是同一个模型”的不同 Codex 账号或网关路由的轻量 skill。它用一段合成音频和 8 道可自动判分的短题，记录正确率、延迟、Token 用量、返回的模型名和请求 ID。

它适合做初步筛查和长期复测，**不能单凭结果判断账号是否被风控、是否被偷偷换了模型，或是否应该升级套餐**。

## 测什么

| 检查 | 内容 | 主要观察 |
|---|---|---|
| 音频能力 | 一段约 3 秒的 `8259` 朗读音频 | 是否接受 `input_audio`，完成后能否复述正确数字 |
| 文本质量 | Python 推演、闭包、迭代器、视频帧计数、剪辑区间、字符串处理、约束排列 | 8 题中的精确正确数 |
| 运行指标 | 每次请求单独计时 | 延迟、输入/输出/总 Token、返回模型名、请求 ID |

题库设计参考了 CRUXEval 和 IFEval 的公开思路，但 8 道题均为本项目自拟，不是官方评测集，分数不能与论文排行榜直接比较。

## 安装为 Codex skill

仓库根目录本身就是 skill 目录。克隆到 Codex 的 skills 目录即可：

```powershell
git clone https://github.com/Yuiffy/codex-model-audit "$HOME\.codex\skills\codex-model-audit"
```

重启或刷新 Codex 后，可通过 `$codex-model-audit` 显式调用，也会在比较同一模型的不同账号表现时被自动发现。

只依赖 Python 3.10+ 标准库，不需要安装第三方包。

## 快速开始

先查看题目和标准答案：

```powershell
python scripts/audit.py list-cases
```

每个待比较对象应该是一个稳定、可单独寻址的路由。用环境变量传入该路由的网关密钥，不要把密钥写进命令历史或仓库：

```powershell
$env:CODEX_AUDIT_API_KEY = "your-route-key"

python scripts/audit.py run `
  --base-url "http://127.0.0.1:8080/v1" `
  --model "your-model-name" `
  --label "account-a" `
  --suite all `
  --rounds 3 `
  --output "runs/account-a"
```

脚本会请求 `{base-url}/responses`，默认使用 `low` 推理强度、`store: false`、流式响应、每次新的 `prompt_cache_key`，并且不会自动重试。音频始终只测一次，`--rounds` 只控制文本质量题重复次数。

如果使用共享账号池，无法固定到单个账号，就不要把结果标成某个账号。可以根据结果里的 `request_id` 或 `client_request_id` 对照你自己的私有网关日志；无法可靠对应时，应称为“账号池路由”。不要按第几次请求来猜命中谁。

只测最便宜的音频能力：

```powershell
python scripts/audit.py run `
  --base-url "http://127.0.0.1:8080/v1" `
  --model "your-model-name" `
  --label "account-a" `
  --suite audio `
  --output "runs/account-a-audio"
```

只测文本质量：

```powershell
python scripts/audit.py run `
  --base-url "http://127.0.0.1:8080/v1" `
  --model "your-model-name" `
  --label "account-a" `
  --suite quality `
  --rounds 3 `
  --output "runs/account-a-quality"
```

合并多个路由的私有结果：

```powershell
python scripts/audit.py report `
  "runs/account-a/results.json" `
  "runs/account-b/results.json" `
  "runs/account-c/results.json" `
  --output "runs/comparison.md"
```

## 怎么解读

- 音频返回 `8259`：这次请求接受了音频，并且正确识别了数字。
- 音频明确返回 HTTP 400，提示不支持音频输入：这是该路由对这次请求的直接行为证据，不等于账号被风控。
- 返回 401、403、429、5xx 或超时：通常是认证、额度、限流或服务问题，不能据此判定模型没有音频能力。
- 多轮中某路由答对更多题：该路由在这套小样本上的精确正确率更高。要同时公布轮数、各轮分数、错题编号和分布。
- 某路由更快或输出 Token 更少：这是运行特征。它可能和推理方式、路由、缓存、排队等有关，单凭速度不能判断质量。
- 接口返回的 `model` 字段与请求一致：这只是提供方回显的标签，不能证明底层一定使用了哪些权重或策略。

只跑一轮适合快速排雷。如果结果会影响购买套餐、停用账号之类的决定，建议每个可单独对应到账号的路由至少跑 3 轮，保留所有轮次，不要只挑最高分。

更完整的设计、评分规则、8 题推导与局限见 [references/methodology.md](references/methodology.md)。最初启发出这套方法的探索性实测见 [references/original-study.md](references/original-study.md)，其中也说明了为什么单轮高分不足以证明“账号降智”。

## 隐私

`results.json` 会保存请求目标地址、原始回答、Token、缓存键和请求 ID，`report.md` 会写入你提供的路由标签。默认输出目录 `codex-model-audit-results/` 已被 `.gitignore` 忽略，但仍应在提交或分享前人工检查。

不要把 API Key、OAuth Cookie、账号邮箱、私有网关数据库导出或内部地址放到公开报告里。脚本只读环境变量中的密钥，不会把它写入结果文件；也不应为了运行脚本去提取 Codex 的 OAuth Cookie。

## 测试与结构

```text
.
├── SKILL.md
├── agents/openai.yaml
├── assets/audio-digits-8259.wav
├── references/
│   ├── cases.json
│   ├── methodology.md
│   └── original-study.md
├── scripts/audit.py
└── tests/test_audit.py
```

验证脚本和标准答案：

```powershell
python -m unittest discover -s tests -v
```

单元测试会用独立计算核对 8 个标准答案、验证错误判分边界，并启动本地模拟 Responses 接口走完文本和音频的完整请求流程，不消耗真实模型额度。

## License

MIT
