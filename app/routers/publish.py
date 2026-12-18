"""Private spool shared with a single host dispatcher. No OAuth secrets in Docker."""
import asyncio
import sqlite3
from typing import Literal
from urllib.parse import unquote
from app import publish_registry as reg
import hashlib
import hmac
import secrets
from urllib.parse import urlsplit
from fastapi.responses import FileResponse, JSONResponse
import json
import re
import shutil
import time
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app import security
from app.services import storage

ROOT = Path('/publish')
router = APIRouter(prefix='/api/publish', dependencies=[Depends(security.require_web_auth)])
WEB = {
    'bilibili-web': ('bilibili.com','b23.tv'),
    'douyin-web': ('douyin.com',),
    'xiaohongshu-web': ('xiaohongshu.com','xhslink.com'),
}
tasks = set()
slots = asyncio.Semaphore(2)


_MEDIA_SECRET = secrets.token_bytes(32)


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
        if a['platform'] in WEB:
            a.update(configured=True,mode='assisted')
            a['used']=sum(j.get('account')==a['id'] and j.get('state')=='manual_done'
                          and time.strftime('%F',time.localtime(j.get('recorded',0)))==time.strftime('%F')
                          for j in result['jobs'])
        if a['id']==reg.DEFAULT:
            a.update(used=result.get('used',0),configured=result.get('connected',True))
    result['accounts']=list(accounts.values())
    for job in result['jobs']:
        job.setdefault('account',job.get('targets',[reg.DEFAULT])[0])
        job.setdefault('platform',accounts.get(job['account'],{}).get('platform','youtube'))
    return result


class Account(BaseModel):
    id: str | None = None
    platform: Literal['youtube','bilibili','bilibili-web','douyin-web','xiaohongshu-web']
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


@router.post('/cover',dependencies=[Depends(guard)])
async def cover(request:Request):
    size=int(request.headers.get('content-length',0))
    if not 0<size<=2*1024**2:
        raise HTTPException(400,'封面上限 2 MB')
    raw=await request.body()
    if not raw.startswith((b'\xff\xd8\xff',b'\x89PNG\r\n\x1a\n')):
        raise HTTPException(400,'封面仅支持 JPEG 或 PNG')
    key=uuid.uuid4().hex
    (ROOT/(key+'.cover')).write_bytes(raw)
    return {'id':key}


class Submission(BaseModel):
    title:str=Field(min_length=1,max_length=80)
    description:str=Field(default='',max_length=2000)
    tid:int=Field(gt=0,le=32767)
    tag:str=Field(min_length=1,max_length=200)
    cover:str=Field(pattern='^[0-9a-f]{32}$')
    original:Literal[True]


def validate(job):
    accounts={a['id']:a for a in overview().get('accounts',[])}
    for key in job.get('targets',[reg.DEFAULT]):
        a=accounts.get(key)
        if not a or not a['enabled'] or not a['configured']:
            raise HTTPException(409,'目标账号未配置或已停用')
        if a['platform']=='bilibili':
            meta=job.get('bili')
            if not meta or not (ROOT/(meta['cover']+'.cover')).is_file():
                raise HTTPException(400,'B站需要分区、标签、封面及自制投稿确认')
    return accounts


class Video(BaseModel):
    node_id: str
    path: str
    title: str = ''
    description: str = ''
    targets:list[str]=Field(default_factory=lambda:[reg.DEFAULT],min_length=1,max_length=20)
    bili:Submission|None=None


def make(video, size):
    path = security.normalize_rel_path(video.path)
    title = (video.title.strip() or Path(path).stem).strip()
    if not re.search(r'\.(mp4|mov|m4v|mkv|avi|webm)$',path,re.I) or not size:
        raise HTTPException(400,'请选择非空视频')
    if not 1 <= len(title) <= 100 or len(video.description.encode()) > 5000 or re.search(r'[<>\x00]',title+video.description):
        raise HTTPException(400,'标题或简介超出限制，不能包含尖括号')
    if len(set(video.targets))!=len(video.targets):
        raise HTTPException(400,"请勿重复选择账号")
    return dict(targets=video.targets,bili=video.bili.model_dump() if video.bili else None,id=uuid.uuid4().hex,node=video.node_id,path=path,title=title,
                description=video.description,size=size,state='draft',created=int(time.time()))


