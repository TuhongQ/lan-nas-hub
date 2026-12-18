"""MCP writes require explicit review in the web application."""
from app.routers import publish as p


def register(server, check, audit):
    @server.tool()
    async def list_video_platforms() -> dict:
        """查询 YouTube 发布服务和共享每日额度。"""
        data=p.overview()
        return dict(platform='YouTube',privacy='unlisted',cap=10,
                    **{k:data.get(k) for k in ('online','used','limit','connected')})

    @server.tool()
    async def list_publish_tasks() -> dict:
        """查看视频队列、进度和异常记录。"""
        return p.overview()

    @server.tool()
    async def get_publish_progress(task_id:str) -> dict:
        """按任务 ID 查询发布状态。"""
        return next((x for x in p.overview()['jobs'] if x['id']==task_id),{})

    @server.tool()
    async def get_publish_history() -> list[dict]:
        """查看已发布历史。"""
        return [x for x in p.overview()['jobs'] if x['state']=='done']

    @server.tool()
    async def check_video_duplicate(sha256:str) -> list[dict]:
        """按 SHA-256 查找重复成片。"""
        return [x for x in p.overview()['jobs'] if x.get('sha')==sha256.lower()]

    @server.tool()
    async def publish_video(node_id:str,path:str,title:str='',description:str='') -> dict:
        """创建 YouTube 不公开投稿草稿，须在发布中心确认。"""
        node=check('publish_video',node_id,'read',path)
        result=await p.draft(p.Video(node_id=node_id,path=path,title=title,description=description))
        audit('publish_video',node,path,details=result['id'])
        return result

    @server.tool()
    async def batch_publish_videos(node_id:str,paths:list[str]) -> list[dict]:
        """同一存储批量创建投稿草稿，须网页确认。"""
        if len(paths)>50:
            raise ValueError('每批最多 50 部')
        return [await publish_video(node_id,path) for path in paths]

    @server.tool()
    async def retry_publish_task(task_id:str) -> dict:
        """为缓存失败的 NAS 任务创建重试草稿，须网页确认。"""
        j=await get_publish_progress(task_id)
        if j.get('state')!='cached_error' or not j.get('node'):
            raise ValueError('仅允许重建 NAS 缓存失败的任务')
        return await publish_video(j['node'],j['path'],j['title'],j['description'])
