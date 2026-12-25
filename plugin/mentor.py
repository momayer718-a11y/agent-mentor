import argparse,json,os,subprocess,sys
from setup_feishu import CONFIG,HERE,doctor,setup,launch
from permissions import apply_url
import archive
from preview import preview

def main():
    os.umask(0o077)
    p=argparse.ArgumentParser()
    p.add_argument('command',choices=['setup','doctor','permissions','inventory','sync','search','preview'])
    p.add_argument('--app-id')
    p.add_argument('--query')
    p.add_argument('--file',type=type(HERE))
    args=p.parse_args()
    if args.command=='setup':return 0 if setup(args.app_id) else 1
    if args.command=='permissions':
        launch(apply_url(args.app_id or json.loads(CONFIG.read_text())['app_id']))
        return 0
    if args.command=='doctor':
        ok=doctor(json.loads(CONFIG.read_text())['app_id'])
        print('权限及事件预检通过，尚需验证群可见范围和真实收发。' if ok else '尚未就绪')
        return 0 if ok else 1
    if args.command=='inventory': data=archive.inventory()
    if args.command=='sync': data=archive.sync()
    if args.command=='search': data=archive.search(args.query or '')
    if args.command=='preview': data=preview(**json.loads((args.file or HERE/'demo.json').read_text()))
    print(json.dumps(data,ensure_ascii=False,indent=2))
    return int(bool(data.get('failed'))) if isinstance(data,dict) else 0
if __name__=='__main__':
    try:sys.exit(main())
    except (OSError,ValueError,KeyError,subprocess.TimeoutExpired) as exc:
        print('未完成。', '请求超时' if isinstance(exc,subprocess.TimeoutExpired) else str(exc),file=sys.stderr)
        sys.exit(1)
