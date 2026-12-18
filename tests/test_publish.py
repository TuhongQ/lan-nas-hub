import asyncio
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.routers import publish as p


class PublishTest(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        mock=patch.object(p,'ROOT',self.root)
        mock.start()
        self.addCleanup(mock.stop)
        (self.root/'access').write_text('unit')
        (self.root/'status.json').write_text(json.dumps(dict(at=0,jobs=[])))
        app=FastAPI()
        app.include_router(p.router)
        app.dependency_overrides[p.security.require_web_auth]=lambda:None
        self.client=TestClient(app)

    def test_upload(self):
        path='/api/publish/local?name=sample.mp4'
        self.assertEqual(self.client.post(path,content=b'abc').status_code,403)
        self.client.headers['x-publish-key']='unit'
        result=self.client.post(path,content=b'abc').json()
        self.assertEqual(result['state'],'queued')
        self.assertEqual(result['sha'],hashlib.sha256(b'abc').hexdigest())
        self.assertEqual(self.client.post(path,content=b'abc').json()['state'],'duplicate')
        self.assertEqual(self.client.post(path+'.exe',content=b'abc').status_code,400)
        self.assertEqual(len(list(self.root.glob('*.mp4'))),1)
        self.assertEqual(self.client.post('/api/publish/'+result['id']+'/approve').status_code,409)

    def test_nas(self):
        async def chunks(*args):
            yield b'abc'
        async def run():
            with patch.object(p.storage,'stat_item',return_value=dict(size=3,is_dir=False)),patch.object(p.storage,'read_stream',chunks):
                job=await p.draft(p.Video(node_id='node',path='dir/test.mp4'))
                self.assertEqual(job['state'],'draft')
                await p.approve(job['id'])
                await asyncio.gather(*p.tasks)
                self.assertEqual(p.overview()['jobs'][0]['state'],'queued')
        asyncio.run(run())

    def test_restart(self):
        j=p.make(p.Video(node_id='',path='x.mov'),4)
        j.update(state='caching')
        p.save(j)
        asyncio.run(p.recover())
        self.assertEqual(p.overview()['jobs'][0]['state'],'cached_error')


def test_host_worker_guards(tmp_path, monkeypatch):
    from deploy import publisher as worker

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(worker, 'root', tmp_path)
    key = 'f' * 32
    path = tmp_path / (key + '.job')
    job = dict(id=key, path='movie.mp4', state='queued')
    worker.write(path, job)
    worker.dispatch()  # Disabled. No host credentials or agent required.
    (tmp_path / 'enabled').touch()
    worker.write(tmp_path / 'daily-count.json', {worker.day(): 10})
    worker.dispatch()
    assert worker.read(path) == job
    worker.write(tmp_path / 'daily-count.json', {})
    (tmp_path / 'limit').write_text(worker.day())
    worker.dispatch()
    assert worker.read(path) == job
    (tmp_path / 'limit').unlink()
    (tmp_path / 'pause').touch()
    worker.dispatch()
    assert worker.read(path) == job


def test_host_dispatch_receipt(tmp_path, monkeypatch):
    import sys
    from unittest.mock import MagicMock
    from deploy import publisher as worker

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(worker, 'root', tmp_path)
    agent = MagicMock(channel='test-channel', plan=[], proxy='test')
    monkeypatch.setitem(sys.modules, 'agent', agent)
    agent.api.side_effect = [
        {'items': [{'id': agent.channel}]},
        {'items': [{'snippet': {'channelId': agent.channel},
                    'status': {'privacyStatus': 'unlisted', 'uploadStatus': 'processed'}}]},
    ]
    key = 'e' * 32
    (tmp_path / 'enabled').touch()
    cached = tmp_path / (key + '.mp4')
    cached.write_bytes(b'video')
    path = tmp_path / (key + '.job')
    worker.write(path, dict(id=key, path='movie.mp4', state='queued', title='test',
                            description='', sha=hashlib.sha256(b'video').hexdigest()))

    def uploader(args, **kwargs):
        assert args[args.index('-privacy') + 1] == 'unlisted'
        worker.write(Path(args[args.index('-metaJSONout') + 1]), {'id': 'test-id'})
        mock = MagicMock()
        mock.poll.return_value = 0
        return mock

    with patch.object(worker.subprocess, 'Popen', side_effect=uploader) as proc:
        worker.dispatch()
        worker.dispatch()
        proc.assert_called_once()
    assert worker.read(path)['state'] == 'done'
    assert not cached.exists()
    agent.reserve.assert_called_once()
    agent.tunnel.terminate.assert_called_once()
