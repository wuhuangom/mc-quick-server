<p align="center">
  <img src="docs/images/logo.svg" width="84" alt="MC 原版一键开服器" />
</p>

<h1 align="center">MC 原版一键开服器</h1>

<p align="center">
  面向 Windows 的 Minecraft Java 版原版一键开服、内置离线客户端与 Radmin VPN 联机工具
</p>

<p align="center">
  <a href="https://github.com/wuhuangom/mc-quick-server/releases/latest"><img src="https://img.shields.io/github/v/release/wuhuangom/mc-quick-server?label=%E6%9C%80%E6%96%B0%E7%89%88%E6%9C%AC&color=10b981" alt="最新版本" /></a>
  <a href="https://github.com/wuhuangom/mc-quick-server/actions/workflows/release.yml"><img src="https://img.shields.io/github/actions/workflow/status/wuhuangom/mc-quick-server/release.yml?branch=main&label=%E8%87%AA%E5%8A%A8%E6%9E%84%E5%BB%BA" alt="自动构建" /></a>
  <img src="https://img.shields.io/badge/%E5%B9%B3%E5%8F%B0-Windows%2010%20%7C%2011%2064--bit-0ea5e9" alt="Windows 10/11 64-bit" />
  <a href="LICENSE"><img src="https://img.shields.io/github/license/wuhuangom/mc-quick-server?label=%E5%BC%80%E6%BA%90%E5%8D%8F%E8%AE%AE" alt="MIT License" /></a>
</p>

<p align="center">
  <a href="https://github.com/wuhuangom/mc-quick-server/releases/latest"><b>下载最新版</b></a> ·
  <a href="#界面预览">界面预览</a> ·
  <a href="#快速使用3-步联机">3 步快速联机</a> ·
  <a href="#从源码运行与打包">从源码运行</a>
</p>

---

> 当前版本：**v1.4.2**（仅支持 Windows 10 / 11，64 位）

## 界面预览

### 服务器控制台（实时监控、TPS 测量、一键开服/安全关服与指令补全）
![服务器控制台](docs/images/screenshot-console.png)

### 规则、白名单与定时自动备份回档
![规则与备份](docs/images/screenshot-rules.png)

### 内置原版离线客户端（口令直连与进服检测）
![启动游戏](docs/images/screenshot-client.png)

## v1.4.2 存档保护与部署优化

- 备份、导入、回档和世界大小统计跟随实例内的单层 `level-name` 目录。导入前生成可回档的 ZIP，删除实例时一并保留旧版导入副本。发现多个候选世界会提示重新选择。
- 备份完成后校验 ZIP 并刷新列表，显示进度、可用空间、最近自动备份和失败原因。隔离定时任务异常，修复损坏回档的二次报错和聊天误触发保存确认。
- 扫描已有服务器时读取原端口、验证模式与核心版本。未知版本可在配置中补填。保留本地核心，切换前确认，旧核心存放于 `backups/cores`。修复保存失败导致配置不一致的问题。
- 支持单独取消部署，服务器初始堆调整为 1 GB，最大堆沿用所选内存。统一邀请口令、游戏直连和联机检测的地址校验。
- 缓存已安装版本和在线版本列表，减少后台轮询。自动模式并发请求版本源，大文件下载自适应调节并发。修复下载残留清理和客户端线程启动失败后无法退出的问题。

## v1.4.1 稳定性与细节修复

