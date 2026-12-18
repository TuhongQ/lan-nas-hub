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

## 第二期 2.1 / 2.2

升级前先备份私有队列与共享缓存目录，暂停新版调度器并等待在途任务结束。将 deploy/publisher.py、deploy/accounts_worker.py、deploy/bilibili_publish.py 和 app/publish_registry.py 一起放入宿主机私有队列目录。宿主机 Python 需有 requests。保留原 agent.py、凭据和计数文件。部署新版 Hub 后，确认 /publish/accounts.sqlite3 已创建且宿主机服务用户可读，再恢复调度。旧版调度器不识别目标账号，禁止混用。回退前先隔离新增任务，避免误投主频道。

账号表保存在独立 SQLite 库，保留旧 job 文件，缺少账号字段的历史任务归主频道。主账号与猫盘共享 10 部上限，新增账号独立按上海日期计数，每账号上限 1 至 10。停用仅拦截本模块新投稿。封面、缓存和凭据均不应提交仓库。一次多选按账号生成独立记录，缓存目录必须支持硬链接。

在发布中心添加账号并复制绑定 ID。使用已经核验主机指纹的 fnos SSH 别名，在持有授权的电脑执行以下命令（替换 ACCOUNT_ID 和本地路径）。绑定只导入现有授权，不会代替平台申请权限。

    python deploy/bind_publish.py youtube ACCOUNT_ID "D:/private/second-channel"
    python deploy/bind_publish.py bilibili ACCOUNT_ID "D:/private/bili.json"

YouTube 文件夹必须包含该频道单独授权产生的 client_secrets.json 和 request.token。视频始终以不公开方式上传。B 站需要开放平台的 USER_INFO、ARC_BASE 权限，账号身份填授权用户的 OpenID，本地 JSON 含 client_id、client_secret、access_token。当前版本 B 站授权过期需重新绑定。请勿使用 Cookie。账号显示已配置仅表示文件存在，派发前会核验授权身份。

B 站仅支持自制视频。选择平台后填写分区 ID、标签、封面并确认公开投稿。MCP 的 publish_video 用 targets 指定账号 ID 列表，bili 对象含 title、description、tid、tag、cover（网页上传返回的封面 ID）及 original=true，仍须网页确认。提交回执只表示平台收稿，审核结果请在创作中心核查。对结果不确定的投稿不会自动重发。

## 个人账号网页辅助投稿

在发布中心的账号管理选择「B 站 · 网页辅助」「抖音 · 网页辅助」或「小红书 · 网页辅助」。填写备注及区分账号的英文代号或 UID。无需营业执照、OpenID、开发密钥或浏览器 Cookie。此处仅记录目标，不会自动切换平台账号。同平台多个账号请分别使用独立的浏览器配置文件。

1. 从文件管理选择成片或选择本地视频，仅勾选所需的网页辅助账号。若同时勾选自动上传账号，这些账号会独立执行。
2. 输入发布码并等缓存完成。在「待辅助投稿」打开任务，预览视频，可重新选帧或下载封面。预览权限仅对当前浏览器的该任务有效，1 小时后需重新打开。浏览器不支持的视频编码请下载后在平台选择封面。
3. 点击官方创作中心，在对应网站登录并核对账号。选择本地原视频或从 Hub 下载的视频，按需复制文案和标签，自行检查可见性后提交。网页辅助不会自动代填或操作第三方网站。
4. 返回 Hub，可填入 HTTPS 作品链接，点击「我已在平台投稿」。此记录由用户确认，不代表平台审核状态。完成或取消只释放本任务的缓存，不删除原文件或其他账号的缓存。
