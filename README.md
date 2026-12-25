# 声亦 · Doppelvoice

**说你的语言，让世界听懂。**

会议实时语音翻译 · [MIT 免费开源](LICENSE) · macOS / Windows

https://github.com/user-attachments/assets/87c11aef-123f-4bdd-b629-b2811c1da222

*40 秒产品演示 · [下载 1080p 高清版](https://github.com/mkuiwu/Doppelvoice-cross-platform/raw/refs/heads/main/docs/videos/shengyi-demo-zh.mp4)*

> **开一小时会，只翻译自己 10 分钟的发言，音频费约 ¥1.37。**
>
> 声亦软件完全免费，云翻译由第三方服务商按用量收费。以上按千问北京地域、原声与译音等长估算，不含文本费。[查看各服务商费用估算](#翻译一次要多少钱)

**你说中文，对方听到英文。** 想用原声说一句？换个按键就行，不用切换会议麦克风。

声亦通过虚拟麦克风把译音或原声送入 Zoom、Teams、腾讯会议等应用。听别人发言时松开按键即可，不会自动采集或翻译其他参会者的声音。

> [!TIP]
> **目前在 Mac 上支持最好。** macOS 是优先开发和验证的平台，提供原生菜单栏、全局快捷键和登录钥匙串支持。Windows 也有桌面界面，但新版尚未完成 Windows 实机联调。

[Mac 快速开始](#mac-快速开始) · [接入会议](#接入会议) · [Windows 安装](#windows-安装) · [配置与排障](README.zh-CN.md) · [English](README.en.md)

## 翻译一次要多少钱

按键翻译特别适合周会和跨国例会：汇报进度、回答问题时才按键。以千问北京地域为例，**每周开 5 场会，每场翻译 10 分钟，一周的音频费约 ¥6.84**。直接用原声打招呼、报项目名，或做本地录音自检，都不产生翻译服务费。

| 翻译服务 | 发言 1 分钟 | 发言 10 分钟 | 发言 30 分钟 | 发言 60 分钟 |
| --- | ---: | ---: | ---: | ---: |
| 千问 LiveTranslate · 北京 | ¥0.14 | **¥1.37** | ¥4.10 | ¥8.21 |
| 千问 LiveTranslate · 新加坡 | ¥0.19 | **¥1.87** | ¥5.61 | ¥11.22 |
| 豆包同传 2.0 | ¥0.48 | **¥4.80** | ¥14.40 | ¥28.80 |

以上是按 [Doppelvoice 0.5.0 的估算公式](src/doppelvoice/engine/pricing.py)计算的人民币音频费用，假设上传音频和返回译音等长，各列独立四舍五入。**不是固定分钟价**，不含文本费用，也未扣除免费额度、资源包或折扣。实际用量随语速、译音长度等变化，最终以服务商账单为准。

## 在会议里怎么用

![左侧为 Mac 待机面板，右侧为翻译中的双语字幕、输入输出电平和本次费用](docs/images/macos/overview.png)

*截图来自 macOS 原生界面。视频使用界面原型演示，字幕、设备和费用均为示例数据。*

假设你正在用中文介绍发布计划。按住 **右 Option** 说完一句，松开后，Doppelvoice 会继续播完剩余译音。下一句要报英文项目名，等面板回到待机，先按住 **右 ⌘**，再按 **右 Option**，看到「原声中」后直接说。两次发言都走同一个会议麦克风。

| 功能 | 你可以怎么用 |
| --- | --- |
| 翻译与原声 | 按住说话，松开停止采集。也可以点主面板按钮开始或停止。原声直通不需要 API Key。 |
| 双语字幕与音色 | 对照原文和译文，按需调大字号。支持的模型可从当次发言提取音色，无需预录。 |
| 两家翻译服务 | 在豆包同传和阿里云千问之间手动切换。一次发言只用一家，失败不会把音频自动转发给另一家。 |
| 会前自检与耳返 | 先用 5 秒本地回放检查麦克风，再选择只听译音、只发给会议，或两边同时听。 |
| 单次用量 | 查看每次发言的输入和输出时长、费用来源，排查「说了话却没听到译音」的原因。 |

### Mac 悬浮字幕

点主面板右上角的「悬浮字幕」，或右键菜单栏 **DV**。浮窗显示的是**你这边发言的原文和译文**，不采集会议中其他人的声音。点击浮窗的 **×** 只隐藏字幕，不会停止采集、翻译或计费；停止发言请松开快捷键或点主面板「停止翻译」。

- 拖动文字或空白处移动，拖左右边缘调宽。鼠标移入显示工具栏：**Aa** 调字号和背景深浅，字幕图标切换双语 / 仅译文，图钉锁定位置和宽度。偏好保存在本机。
- 约 6 秒没有新字幕时淡出，下次发言自动出现。手动关闭后不会自动弹出，可从主面板或菜单栏重新打开。若开启了鼠标穿透，右键菜单栏 **DV → 恢复默认位置并解除穿透**。
- 上滚回看，点「回到实时」返回。右键可复制原文或译文、清空历史。浮窗只在内存中保留最近 30 条；若另行开启字幕调试日志，仍按该设置记录。
- 默认按 **⌃ ⇧ ⌘** 加 **S** 显隐、**L** 锁定、**B** 切换双语、**↑ / ↓** 调字号。通过右键菜单「字幕快捷键」可切换组合或关闭。字幕快捷键不使用 Option，以免触发发言。
- 「尝试从共享中隐藏」不是隐私保障。部分系统和会议软件仍可捕获浮窗，涉及敏感内容时请关闭字幕或仅共享指定应用窗口。

## Mac 快速开始

准备好 Git、Python 3.12 和一副耳机。**只做本地录音自检，不需要密钥、虚拟声卡或会议账号。**

```bash
git clone https://github.com/mkuiwu/Doppelvoice-cross-platform.git
cd Doppelvoice-cross-platform
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-mac.txt
./Doppelvoice.command
```

以后可以双击 `Doppelvoice.command` 启动，运行时保留终端窗口。关掉面板后，点菜单栏的 **DV** 即可重新打开。

### Mac 自动打包

仓库内置 GitHub Actions macOS 打包流水线：

- Pull Request：在 macOS runner 上安装依赖并运行测试；
- 推送 `main`：构建 `Doppelvoice.app` 和 macOS ZIP，并保存为 Actions artifact；
- 推送 `ci-*` 标签：生成未签名 ZIP/DMG 测试包，并上传到 GitHub **预发布 Release**；
- 推送 `v*` 标签：使用固定签名身份后上传到 GitHub **正式 Release**；
- App 固定使用 `com.mkuiwu.doppelvoice` Bundle ID，后续接入同一签名身份时不会因版本号变化而更换应用身份。

当前没有 Apple Developer 证书时，流水线会生成未签名的开发包，首次打开需要在系统设置中手动允许。要面向外部用户稳定分发，请在仓库 Secrets 配置同一份 `Developer ID Application` 证书、证书密码、钥匙串密码和 `MACOS_SIGNING_IDENTITY`；流水线会对嵌套 Mach-O 文件和 App bundle 使用同一签名身份，并在签名失败时阻止发布。Apple 公证可在之后增加，不会改变构建入口或 Bundle ID。

### 1. 先确认自己能听见

戴好耳机，打开 **设置 → 音频与设备**，选实体麦克风和耳机，点「录 5 秒并回放」。说一句话，录满后应用会先关麦，再通过耳机播放。录音只在内存中处理。

自检不会保存修改。自检结束后重新打开设置，选 **仅本地试听** 和耳机，点「保存设置」。这样下一步试听译音时，声音不会送入虚拟麦克风。

![音频与设备：选择实体麦克风、BlackHole 和耳机，底部可开始五秒自检](docs/images/macos/audio.png)

### 2. 选一家翻译服务

打开 **设置 → 翻译服务商**，按你已有的账号选一家即可。翻译需要开通对应的云服务，可能产生费用。

| 服务 | 需要填写 | 适合的用法 |
| --- | --- | --- |
| [豆包同传 2.0](https://console.volcengine.com/speech/new/setting/apikeys) | 语音 API Key；兼容旧版双密钥 | 指定语言方向，或用 `zhen` 在同一支麦克风上自动中英互译。可选连接预热。 |
| [阿里云千问 LiveTranslate](https://bailian.console.aliyun.com/) | 同一地域的业务空间 ID 和 API Key | 自动识别源语言，指定一种目标语言。支持北京和新加坡地域，发言时按需连接。 |

点「测试连接」只验证服务能否建立会话，不会开麦。通过后点「保存设置」，到「语言与音色」确认目标语言。回到主面板，按住右 Option 说一句非敏感短句，松开后听译音。

![翻译服务商：豆包和千问二选一，千问可选择地域、填写业务空间并测试连接](docs/images/macos/providers.png)

Mac 设置里输入的临时密钥只在本次运行有效。希望下次自动读取？见[登录钥匙串与配置文件](README.zh-CN.md#保存凭据)。

## 接入会议

要让参会者听到译音，Mac 需安装 [BlackHole 2ch](https://github.com/ExistentialAudio/BlackHole)，Windows 需安装 [VB-CABLE](https://vb-audio.com/Cable/)。在 Doppelvoice 里选 **仅虚拟麦输出**，想同时听到自己发出的声音则选 **虚拟麦 + 耳返**。

| 平台 | Doppelvoice 输出 | 会议软件的麦克风 | 按住翻译 | 按住原声直通 |
| --- | --- | --- | --- | --- |
| **macOS（推荐）** | `BlackHole 2ch` | `BlackHole 2ch` | 右 Option | 右 ⌘ → 右 Option |
| Windows | `CABLE Input` | `CABLE Output` | 右 Alt | 右 Ctrl → 右 Alt |

组合键里的箭头表示**按住前一个键，再按后一个键**。会议扬声器仍选耳机，不要把系统输出改到虚拟声卡。入会前可以用会议软件的「测试麦克风」录一段原声，确认线路正确，再试翻译。

## 看懂每次发言的费用

点击主面板左下角的 **运行统计**。选「近 7 天」看费用趋势，或按服务商筛选，点一条记录查看麦克风采集、上传、收到译音和输出设备的情况。

![运行统计：按日期和服务商筛选费用趋势，右侧展示单次发言详情](docs/images/macos/usage.png)

优先按服务商回报的用量折算标价；缺少回报时，按音频时长估算，不含文本费用。**未收到译音不代表没有费用**，实际扣款以服务商账单为准。

## Windows 安装

在命令提示符中运行以下命令。请使用本仓库源码，上游安装包不含本版全部功能。

```cmd
git clone https://github.com/mkuiwu/Doppelvoice-cross-platform.git
cd Doppelvoice-cross-platform
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
gui.bat
```

以后双击 `gui.bat` 启动。先完成本地自检，再按上表选择虚拟声卡的两端。若右 Alt 同时用作 AltGr，可在「高级设置」关闭全局快捷键。

## 隐私与使用边界

- **会议软件静音不会阻止 Doppelvoice 上传翻译音频。** 不需要翻译时，请松开快捷键或点击「停止翻译」。
- 原声直通不向翻译服务发送音频，但在会议输出模式下，会议软件仍会把原声发送给参会者。
- 默认不保存录音和字幕正文。运行统计会在本机保存时间、设备、用量等记录。不要公开 `.env`、运行日志或账本。
- 音色效果和翻译延迟受服务商、网络和麦克风影响。请以获得授权的声音和内容使用本工具。

## 项目说明

基于 [Tianqi-Bu/Doppelvoice](https://github.com/Tianqi-Bu/Doppelvoice) 的跨平台衍生版本，保留 [MIT 许可](LICENSE)。感谢 [Seed LiveInterpret](https://seed.bytedance.com/en/seed_liveinterpret)、[阿里云百炼](https://help.aliyun.com/zh/model-studio/livetranslate-realtime-websocket-access)、[Sokuji](https://github.com/kizuna-ai-lab/sokuji) 以及虚拟声卡项目。

[更新记录](CHANGELOG.md) · [第三方声明](THIRD_PARTY_LICENSES.md) · [参与贡献](CONTRIBUTING.md) · [反馈问题](https://github.com/mkuiwu/Doppelvoice-cross-platform/issues)