- **欢迎语（MOTD）与配置安全加固**：修复反斜杠 `\` 未转义导致 Java 解析 `server.properties` 崩溃或吞掉下一行配置的问题；读取配置兼容 UTF-8 BOM 与旧版 GBK/GB18030 编码，不再乱码或误报损坏；合法低视距允许设为 `2`。
- **防止玩家聊天伪造在线名单与崩溃横幅**：日志解析剥离系统日志头并跳过 `<玩家名>` 等公屏聊天行，杜绝恶意聊天污染「在线玩家 & OP」列表或误弹崩溃修复横幅。
- **内置客户端诊断与兼容性升级**：合并捕获游戏 `stdout/stderr`，闪退时可在客户端日志看到真实报错原因；支持 `23w14a+` 周快照与 IPv6 自动直连；补齐 `1.7.10` 等老版本 `virtual/legacy` 音效映射与中文路径纯 ASCII `natives` 临时目录；过滤 Windows x64 冗余 `arm64/x86` 运行库，并在下载结束时统一关闭连接池。
- **下载、防火墙与更新体验修复**：UAC 取消授权不再虚假提示“放行成功”；Radmin 进程改用 `tasklist` 快速检测避免冷启动误判，局域网 IP 过滤虚拟网卡；更新下载支持取消、杀软扫描锁 `PermissionError` 短重试，并在 `asset.digest` 尚未生成时回退提取正文 SHA-256；自动内存给 8GB 电脑现代原版服保底 `2 GB`。
- **前端界面与交互修复**：修复默认「极简白」主题下控制台标题隐形与红/黄按钮变灰白；修复「启动游戏」联机地址框被轮询覆盖无法粘贴、已装版本列表重绘吞点击、复制口令优先用了历史残留 IP、删除确认框标题被污染及中文输入法回车误发半截指令；导入本地存档前增加二次确认提示；新增 `--self-check` 打包后启动自检。

## v1.4.0 更新说明

- **GitHub Actions 自动测试与自动发版**：新增 CI/CD 工作流，每次推送 `main` 自动跑全套单元测试；推送 `v*` 标签自动核对版本号、打包单文件 EXE、计算 SHA-256 并发布正式 GitHub Release。
- **修复离线角色 UUID 算法不一致**：内置客户端启动现已与 Java 版服务端对齐，使用标准 `MD5("OfflinePlayer:" + 角色名)` 生成离线 UUID，导入单人存档到离线服不再丢失背包与位置。
- **支持编辑已有存档配置**：控制台顶部与「存档管理」卡片新增「配置」按钮，停服后可随时修改显示名称、内存/自动内存、端口及正版/离线验证开关。
- **客户端支持取消下载 & 更新下载显示实时进度条**：内置客户端下载资源过程中可点击「取消下载」安全中止（已下完文件保留）；软件自身更新下载改用流式 SHA-256 校验并在弹窗中显示实时百分比与已下载大小。
- **并发安全与边界加固**：服务端 `stdin` 写入统一加锁避免指令并发冲突；修复「出生点保护半径」清空保存时的崩溃；拦截 Windows 保留设备名与超长存档目录名；`open_url` 仅允许 `http/https` 链接；托盘退出先唤回主窗口避免确认弹窗被隐藏；前端剩余原生 `confirm()` 全部替换为软件内自定义弹窗。

## v1.3.2 离线服白名单修复

- 兼容 Java 版 26.3 起的白名单默认值。已有离线服配置缺少 white-list 时，开服器会补写 false。已经写明的开启、关闭和强制执行设置保持原样。
- 遇到「你不在此服务器的白名单中」时，请房主打开「规则与备份 → 进服白名单」。开服完成后，输入好友的游戏角色名并添加，再让好友重新连接。也可点击名单中的名字移除玩家。
- 如果旧服务器已有 white-list=true，升级不会自动关闭。仅在可信好友网络内，房主可以确认关闭白名单。离线模式不能验证玩家的正版账号身份。
- 开关支持停服时保存和运行时修改，离线服按区分大小写的角色名计算离线 UUID，修改前将原名单备份为 whitelist.json.bak，再通知服务端重载。正版验证服使用原版名单命令。关闭白名单不会清空已有名单。

## v1.3.1 稳定性更新

- 重复打开同一用户配置下的新版会唤回已有窗口。退出后记住所选存档、普通窗口大小和位置。
- 服务器运行或部署时，退出前询问确认。备份、回档、客户端准备或更新下载期间暂缓退出。关服超时保留控制台。
- 修复 Windows Java 入口转发导致的内存读数偏低。客户端与服务器安装同一 Java 时共用安装流程，验证后再启用。
- 下载、配置保存和世界导入先写入临时位置。导入失败时保留旧世界。官方核心在成功校验并记录后，可在版本详情请求失败时校验本地文件再复用。
- 数据盘剩余空间低于 3 GB 时提醒。「设置与工具」提供下载残留清理，只清理已知下载目录中的临时分片，请先结束相关任务。
- 联机继续使用局域网或 Radmin VPN。升级前请安全关服，保留原程序和世界备份。

## v1.3.0 新功能

- **启动器更新**　启动后在后台查询 GitHub Releases 的最新正式版，可在「设置与工具」关闭、手动检查或跳过。点击下载后，程序会核对发布附件大小与 SHA-256，并单独保存到用户目录的 Downloads/MC-Quick-Server。安全关服、退出旧版后再运行新版。若需回退，关闭新版再打开保留的旧程序。更新不替换服务器核心。
- **服务器监控**　控制台每两秒采样当前 Java 进程的 CPU、内存、运行时长和已知在线人数。CPU 按整机归一化，进程工作集含堆外内存，可能超过 Java 堆上限。世界大小每分钟统计一次，仅统计 world。人数来自服务端日志，可点刷新更新名单。
- **TPS 测量**　开服完成后点「测量」。启动器间隔约五秒发送两次 time query gametime，用返回的游戏刻差除以实际间隔。计数不支持、响应超时或无法解析英文回显时显示暂无数据。测量值保留一分钟。
- **自动内存**　新服和客户端可选择自动分配。启动时结合物理内存、当前可用量、已启动实例的分配和游戏版本估算。已有服务器沿用原配置，手动选择优先。
- **联机指南与诊断**　首次设置后显示指南，控制台可重新打开。房主在联机设置运行本机体检，朋友在启动游戏页面填写地址、版本和角色名后点进服检测。状态查询不代表一定能登录，远程名单可能不完整。
- **系统托盘**　标题栏下箭头可隐藏到托盘。点击托盘图标恢复，右键可安全关服并退出。联机仍使用原有局域网或 Radmin VPN。

## v1.2.1 存档与升级说明

- 删除服务器时，已有备份会移至数据目录的 `backups/<服务器名>_<唯一编号>/`。要恢复，先新建服务器，再把 ZIP 复制到该服务器的 `backups` 目录，在回档页选择它。
- 回档前先解压检查，再创建保护备份。请预留解压和备份所需的磁盘空间。
- 更换数据目录前，请先关闭游戏和服务器并等待后台任务完成。启动客户端时会校验文件，按需补齐下载。

## 主要功能

- **一键下载并开服**：自动获取官方原版版本清单与 `server.jar`，自动识别版本所需的 Java 大版本（Java 8 / 17 / 21 / 25 等），优先复用本机 Java，缺失时自动下载便携版 JRE。
- **内置原版离线客户端**：无需额外安装启动器，填入 3~16 位英文/数字/下划线角色名即可下载并启动对应原版游戏；支持「复制口令给朋友」与「粘贴口令自动填」一键直连。
- **最高 32 线程并发分段下载 + 自动切源**：
  - 针对 `BMCLAPI 国内镜像` 与 `Mojang 官方源` 并发测延迟择优；
  - `BMCLAPI` 采用单次 302 跳转锁节点策略，避免触发短时限流；
  - 大文件（`server.jar`、便携版 `JRE`、`client.jar`）启用最高 32 线程 HTTP `Range` 并发下载（`requests.Session` 连接池复用 + SHA1 校验），探测失败秒切备用源，低速（`< 1 MB/s`）自动换源。
- **联机辅助**：
  - 自动检测 Radmin VPN（`26.x.x.x`）IP 与 Windows 防火墙状态，支持一键 UAC 放行端口；
  - 可视化中文游戏规则与 `server.properties` 设置（运行中热生效，自动适配 MC `1.21.11+ / 26.x` 新版 `snake_case` 规则名与旧版规则名，中文欢迎语 MOTD 自动转义防乱码）；
  - 定时自动热备份（可按间隔与保留份数自动清理旧包）+ **一键安全回档**（回档前自动关服留底防翻车）；
  - **13 类离线崩溃智能诊断横幅 + 一键自愈修复**（自动换空闲端口、恢复 Java、调内存、清残留锁、修损坏 JSON 等）；
  - 内置一键联机体检、导入本地存档（自动备份旧存档）、安全关服（`stop`）、在线玩家 OP 管理、中文指令补全与排错报告导出；
- 新建配置默认关闭白名单，更新已有配置时保留房主的白名单选择。

## 快速使用（3 步联机）

1. **安装并连入同一个 Radmin VPN 房间**（房主和朋友都要装）  
   房主点「网络 → 创建网络」，朋友点「网络 → 加入网络」输入同一房间名和密码。
2. **房主一键开服**  
   打开 `MC-Quick-Server-v1.4.2.exe`，新建或选择存档后点击「一键启动服务器」。若朋友连不上，点左侧「联机设置 → 一键放行防火墙」。
3. **直接启动游戏进服**  
   点左侧「启动游戏」，填写角色名。房主可点「复制口令给朋友」，朋友复制后点「粘贴口令自动填」，最后点「一键下载并启动游戏」即可自动直连。

## 相关第三方软件官方链接

本仓库不重新分发闭源第三方安装包，如有需要请从官方渠道下载：

- **Radmin VPN**（免费虚拟局域网）：https://www.radmin-vpn.com/cn/
- **HMCL 启动器**（如需微软正版账号登录）：https://github.com/HMCL-dev/HMCL/releases
- **Eclipse Adoptium OpenJDK 21**（备用 Java 环境）：https://adoptium.net/temurin/releases/?version=21

## 从源码运行与打包

```powershell
# 1. 安装依赖
pip install -r requirements.txt