async def draft(video):
    path = security.normalize_rel_path(video.path)
    info = await storage.stat_item(video.node_id,path)
    job = make(video,0 if info['is_dir'] else info['size'])
    if not (ROOT/'status.json').exists():
        raise HTTPException(503,'未配置发布服务')
    validate(job)
    save(job)
    return job


async def cache(job, stream):
    path = ROOT/(job['id']+Path(job['path']).suffix.lower())
    digest = hashlib.sha256()
    total = 0
    last = 0
    try:
        async with slots:
            if shutil.disk_usage(ROOT).free < job['size']+2**30:
                raise ValueError()
            with path.open('wb') as out:
                async for chunk in stream:
                    total += len(chunk)
                    if total > job['size'] or shutil.disk_usage(ROOT).free < 512*2**20:
                        raise ValueError()
                    await asyncio.to_thread(out.write, chunk)
                    digest.update(chunk)
                    if time.time()-last > 2:
                        last=time.time()
                        job.update(percent=round(total*100/job['size'],1))
                        save(job)
            if total != job['size']:
                raise ValueError()
            sha = digest.hexdigest()
            accounts=validate(job)
            existing=overview()['jobs']
            # One cache per source. Each destination owns a hard link, so completion
            # on one account cannot remove another account's input.
            children=[]
            links=[]
            group=job['id']
            for index,key in enumerate(job.get('targets',[reg.DEFAULT])):
                platform=accounts[key]['platform']
                child=dict(job,id=uuid.uuid5(uuid.NAMESPACE_URL,group+key).hex if index else group,
                           group=group,targets=[key],account=key,platform=platform,
                           sha=sha,state='queued',percent=0)
                if platform in WEB:
                    child.update(state='assisted')
                if platform=='bilibili':
                    child.update(title=job['bili']['title'],description=job['bili']['description'])
                else:
                    child.pop('bili',None)
                duplicate=next((j for j in existing if j.get('sha')==sha and
                    j['id']!=job['id'] and j.get('account',reg.DEFAULT)==key and
                    j['state'] not in ('failed','duplicate','draft','cached_error','cancelled')),None)
                if duplicate:
                    child.update(state='duplicate',video=duplicate.get('video'),same_as=duplicate['id'])
                elif index:
                    link=ROOT/(child['id']+path.suffix)
                    links.append(link)
                children.append(child)
            for link in links:
                if link.exists() and not link.samefile(path):
                    raise ValueError('已有缓存，需人工核对')
                if not link.exists():
                    link.hardlink_to(path)
            for child in reversed(children):
                save(child)
            job.clear()
            job.update(children[0])
            if job['state']=='duplicate':
                path.unlink(missing_ok=True)
    except (Exception, asyncio.CancelledError):
        path.unlink(missing_ok=True)
        job.update(state='cached_error',error='缓存失败，请检查源文件、连接和可用空间')
        save(job)
        if not job['node']:
            raise HTTPException(400,job['error'])


def start(job):
    job.update(state='caching',percent=0,error='')
    save(job)
    task=asyncio.create_task(cache(job,storage.read_stream(job['node'],job['path'])))
    tasks.add(task)
    task.add_done_callback(tasks.discard)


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
    validate(job)
    job['state']='caching'
    save(job)
    await cache(job, request.stream())
    return job


@router.post('/{key}/approve',dependencies=[Depends(guard)])
async def approve(key:str):
    if not re.fullmatch('[a-f0-9]{32}',key):
        raise HTTPException(404)
    path=next((ROOT/(key+ext) for ext in ('.task','.job') if (ROOT/(key+ext)).exists()),None)
    if not path:
        raise HTTPException(404)
    job=json.loads(path.read_text())
    validate(job)
    if job['state'] in ('draft','cached_error') and job['node']:
        start(job)
    elif job['state']=='failed':
        job.update(state='queued',error='',retry=0)
        save(job)
    else:
        raise HTTPException(409,'当前状态禁止重复提交')
    return job


