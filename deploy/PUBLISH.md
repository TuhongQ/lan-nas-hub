# 飞牛 YouTube 发布中心

网页的文件管理列表支持勾选 NAS 视频。发布中心也能选择本地视频，本地直传需要保持页面打开。MCP 的单条和批量投稿工具只创建草稿，需要在网页核对来源、标题和简介后确认。上传默认不公开，获得链接的人可以观看。

## 部署边界

此适配器依赖现有的飞牛上传服务。单独克隆仓库不会自动获得频道权限。宿主机使用 Python 3.11 或更高版本，在私有队列目录安装 publisher.py，与现有 agent.py、youtubeuploader、plan-fnos.json 和 daily-count.json 放在一起。agent 提供进程锁、渠道校验所需的频道 ID、授权刷新、转发、每日计数和错误记录。不要把账号文件、缓存、日志、转发密钥或视频清单提交到仓库。

1. 在宿主机准备私有目录 /vol1/.hub-publish，仅允许服务账号和容器读写。将其作为 /vol1/.hub-publish:/publish 挂载到 Hub 容器，勿作为存储节点公开。发布操作沿用 Hub 网页访问控制。生产环境请启用 Hub PIN 并限制网络访问，任务列表包含视频链接。
2. 在私有队列目录执行 python3 publisher.py --snapshot。检查 /api/publish 是否显示现有队列。Google 授权保留在宿主机。
3. 以服务账号每分钟分别执行以下两行。先检查已有 crontab，避免重复添加。在已有服务上升级时保留原定时器和 enabled 标记。

```sh
flock -n watch.lock python3 publisher.py --watch
flock -n publish.lock python3 publisher.py
```

工作目录须为私有队列目录。watch 每 5 秒更新猫盘状态，调度器与原队列共享进程锁。出现 pause 或缺少 enabled 时不启动新投稿。网络结果不明的任务进入人工核对状态，先检查 YouTube Studio，避免重复上传。核验频道、可见性和处理状态后标记完成，保留原视频。

## 验证

运行 python -m pytest -q。tests/test_publish.py 使用临时目录和模拟上传器，不需要真实授权，也不会向频道投稿。

## YouTube 直传

将 deploy/publisher.py、deploy/accounts_worker.py 和 app/publish_registry.py 一起放入宿主机私有队列目录。保留原 agent.py、凭据和计数文件。服务用户需能执行 docker exec lan-nas-hub python -m app.publish_source。旧版调度器不可混用。仅猫盘自动队列执行每天 10 次的本地上限。手动发布不占用自动队列的次数，仍遵守 YouTube 返回的上传限制。使用 python deploy/bind_publish.py youtube 绑定ID 凭据目录 绑定其他频道。

存储任务仅保存路径、大小、修改时间等信息。执行时从指定路径读取一次，直接流式送入 youtubeuploader。手动上传不计算内容哈希，不按内容去重。同一路径的在途任务仍防止重复提交。上传完成前请保持源文件可访问。本地直传通过 Unix 套接字传输，浏览器需保持打开，通道忙时请稍后重试。反向代理需要关闭请求体落盘缓冲。两种方式均不写入视频副本。
