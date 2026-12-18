import json
import os
import sys
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import publish_registry as reg
from app.routers import publish as p
from deploy import accounts_worker as accounts, publisher as worker


@pytest.fixture
def env(tmp_path,monkeypatch):
    monkeypatch.chdir(tmp_path)
    root=tmp_path/'spool'
    root.mkdir()
    monkeypatch.setattr(p,'ROOT',root)
    monkeypatch.setattr(worker,'root',root)
    reg.initialize(root)
    other=reg.configure(root,'youtube','UC'+'x'*22,'other',2,True)
    b=reg.configure(root,'bilibili','owner','B',1,True)
    (root/'status.json').write_text(json.dumps(dict(at=0,used=0,jobs=[],connected=True,
        account_stats={key:dict(configured=True) for key in (b,other)})))
    app=FastAPI()
    app.include_router(p.router)
    app.dependency_overrides[p.security.require_web_auth]=lambda:None
    return TestClient(app),other,b


def test_account_guard_and_immutable_identity(env):
    client,other,b=env
    data=dict(id=other,platform='youtube',identity='UC'+'x'*22,label='edited',cap=3,enabled=False)
    url='/api/publish/accounts'
    assert client.post(url,json=data,headers={'sec-fetch-site':'cross-site'}).status_code==403
    assert client.post(url,json=data).status_code==200
    assert client.post(url,json=dict(data,identity='UC'+'y'*22)).status_code==409
    assert client.post(url,json=dict(data,id=None)).status_code==409
    assert client.post(url,json=dict(data,cap=11)).status_code==422
    assert client.post(url,json=dict(data,platform='bilibili')).status_code==422
    assert {a['platform'] for a in p.overview()['accounts']}=={'youtube'}


def test_multi(env):
    client,other,b=env
    j=p.make(p.Video(node_id='node',path='test.mov',targets=['primary',other]),20)
    j.update(transfer='nas')
    p.start(j)
    assert {x['account'] for x in p.overview()['jobs']}=={'primary',other}
    assert not list(p.ROOT.glob('*.mov'))
    with pytest.raises(p.HTTPException):
        p.start(j)


def test_short_stream(env,monkeypatch):
    import io
    monkeypatch.setattr(worker,'source',lambda *args:io.BytesIO(b'abc'))
    sent=[]
    with pytest.raises(ValueError):
        worker.pump(None,dict(size=4),sent.append)
    assert not sent


def test_wrong_youtube_channel_never_uploads(env,monkeypatch):
    client,other,b=env
    j=p.make(p.Video(node_id='node',path='test.mov',targets=[other]),20)
    j.update(transfer='nas')
    p.start(j)
    (p.ROOT.parent/'enabled').touch()
    folder=accounts.folder(other)
    folder.mkdir(parents=True)
    for f in ['client_secrets.json','request.token']:
        (folder/f).write_text('{}')
    agent=MagicMock()
    agent.api.return_value={'items':[{'id':'wrong'}]}
    monkeypatch.setitem(sys.modules,'agent',agent)
    monkeypatch.setattr(accounts,'refresh_youtube',MagicMock())
    proc=MagicMock()
    monkeypatch.setattr(worker.subprocess,'Popen',proc)
    worker.dispatch()
    proc.assert_not_called()
    assert p.overview()['jobs'][0]['state']=='failed'
    assert not (folder/'daily-count.json').exists()


def test_browser_socket(env):
    import asyncio
    import hashlib
    import time
    from types import SimpleNamespace
    client,other,b=env
    worker.write(p.ROOT/'status.json',dict(at=time.time(),jobs=[],connected=True))
    data=b'streaming-test'
    async def stream():
        yield data
    async def run():
        request=SimpleNamespace(headers={'content-length':str(len(data)),
            'x-publish-options':json.dumps(dict(sha=hashlib.sha256(data).hexdigest()))},stream=stream)
        task=asyncio.create_task(p.local(request,'test.mp4'))
        for _ in range(100):
            await asyncio.sleep(.01)
            if list(p.ROOT.glob('*.job')):
                break
        path=next(p.ROOT.glob('*.job'))
        job=worker.read(path)
        received=[]
        await asyncio.to_thread(worker.pump,path,job,received.append)
        assert b''.join(received)==data
        worker.write(path,dict(job,state='processing'))
        assert (await task)['state']=='processing'
        assert not list(p.ROOT.glob('*.mp4'))
        assert not list(p.ROOT.glob('*.sock'))
    asyncio.run(run())
