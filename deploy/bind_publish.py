"""Send an existing OAuth grant to fnOS over an authenticated SSH connection."""
import argparse
import json
from pathlib import Path
import re
import subprocess


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('platform',choices=['youtube','bilibili'])
    parser.add_argument('account',help='32-character binding ID shown in Hub')
    parser.add_argument('source',type=Path,help='YouTube credentials folder or Bilibili JSON file')
    args=parser.parse_args()
    if not re.fullmatch('[a-f0-9]{32}',args.account):
        parser.error('Invalid binding ID')
    if args.platform=='youtube':
        payload={key:json.loads((args.source/name).read_text('utf-8-sig'))
                 for key,name in [('client','client_secrets.json'),('token','request.token')]}
        if not payload['token'].get('refresh_token'):
            parser.error('The selected channel needs an offline OAuth grant')
    else:
        doc=json.loads(args.source.read_text('utf-8-sig'))
        payload={key:doc[key] for key in ('client_id','client_secret','access_token')}
    cmd='python3 ~/.config/youtube-nas-upload/queue/accounts_worker.py '+args.account+' '+args.platform
    subprocess.run(['ssh','-T','-o','StrictHostKeyChecking=yes','fnos',cmd],
                   input=json.dumps(payload).encode(),check=True)
    print('Credentials stored. Account identity is checked before upload.')


if __name__=='__main__':
    main()
