"""Run inside the existing private youtube-nas-upload/queue on fnOS."""
import datetime as dt
import hashlib
import socket
from contextlib import contextmanager
import json
import os
from pathlib import Path as P
import re
import subprocess
import sys

if __package__:
    from . import accounts_worker as accounts
else:
    import accounts_worker as accounts
import time

root=P('/vol1/.hub-publish')
day=lambda: dt.date.today().isoformat()


def read(path, default=None):
    return json.loads(path.read_text()) if path.exists() else default


def write(path, obj):
    tmp=path.with_suffix('.tmp')
    tmp.write_text(json.dumps(obj,ensure_ascii=False))
    tmp.replace(path)


def progress(log):
    with log.open('rb') as f:
        f.seek(max(0,log.stat().st_size-4096))
        matches=re.findall(rb'([\d.]+ MiB/s).*?\(([\d.]+)%\) ETA (\S+)',f.read())
    if not matches:
        return {}
    speed,pct,eta=matches[-1]
    return dict(speed=speed.decode(),percent=float(pct),eta=eta.decode())


def busy():
    import fcntl
    with open('queue.lock','a') as f:
        try:
            fcntl.flock(f,fcntl.LOCK_NB|fcntl.LOCK_EX)
        except BlockingIOError:
            return True
    return P('pause').exists() or not P('enabled').exists()


@contextmanager
def source(path,j):
    if j.get('transfer')=='browser':
        with socket.socket(socket.AF_UNIX) as conn:
            conn.settimeout(120)
            conn.connect(str(path.with_suffix('.sock')))
            with conn.makefile('rb') as stream:
                yield stream
        return
    if j.get('transfer')!='nas':
        raise ValueError('旧任务请重新选择文件')
    with subprocess.Popen(['/usr/bin/docker','exec','lan-nas-hub','python','-m',
                           'app.publish_source',path.name],stdout=subprocess.PIPE) as reader:
        try:
            yield reader.stdout
            if reader.wait()!=0:
                raise IOError('source read failed')
        finally:
            if reader.poll() is None:
                reader.kill()


def pump(path,j,send=None,update=None):
    digest=hashlib.sha256()
    size=0
    last=start=time.monotonic()
    tail=b''
    with source(path,j) as stream:
        while chunk:=stream.read(1024*1024):
            size+=len(chunk)
            if size>j['size']:
                raise ValueError('source grew')
            digest.update(chunk)
            if send:
                if tail:
                    send(tail)
                tail=chunk
                now=time.monotonic()
                if now-last>4:
                    last=now
                    update('uploading',percent=round((size-len(tail))*100/j['size'],1),
                           speed=f'{size/(now-start)/1048576:.1f} MiB/s')
    sha=digest.hexdigest()
    if size!=j['size'] or j.get('sha',sha)!=sha:
        raise ValueError('source changed')
    if send:
        send(tail)
    return sha


def snapshot():
    jobs=[]
    for x in read(P('plan-fnos.json')):
        k=str(x['i'])
        state='done' if x['id'] else 'queued'
        extra={}
        if not x['id'] and P(k+'.pending').exists():
            log=max(P('.').glob(k+'-*.log'),default=None)
            state='review'
            if log and time.time()-log.stat().st_mtime<180:
                state='uploading'
                extra=progress(log)
        jobs.append(dict(id='cat-'+k,title=x['title'],size=x['size'],video=x['id'],
                         sha=x['sha'],state=state,**extra))
    errors=[json.loads(line) for line in P('errors.jsonl').read_text().splitlines()[-10:]] if P('errors.jsonl').exists() else []
    with open('run.log','rb') as f:
        f.seek(max(0,os.fstat(f.fileno()).st_size-16000))
        logs=[s for s in f.read().decode(errors='ignore').splitlines() if re.fullmatch(r'[0-9 :\-]+[a-zA-Z0-9 ;_\-]+',s)]
    write(root/'status.json',dict(at=time.time(),busy=busy(),account_stats=accounts.stats(root,day()),jobs=jobs,errors=errors,logs=logs[-8:],
         used=read(P('daily-count.json'),{}).get(day(),0),limit=P('limit').read_text() if P('limit').exists() else '',
         connected=P('request.token').exists()))