async def recover():
    if not ROOT.is_dir():
        return
    reg.initialize(ROOT)
    for f in [*ROOT.glob('*.job'),*ROOT.glob('*.task')]:
        job=json.loads(f.read_text())
        if job['state']=='caching':
            if job['node']:
                start(job)
            else:
                (ROOT/(job['id']+Path(job['path']).suffix.lower())).unlink(missing_ok=True)
                job.update(state='cached_error',error='请重新选择本地文件')
                save(job)


def assisted_job(key):
    if not re.fullmatch('[a-f0-9]{32}', key):
        raise HTTPException(404)
    path = ROOT / (key + '.task')
    if not path.is_file():
        raise HTTPException(404)
    job = json.loads(path.read_text())
    if job['id'] != key or job['state'] != 'assisted' or job.get('platform') not in WEB:
        raise HTTPException(409, '该任务不在待辅助投稿状态')
    account = reg.accounts(ROOT).get(job['account'])
    if not account or account['platform'] != job['platform']:
        raise HTTPException(409, '账号不匹配')
    cache_path = ROOT / (key + Path(job['path']).suffix.lower())
    if cache_path.is_symlink() or not re.fullmatch(r'\.(mp4|mov|m4v|mkv|avi|webm)', cache_path.suffix):
        raise HTTPException(400)
    return job, account, cache_path


def media_signature(key, expires):
    return hmac.new(_MEDIA_SECRET, f'media:{key}:{expires}'.encode(), hashlib.sha256).hexdigest()


@router.post('/assist/{key}', dependencies=[Depends(guard)])
async def open_assistant(key: str, request: Request):
    job, account, path = assisted_job(key)
    if not account['enabled'] or not path.is_file():
        raise HTTPException(409, '账号已停用或缓存不存在')
    expiry = int(time.time()) + 3600
    response = JSONResponse({'id': key, 'name': Path(job['path']).name})
    response.set_cookie('publish_media', f'{expiry}.{media_signature(key,expiry)}',
                        httponly=True, secure=request.url.scheme=='https', samesite='strict',
                        path=f'/api/publish/assist/{key}/media', max_age=3600)
    return response


@router.get('/assist/{key}/media')
async def assisted_media(key: str, request: Request, download: bool=False):
    stamp, _, signature = request.cookies.get('publish_media','').partition('.')
    if (not re.fullmatch('[0-9]{10}', stamp) or int(stamp)<=time.time()
            or not hmac.compare_digest(media_signature(key,stamp),signature)):
        raise HTTPException(403,'请重新打开辅助投稿')
    job, account, path = assisted_job(key)
    if not account['enabled'] or not path.is_file():
        raise HTTPException(409)
    return FileResponse(path,filename=Path(job['path']).name,
                        content_disposition_type='attachment' if download else 'inline',
                        headers={'Cache-Control':'private, no-store','X-Content-Type-Options':'nosniff',
                                 'Cross-Origin-Resource-Policy':'same-origin'})


class ManualResult(BaseModel):
    action: Literal['record','cancel']
    url: str = Field(default='',max_length=1024)


@router.post('/assist/{key}/result', dependencies=[Depends(guard)])
async def record_assisted(key: str, result: ManualResult):
    job, account, path = assisted_job(key)
    link = result.url.strip()
    if result.action=='record' and link:
        try:
            u = urlsplit(link)
            valid = (u.scheme=='https' and not u.username and not u.password and u.port in (None,443)
                     and any(u.hostname==h or (u.hostname or '').endswith('.'+h) for h in WEB[job['platform']]))
        except ValueError:
            valid = False
        if not valid or '\\' in link:
            raise HTTPException(400,'仅接受所选平台的 HTTPS 作品链接')
    job.update(state='manual_done' if result.action=='record' else 'cancelled',
               recorded=int(time.time()),manual_url=link if result.action=='record' else '')
    save(job)
    path.unlink(missing_ok=True)
    return job
