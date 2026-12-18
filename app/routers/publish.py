"""Private spool shared with a single host dispatcher. No OAuth secrets in Docker."""
import asyncio
import hashlib
import hmac
import json
import re
import shutil
import time
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app import security
from app.services import storage

ROOT = Path('/publish')
router = APIRouter(prefix='/api/publish', dependencies=[Depends(security.require_web_auth)])
tasks = set()
slots = asyncio.Semaphore(2)


def guard(request: Request):
    if not (ROOT/'access').is_file():
        raise HTTPException(503, '未配置发布服务')
    if not hmac.compare_digest(request.headers.get('x-publish-key','').encode(),
                               (ROOT/'access').read_bytes().strip()):
        raise HTTPException(403, '发布码不正确')


def save(job):
    path = ROOT/(job['id']+'.job')
    tmp = path.with_suffix('.new')
    tmp.write_text(json.dumps(job, ensure_ascii=False))
    tmp.replace(path)


def overview():
    status = ROOT/'status.json'
    if not status.exists():
        return dict(online=False, jobs=[], errors=[], used=0)
    result = json.loads(status.read_text())
    result['online'] = time.time()-result['at'] < 100
    result['jobs'] = [json.loads(f.read_text()) for f in ROOT.glob('*.job')] + result['jobs']
    return result


class Video(BaseModel):
    node_id: str
    path: str
    title: str = ''
    description: str = ''


def make(video, size):
    path = security.normalize_rel_path(video.path)
    title = (video.title.strip() or Path(path).stem).strip()
    if not re.search(r'\.(mp4|mov|m4v|mkv|avi|webm)$',path,re.I) or not size:
        raise HTTPException(400,'请选择非空视频')
    if not 1 <= len(title) <= 100 or len(video.description.encode()) > 5000 or re.search(r'[<>\x00]',title+video.description):
        raise HTTPException(400,'标题或简介超出限制，不能包含尖括号')
    return dict(id=uuid.uuid4().hex,node=video.node_id,path=path,title=title,
                description=video.description,size=size,state='draft',created=int(time.time()))


async def draft(video):
    path = security.normalize_rel_path(video.path)
    info = await storage.stat_item(video.node_id,path)
    job = make(video,0 if info['is_dir'] else info['size'])
    if not (ROOT/'status.json').exists():
        raise HTTPException(503,'未配置发布服务')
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
            duplicate = next((j for j in overview()['jobs'] if j.get('sha')==sha and
                              j['id']!=job['id'] and j['state'] not in ('failed','duplicate','draft','cached_error')),None)
            job.update(sha=sha,state='duplicate' if duplicate else 'queued',percent=0)
            if duplicate:
                job.update(video=duplicate.get('video'),same_as=duplicate['id'])
                path.unlink(missing_ok=True)
            save(job)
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
    job=make(Video(node_id='',path=Path(name).name,title=title,description=description),
             int(request.headers.get('content-length','0')))
    job['state']='caching'
    save(job)
    await cache(job, request.stream())
    return job


@router.post('/{key}/approve',dependencies=[Depends(guard)])
async def approve(key:str):
    if not re.fullmatch('[a-f0-9]{32}',key) or not (ROOT/(key+'.job')).exists():
        raise HTTPException(404)
    job=json.loads((ROOT/(key+'.job')).read_text())
    if job['state'] in ('draft','cached_error') and job['node']:
        start(job)
    elif job['state']=='failed':
        job.update(state='queued',error='',retry=0)
        save(job)
    else:
        raise HTTPException(409,'当前状态禁止重复提交')
    return job


async def recover():
    for f in ROOT.glob('*.job'):
        job=json.loads(f.read_text())
        if job['state']=='caching':
            if job['node']:
                start(job)
            else:
                (ROOT/(job['id']+Path(job['path']).suffix.lower())).unlink(missing_ok=True)
                job.update(state='cached_error',error='请重新选择本地文件')
                save(job)
