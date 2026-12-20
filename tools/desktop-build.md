# SoloSub 桌面构建与交接

## 单一版本来源

每次发布只在 `solosub/__init__.py` 修改一次 `__version__`。运行 `tools/desktop_release.py` 会同步 Windows 启动器和 CEP 清单版本，用发行白名单生成一份不含任何个人素材、模型权重、密钥、输出目录和本地路径的源码包。Windows 和 macOS 都消费这一版本。跨平台界面、音轨选择、模型调用、项目、审校、对轴、播放器和导出均修改 `solosub/` 内原文件。操作系统适配集中在 `distribution.py`、凭据服务、系统打开文件和 CEP 路径。不要在应用包内改业务代码。

## 维护者的一次构建

准备好 Windows 构建缓存和 WSL Ubuntu 中的跨编译工具后，在项目根目录执行以下命令。构建不上传文件，不发布仓库。

```powershell
.\.venv\Scripts\python.exe -B tools/desktop_release.py --target all --out outputs/release --win-cache "D:\cache"
```

只出 Mac 时使用 `--target macos`，或者只构建 `macos-arm64` 和 `macos-x86_64` 中的一种。只出 Windows 使用 `--target windows`。Windows 主机可用 `--distro` 选 WSL 发行环境。`--mac-work` 指向构建缓存目录，`--mac-env` 指向维护者自己创建的构建环境脚本，两个都是构建机内路径。默认直接使用其 PATH。签名工具来自 Windows 缓存的 `ZXPSignCmd.exe`，签名结果必须与插件文件逐一匹配。已经有同版签名面板时，Mac 构建可用 `--panel` 指向它。

构建时使用 MSVC 14.50 稳定版，运行库最低版本为 14.50.35717.0。提升工具集时同步检查 SetupInstaller.cs 的 RuntimeReady 和干净系统安装。安装包不复制 VC 运行库。公开 Windows 候选需逐项检查安装器、程序源码和 Windows 第三方组件源码附件，三者同版本分开提供。Windows 包继续走 `tools/package_windows.py` 的独立安装验证。Mac 依赖清单在 `tools/desktop-runtime.lock.json`，固定 CPython 3.12.16、Qt 6.9.3 的 Mac 轮子、媒体和密钥组件的下载地址和摘要。当前的 macOS 下限 14.0 是根据包内实际 Mach-O 文件核对的。依赖升级后必须再次核对，不能只看 wheel 文件名。两个 Mac 架构共用一个 `tools/package_mac.py`，只选择对应架构的原生依赖。macOS 的程序入口是 `tools/desktop_main.c`，只初始化内嵌 Python 并转交 `solosub/desktop.py`，不在这里写业务逻辑。

跨编译机需要 Python 3.10+、requests、Rust、Zig 0.14.1 和 cargo-zigbuild 0.25.1。安装 Rust 的 `aarch64-apple-darwin` 与 `x86_64-apple-darwin` 目标。Mac 本机编译可直接用 Apple clang、Rust、codesign。若在 Mac 上启动总入口，还需要运行图标渲染所需的 PySide6。编译器和缓存仅用于构建，用户无需安装。桌面安装包通过同一 CPU 组件执行单稿、双稿与发音核对，无需再额外打包 OneAsr CLI。源码安装仍可使用上游工具。Windows 版先按同版本 components.zip 中 BUILD.md 生成 media 缓存。

## 验收

核对 dist 下的 `SHA256SUMS.txt` 以及 checks 下两个 JSON 报告。报告记录源码摘要、独立架构、装载路径、Mach-O 最低系统版本、签名页和文件资源摘要。两个 Mac 报告的 source 值必须相同。跨编译环境不能替代 Apple 真机测试。临时签名用于本机内测，不是 Developer ID 公证。公开前仍需在 macOS 完成启动、本地凭据复用、手动迁移旧会话、麦克风、仅对轴、多音轨、模型下载及 PR 宿主实测，并完成第三方许可审查。

## 待办

Linux 桌面安装包已暂停。以后在相同入口增加 Linux 目标，沿用同一源码快照和版本号，单独处理 Qt 运行库、密钥服务、音频设备、桌面图标和更新格式。本次不生成 Linux 安装包。
