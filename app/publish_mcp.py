"""MCP writes require explicit review in the web application."""
from app.routers import publish as p


def register(server, check, audit):
    @server.tool()
    async def list_video_platforms() -> dict:
        """查询发布平台、账号及每日额度。"""
        data=p.overview()
        return dict(platform='YouTube',privacy='unlisted',cap=10,platforms=['youtube','bilibili',*p.WEB],accounts=data.get('accounts',[]),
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
        return [x for x in p.overview()['jobs'] if x['state'] in ('done','submitted','manual_done')]

    @server.tool()
    async def check_video_duplicate(sha256:str,account_id:str='') -> list[dict]:
        """按 SHA-256 查找重复成片。"""
        return [x for x in p.overview()['jobs'] if x.get('sha')==sha256.lower() and (not account_id or x.get('account')==account_id)]

    @server.tool()
    async def publish_video(node_id:str,path:str,title:str='',description:str='',targets:list[str]|None=None,bili:dict|None=None) -> dict:
        """创建投稿草稿，默认 YouTube 主账号。网页辅助账号只备料，需本人在创作中心投稿。B站 API 才需要封面 ID 和原创信息。"""
        node=check('publish_video',node_id,'read',path)
        result=await p.draft(p.Video(node_id=node_id,path=path,title=title,description=description,targets=targets or ['primary'],bili=bili))
        audit('publish_video',node,path,details=result['id'])
        return result

    @server.tool()
    async def batch_publish_videos(node_id:str,paths:list[str],targets:list[str]|None=None) -> list[dict]:
        """同一存储批量创建投稿草稿，须网页确认。"""
        if len(paths)>50:
            raise ValueError('每批最多 50 部')
        return [await publish_video(node_id,path,targets=targets) for path in paths]

    @server.tool()
    async def retry_publish_task(task_id:str) -> dict:
        """为缓存失败的 NAS 任务创建重试草稿，须网页确认。"""
        j=await get_publish_progress(task_id)
        if j.get('state')!='cached_error' or not j.get('node'):
            raise ValueError('仅允许重建 NAS 缓存失败的任务')
        return await publish_video(j['node'],j['path'],j['title'],j['description'],j.get('targets'),j.get('bili'))
