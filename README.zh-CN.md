# Doppelvoice · Windows 与 macOS 跨平台版

按住单键，让豆包把你说的话翻译成目标语言，默认中文 → 英文。按住组合键，让对方直接听到你的原声，**不调用豆包，不需要密钥**。两种模式共用 Zoom 的同一个麦克风，不用在会议中切设备。

[English](README.md) · [架构设计](docs/zh/ARCHITECTURE.md) · [上游 Windows 安装参考](docs/zh/SETUP.md) · [故障排查](docs/zh/TROUBLESHOOTING.md)

| 平台 | 按住翻译 | 按住原声直通 | Doppelvoice 输出 | Zoom 麦克风 |
|---|---|---|---|---|
| Windows | 右 Alt | 右 Ctrl + 右 Alt | `CABLE Input` | `CABLE Output` |
| macOS | 右 Option | 右 Command + 右 Option | `BlackHole 2ch` | `BlackHole 2ch` |

**发送原声时，先按住右 Ctrl 或右 Command，再按右 Alt 或右 Option**，看到原声状态后再说话。松开停止采集，切换模式前先放开所有按键并等到待机。翻译模式会继续播放最后一句。热键在后台也生效；如果右 Alt 用作 AltGr，或其他应用也用这些快捷键，请先停用热键，避免误开麦。

## 自己试听（不需要打开 Zoom）

**排查没声音**：切换到「仅本地试听」，选好实体麦克风和耳机，点击「录 5 秒并回放」。看到「正在录音」后说话，录满后会先关闭麦克风，再通过所选设备回放。可中途取消。录音仅在内存中处理，不发送给豆包或虚拟麦克风。Mac 的权限状态对应实际启动程序的宿主（如 Ghostty 或终端）。

- 输入没有电平：看是否提示「未返回音频帧」或「接近静音」，检查授权、实体麦克风和系统输入音量。戴有线耳机时可明确选择 MacBook 内置麦克风再试。
- 回放时输出有电平却听不到：检查所选设备、耳机音量和静音。电平是软件信号，不等于耳机确实发声。
- 自检能听见再用「手动翻译」。上传和译音统计的是本次发言的音频载荷，不是费用。若手动能翻译但按键不行，检查是否启用了全局快捷键，观察 Mac 面板的按键识别提示。

戴好耳机并调低音量。启动默认「仅会议输出」，改成 **仅本地试听** 后选择耳机。Mac 可直接点击「试听原声」，再点「停止试听」结束。两端也都能用上表的原声组合键，**无需密钥、无需虚拟声卡**。试听英文用单键，翻译仍要上传豆包和计费，但不写入虚拟麦克风。测试时退出会议或在 Zoom 中静音，防止 Zoom 自己直接采集实体麦克风。

「会议 + 耳返」会把同一份原声或译音同时送到耳机和会议虚拟麦。切换前先停止发言并等待收尾。没有找到耳机时不会自动切换到另一设备；请重新连接后重启应用或刷新设备。不要用外放测试原声，避免啸叫。

## 音频走向（仅会议输出）

```
翻译：实体麦克风 → 豆包同传 2.0 → 译音 → 虚拟声卡 → Zoom
原声：实体麦克风 → 本地音频直通         → 虚拟声卡 → Zoom
```

