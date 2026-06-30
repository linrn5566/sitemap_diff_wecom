# Site Bot

一个支持**企业微信群机器人 Webhook**推送的站点监控工具。每小时自动检查 sitemap 更新，发现新增 URL 后推送到企业微信群。

同时保留对 Telegram / Discord 的可选向后兼容。

## 环境要求

- Python 3.10+
- pip
- virtualenv

## 安装步骤

1. 克隆项目
```bash
git clone [项目地址]
cd site-bot
```

2. 创建并激活虚拟环境
```bash
# 创建虚拟环境
python -m venv venv

# Windows激活虚拟环境
venv\Scripts\activate

# Linux/Mac激活虚拟环境
source venv/bin/activate
```

3. 安装依赖
```bash
pip install -r requirements.txt
```

4. 配置环境变量
```bash
# 复制环境变量示例文件
cp env.example .env

# 编辑.env文件，填入企业微信 Webhook URL
```

### 环境变量说明

必填配置:
- `WECOM_WEBHOOK_URL`: 企业微信群机器人 Webhook URL
  - 获取方式：企业微信 PC 端 → 群聊 → 群设置 → 群机器人 → 添加机器人 → 复制 Webhook 地址

可选配置（向后兼容）:
- `TELEGRAM_BOT_TOKEN`: Telegram 机器人 token
- `TELEGRAM_TARGET_CHAT`: Telegram 消息发送目标
- `DISCORD_TOKEN`: Discord 机器人 token

## 使用方式

### 守护模式（定时监控）

直接运行主程序，每小时自动检查所有订阅的 sitemap 更新并推送到企业微信群：

```bash
python site-bot.py
```

使用启动脚本（Linux）:

```bash
chmod +x restart.sh
./restart.sh
```

### CLI 模式（交互式管理）

企业微信 Webhook 是单向推送，不支持在群内发命令。使用 CLI 管理订阅：

```bash
# 查看所有监控的 sitemap
python site-bot.py list

# 添加新的 sitemap 监控
python site-bot.py add https://example.com/sitemap.xml

# 删除 sitemap 监控
python site-bot.py del https://example.com/sitemap.xml

# 手动触发关键词汇总推送
python site-bot.py news
```

## 日志查看

程序运行日志直接输出到控制台。使用 restart.sh 启动时日志输出到：

```bash
tail -f /tmp/site-bot.log
```

## 目录结构

```
project/
├── apps/                 # 应用入口层
│   ├── wecom_bot.py     # 企业微信 Webhook 客户端 + 定时任务
│   ├── telegram_bot.py  # Telegram 机器人（可选）
│   └── discord_bot.py   # Discord 机器人（可选）
├── core/                 # 核心配置层
│   └── config.py        # 配置文件处理
├── services/            # 具体服务层
│   └── rss/             # RSS 服务实现
│       ├── commands.py  # 通知逻辑 + CLI 命令
│       └── manager.py   # Sitemap 下载/比较/管理
├── storage/             # 数据存储层（运行时自动创建）
└── site-bot.py          # 主程序入口
```

## 监控功能说明

1. 添加 sitemap 后，程序会：
   - 立即下载并保存 sitemap 文件
   - 推送 sitemap 文件到企业微信群
   - 如有新的 URL，会列出新增内容
2. 定时任务会：
   - 每小时检查一次所有订阅的 sitemap
   - 自动对比并发现新增的 URL
   - 将更新内容推送到企业微信群
   - 发送关键词汇总（按域名分组）

## 企业微信 Webhook 限制

- 每个机器人每分钟最多发送 20 条消息
- 文本消息上限 2048 字节，Markdown 消息上限 4096 字节（超长自动分段）
- 文件发送需先上传素材（自动处理）
- 请妥善保管 Webhook URL 中的 key，泄露后他人也可向群内发送消息

## 注意事项

1. 确保 .env 文件中配置了正确的 WECOM_WEBHOOK_URL
2. 企业微信需要先注册账号（个人可免费注册）
3. 首次运行时需要创建虚拟环境并安装依赖
4. 如需同时使用 Telegram/Discord，安装对应依赖后在 .env 中配置 token
