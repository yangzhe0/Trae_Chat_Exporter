# Trae Chat Exporter

中文说明 | [English README](./README_EN.md)

将 Trae 当前打开的对话导出为 `HTML`、`Markdown` 和 `JSON`。

一个基于 Trae 远程调试页面的本地导出工具，适合保存长对话、整理聊天记录和做后续处理。

![示例预览](./screenshots/sample-conversation-preview.svg)

## 适用环境

- Windows 桌面版 Trae
- Python 3.10+
- 需要能以远程调试模式启动 Trae

## 输出

- `HTML`
  本地阅读体验最好
- `Markdown`
  只保留核心正文，便于整理
- `JSON`
  保留原始消息数据，便于二次处理

示例输出见：[examples](./examples)

## 特性

- 长对话预热与多轮滚动扫描
- 按会话名自动命名导出文件
- Markdown 只保留核心对话内容
- HTML 提供接近聊天界面的阅读视图
- JSON 保持原始消息结构，方便后处理

## 快速开始

安装依赖：

```powershell
python -m pip install -r .\requirements.txt
```

运行：

```powershell
powershell -ExecutionPolicy Bypass -File .\launch_trae_export.ps1
```

使用步骤：

1. 运行上面的启动脚本
2. 脚本会自动关闭旧的 Trae，并以调试模式重新启动
3. 在 Trae 中完成登录
4. 打开你要导出的目标会话
5. 等待终端提示扫描完成
6. 到 `exports` 目录查看生成的 `html / md / json`

默认输出目录：

```text
.\exports
```

## 目录结构

- `launch_trae_export.ps1`：入口脚本
- `trae_export_current_chat.py`：主导出程序
- `requirements.txt`：Python 依赖
- `examples/`：示例输出
- `exports/`：导出结果目录

## 配置

启动脚本支持以下环境变量：

- `TRAE_EXE`
  `Trae.exe` 的完整路径
- `TRAE_DEBUG_PORT`
  调试端口，默认 `9223`
- `TRAE_EXPORT_DIR`
  导出目录，默认 `.\exports`

示例：

```powershell
$env:TRAE_EXE = 'C:\Software\Code\Trae\Trae.exe'
$env:TRAE_DEBUG_PORT = '9223'
$env:TRAE_EXPORT_DIR = 'C:\Temp\trae_exports'
powershell -ExecutionPolicy Bypass -File .\launch_trae_export.ps1
```

## 限制

- 工具不会自动替你选择要打开哪一条会话
- 登录后仍需要你手动点击目标会话
- 导出完整度取决于 Trae 前端实际恢复了多少历史
- HTML 是结构保真导出，不是 Trae 前端的像素级 1:1 克隆
