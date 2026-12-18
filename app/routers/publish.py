"""Private spool shared with a single host dispatcher. No OAuth secrets in Docker."""
import asyncio
import sqlite3
from typing import Literal
from urllib.parse import unquote
from app import publish_registry as reg
from urllib.parse import urlsplit
import json
import re
import time
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app import security
from app.services import storage

ROOT = Path('/publish')
router = APIRouter(prefix='/api/publish', dependencies=[Depends(security.require_web_auth)])
def guard(request: Request):
    """Use the router's Hub session and reject cross-origin browser writes."""
    origin = request.headers.get('origin')
    if (request.headers.get('sec-fetch-site') in ('cross-site', 'same-site')
            or origin and origin.rstrip('/') != str(request.base_url).rstrip('/')):
        raise HTTPException(403, '请从 Hub 页面提交')
    if not ROOT.is_dir():
        raise HTTPException(503, '未配置发布服务')


def save(job):
    suffix='.task' if job.get('account',job.get('targets',[reg.DEFAULT])[0])!=reg.DEFAULT else '.job'
    path = ROOT/(job['id']+suffix)
    tmp = path.with_suffix('.new')
    tmp.write_text(json.dumps(job, ensure_ascii=False))
    tmp.replace(path)


def overview():
    status = ROOT/'status.json'
    if not status.exists():
        return dict(online=False, jobs=[], errors=[], used=0)
    result = json.loads(status.read_text())
    result['online'] = time.time()-result['at'] < 100
    result['jobs'] = [json.loads(f.read_text()) for ext in ('*.job','*.task') for f in ROOT.glob(ext)] + result['jobs']
    accounts=reg.accounts(ROOT)
    for a in accounts.values():
        stats=result.get('account_stats',{}).get(a['id'],{})
        a.update(used=stats.get('used',0),configured=stats.get('configured',False))
        if a['id']==reg.DEFAULT:
            a.update(used=result.get('used',0),configured=result.get('connected',True))
    result['accounts']=list(accounts.values())
    for job in result['jobs']:
        job.setdefault('account',job.get('targets',[reg.DEFAULT])[0])
        job.setdefault('platform',accounts.get(job['account'],{}).get('platform','youtube'))
    result['jobs']=[j for j in result['jobs'] if j['platform']=='youtube' and j['account'] in accounts]
    result['account_stats']={k:v for k,v in result.get('account_stats',{}).items() if k in accounts}
    return result


class Account(BaseModel):
    id: str | None = None
    platform: Literal['youtube']
    identity: str = Field(pattern=r'^[A-Za-z0-9_.-]{1,128}$')
    label: str = Field(min_length=1,max_length=60)
    cap: int = Field(ge=1,le=10)
    enabled: bool = True


@router.post('/accounts',dependencies=[Depends(guard)])
def configure(account:Account):
    if account.platform=='youtube' and not re.fullmatch(r'UC[\w-]{22}',account.identity):
        raise HTTPException(400,'请填写 YouTube 频道 ID')
    if account.id==reg.DEFAULT and account.cap!=10:
        raise HTTPException(400,'猫盘共用的主账号固定为 10 部')
    fields=account.model_dump()
    try:
        key=reg.configure(ROOT,key=fields.pop('id'),**fields)
    except (sqlite3.IntegrityError,ValueError):
        raise HTTPException(409,'账号已存在或身份不匹配')
    return {'id':key}


def validate(job):
    accounts={a['id']:a for a in overview().get('accounts',[])}
    for key in job.get('targets',[reg.DEFAULT]):
        a=accounts.get(key)
        if not a or not a['enabled'] or not a['configured']:
            raise HTTPException(409,'目标账号未配置或已停用')
    return accounts


class Video(BaseModel):
    node_id: str
    path: str
    title: str = ''
    description: str = ''
    targets:list[str]=Field(default_factory=lambda:[reg.DEFAULT],min_length=1,max_length=20)



def make(video, size):
    path = security.normalize_rel_path(video.path)
    title = (video.title.strip() or Path(path).stem).strip()
    if not re.search(r'\.(mp4|mov|m4v|mkv|avi|webm)$',path,re.I) or not size:
        raise HTTPException(400,'请选择非空视频')
    if not 1 <= len(title) <= 100 or len(video.description.encode()) > 5000 or re.search(r'[<>\x00]',title+video.description):
        raise HTTPException(400,'标题或简介超出限制，不能包含尖括号')
    if len(set(video.targets))!=len(video.targets):
        raise HTTPException(400,"请勿重复选择账号")
    return dict(targets=video.targets,id=uuid.uuid4().hex,node=video.node_id,path=path,title=title,
                description=video.description,size=size,state='draft',created=int(time.time()))