只处理你的发言，不翻译其他人的声音。两端都填 `zhen` 是针对同一个输入流的中英自动互译，不会额外采集会议声音。翻译语种组合与音色支持见[豆包同传说明](https://docs.volcengine.com/docs/doubao-voice/simultaneous-interpretation?lang=zh)。

## 特性

- 🎙 **端到端语音到语音** — 不需要分别接 STT / MT / TTS 三段
- 🗣 **0 样本音色克隆** — 模型边采边克隆，不用预录；显式 `denoise=false` 保留气声/共鸣等独特音色
- 🌐 **8 种语言和 1 种自动模式** — `zh / en / ja / id / es / pt / de / fr / zhen`
- 🪟 **Windows GUI**（PySide6）和 **macOS 菜单栏**（Cocoa），均支持双语字幕
- 🔌 **通用兼容** — 任何能选麦克风的软件都能用
- 🔁 **连续翻译**支持自动重连；按键翻译默认预热并复用空闲连接（60 秒后释放，可关闭）
- 🔒 **默认零落盘** — 译音和字幕都不写硬盘，除非你显式打开；日志全局自动脱敏 API 密钥/Bearer token
- 🧹 **设备列表干净** — 每颗物理设备只一条（host API 重复合并；MME 31 字符截断已处理）
- 🛠 **可调参数** — 采样率、jitter buffer、RMS 门限、降噪开关、speaker_id 全可调

## 上游 Windows 界面参考

![Doppelvoice GUI](docs/images/screenshot.png)

## 快速开始

使用本仓库的源码；上游 Windows 安装包不含本版热键功能。下列步骤以 Python 3.12 为例。

```sh
git clone https://github.com/mkuiwu/Doppelvoice-cross-platform.git
cd Doppelvoice-cross-platform
```

### Windows

需要会议输出时安装 [VB-Audio Virtual Cable](https://vb-audio.com/Cable/) 后按提示重启。在仓库根目录打开命令提示符：

```cmd
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
gui.bat
```

以后直接双击 `gui.bat`。工具内选择实体麦克风和 `CABLE Input`。使用连续翻译按钮时，请先手动停止再用热键。

### macOS

需要会议输出时安装 [BlackHole 2ch](https://github.com/ExistentialAudio/BlackHole)。在仓库根目录打开终端：

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-mac.txt
./Doppelvoice.command
```

以后双击 `Doppelvoice.command`，运行期间请保留终端窗口。关闭面板后可点菜单栏「DV 译」重新打开。休眠或切换用户后检查热键是否启用。想先检测音频输出，可在入会前点击「发送 Zoom 测试音」，不需要开麦或联网。

Mac 面板启动时优先读取登录钥匙串中的应用程序密码（名称 `doubao-同传`，账户 `voicemodel`），只保存在进程内。读取不到才尝试现有环境配置，也可在面板临时替换。不需要把钥匙串中的密钥再复制到配置文件。

- 「测试连接」验证能否建立同传会话，不开麦，不发音频；显示的是会话就绪时间，不是译音延迟。
- 「预热并复用连接」默认开启。首次预热只连接 WebSocket；按键翻译收到首帧后才开会话，松键结束会话、播完译音后最多保留连接 60 秒，不用静音包保活。空闲超时后按需重连；取消勾选则每次新建连接。原声直通不向服务端发送音频。
- 按键翻译优先按服务端 `UsageResponse` 回报的输入音频、输出文本和输出音频 Token 折算标价。未回报时按输入、译音时长估算，缺少的文字费用不计。未回报不代表免费；试用、资源包抵扣和实际扣款看控制台账单。

### 接入 Zoom 与入会前自测

1. 本工具选择实体麦克风，按系统提示允许麦克风访问。在 Zoom「设置 → 音频」中按照上表选择麦克风，扬声器选耳机。不要把虚拟声卡设为系统扬声器，以免把其他应用的声音送进会议。
2. 无需密钥，先在 Zoom 点击「测试麦克风」，按组合键说一句话，松开后听回放。如果没声音，检查输入权限和虚拟设备方向。
3. 翻译另需开通豆包同传。Mac 可使用上面的钥匙串或在面板临时输入密钥。另一种方式是复制 `.env.example` 为 `.env`，填入 `DOUBAO_API_KEY`（[豆包语音控制台](https://console.volcengine.com/speech/new/setting/apikeys)），重启工具。用非敏感短句测试单键翻译，等译音播完再停录。
4. 入会后需解除 Zoom 静音才能让对方听到。反过来，**Zoom 静音不会阻止翻译模式上传到豆包**，不用时请停采或退出。

## Windows 命令行

```cmd
run.bat                              :: 启动同传（CLI）
run.bat --gui                        :: 启动 GUI
run.bat --check                      :: 检查设备并连接豆包，不是离线测试
run.bat --list-devices               :: 列音频设备
run.bat --source en --target zh      :: 反向（英→中）
run.bat --jitter-ms 80               :: 低延迟（更易抖动）
run.bat --log-level DEBUG            :: 详细日志
```

## 配置项

默认值都合理。需要时在 `.env` 或命令行覆盖。

| 变量 | 默认 | 说明 |
|---|---|---|
| `DOUBAO_API_KEY` | 空 | 翻译推荐使用，优先于旧版双密钥；原声不需要 |
| `DOUBAO_APP_KEY` / `DOUBAO_ACCESS_KEY` | 空 | 旧版鉴权，须成对填写 |
| `DOUBAO_RESOURCE_ID` | `volc.service_type.10053` | 同传 2.0 服务 ID |
| `SOURCE_LANG` / `TARGET_LANG` | `zh` / `en` | `zh / en / ja / id / es / pt / de / fr / zhen` 之一。`zhen` = 中英互译，**两端都填 `zhen`**。 |
| `MODE` | `s2s` | `s2s`（语音→语音）或 `s2t`（语音→文本） |
| `DENOISE` | `0` | `1`=服务端降噪开（输入更干净但克隆音色更平），`0`=保留气声/共鸣供更好克隆 |
| `SPEAKER_ID` | _空_ | 豆包 `ReqParams.speaker_id` —— 留空 = 克隆你；填如 `zh_female_vv_uranus_bigtts` 用预设音色 |
| `INPUT_DEVICE` / `OUTPUT_DEVICE` | 默认输入 / 平台虚拟输出 | 设备名子串匹配；输出是 Windows `CABLE Input` 或 macOS `BlackHole 2ch` |
| `LOG_LEVEL` | `INFO` | `DEBUG` 详细模式 |
| `DUMP_AUDIO` | `false` | 译音 ogg 落盘（仅调试用） |
| `LOG_SUBTITLE` | `false` | 字幕文本写入日志（仅调试用） |

## 架构

```
src/doppelvoice/
├── engine/        # 豆包 AST 2.0 protobuf WebSocket 客户端
├── audio/         # PortAudio (sounddevice) 采集 + 播放 + ogg/opus 解码
├── pipeline/      # 按键翻译、原声直通、连续翻译
├── gui/           # Windows Qt 界面、会话控制
├── mac.py         # macOS Cocoa 菜单栏
├── cli.py
└── config.py
```

完整协议细节见 [docs/zh/ARCHITECTURE.md](docs/zh/ARCHITECTURE.md)。

## 上游 Windows 测试环境（原始版本实机验收）

- Windows 10 / 11 x64
- Python 3.10–3.12
- VB-Audio Virtual Cable 1.0.4 (Driver Pack 43)
- Zoom、腾讯会议、微信电话、Google Meet (Chrome)、OBS

## 已知限制

1. **音色克隆质量受麦克风影响**。AirPods 蓝牙 HFP（16kHz 窄带电话模式）效果差，建议有线/USB 麦或笔记本内置麦。默认 `denoise=false` 已经告诉服务端尽量保留你的独特音色；在设置里打开降噪反而会让克隆更平
2. **翻译有延迟**。建连、网络状况和句子长度会影响首句播放时间；预热复用可减少每轮建立连接的等待。
3. **音色表达性**比火山控制台 demo 略弱（控制台走不同的 BFF 端点带额外韵律处理）
4. **整句解码** ogg_opus 比 PCM 流多约 500 ms 延迟（API 目前不响应 PCM 输出）
5. **请戴耳机，别用外放。** 用扬声器时会议音频会被你的麦再录回去 → 重新翻译 → 推回给对方，对方就听到了"自己声音的中文翻译版"——典型的声学反馈环。详见 [故障排查](docs/zh/TROUBLESHOOTING.md#外放声学反馈环)

## 隐私

- `.env` 已被 Git 忽略，但密钥是明文，请勿分享。
- 译音和字幕**默认不落盘**
- `DUMP_AUDIO=1` / `LOG_SUBTITLE=1` 仅调试用
- 只有翻译模式将发言发送至豆包。原声模式在本机直通，不经豆包，但 Zoom 仍会向参会者发送声音。处理敏感内容前请阅读[服务条款](https://www.volcengine.com/docs/82379/1394617)。

## 贡献

欢迎 PR。见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 许可

基于 [Tianqi-Bu/Doppelvoice](https://github.com/Tianqi-Bu/Doppelvoice) 的跨平台衍生版本，保留 [MIT 许可](LICENSE) 和[第三方声明](THIRD_PARTY_LICENSES.md)。

## 致谢

- [字节 Seed LiveInterpret 2.0](https://seed.bytedance.com/en/seed_liveinterpret) — 底层翻译模型
- [kizuna-ai-lab/sokuji](https://github.com/kizuna-ai-lab/sokuji) — protobuf 逆向参考
- [VB-Audio Virtual Cable](https://vb-audio.com/Cable/) — Windows 虚拟音频
