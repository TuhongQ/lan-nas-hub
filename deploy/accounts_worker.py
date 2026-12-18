"""Host-only account binding and quota handling. No tokens in the shared spool."""
from pathlib import Path as P
import json
import os
import re
import sys
import time

if __package__:
    from app import publish_registry as registry
else:
    import publish_registry as registry


def folder(key):
    if key=='primary':
        return P.cwd()
    if not re.fullmatch('[0-9a-f]{32}',key):
        raise ValueError('Invalid account')
    return P.cwd()/'accounts'/key


def configured(a):
    base=folder(a['id'])
    names=['client_secrets.json','request.token'] if a['platform']=='youtube' else ['bilibili.json']
    return all((base/n).is_file() and (base/n).stat().st_size for n in names)


def lookup(root):
    if not (root/'accounts.sqlite3').exists():
        return {'primary':dict(id='primary',platform='youtube',enabled=True,cap=10)}
    return registry.accounts(root)


def quota(a,day):
    p=folder(a['id'])/'daily-count.json'
    return json.loads(p.read_text()).get(day,0) if p.exists() else 0


def stats(root,day):
    return {k:dict(used=quota(a,day),configured=configured(a))
            for k,a in lookup(root).items()}


def refresh_youtube(agent,base):
    # The existing relay helper resolves the token relative to the working
    # directory. This single-job process restores cwd before any queue writes.
    previous=P.cwd()
    try:
        os.chdir(base)
        data=json.loads(P('request.token').read_text())
        client=json.loads(P('client_secrets.json').read_text())
        web=client.get('web') or client['installed']
        result=agent.call('https://oauth2.googleapis.com/token',dict(
            client_id=web['client_id'],client_secret=web['client_secret'],
            grant_type='refresh_token',refresh_token=data['refresh_token']))
        data.update(access_token=result['access_token'],
                    expiry=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime(time.time()+result['expires_in'])))
        agent.save('request.token',data)
    finally:
        os.chdir(previous)


def youtube_api(agent,base,path):
    previous=P.cwd()
    try:
        os.chdir(base)
        return agent.api(path)
    finally:
        os.chdir(previous)


def bind(key,platform):
    root=P('/vol1/.hub-publish')
    account=lookup(root)[key]
    if key=='primary' or account['platform']!=platform:
        raise ValueError('Invalid target')
    base=folder(key)
    base.mkdir(parents=True,exist_ok=True,mode=0o700)
    data=json.load(sys.stdin)
    if platform=='youtube':
        client=data['client']
        web=client.get('web') or client['installed']
        if not web.get('client_id') or not web.get('client_secret') or not data['token'].get('refresh_token'):
            raise ValueError('Missing YouTube OAuth fields')
        files={'client_secrets.json':client,'request.token':data['token']}
    else:
        files={'bilibili.json':{k:data[k] for k in ('client_id','client_secret','access_token')}}
    for name,doc in files.items():
        tmp=base/(name+'.new')
        tmp.write_text(json.dumps(doc))
        tmp.replace(base/name)


if __name__=='__main__':
    import fcntl
    os.umask(0o077)
    os.chdir(P(__file__).resolve().parent)
    with open('publish.lock','a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        bind(*sys.argv[1:])
