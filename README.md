# 语音日历桌面宠物

一个基于 PySide6 的桌面宠物式日历助手。当前版本包含透明置顶桌面窗口、拖拽、缩放、系统托盘、本地 SQLite 日历事件、日历窗口编辑、到点提醒，以及 Qwen-Omni-Realtime 语音交互。

## 运行环境

- Windows 10/11
- Python 3.10-3.12，推荐 Python 3.11；安装时勾选 `Add python.exe to PATH`
- 麦克风和扬声器设备
- DashScope API Key（语音功能需要）

## 首次启动

收到项目后，打开 PowerShell，进入项目根目录，运行：

```powershell
powershell -ExecutionPolicy Bypass -File .\run_windows.ps1
```

脚本会自动完成这些事情：

- 在当前项目目录创建本机 `.venv`
- 从 `.env.example` 创建 `.env`
- 默认通过清华 PyPI 镜像更新 `pip`、`setuptools`、`wheel`
- 默认通过清华 PyPI 镜像安装 `requirements.txt`
- 检查依赖、资源文件和 API Key
- 启动程序

如需使用其它 Python 包源，可在运行脚本前设置 `PIP_INDEX_URL` 环境变量覆盖默认镜像。

首次运行脚本会在项目根目录创建 `.env`。打开 `.env`，把 `DASHSCOPE_API_KEY=sk-xxxx` 改成自己的 DashScope API Key，然后再次运行启动命令即可使用语音功能。

## 以后启动

首次启动成功后，后续打开助手直接运行快速启动脚本：

```powershell
powershell -ExecutionPolicy Bypass -File .\start_windows.ps1
```

这个脚本只会使用已有 `.venv` 启动程序，不会重新安装依赖，也不会重新检查环境。

## 常见环境问题

- 如果启动脚本提示找不到 Python，请重新安装 Python 3.10-3.12，并勾选 `Add python.exe to PATH`。
- 如果依赖安装失败，优先使用 Python 3.11，并确认网络可以访问 Python 包源。
- 如果遇到 PySide6/Qt 相关 DLL 加载错误，请删除 `.venv` 后重新运行 `run_windows.ps1`。项目依赖已固定到 Windows 兼容性更好的 `PySide6==6.6.3` 和 `numpy==1.26.4`。
- 如果提示缺少 `DASHSCOPE_API_KEY`，说明 `.env` 没有填写 API Key。程序界面可以打开，但语音连接不能使用。
- 如果 `start_windows.ps1` 提示找不到 `.venv`，说明还没有完成首次启动，请先运行一次 `run_windows.ps1`。
- 如果提示缺少资源文件，请确认拿到的是完整项目目录，里面应包含 `assets`、`app`、`calendar_core`、`voice`、`vendor`、`scripts` 等目录。

## Qwen 语音配置

启动脚本会自动从 `.env.example` 创建 `.env`。语音功能需要在 `.env` 中填入 DashScope API Key：

```text
DASHSCOPE_API_KEY=sk-xxxx
QWEN_REALTIME_MODEL=qwen3.5-omni-plus-realtime
QWEN_OMNI_VOICE=Tina
QWEN_WAKE_PHRASE=小红小红
QWEN_SLEEP_PHRASE=回答完毕
QWEN_TURN_DETECTION=semantic_vad
QWEN_SPEAKER_FILTER=1
QWEN_SPEAKER_FILTER_THRESHOLD=
QWEN_SPEAKER_FILTER_WINDOW_MS=1200
WEATHER_USE_WINDOWS_LOCATION=1
WEATHER_LOCATION=上海
```

当前桌面工具的语音输入、模型理解、工具调用决策和语音输出都使用 `qwen3.5-omni-plus-realtime`。模型听到日历请求后会调用本地 `execute_calendar_command` 工具执行添加、修改、删除、查询和定位，再用 `Tina` 音色自然回复。

`QWEN_TURN_DETECTION=semantic_vad` 使用模型的语义轮次检测，减少附和声、短背景音和无意义声音触发打断。需要回退到普通服务端 VAD 时可设为 `server_vad`。

语音会话启动后默认处于待命状态。说“小红小红”唤醒助手，说“回答完毕”让助手回到待命状态。

## 日历窗口

右键桌面角色或托盘图标，选择“查看日历”。日历窗口支持：

- 新增日程
- 编辑选中日程，双击日程也可以编辑
- 删除选中日程
- 查看选中日期的日程
- 24 小时时间轴、重叠日程并排展示
- 查看日程详情

## 语音命令示例

```text
添加 明天 9:00 到 10:00 团队晨会
添加 今天 18:30 健身
修改 3 明天 10:00 到 11:00 项目会
查看 今天
查看 明天
查看 本周
下周有哪些日程
6月1日到6月7日有哪些安排
查看明天下午三点的需求评审
第二个
关闭这个日程
删除 3
删除明天的团队晨会
清除6月份全部安排
删除6月1日到6月7日的全部日程
恢复刚刚误删的安排
打开日历
把日历翻到2026年6月
关闭日历
结束会话
今天天气怎么样
明天会下雨吗
帮助
```