def dispatch():
    files=sorted([*root.glob('*.job'),*root.glob('*.task')],key=lambda p:(read(p).get('transfer')!='browser',p.stat().st_mtime))
    registry=accounts.lookup(root)
    for path in files:
        j=read(path)
        if j['state'] not in ('queued','processing','uploading','checking','submitting') or j.get('retry',0)>time.time():
            continue
        target=j.get('account','primary')
        account=registry.get(target)
        if not account or not account['enabled'] or account['platform']!=j.get('platform','youtube'):
            continue
        if account['platform']!='youtube':
            continue
        browser=j.get('transfer')=='browser'
        if browser and j['state'] in ('queued','checking') and not path.with_suffix('.sock').is_socket():
            write(path,dict(j,state='failed',error='直传已断开，请重新选择文件'))
            continue
        primary=target=='primary'
        base=accounts.folder(target)
        limit=base/'limit'
        if j['state'] in ('queued','checking') and (accounts.quota(account,day())>=account['cap'] or
             (limit.exists() and (limit.read_text()>=day() or time.strftime('%H:%M')<'12:30'))):
            continue
        if P('pause').exists() or not P('enabled').exists():
            return
        import agent as a  # shares queue.lock, tunnel, channel and daily budget
        key=path.stem
        if not re.fullmatch('[a-f0-9]{32}',key):
            return
        receipt=P(key+'.json').resolve()
        log=P(key+'.log')
        def update(state,**kw):
            j.update(state=state,**kw)
            write(path,j)
        try:
            if j['state'] in ('submitting','uploading') and not receipt.exists():
                update('review',error='上传中断，需在 YouTube Studio 核对')
                return
            if not primary and not accounts.configured(account):
                update('failed',error='请先绑定授权')
                return
            a.start()
            if primary:
                a.refresh()
            else:
                accounts.refresh_youtube(a,base)
            channel=a.channel if primary else account['identity']
            def api(path):
                return accounts.youtube_api(a,base,path)
            channels=api('channels?part=id&mine=true')['items']
            if len(channels)!=1 or channels[0]['id']!=channel:
                update('failed',error='授权频道不匹配')
                return
            if not receipt.exists():
                update('checking')
                if not browser:
                    update('checking',sha=pump(path,j))
                if (primary and any(x['sha']==j['sha'] for x in a.plan)) or any(
                    other.get('account','primary')==target and other.get('sha')==j['sha'] and other['state'] in ('processing','done','review','submitted')
                    for other in (read(p) for p in files)):
                    update('duplicate')
                    return
                if P('pause').exists() or not P('enabled').exists():
                    update('queued')
                    return
                current=accounts.lookup(root).get(target)
                if not current or not current['enabled'] or accounts.quota(current,day())>=current['cap']:
                    update('queued')
                    return
                if limit.exists():
                    limit.replace(base/'previous-limit')
                if primary:
                    if not a.reserve(0):
                        update('queued')
                        return
                else:
                    budget=base/'daily-count.json'
                    counts=read(budget,{})
                    counts[day()]=counts.get(day(),0)+1
                    write(budget,counts)
                update('uploading',percent=0,error='')
                with log.open('wb') as out:
                    proc=subprocess.Popen([str(P('youtubeuploader').absolute()),'-filename','-','-privacy','unlisted',
                        '-notify=false','-title',j['title'],'-description',j['description'] or j['title'],
                        '-metaJSONout',str(receipt)],stdin=subprocess.PIPE,stdout=out,stderr=out,
                        cwd=base,env=dict(os.environ,HTTPS_PROXY=a.proxy,https_proxy=a.proxy),pass_fds=(a.lock.fileno(),))
                    try:
                        pump(path,j,proc.stdin.write,update)
                        proc.stdin.close()
                        proc.wait()
                    except BrokenPipeError:
                        proc.wait()
                    except BaseException:
                        proc.kill()
                        proc.wait()
                        raise
                if not receipt.exists():
                    if b'uploadLimitExceeded' in log.read_bytes()[-8192:]:
                        limit.write_text(day())
                        update('queued',error='平台限额，次日 12:30 后再试')
                        a.fault('YOUTUBE_LIMIT',0)
                    else:
                        update('review',error='结果不明，请在 YouTube Studio 核对')
                        a.fault('UPLOAD_FAILED',0)
                    return
            vid=read(receipt)['id']
            update('processing',video=vid,percent=100)
            item=api('videos?part=status,snippet&id='+vid)['items'][0]
            if item['snippet']['channelId']!=channel or item['status']['privacyStatus']!='unlisted' or item['status']['uploadStatus'] in ('failed','rejected','deleted'):
                update('review',error='请核查频道、可见性或处理结果')
            elif item['status']['uploadStatus']=='processed':
                update('done',error='')
            else:
                update('processing',retry=time.time()+120)
        except Exception as e:
            kind=str(e) if str(e) in ('API_FAILED','AUTH_FAILED') else type(e).__name__
            a.fault(kind,0)
            state='processing' if receipt.exists() else ('review' if j['state']=='uploading' else 'failed' if browser or isinstance(e,(ValueError,FileNotFoundError,OSError)) else 'queued')
            update(state,error=kind,retry=time.time()+1800)
        finally:
            if hasattr(a,'tunnel'):
                a.tunnel.terminate()
        return


if __name__=='__main__':
    os.chdir(P(__file__).resolve().parent)
    os.environ['TZ']='Asia/Shanghai'
    time.tzset()
    os.umask(0o077)
    if '--watch' in sys.argv:
        for _ in range(12):
            snapshot()
            time.sleep(5)
    elif '--snapshot' in sys.argv:
        snapshot()
    else:
        dispatch()
