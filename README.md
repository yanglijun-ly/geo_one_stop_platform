# GEO 一站式平台

面向 **生成式引擎优化（GEO）** 的开源内容闭环工具：用 AI 写稿 → 多平台一键分发 → 再回到各大 AI 回答里观测品牌表现，形成「生产—投放—反馈」闭环。

> **说明**：本项目为工作之余开发与维护，功能与稳定性仍在持续打磨。存在问题欢迎及时反馈，也欢迎引用或维护本项目。  
> **交流邮箱**：[1179069826@qq.com](mailto:1179069826@qq.com)

仓库地址：https://github.com/yanglijun-ly/geo_one_stop_platform

---

## 能做什么

### 1. AI 生文

- 按主题 / 关键词生成文章，支持**流式**与非流式输出
- 多套大模型配置（OpenAI 兼容协议：百炼、DeepSeek、Kimi、通义、豆包、智谱、本地 Ollama 等）
- 提示词模板管理、变量渲染；文章库编辑、版本存档与回滚
- AI 二次改写；推理模型思维链与正文分流展示
- Word 导入 / 导出，方便与既有文稿流转

### 2. 自动发文

定稿后勾选平台一键投递，默认**直接发布**（也可改存草稿）。已接入例如：

| 平台 | 说明 |
| --- | --- |
| 网易号 | 浏览器登录 + 编辑页投递，支持正文插图与封面 |
| 今日头条 | 浏览器登录 + 后台投递 |
| 搜狐号 | 浏览器登录 + 编辑页投递 |
| TapTap | 创作者中心长帖 / 图文，封面与正文图需走官方上传 |
| 百家号 | 内部接口优先，失败回落页面操作 |
| B 站专栏 | 创作中心草稿 / 发布接口 + DOM 回落 |
| 知乎 | 专栏草稿 / 发布接口 + DOM 回落 |
| 一点号 | 浏览器编辑页投递 |

账号在「配置中心 → 发布平台账号」维护：半自动登录（自动填表，验证码 / 滑块人工完成一次），之后登录态本地复用。发文任务异步排队，**同类最高并发 10**，超出依次处理。

### 3. GEO 观测

- 向多个 AI 网页版（如通义、豆包、元宝等，见 `channels.yaml`）批量提问
- 抓取回答后用大模型抽取品牌排名、提及与情感，汇总报告
- 通道登录态按平台隔离；同通道串行、不同通道可并行
- 选择器配置可热重载，便于应对页面改版

### 4. 配置与运维能力

- 模型、提示词、发布账号、GEO 通道、图片库统一在配置中心管理
- API Key / 密码等敏感字段加密落库、接口脱敏回显
- 发文 / GEO / AI 生文分池限流，保护本机资源稳定
- 失败截图落在 `backend/data/screenshots/`，便于排查

---

## 技术栈

| 层 | 选型 |
| --- | --- |
| 后端 | FastAPI + SQLAlchemy 2.0（异步）+ SQLite + Pydantic v2 |
| 前端 | React 19 + TypeScript + Vite + Ant Design 5 + TanStack Query |
| 大模型 | OpenAI 兼容 `/v1/chat/completions`，多 Profile 可切换 |
| 浏览器 | Playwright 持久化 Context（登录态 / GEO 抓取 / 部分发文） |
| 任务 | 进程内 asyncio 队列（发文 / GEO / 生文各自限流） |

---

## 目录结构（简要）

```
geo_one_stop_platform/
├── backend/
│   ├── app/
│   │   ├── main.py              FastAPI 入口
│   │   ├── api/v1/              HTTP 路由
│   │   ├── services/
│   │   │   ├── llm/             模型客户端与提示词
│   │   │   ├── publish/         各平台发布器
│   │   │   ├── geo/             GEO 抓取与分析
│   │   │   └── task_runner.py   并发队列
│   ├── data/                    数据库 / 登录态 / 截图（gitignore）
│   └── requirements.txt
├── frontend/                    Web 控制台
├── .env.example
└── README.md
```

---

## 快速开始

### 环境要求

- Python 3.12+
- Node.js 20+

### 后端

