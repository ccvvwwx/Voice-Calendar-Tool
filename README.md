# 语音日历桌面宠物

一个基于 PySide6 的桌面宠物式日历助手。当前版本包含透明置顶桌面窗口、拖拽、缩放、系统托盘、本地 SQLite 日历事件、日历窗口编辑、到点提醒，以及 Qwen-Omni-Realtime 语音交互。

## 启动

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python main.py
```

## Qwen 语音配置

复制 `.env.example` 为 `.env`，填入 DashScope API Key：

```powershell
Copy-Item .env.example .env
```

```text
DASHSCOPE_API_KEY=sk-xxxx
QWEN_REALTIME_MODEL=qwen3.5-omni-plus-realtime
QWEN_OMNI_VOICE=Tina
QWEN_WAKE_PHRASE=小红小红
QWEN_SLEEP_PHRASE=回答完毕
```

当前桌面工具的语音输入、模型理解、工具调用决策和语音输出都使用 `qwen3.5-omni-plus-realtime`。模型听到日历请求后会调用本地 `execute_calendar_command` 工具执行添加、删除和查询，再用 `Tina` 音色自然回复。

语音会话启动后默认处于待命状态。说“小红小红”唤醒助手，说“回答完毕”让助手回到待命状态。

## 日历窗口

右键桌面角色或托盘图标，选择“查看日历”。日历窗口支持：

- 新增日程
- 编辑选中日程，双击日程也可以编辑
- 删除选中日程
- 查看选中日期的日程

## 语音命令示例

```text
添加 明天 9:00 团队晨会
添加 今天 18:30 健身
查看 今天
查看 明天
查看 本周
删除 3
打开日历
关闭日历
帮助
```

语音模式下，模型会调用本地日历工具执行命令。

## 桌面宠物操作

- 左键拖拽：移动桌面宠物
- 鼠标滚轮：放大或缩小桌面宠物
- 右键菜单：开始/停止语音、查看日历、查看日程、恢复大小、隐藏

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
  qwen_realtime.py
assets/
  .gitkeep
data/
```
