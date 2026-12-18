import json
import os
import sys
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import publish_registry as reg
from app.routers import publish as p
from deploy import accounts_worker as accounts, bilibili_publish as bili, publisher as worker


@pytest.fixture
def env(tmp_path,monkeypatch):
    monkeypatch.chdir(tmp_path)
    root=tmp_path/'spool'
    root.mkdir()
    monkeypatch.setattr(p,'ROOT',root)
    monkeypatch.setattr(worker,'root',root)
    (root/'access').write_text('test')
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
    assert client.post(url,json=data).status_code==403
    client.headers['x-publish-key']='test'
    assert client.post(url,json=data).status_code==200
    assert client.post(url,json=dict(data,identity='UC'+'y'*22)).status_code==409
    assert client.post(url,json=dict(data,id=None)).status_code==409
    assert client.post(url,json=dict(data,cap=11)).status_code==422
    assert client.post('/api/publish/local?name=f.mp4',content=b'test',
        headers={'x-publish-options':json.dumps({'targets':[other]})}).status_code==409


def test_shared_cache_separate_receipts(env):
    client,other,b=env
    client.headers['x-publish-key']='test'
    cover=client.post('/api/publish/cover',content=b'\xff\xd8\xfftest').json()['id']
    meta=dict(title='B',description='info',tag='test',tid=1,cover=cover,original=True)
    def post(opts):
        return client.post('/api/publish/local?name=f.mp4',content=b'test',
            headers={'x-publish-options':json.dumps(opts)})
    assert post(dict(targets=[b])).status_code==400
    assert post(dict(targets=['primary',b],bili=meta)).status_code==200
    jobs=p.overview()['jobs']
    assert {j['platform'] for j in jobs}=={'youtube','bilibili'}
    first,second=list(p.ROOT.glob('*.mp4'))
    assert os.path.samefile(first,second)
    first.unlink()
    assert second.read_bytes()==b'test'
    assert post(dict(targets=['primary'])).json()['state']=='duplicate'
    assert post(dict(targets=[other])).json()['state']=='queued'


def test_signature():
    auth=dict(client_id='93a0f774fae84e6c',client_secret='test_secret',access_token='example')
    headers=bili.signed(auth,b'',1730185575,'1730185575446751000')
    assert headers['Authorization']=='93daf316cf499f313e6e7c487857fe3b1c8e9b6a262123e36ddf867bd97e5e1f'


def test_bili_upload_protocol(env,monkeypatch):
    monkeypatch.setattr(bili,'CHUNK',3)
    def reply(data):
        r=MagicMock(status_code=200)
        r.json.return_value={'code':0,'data':data}
        return r
    session=MagicMock()
    session.request.side_effect=[reply(x) for x in (
        dict(openid='owner'),dict(url='cover'),dict(upload_token='example'),{},{},{},dict(resource_id='R'))]
    source=p.ROOT/'video.mp4'
    source.write_bytes(b'12345')
    cover=p.ROOT/'cover'
    cover.write_bytes(b'jpeg')
    result=bili.submit(dict(identity='owner'),dict(client_id='app',client_secret='test',access_token='test'),
        source,cover,dict(size=5,bili=dict(title='video',description='',tag='x',tid=1,original=True)),MagicMock(),session)
    assert result=='R'
    parts=[c.kwargs for c in session.request.call_args_list if c.args[1]==bili.PART]
    assert [c['data'] for c in parts]==[b'123',b'45']
    assert [c['params']['part_number'] for c in parts]==[1,2]
    assert all('access-token' not in c['headers'] for c in parts)


def test_wrong_youtube_channel_never_uploads(env,monkeypatch):
    client,other,b=env
    client.post('/api/publish/local?name=x.mp4',headers={'x-publish-key':'test',
        'x-publish-options':json.dumps(dict(targets=[other]))},content=b'video')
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


