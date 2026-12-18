"""Run inside the existing private youtube-nas-upload/queue on fnOS."""
import datetime as dt
import hashlib
import json
import os
from pathlib import Path as P
import re
import subprocess
import sys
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
    write(root/'status.json',dict(at=time.time(),jobs=jobs,errors=errors,logs=logs[-8:],
         used=read(P('daily-count.json'),{}).get(day(),0),limit=P('limit').read_text() if P('limit').exists() else '',
         connected=P('request.token').exists()))


def dispatch():
    files=sorted(root.glob('*.job'),key=lambda p:p.stat().st_mtime)
    for path in files:
        j=read(path)
        if j['state'] not in ('queued','processing','uploading','checking') or j.get('retry',0)>time.time():
            continue
        if j['state'] in ('queued','checking') and (read(P('daily-count.json'),{}).get(day(),0)>=10 or
             (P('limit').exists() and (P('limit').read_text()>=day() or time.strftime('%H:%M')<'12:30'))):
            continue
        if P('pause').exists() or not P('enabled').exists():
            return
        import agent as a  # shares queue.lock, tunnel, channel and daily budget
        key=path.stem
        if not re.fullmatch('[a-f0-9]{32}',key):
            return
        source=root/(key+P(j['path']).suffix.lower())
        receipt=P(key+'.json')
        log=P(key+'.log')
        def update(state,**kw):
            j.update(state=state,**kw)
            write(path,j)
        try:
            if j['state']=='uploading' and not receipt.exists():
                update('review',error='上传中断，需在 YouTube Studio 核对')
                return
            a.start()
            a.refresh()
            assert a.api('channels?part=id&mine=true')['items'][0]['id']==a.channel
            if not receipt.exists():
                update('checking')
                with source.open('rb') as f:
                    assert hashlib.file_digest(f,'sha256').hexdigest()==j['sha']
                if any(x['sha']==j['sha'] for x in a.plan) or any(
                    other.get('sha')==j['sha'] and other['state'] in ('processing','done','review')
                    for other in (read(p) for p in files)):
                    update('duplicate')
                    source.unlink(missing_ok=True)
                    return
                if P('pause').exists() or not P('enabled').exists():
                    update('queued')
                    return
                if P('limit').exists():
                    P('limit').replace('previous-limit')
                if not a.reserve(0):
                    update('queued')
                    return
                update('uploading',percent=0,error='')
                with log.open('wb') as out:
                    proc=subprocess.Popen(['./youtubeuploader','-filename',str(source),'-privacy','unlisted',
                        '-notify=false','-title',j['title'],'-description',j['description'] or j['title'],
                        '-metaJSONout',str(receipt)],stdout=out,stderr=out,
                        env=dict(os.environ,HTTPS_PROXY=a.proxy,https_proxy=a.proxy),pass_fds=(a.lock.fileno(),))
                    while proc.poll() is None:
                        time.sleep(4)
                        update('uploading',**progress(log))
                if not receipt.exists():
                    if b'uploadLimitExceeded' in log.read_bytes()[-8192:]:
                        P('limit').write_text(day())
                        update('queued',error='平台限额，次日 12:30 后再试')
                        a.fault('YOUTUBE_LIMIT',0)
                    else:
                        update('review',error='结果不明，请在 YouTube Studio 核对')
                        a.fault('UPLOAD_FAILED',0)
                    return
            vid=read(receipt)['id']
            update('processing',video=vid,percent=100)
            item=a.api('videos?part=status,snippet&id='+vid)['items'][0]
            if item['snippet']['channelId']!=a.channel or item['status']['privacyStatus']!='unlisted' or item['status']['uploadStatus'] in ('failed','rejected','deleted'):
                update('review',error='请核查频道、可见性或处理结果')
            elif item['status']['uploadStatus']=='processed':
                update('done',error='')
                source.unlink(missing_ok=True)
            else:
                update('processing',retry=time.time()+120)
        except Exception as e:
            kind=str(e) if str(e) in ('API_FAILED','AUTH_FAILED') else type(e).__name__
            a.fault(kind,0)
            state='processing' if receipt.exists() else ('review' if j['state']=='uploading' else 'failed' if isinstance(e,(AssertionError,FileNotFoundError)) else 'queued')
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
