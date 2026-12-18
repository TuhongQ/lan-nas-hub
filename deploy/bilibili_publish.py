"""Bilibili Open Platform ARC_BASE adapter. Only uses official HTTPS endpoints."""
import hashlib
import hmac
import json
import time
import uuid

BASE='https://member.bilibili.com/arcopen/fn/'
PART='https://openupos.bilivideo.com/video/v2/part/upload'
CHUNK=10*1024*1024


def signed(auth, body, now=None, nonce=None):
    headers={
        'x-bili-accesskeyid':auth['client_id'],
        'x-bili-content-md5':hashlib.md5(body,usedforsecurity=False).hexdigest(),
        'x-bili-signature-method':'HMAC-SHA256',
        'x-bili-signature-nonce':nonce or uuid.uuid4().hex,
        'x-bili-signature-version':'2.0',
        'x-bili-timestamp':str(now or int(time.time())),
    }
    msg='\n'.join(f'{key}:{headers[key]}' for key in sorted(headers))
    headers['Authorization']=hmac.new(auth['client_secret'].encode(),msg.encode(),hashlib.sha256).hexdigest()
    headers['access-token']=auth['access_token']
    return headers


class BiliError(Exception):
    pass


def response(r):
    if r.status_code!=200:
        raise BiliError('HTTP '+str(r.status_code))
    data=r.json()
    if data.get('code')!=0:
        raise BiliError('B站返回码 '+str(int(data.get('code',-1))))
    return data.get('data') or {}


def submit(account,auth,source,cover,job,update,session=None):
    if session is None:
        import requests
        session=requests.Session()
        session.trust_env=False

    def api(route, payload=None, params=None, files=None,method='POST'):
        body=b'' if payload is None else json.dumps(payload,ensure_ascii=False,separators=(',',':')).encode()
        headers=signed(auth,body)
        if not files:
            headers['Content-Type']='application/json'
        return response(session.request(method,BASE+route,headers=headers,params=params,
                         files=files,data=body or None,allow_redirects=False,timeout=(15,180)))

    me=api('user/account/info',method='GET')
    if me.get('openid')!=account['identity']:
        raise BiliError('B站账号不匹配')
    info=job['bili']
    if info.get('original') is not True:
        raise BiliError('需要确认自制投稿')
    raw=cover.read_bytes()
    mime='image/png' if raw.startswith(b'\x89PNG') else 'image/jpeg'
    image=api('archive/cover/upload',files={'file':('cover.'+mime.split('/')[1],raw,mime)})['url']
    token=api('archive/video/init',{'name':source.name})['upload_token']
    sent=0
    with source.open('rb') as stream:
        for index,part in enumerate(iter(lambda:stream.read(CHUNK),b''),1):
            response(session.request('POST',PART,params={'upload_token':token,'part_number':index},
                     headers={'Content-Type':'application/octet-stream'},data=part,
                     allow_redirects=False,timeout=(15,300)))
            sent+=len(part)
            update('uploading',percent=round(100*sent/job['size'],1))
    params={'upload_token':token}
    merged=api('archive/video/complete',params=params)
    params['upload_token']=merged.get('upload_token',token)
    meta={k:info[k] for k in ('title','tid','tag')}
    meta.update(copyright=1,desc=info['description'],cover=image)
    update('submitting',percent=100)
    result=api('archive/add-by-utoken',meta,params=params)
    return result['resource_id']