def test_bili_receipt_is_not_youtube_and_no_repost(env,monkeypatch):
    client,other,b=env
    client.headers['x-publish-key']='test'
    cover=client.post('/api/publish/cover',content=b'\xff\xd8\xfftest').json()['id']
    meta=dict(title='B',description='info',tag='test',tid=1,cover=cover,original=True)
    result=client.post('/api/publish/local?name=one.mp4',content=b'payload',
        headers={'x-publish-options':json.dumps(dict(targets=[b],bili=meta))})
    assert result.status_code==200
    assert not list(p.ROOT.glob('*.job'))
    (p.ROOT.parent/'enabled').touch()
    folder=accounts.folder(b)
    folder.mkdir(parents=True)
    (folder/'bilibili.json').write_text('{}')
    agent=MagicMock()
    monkeypatch.setitem(sys.modules,'agent',agent)
    submit=MagicMock(return_value='resource')
    monkeypatch.setattr(bili,'submit',submit)
    worker.dispatch()
    worker.dispatch()
    submit.assert_called_once()
    agent.start.assert_not_called()
    job=p.overview()['jobs'][0]
    assert job['state']=='submitted' and job['resource']=='resource'
    assert accounts.quota(reg.accounts(p.ROOT)[b],worker.day())==1
    assert not (p.ROOT.parent/'daily-count.json').exists()


@pytest.mark.parametrize('platform',['bilibili-web','douyin-web','xiaohongshu-web'])
def test_assisted_is_manual_and_media_scoped(env,platform,monkeypatch):
    client,_,_=env
    client.headers['x-publish-key']='test'
    key=client.post('/api/publish/accounts',json=dict(platform=platform,identity='profile1',label='personal',cap=10)).json()['id']
    def prepare(payload):
        return client.post('/api/publish/local?name=one.mp4',content=payload,
            headers={'x-publish-options':json.dumps(dict(targets=[key]))}).json()
    job=prepare(b'first-video')
    other=prepare(b'next-video')
    assert job['state']=='assisted'
    assert prepare(b'first-video')['state']=='duplicate'
    agent=MagicMock()
    monkeypatch.setitem(sys.modules,'agent',agent)
    (p.ROOT.parent/'enabled').touch()
    worker.dispatch()
    agent.start.assert_not_called()
    assert all(j['state'] in ('assisted','duplicate') for j in p.overview()['jobs'])
    base='/api/publish/assist/'+job['id']
    assert client.get(base+'/media').status_code==403
    assert client.post(base).status_code==200
    assert client.get(base+'/media',headers={'Range':'bytes=0-4'}).content==b'first'
    assert client.get('/api/publish/assist/'+other['id']+'/media').status_code==403
    assert client.get(base+'/media?download=true').headers['content-disposition'].startswith('attachment')
    assert client.post(base+'/result',json={'action':'record','url':'https://bilibili.com.bad.example/a'}).status_code==400
    assert client.post(base+'/result',json={'action':'record','url':'https://www.'+p.WEB[platform][0]+'/video/123'}).json()['state']=='manual_done'
    assert not (p.ROOT/(job['id']+'.mp4')).exists()
    assert client.get(base+'/media').status_code==409
    assert client.post('/api/publish/assist/'+other['id']+'/result',json={'action':'cancel'}).json()['state']=='cancelled'
    assert prepare(b'next-video')['state']=='assisted'


def test_assist_shares_cache_without_changing_youtube(env):
    client,_,_=env
    client.headers['x-publish-key']='test'
    key=reg.configure(p.ROOT,'bilibili-web','uid','label',10,True)
    result=client.post('/api/publish/local?name=test.mp4',content=b'same source',
        headers={'x-publish-options':json.dumps(dict(targets=[key,'primary']))})
    assert result.status_code==200
    jobs=p.overview()['jobs']
    assert sorted(j['state'] for j in jobs)==['assisted','queued']
    yt=next(j for j in jobs if j['account']=='primary')
    assert client.post('/api/publish/assist/'+result.json()['id']+'/result',json={'action':'cancel'}).status_code==200
    assert (p.ROOT/(yt['id']+'.mp4')).read_bytes()==b'same source'


def test_creator_shortcuts_ready_without_binding(env):
    client,_,_=env
    reg.initialize(p.ROOT)
    rows=client.get('/api/publish').json()['accounts']
    shortcuts=[a for a in rows if a['platform'] in p.WEB]
    assert len(shortcuts)==3
    assert all(a['enabled'] and a['configured'] and a['mode']=='assisted' for a in shortcuts)
    assert set(a['platform'] for a in shortcuts)==set(p.WEB)
    assert all(a['id']!='primary' for a in shortcuts)
