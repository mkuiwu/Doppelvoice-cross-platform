# Doppelvoice 中文指南 · 配置与排障

[返回中文首页与界面预览](README.md) · [Mac 安装](README.md#mac-快速开始) · [Windows 安装](README.md#windows-安装) · [English](README.en.md)

**目前 macOS 获得最佳支持。** 本指南以 Mac 原生菜单栏版为主；Windows 的 Qt 界面和快捷键已接入，新版仍需 Windows 实机验证。

## 先选正确的音频路径

在「设置 → 音频与设备」修改路由，等发言和播放完成后再保存。下次启动会沿用已保存的路由。

| 路由 | 输出位置 | 适合场景 |
| --- | --- | --- |
| 仅本地试听 | 指定耳机 | 自己练习、检查译音，不通过虚拟麦发送 |
| 仅虚拟麦输出 | BlackHole 或 CABLE Input | 会议中只让对方听到输出，首次启动默认选项 |
| 虚拟麦 + 耳返 | 同时送往虚拟麦和耳机 | 确认自己发给会议的声音 |

**本地试听决定声音送到哪里，原声直通决定是否调用翻译服务。** 即使只通过耳机听，点击「开始翻译」仍会把发言发给云服务。如需完全本地的音频检查，使用「录 5 秒并回放」。自检使用草稿中选择的设备，结束后不保留本次未保存的修改。

## 保存凭据

### macOS 登录钥匙串

Mac 菜单栏版会尝试读取当前服务商对应的登录钥匙串通用密码。可以用「钥匙串访问」添加密码项目。名称和账户需匹配下表，密码栏填写该服务的 API Key。

| 服务商 | 项目名称 | 账户 |
| --- | --- | --- |
| 豆包 | `doubao-同传` | `voicemodel` |
| 千问 | `qwen-同传` | `voicemodel` |

应用优先读取钥匙串，读取不到时使用已有环境配置。千问还需配置相同地域的业务空间 ID。**设置窗口中的临时密钥只在本次启动有效，不会写回钥匙串**。修改已绑定千问密钥的业务空间或地域时，须重新填写对应密钥；持久切换时也要更新本机保存的配置。

### 配置文件与 Windows

源码运行时，配置文件是仓库根目录的 `.env`。如果它还不存在，可复制 [.env.example](.env.example) 并重命名。已有配置请直接编辑，不要覆盖。Windows 的设置页可将修改过的凭据保存到 `.env`，这是明文文件。环境变量优先于文件，直接编辑文件后请退出并重新打开应用。

| 配置项 | 用途 |
| --- | --- |
| `TRANSLATION_PROVIDER` | `doubao`（默认）或 `qwen`，不会自动切换 |
| `DOUBAO_API_KEY` | [豆包语音控制台](https://console.volcengine.com/speech/new/setting/apikeys) 的 API Key |
| `DOUBAO_APP_KEY`、`DOUBAO_ACCESS_KEY` | 旧版鉴权，两个值必须配套。`DOUBAO_AUTH_MODE=legacy` 显式选旧版；未指定时优先 API Key |
| `DOUBAO_RESOURCE_ID` | 默认 `volc.service_type.10053` |
| `DASHSCOPE_API_KEY`、`DASHSCOPE_WORKSPACE` | [阿里云百炼](https://bailian.console.aliyun.com/) 密钥及业务空间 ID；只填 ID，不填完整域名 |
| `QWEN_REGION`、`QWEN_MODEL` | `cn-beijing` 或 `ap-southeast-1`；当前适配 `qwen3.8-livetranslate-flash-realtime` |
| `INPUT_DEVICE`、`OUTPUT_DEVICE` | 实体麦克风和虚拟输出。建议在界面里选设备名 |
| `OUTPUT_MODE`、`MONITOR_DEVICE` | `meeting`、`local`、`both`；后两者须提供本地耳机的完整名称 |
| `SOURCE_LANG`、`TARGET_LANG` | 默认 `zh` → `en`。千问自动识别输入；豆包中英自动互译时两端都填 `zhen` |
| `VOICE_CLONE`、`SPEAKER_ID`、`DENOISE` | 千问音色复刻开关；豆包预设音色 ID 和降噪开关。可用音色和语种取决于服务商 |
| `GLOBAL_HOTKEYS`、`PREWARM` | 全局快捷键、豆包按键发言预热，`0` 关闭、`1` 开启 |
| `SHOW_SOURCE`、`SUBTITLE_SIZE` | 是否同时显示原文；译文字号 `18`、`21` 或 `24` |
| `DUMP_AUDIO`、`LOG_SUBTITLE` | 译音文件和字幕日志默认关闭。只在确需排障时开启，用完后重新关闭 |

预热只建立豆包连接，不会在待机时打开麦克风或发送静音音频。连接空闲最多保留 60 秒。千问按需连接。服务说明：[豆包同传](https://docs.volcengine.com/docs/doubao-voice/simultaneous-interpretation?lang=zh) · [千问 LiveTranslate](https://help.aliyun.com/zh/model-studio/livetranslate-realtime-websocket-access)。

## 没声音？按顺序检查

1. **先排除采集问题。** 戴耳机做 5 秒录音自检。没输入电平时，确认输入选的是实体麦克风。在 Mac 的「系统设置 → 隐私与安全性 → 麦克风」中检查实际启动应用的权限，例如终端。蓝牙耳麦音质不稳定时，可改用内置麦克风和有线耳机。
2. **再检查本地输出。** 自检有输出电平但听不到声音，检查耳机、音量与静音。重新连接设备后点「刷新设备」。电平只能说明应用处理了音频，不能证明耳机实际发声。
3. **确认翻译服务。** 待机时打开「翻译服务商」，按「测试连接」。成功只表示会话握手完成，不代表翻译成功；显示的毫秒数也不是首句延迟。保存后选「仅本地试听」，按单键说一句完整的非敏感短句，松开后等译音播完。
4. **最后接入会议。** 按[设备对照表](README.md#接入会议)选择虚拟麦克风，用会议软件的测试麦克风功能先试原声再试翻译。会议扬声器选耳机；系统输出不要选虚拟声卡，否则系统声音也可能进入会议。

如果按钮有效但快捷键无效，请关闭设置窗口、松开所有键并等到待机，再试键盘右侧的按键。Mac 休眠或切换用户后检查「高级设置 → 启用全局快捷键」。原声组合键请先按住右 Command（Windows 为右 Ctrl），再按右 Option（Windows 为右 Alt）。

## 统计和隐私

- 「运行统计」按服务商和时间筛选。没有收到译音的请求也可能已上传音频。按服务端用量折算与按时长估算均为参考价，未考虑资源包、优惠等，以服务商账单为准。
- 源码版在本地 `logs/usage.json` 保存运行时间、设备名、服务商、用量和诊断等信息。账本不保存录音或字幕正文；开启调试保存后，`logs/` 可能包含译音文件、字幕或其他敏感内容。
- 如需反馈，请只提交脱敏后的错误提示、系统版本、服务商和路由模式。不要分享 `.env`、完整日志、使用账本或密钥截图。

## Windows 命令行

```cmd
run.bat --list-devices
run.bat --check
run.bat --source en --target zh
run.bat --jitter-ms 80
run.bat --log-level DEBUG
```

`--check` 会连接所选云服务，不是离线录音自检。其他参数见 `run.bat --help`。旧版[架构说明](docs/zh/ARCHITECTURE.md)与[故障排查](docs/zh/TROUBLESHOOTING.md)可作参考；涉及新版界面和服务商配置时请以本页为准。
