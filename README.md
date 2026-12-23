# MC 原版一键开服器

面向 Windows 的 **Minecraft Java 版原版一键开服与离线联机工具**，适配 **Radmin VPN** 虚拟局域网，帮房主和朋友省去繁琐的命令行、Java 环境配置和端口映射折腾。

> 当前版本：**v1.3.0**（仅支持 Windows 10 / 11，64 位）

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
- **32 线程并发分段下载 + 自动切源**：
  - 针对 `BMCLAPI 国内镜像` 与 `Mojang 官方源` 并发测延迟择优；
  - `BMCLAPI` 采用单次 302 跳转锁节点策略，避免触发短时限流；
  - 大文件（`server.jar`、便携版 `JRE`、`client.jar`）启用 32 线程 HTTP `Range` 并发下载（`requests.Session` 连接池复用 + SHA1 校验），探测失败秒切备用源，低速（`< 1 MB/s`）自动换源。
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
   打开 `MC-Quick-Server-v1.3.0.exe`，新建或选择存档后点击「一键启动服务器」。若朋友连不上，点左侧「联机设置 → 一键放行防火墙」。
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
python mc_webview_app.py

# 3. 打包单文件 EXE（Windows PowerShell）
pyinstaller --noconfirm --onefile --windowed --icon="ui\app.ico" --add-data="ui;ui" --collect-data="minecraft_launcher_lib" --exclude-module=numpy --hidden-import=pystray._win32 --exclude-module=pygments --exclude-module=scipy --exclude-module=matplotlib --exclude-module=pandas --exclude-module=pygame --exclude-module=IPython --exclude-module=pytest --name="MC-Quick-Server-v1.3.0" mc_webview_app.py
```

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
