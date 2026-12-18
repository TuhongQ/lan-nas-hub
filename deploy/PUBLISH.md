# 飞牛 YouTube 发布中心

网页的文件管理列表支持勾选 NAS 视频。发布中心也能选择本地视频，等缓存完成后即可关闭浏览器。MCP 的单条和批量投稿工具只创建草稿，需要在网页核对来源、标题和简介后输入发布码确认。上传默认不公开，获得链接的人可以观看。

## 部署边界

此适配器依赖现有的飞牛上传服务。单独克隆仓库不会自动获得频道权限。宿主机使用 Python 3.11 或更高版本，在私有队列目录安装 publisher.py，与现有 agent.py、youtubeuploader、plan-fnos.json 和 daily-count.json 放在一起。agent 提供进程锁、渠道校验所需的频道 ID、授权刷新、转发、每日计数和错误记录。不要把账号文件、缓存、日志、转发密钥或视频清单提交到仓库。

1. 在宿主机准备私有目录 /vol1/.hub-publish，仅允许服务账号和容器读写。将其作为 /vol1/.hub-publish:/publish 挂载到 Hub 容器，勿作为存储节点公开。access 文件中放入独立的随机发布码。生产环境请启用 Hub PIN 并限制网络访问，任务列表包含视频链接。
2. 在私有队列目录执行 python3 publisher.py --snapshot。检查 /api/publish 是否显示现有队列。发布码仅用于网页确认，Google 授权保留在宿主机。
3. 以服务账号每分钟分别执行以下两行。先检查已有 crontab，避免重复添加。在已有服务上升级时保留原定时器和 enabled 标记。

```sh
flock -n watch.lock python3 publisher.py --watch
flock -n publish.lock python3 publisher.py
```

工作目录须为私有队列目录。watch 每 5 秒更新猫盘状态，调度器与原队列共享锁及每日 10 部预算。出现 pause 或缺少 enabled 时不启动新投稿。网络结果不明的任务进入人工核对状态，先检查 YouTube Studio，避免重复上传。仅在核验频道、可见性和处理状态后清除新任务缓存，保留原视频。

## 验证

运行 python -m pytest -q。tests/test_publish.py 使用临时目录和模拟上传器，不需要真实授权，也不会向频道投稿。