语音模式下，模型会调用本地日历工具执行命令。
一次添加多个日程时，语音工具会通过结构化 `events` 数组在一次调用里批量写入，避免拆成多轮对话或漏写其中一项。
当用户已经说明标题、开始时间，并给出结束时间或持续时长时，助手会直接写入日历；信息不完整时才会追问。新建日程默认提前 30 分钟响铃提醒，提醒音频位于 `assets/sounds/basic-alarm-ringtone.mp3`。提醒只在助手运行时响铃，但日程和未触发提醒会保存在本地数据库中，重启后仍然生效。删除某个、某段时间或全部日程后，对应提醒也会随日程一起清除。误删后可以说“恢复刚刚误删的安排”，助手会恢复最近一次删除的日程批次。用户让日历翻到某年某月时，助手会直接切换 UI 日历页面。

天气查询在用户没说地点时会优先使用 Windows 本机定位；如果未授权或定位失败，则回退到 `.env` 中的 `WEATHER_LOCATION`，例如 `WEATHER_LOCATION=上海`。如需关闭本机定位，可设置 `WEATHER_USE_WINDOWS_LOCATION=0`。天气数据来自 Open-Meteo，无需额外 API Key。

## 日程界面语音交互

打开日历后，可以继续用语音定位和查看当前日期里的日程：

```text
今天有什么日程
看第二个
查看下午三点那个会
关闭这个日程
删除刚刚添加的那个
```

查询到具体日程后，日历会自动切到对应日期、滚动到时间轴位置，并高亮目标日程。

## 声纹识别

右键桌面角色或托盘图标，选择“录入声纹”，按界面提示录入 4 段不同内容。每段约 6.5 秒，界面会按阶段给出参考模板：

```text
小红小红，帮我管理今天的日程
今天下午三点有一个项目会议，结束后提醒我整理会议纪要
明天上午九点添加一个需求评审，提前十分钟提醒我
现在我正在测试语音助手，希望它只识别我的声音，不要被旁边的人打扰
```

录入后，只有通过声纹验证的“小红小红”才会唤醒助手。声纹特征保存在本地 `data/speaker_profile.json`，不会保存原始录音。

右键桌面角色或托盘图标，可以勾选“声纹模式（仅本人）”在两种运行方式之间切换：

- 关闭：普通模式，保留已录入声纹，但不限制唤醒和语音输入。
- 开启：声纹模式，只允许已录入声音唤醒，并过滤唤醒后的旁人声音。

唤醒后会继续启用本地说话人过滤：如果已经录入声纹，麦克风音频会先在本地和已录入音色比对，只有通过验证的声音片段才会发送给 Qwen，降低旁人说话被模型识别的概率。可以通过 `.env` 调整：

- `QWEN_SPEAKER_FILTER=1`：开启唤醒后的说话人过滤，设为 `0` 可关闭。
- `QWEN_SPEAKER_FILTER_THRESHOLD=`：可选，覆盖声纹相似度阈值；同时作用于唤醒验证和唤醒后的说话人过滤，越高越严格。
- `QWEN_SPEAKER_FILTER_WINDOW_MS=1200`：验证窗口长度，越长越稳但延迟越高。

## 桌面宠物操作

- 左键拖拽：移动桌面宠物
- 鼠标滚轮：放大或缩小桌面宠物
- 右键菜单：开始/停止语音、查看日历、查看日程、形象替换、恢复大小、隐藏

形象替换会同步切换界面主题色和 Qwen 回复音色：绿色形象使用 `Momo`，金色形象使用 `Katerina`，红色形象使用 `Cindy`。默认粉色形象使用 `Tina`。

## 动态状态

桌面形象会根据交互状态自动变化：

- 待命：轻微呼吸和摆动
- 唤醒/聆听：粉色光环脉冲
- 识别/思考：顶部思考点动画
- 回复：侧边声波动画
- 提醒：抖动和提醒标记

## 结构

```text
main.py
app/
  animated_pet_canvas.py
  calendar_dialog.py
  controller.py
  event_editor_dialog.py
  pet_window.py
  tray.py
calendar_core/
  database.py
  event_service.py
  models.py
  reminder_service.py
voice/
  agent.py
  calendar_tool.py
  location_service.py
  qwen_realtime.py
  speaker_verification.py
  weather_service.py
assets/
  .gitkeep
data/
```
## demo视频链接
通过网盘分享的文件：语音助手.mp4
链接: https://pan.baidu.com/s/1qPsh7v1HejJ3ZfhhPU-lyA?pwd=xmdy 提取码: xmdy
