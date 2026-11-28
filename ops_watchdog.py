"""Run independently of Flask. Persist downtime and report it after recovery."""
import argparse
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib import request
from urllib.parse import urlsplit

from feishu_approvals import bridge_call
from upstream import NoRedirect


class Watchdog:
    def __init__(self, base_url, token, state_file):
        parsed=urlsplit(base_url)
        if parsed.scheme!='http' or parsed.hostname not in ('127.0.0.1','localhost','::1') or parsed.username or parsed.password:
            raise ValueError('Use a local loopback HTTP URL')
        self.base_url,self.token,self.path=base_url.rstrip('/'),token,Path(state_file)
        self.path.parent.mkdir(parents=True,exist_ok=True)
        self.state=json.loads(self.path.read_text(encoding='utf-8')) if self.path.exists() else {'down_since':None}

    def save(self):
        temp=self.path.with_suffix(self.path.suffix+'.tmp')
        temp.write_text(json.dumps(self.state),encoding='utf-8')
        temp.replace(self.path)

    def tick(self):
        now=datetime.now(timezone.utc).isoformat(timespec='seconds')
        try:
            with request.build_opener(NoRedirect()).open(self.base_url+'/v1/health',timeout=5) as response:
                if json.loads(response.read(1000)).get('ok') is not True:
                    raise ValueError('Unhealthy')
        except Exception:
            if not self.state['down_since']:
                self.state['down_since']=now
            self.state['last_check']=now
            self.save()
            print(now+' platform unavailable; saved locally',flush=True)
            return False
        if self.state['down_since']:
            try:
                bridge_call(self.base_url,self.token,{'action':'outage','detail':f"首次发现 {self.state['down_since']}；恢复检查 {now}。"})
            except Exception:
                self.save()
                print(now+' recovered; incident delivery pending',flush=True)
                return True
            self.state['down_since']=None
        # Claim is intentionally not used here: the bot owns delivery leases.
        try:
            bridge_call(self.base_url,self.token,{'action':'maintenance'})
        except Exception:
            print(now+' maintenance unavailable; check bridge configuration',flush=True)
        self.state['last_check']=now
        self.save()
        return True


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base-url',default='http://127.0.0.1:8765')
    parser.add_argument('--state',default='data/operations-watchdog.json')
    parser.add_argument('--interval',type=int,default=30)
    parser.add_argument('--once',action='store_true')
    args=parser.parse_args()
    # app loads the workspace .env without printing credentials.
    import app
    token=os.environ.get('AI4M_APPROVAL_BRIDGE_TOKEN','')
    if len(token)<32:
        parser.error('Configure AI4M_APPROVAL_BRIDGE_TOKEN (at least 32 characters)')
    watchdog=Watchdog(args.base_url,token,args.state)
    while True:
        ok=watchdog.tick()
        if args.once:
            raise SystemExit(0 if ok else 1)
        time.sleep(max(5,args.interval))
