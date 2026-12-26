# 打包 AI Workflow

在 Agent Hub 源码根目录使用 Python 3.11 或更高版本。将第一个路径替换为审核过的 AI Workflow 源码目录，第二个路径指定尚不存在的输出目录。

```sh
python3 examples/ai-workflow/pack.py ../ai-workflow dist/workflow-4.0.0
```

脚本读取当前工作树，包含未提交的修改。请先核对源码版本。它按 [pack.py](pack.py) 的文件清单读取项目服务、看板、内嵌查看器及共享 Python 模块和页面资源，保留相对路径。任务数据、开发样本目录、测试和本地配置均不在清单内。运行文件缺失或含链接时打包失败。上游新增运行文件时请同步清单。

默认沿用项目服务与看板的共同版本。可用 `--version 4.0.1` 单独指定整包版本，子包版本仍取自各自的 `package.json`。两个注册插件的版本不同时必须指定整包版本。

在网页「发布资源」上传生成的 ZIP，或使用已获得发布授权的客户端。以下示例首次发布到 `data` 团队，执行前替换团队标识并核对文件和可见范围。

```sh
agpm push data/ai-workflow@4.0.0 --access team \
  --manifest dist/workflow-4.0.0/plugin.json \
  --bundle dist/workflow-4.0.0/ai-workflow-4.0.0.zip
agpm install data/ai-workflow@4.0.0 --agent dsh --scope user --dsh-profile web --dry-run
```

运行 AI Workflow 需要支持 `fcntl` 的 Python 3.10+、Node.js 22+ 和提供 `webServer` 与 `connection` 的 DSH。使用工作流的浏览器测试工具时还需另备 Playwright 和浏览器。

实际安装前请确认信任源码及其宿主权限。重载目标配置后，在 DSH 内核对项目服务与看板均已启用，再打开「工作流」检查项目列表和文件查看功能。查看器随包交付，无需单独启用。