```bash
python -m venv .venv
.\.venv\Scripts\Activate.ps1        # Windows PowerShell
pip install -r backend/requirements.txt
python -m playwright install chromium

cd backend
copy ..\.env.example .env           # 务必修改 SECRET_KEY
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

> Windows 上建议**不要**加 `--reload`（与 Playwright 事件循环不兼容时易出问题）。

API 文档：http://127.0.0.1:8000/docs

### 前端（仅本机开发调试）

```bash
cd frontend
npm install
npm run dev
```

打开 http://127.0.0.1:5173 （Vite 已将 `/api`、`/uploads` 代理到 8000）。

---

## 公司公用机 + 局域网多人使用（推荐）

把服务装在一台**常开的公司电脑**上，同事用浏览器访问该机局域网地址即可。每人注册自己的账号，数据按用户隔离。

### 一次性准备（在公用机上）

1. 安装 Python 3.12+、Node.js 20+
2. 拉取/解压源码后：
   ```bash
   python -m venv .venv
   .\.venv\Scripts\pip install -r backend\requirements.txt
   .\.venv\Scripts\python -m playwright install chromium
   copy .env.example backend\.env
   ```
3. 编辑 `backend\.env`：改掉 `SECRET_KEY`；确认 `APP_HOST=0.0.0.0`、`CORS_ALLOW_LAN=true`、`SERVE_FRONTEND=true`
4. **Windows 防火墙**放行入站 TCP `8000`
5. 双击运行根目录 **`start-lan.bat`**（会构建前端并以单端口启动）

### 同事怎么访问

1. 在公用机上看启动日志里的「局域网访问」地址，或在该机执行 `ipconfig` 查看 IPv4
2. 浏览器打开：`http://192.168.x.x:8000/`（换成实际 IP）
3. 各自**注册/登录**后使用；模型 Key、发文账号按人配置

### 关于「登录」弹窗

配置中心点「登录」时，有头浏览器开在**公用机屏幕**上，需要有人在那台电脑前完成扫码/验证码。完成后登录态留在公用机，同事远程发文/观测可继续用（无头）。

### 开发态双端口（可选）

若暂不 build 前端：后端 `0.0.0.0:8000` + `npm run dev`（已默认 `--host 0.0.0.0`），同事访问 `http://IP:5173`。生产公用机仍建议用 `start-lan.bat` 单端口方案。

---

## 首次使用建议

1. **配置中心 → 模型配置**：测试连通；可配多套并设默认。
2. **AI 生文**：生成 → 编辑 → 入库文章库。
3. **发布平台账号**：保存后点「登录」，完成验证码 / 滑块。
4. **自动发文**：选文章、勾平台、按需调封面等选项后发送；在「发布记录」看结果。
5. **GEO 通道登录** → **新建观测**：填品牌与问题后开跑。

---

## 使用注意

- 各媒体后台与 AI 网页**频繁改版**，选择器或投递流程可能需要本地微调；失败请先看截图与任务日志。
- 请遵守各平台用户协议与内容规范；自动化发文 / 抓取仅建议用于自有账号与合规场景。
- `.env`、`backend/data/`、浏览器登录态**不要提交到公开仓库**。
- 发布账号请在「配置中心」自行添加；`default_accounts.py` 默认预置列表为空，勿把真实账密写进仓库。

---

## 设计要点（摘录）

- **发布器抽象**：差异收在 `Publisher` 子类；前端表单由 `credential_fields` / `option_fields` 驱动。
- **登录半自动**：自动填表，验证交给人，登录态持久化后可无头复用。
- **GEO 选择器 YAML 化**：改版时改配置热重载，避免整包发版。
- **同通道串行**：同一 Playwright profile 不可并发打开。

---

## 反馈与交流

本项目为工作之余开发与维护，功能与稳定性仍在持续打磨。存在问题欢迎及时反馈，也欢迎引用或维护本项目。若你在使用中遇到 Bug、有改进想法，或希望交流 GEO / 自动化发文实践：

- 邮箱：**1179069826@qq.com**
- 也可在 GitHub 仓库提 Issue

若对你有帮助，点个 Star 就是最大的鼓励。

---

## 许可证

若仓库根目录后续补充 `LICENSE` 文件，以该文件为准；未声明前请遵循开源社区惯例合理使用，商用前建议邮件沟通确认。
