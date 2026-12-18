"""Read a queued NAS source inside the Hub, sending only video bytes on stdout."""
import asyncio
import json
import re
import sys
from pathlib import Path

from app.services import storage


async def stream(name, output):
    if not re.fullmatch(r'[a-f0-9]{32}\.(job|task)', name):
        raise ValueError('invalid job')
    job=json.loads((Path('/publish')/name).read_text())
    if job.get('transfer')!='nas' or job['state'] not in ('checking','uploading'):
        raise ValueError('invalid source')
    args=job['node'],job['path']
    info=await storage.stat_item(*args)
    if info['is_dir'] or info['size']!=job['size'] or info.get('mtime')!=job.get('mtime'):
        raise ValueError('source changed')
    async for chunk in storage.read_stream(*args):
        output.write(chunk)


if __name__=='__main__':
    output=sys.stdout.buffer
    sys.stdout=sys.stderr
    asyncio.run(stream(sys.argv[1],output))
    output.flush()