# 2. 直接运行源码
# 使用 Python 3.12
python mc_webview_app.py

# 3. 本地打包单文件 EXE（Windows PowerShell）
pyinstaller --noconfirm --onefile --windowed --icon="ui\app.ico" --add-data="ui;ui" --collect-data="minecraft_launcher_lib" --exclude-module=numpy --hidden-import=pystray._win32 --hidden-import=PIL.IcoImagePlugin --hidden-import=PIL.PngImagePlugin --exclude-module=pygments --exclude-module=scipy --exclude-module=matplotlib --exclude-module=pandas --exclude-module=pygame --exclude-module=IPython --exclude-module=pytest --name="MC-Quick-Server-v1.4.2" mc_webview_app.py
```

> 推送 `vX.Y.Z` 格式的 Git 标签后，GitHub Actions 会自动运行测试、校验版本号、打包 EXE 并发布对应 Release。

## 测试

在项目目录执行 `python -m unittest discover -v`。自动化测试使用临时数据目录和本机回环地址，无需启动 Minecraft。

## 文件说明

- `mc_webview_app.py`：桌面窗口主入口（`pywebview` + DPI 自适应启动进度条）
- `mc_quick_server.py`：开服核心逻辑、多源并发下载器、Java 管理、防火墙与存档管理
- `mc_client.py`：内置原版离线客户端启动器（基于 `minecraft-launcher-lib 8.0`）
- `ui/index.html`、`ui/app.ico`：离线前端界面与图标
- `test_mc_connect.py`：可选的 MC 服务器握手连通性自检脚本

## 免责声明

- 本项目为非官方开源小工具，与 Mojang AB / Microsoft 无任何关联。
- 内置客户端仅提供离线模式用于**朋友私服 / 虚拟局域网联机体验**，请支持并购买 Minecraft 正版。
- 使用本工具产生的存档与配置均保存在本地，关服时请尽量使用界面内的「安全关服（stop）」。

## 开源协议

基于 [MIT License](LICENSE) 开源。