async def draft(video):
    path = security.normalize_rel_path(video.path)
    info = await storage.stat_item(video.node_id,path)
    job = make(video,0 if info['is_dir'] else info['size'])
    if not (ROOT/'status.json').exists():
        raise HTTPException(503,'未配置发布服务')
    job.update(transfer="nas",mtime=info.get("mtime"))
    validate(job)
    save(job)
    return job


def start(job):
    validate(job)
    for other in overview()['jobs']:
        if (other.get('account') in job['targets'] and other['state'] in ('queued','checking','uploading')
                and all(other.get(k)==job.get(k) for k in ('node','path','size','mtime'))):
            raise HTTPException(409,'该视频已在队列中')
    for i,target in enumerate(job['targets']):
        item=dict(job,account=target,targets=[target],platform='youtube',state='queued',retry=0,error='')
        if i:
            item['id']=uuid.uuid4().hex
        else:
            job.update(item)
        save(item)


@router.get('')
def status():
    return overview()


@router.post('/nas',dependencies=[Depends(guard)])
async def submit(video: Video):
    job=await draft(video)
    start(job)
    return job


@router.post('/local',dependencies=[Depends(guard)])
async def local(request: Request,name: str,title: str='',description: str=''):
    try:
        opts=json.loads(unquote(request.headers.get('x-publish-options','{}')))
        video=Video(node_id='',path=Path(name).name,title=opts.get('title',title),
                    description=opts.get('description',description),targets=opts.get('targets',[reg.DEFAULT]),bili=opts.get('bili'))
    except (AttributeError,ValueError):
        raise HTTPException(400,'投稿参数不正确')
    job=make(video,
             int(request.headers.get('content-length','0')))
    accounts=validate(job)
    sha=opts.get('sha','')
    if len(video.targets)!=1 or not isinstance(sha,str) or not re.fullmatch('[0-9a-f]{64}',sha):
        raise HTTPException(400,'本地直传需要一个账号和文件校验值')
    target=video.targets[0]
    status=overview()
    if (not status['online'] or (status.get('busy') and not any(j.get('transfer')=='browser' and j['state']=='processing' for j in status['jobs'])) or accounts[target]['used']>=accounts[target]['cap']
            or any(j.get('transfer')=='browser' and j['state'] in ('queued','checking','uploading') for j in status['jobs'])):
        raise HTTPException(409,'上传通道繁忙或已达限额，请稍后重试，或从存储节点选择文件排队')
    job.update(account=target,platform='youtube',state='queued',transfer='browser',sha=sha)
    sock=ROOT/(job['id']+'.sock')
    path=ROOT/(job['id']+('.job' if target==reg.DEFAULT else '.task'))
    connected=asyncio.get_running_loop().create_future()
    def accept(reader,writer):
        if connected.done():
            writer.close()
        else:
            connected.set_result(writer)
    server=await asyncio.start_unix_server(accept,path=str(sock))
    try:
        owner=ROOT.stat()
        if sock.stat().st_uid!=owner.st_uid:
            import os
            os.chown(sock,owner.st_uid,owner.st_gid)
        sock.chmod(0o600)
        save(job)
        for _ in range(90):
            if (await asyncio.wait([connected],timeout=1))[0]:
                break
            current=json.loads(path.read_text())
            if current['state']=='duplicate':
                return current
            if current['state'] in ('failed','review'):
                raise HTTPException(409,current.get('error') or '无法直传')
        else:
            raise HTTPException(409,'通道繁忙，请稍后重新选择本地文件')
        writer=connected.result()
        async for chunk in request.stream():
            writer.write(chunk)
            await writer.drain()
        writer.write_eof()
        await writer.drain()
        for _ in range(60):
            current=json.loads(path.read_text())
            if current['state'] not in ('checking','uploading','queued'):
                break
            await asyncio.sleep(1)
        if current['state'] in ('failed','review'):
            raise HTTPException(409,current.get('error') or '请检查任务记录')
        return current
    finally:
        server.close()
        if connected.done():
            connected.result().close()
        else:
            connected.cancel()
        await server.wait_closed()
        sock.unlink(missing_ok=True)


@router.post('/{key}/approve',dependencies=[Depends(guard)])
async def approve(key:str):
    if not re.fullmatch('[a-f0-9]{32}',key):
        raise HTTPException(404)
    path=next((ROOT/(key+ext) for ext in ('.task','.job') if (ROOT/(key+ext)).exists()),None)
    if not path:
        raise HTTPException(404)
    job=json.loads(path.read_text())
    validate(job)
    if job.get('transfer')!='nas' or job['state'] not in ('draft','failed'):
        raise HTTPException(409,'请重新选择文件或检查状态')
    start(job)
    return job


async def recover():
    if ROOT.is_dir():
        reg.initialize(ROOT)
        for socket_path in ROOT.glob('*.sock'):
            if re.fullmatch('[a-f0-9]{32}',socket_path.stem) and socket_path.is_socket():
                socket_path.unlink(missing_ok=True)
