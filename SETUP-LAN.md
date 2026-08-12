# 公司公用机 · 环境安装与启动

适用：Windows 10/11，局域网多人通过 `http://本机IP:8000/` 访问。

---

## 一、需要先装好的软件（管理员装一次即可）

下面两种方式二选一即可。**推荐命令行（winget）**，Windows 10/11 一般自带。

### 方式 A：PowerShell 下载官方安装包（无 winget 时用这个）

**以管理员身份**打开 PowerShell，复制整段执行：

```powershell
$ErrorActionPreference = "Stop"
$td = Join-Path $env:TEMP "geo-runtime-setup"
New-Item -ItemType Directory -Force -Path $td | Out-Null

# Python 3.12（64 位）
$py = Join-Path $td "python-3.12.10-amd64.exe"
Invoke-WebRequest -Uri "https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe" -OutFile $py
Start-Process -FilePath $py -ArgumentList "/quiet","InstallAllUsers=1","PrependPath=1","Include_test=0" -Wait

# Node.js 20 LTS（64 位 MSI）
$node = Join-Path $td "node-v20.19.0-x64.msi"
Invoke-WebRequest -Uri "https://nodejs.org/dist/v20.19.0/node-v20.19.0-x64.msi" -OutFile $node
Start-Process msiexec.exe -ArgumentList "/i `"$node`" /qn" -Wait

Write-Host "安装完成。请关闭 PowerShell，重新打开后再执行："
Write-Host "  python --version"
Write-Host "  node --version"
```

装完必须**新开一个终端**，PATH 才会生效。

若公司网络拦截下载，改用下面「方式 B」在能上网的电脑下载安装包，拷到公用机双击安装。

### 方式 B：官网安装包（图形界面）

#### 1. Python 3.12+

下载页：https://www.python.org/downloads/windows/

安装时勾选：**Add python.exe to PATH**

#### 2. Node.js 20 LTS

下载页：https://nodejs.org/zh-cn/download

选 Windows 安装包（LTS）。

验证：

```powershell
python --version
pip --version
node --version
npm --version
```

---

## 二、拿到项目代码

**方式 A：解压我们打的 zip** 到例如：

`D:\apps\geo_one_stop_platform`

**方式 B：Git 克隆**

```powershell
cd D:\apps
git clone https://github.com/yanglijun-ly/geo_one_stop_platform.git
cd geo_one_stop_platform
git checkout develop
```

---

## 三、一键准备依赖（推荐）

在项目根目录双击或运行：

```powershell
cd D:\apps\geo_one_stop_platform
.\setup-lan.bat
```

脚本会：创建虚拟环境、安装 Python 依赖、安装 Playwright Chromium、复制 `.env`。

若不想用脚本，可手动执行下面「四」。

---

## 四、手动安装命令（PowerShell）

在**项目根目录**执行：

```powershell
# 1) Python 虚拟环境
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2) 后端依赖
pip install -U pip
pip install -r backend\requirements.txt

# 3) 浏览器内核（发文 / GEO 必需）
python -m playwright install chromium

# 4) 环境变量文件
copy .env.example backend\.env

# 5) 前端依赖（首次 build 也需要）
cd frontend
npm install
cd ..
```

然后用记事本打开 `backend\.env`，至少修改：

```env
SECRET_KEY=请改成一长串随机字符
APP_HOST=0.0.0.0
APP_PORT=8000
CORS_ALLOW_LAN=true
SERVE_FRONTEND=true
```

生成随机密钥可用：

```powershell
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

---

## 五、防火墙放行（公用机）

以管理员 PowerShell：

```powershell
New-NetFirewallRule -DisplayName "GEO One-Stop 8000" -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow
```

或在「Windows 安全中心 → 防火墙 → 高级设置」中添加入站规则：TCP **8000**。

---

## 六、启动服务

```powershell
cd D:\apps\geo_one_stop_platform
.\start-lan.bat
```

首次会 `npm run build` 再启动后端。看到类似日志：

- `局域网访问（推荐）：http://192.168.x.x:8000/`

### 本机

浏览器打开：http://127.0.0.1:8000/

### 同事（同一公司网）

浏览器打开：`http://公用机局域网IP:8000/`  
（在公用机上 `ipconfig` 看「IPv4 地址」）

每人自己注册账号后使用。

---

## 七、平台「登录」注意

点配置中心里的「登录」时，Chromium 窗口会出现在**公用机屏幕**上，需要有人在那台电脑前完成扫码/验证码。完成后其他人可在各自电脑上继续发文/观测。

---

## 八、常用检查命令

```powershell
# 本机 API 是否通
curl http://127.0.0.1:8000/health

# 看本机局域网 IP
ipconfig | findstr IPv4

# 看 8000 是否在听
netstat -ano | findstr ":8000"
```

---

## 九、卸载 / 清体积（可选）

不需要迁走时，可删这些大目录（会丢登录态与本地库）：

- `.venv`
- `frontend\node_modules`
- `frontend\dist`
- `backend\data`
