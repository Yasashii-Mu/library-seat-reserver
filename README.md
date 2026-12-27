# 安徽师范大学图书馆座位预约（seatengine）

源项目：[dfse222/11](https://github.com/dfse222/11)。本独立仓库保留预约逻辑，增加日期调度、自动接续、真实预热诊断和安全检查。

## 当前自动运行方式

自动入口是 **Automatic reservation with waiting timers**（`durable-reserve.yml`）。
它使用 GitHub Environments 的服务端等待计时器，在等待结束后自动启动日期调度器；调度器先安排下一轮，再进入当天的预约流程。
等待期间电脑可以关机，不需要 ChatGPT 保持在线，也不需要额外的个人访问令牌。

该方案不依赖本账号下始终没有派发记录的 `schedule` cron 事件。
调度器使用预先配置的 1、5、15、30、60、120、360、720、1380 分钟等待环境逐步接近执行日期，
在北京时间约 11:35–11:45 释放正式预约任务；随后由程序等待至 12:00 提交。
实际唤醒仍受 GitHub 服务可用性影响，不能保证任何日期都绝不延迟。

`service_date` 表示北京时间的**执行日期**，预约的是它的次日。
任务如果错过 12:01，会跳过本次并继续安排次日。
同一执行日期的预约任务串行运行，并检查该日期是否已有成功完成的预约任务，避免正常重复执行。

验证模式 `probe_mode=true` 默认开启，只允许登录和预热，不允许提交预约；`probe_remaining` 为 1 或 2，验证到指定轮数即停止。
正式任务使用 `probe_mode=false`，会持续接续下一日。
另一个入口 **Manual reservation diagnostics** 仅供手动检查，默认不提交预约。

账号密码只在本仓库的 Actions Secrets 中，名称为 `USERNAMES`、`PASSWORDS`。从旧仓库迁移时使用目标仓库公钥密封加密，未记录明文。

## 调度恢复方法

如果所有日期任务都被人为取消，需要重新启动一次日期链。选择 Automatic reservation with waiting timers，
填写下一个希望执行的日期，使用 `timer-1m`，关闭 `probe_mode`；日期调度器会自动选择后续等待环境。
不要为同一日期反复启动多条正式链。取消当天预约任务不会取消此前已经排入的下一次任务；
需要完全停用时应禁用日期工作流并取消所有仍在等待或排队的日期任务。

适配 `reserve.chaoxing.com` 新版座位预约系统，支持滑块验证码自动识别，通过 GitHub Actions 定时自动抢座。

## 部署方式

### GitHub Actions（推荐）

1. **Fork 本仓库** 或直接使用
2. **修改 `config.json`**，填入你的预约信息（账号密码留空或用占位符）
3. **配置 Secrets**：在 Settings → Secrets and variables → Actions 中添加：
   - `USERNAMES`：你的学号
   - `PASSWORDS`：你的密码
4. 确认工作流文件位于仓库的默认分支；Fork 后在 Actions 页面启用工作流。
5. 自动运行使用上述等待计时器日期链；程序使用北京时间等待至 **12:00** 后预约次日座位，**12:01** 停止新的提交。
6. 手动运行前可用 `python main.py --action --check` 检查配置和 Secrets 是否齐全；此命令不会登录或预约。缺少 Secrets 或预约失败时，工作流会显示失败。
7. 2026-12-09 发现旧仓库 cron 未产生自动运行记录，重新启用、重新注册及独立仓库验证仍没有派发。因此切换至等待计时器日期链，验证以计时器自动放行以及 `github-actions[bot]` 自动接续的记录为准，不能用手动检查结果代替。

### 开放前准备与提交

正常启动时按北京时间执行以下流程：

| 时间 | 动作 |
| --- | --- |
| 约 11:35–11:45 | 服务端等待结束，先接续下一日，再启动正式预约任务并安装依赖 |
| 11:59:15 | 登录，提前加载验证码识别库 |
| 11:59:35 | 获取目标日期和房间的预约签名参数，同时建立预约服务器连接 |
| 11:59:45 | 尝试准备滑块验证结果，开放前失败时在剩余预算内最多尝试三次 |
| 12:00:00 起 | 直接使用仍有效的预热数据尝试提交；准备失败则补取 |
| 12:01 | 停止新的提交；正在进行的请求可能稍后返回 |

程序不会在开放前提交预约。验证码和签名在内存中分别最多缓存 20 秒、45 秒，
这是本地保守刷新上限，不代表服务端保证有效这么久；服务端拒绝时会清除并刷新。
网络超时后丢弃可能已被消费的验证码，重试轮次之间不会恢复最初的旧验证码。
网络请求的超时还会受剩余准备或预约时间限制。

日志会记录首次提交时间及距开放的毫秒数，供首次正式运行后评估实际速度。
离线测试中的时钟和网络响应均为模拟，不代表真实提交延迟或抢座成功率。
GitHub 调度、网络以及服务端验证码有效期仍可能影响结果，不能保证抢到固定座位。

### 本地部署

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python main.py            # 正式运行
```

如果不使用虚拟环境，请将上述命令中的 `python` 和 `pip` 替换为 `python3` 和 `python3 -m pip`。

如果 Homebrew Python 安装依赖时出现证书验证错误，可执行以下命令后重试安装：

```bash
export SSL_CERT_FILE="$(python3 -c 'import certifi; print(certifi.where())')"
python -m pip install -r requirements.txt
```

## 配置说明

本部署预约花津校区-花津2楼北-教师教育阅览室（房间 `11228`）的 `053` 号座位。
`date_times` 按实际用座日期指定时段，优先于每周安排。`last_use_date` 包含最后一个用座日，超过该日期即停止预约。云端在最后用座日的前一天执行最后一轮，不再派发下一天的任务。

`weekly_times` 和 `daysofweek` 均按实际使用日期的星期选择，预约次日时会自动提前一天运行：

| 使用日期 | 预约时段 |
| --- | --- |
| 周一、周二、周三 | 14:00–22:00 |
| 周四 | 10:00–22:00 |
| 周五 | 18:00–22:00 |
| 周六、周日 | 08:00–22:00 |

手动诊断工作流默认勾选 `check_only`，仅验证配置，不会提交预约；日期链的正式模式在目标执行日预约。
GitHub Actions 应启用在自己的 Fork 仓库。账号密码仅放在该仓库的 Actions Secrets 中，分别为 `USERNAMES` 和 `PASSWORDS`。

```json
{
    "reserve": [
        {
            "username": "xxxxxxxxxx",
            "password": "xxxxxxxxx",
            "time": ["08:00","22:00"],
            "roomid": "11228",
            "seatid": ["053"],
            "daysofweek": ["Monday","Tuesday","Wednesday","Thursday","Friday","Saturday","Sunday"]
        }
    ]
}
```

## 关键参数（main.py）

```python
SLEEPTIME = 0.15       # 抢座间隔（秒）
STARTTIME = "12:00:00" # 北京时间开始预约
ENDTIME = "12:01:00"   # 截止时间（学校开放时间+1分钟）
ENABLE_SLIDER = True   # 滑块验证码
MAX_ATTEMPT = 100      # 单个座位每轮最大重试次数（受截止时间限制）
RESERVE_NEXT_DAY = True # 预约次日；False 为当天
LOGIN_LEAD_SECONDS = 45      # 开放前登录
PARAMETER_LEAD_SECONDS = 25  # 开放前准备预约参数
CAPTCHA_LEAD_SECONDS = 15    # 开放前准备验证码
```

## License

MIT
