"""Local-only evidence search. No teacher database is exposed to the robot."""
import hashlib,json,os,re,sqlite3
from pathlib import Path
from contextlib import contextmanager
from setup_feishu import HOME,HERE

@contextmanager
def reader(path):
    if path.suffix=='.zst':
        from compression import zstd
        with zstd.open(path,'rt',encoding='utf8') as f: yield f
    else:
        with path.open(encoding='utf8') as f: yield f

def sources():
    c=Path(os.environ.get('CODEX_HOME',Path.home()/'.codex'))
    a=Path(os.environ.get('CLAUDE_CONFIG_DIR',Path.home()/'.claude'))
    return [('codex',c/'sessions'),('codex',c/'archived_sessions'),('claude',a/'projects')]

def paths():
    for host,root in sources():
        for p in root.rglob('*.jsonl*'):
            if not p.name.endswith(('.jsonl','.jsonl.zst')) or p.is_symlink(): continue
            if p.resolve().is_relative_to(root.resolve()): yield host,p

def lines(f):
    while line:=f.readline(16*1024*1024):
        if len(line)>=16*1024*1024: raise ValueError('oversize')
        yield json.loads(line)

def identify(host,path):
    with reader(path) as f:
        for n,row in enumerate(lines(f)):
            if n>=50: break
            if host=='codex':
                if row.get('type')!='session_meta': break
                m=row['payload']
                return m['id'],m.get('cwd',''),bool(isinstance(m.get('source'),dict) and 'subagent' in m['source'])
            if row.get('sessionId') and row.get('cwd'):
                return row['sessionId'],row['cwd'],'subagents' in path.parts
    raise ValueError('missing metadata')

def inventory():
    groups={}; errors=0
    for host,path in paths():
        try: sid,cwd,sub=identify(host,path)
        except Exception: errors+=1;continue
        g=groups.setdefault((host,cwd),[set(),0,0])
        g[0].add(sid);g[1]+=1;g[2]+=int(sub)
    return {'workspaces':[dict(host=k[0],root=k[1],sessions=len(v[0]),files=v[1],subagent_files=v[2])
                          for k,v in sorted(groups.items())],'unresolved':errors}

def allowed(cwd,cfg):
    if not cwd or not Path(cwd).is_absolute():return False
    path=Path(cwd).resolve()
    block=[HOME,HERE,HERE.parent,*map(Path,cfg['exclude'])]
    def under(p):return path.is_relative_to(p.expanduser().resolve())
    if any(under(p) for p in block):return False
    return cfg['mode']=='all_except' or any(under(Path(p)) for p in cfg['include'])

def scrub(text):
    return re.sub(r'(?i)(?:\b(?:sk-|ghp_|xoxb-|Bearer\s+)[\w.\-]{6,}|(?:token|secret|password|api[_-]?key|密钥|密码)["\x27\s]*[:=]\s*[^\s,]+)','[已遮盖]',text)

def events(host,path,cfg):
    with reader(path) as f:
        for n,r in enumerate(lines(f),1):
            m=r.get('payload',{}) if host=='codex' else r.get('message',{})
            cwd=r.get('cwd') or (m.get('cwd') if isinstance(m,dict) else None)
            if cwd and not allowed(cwd,cfg):raise ValueError('mixed workspace')
            if host=='codex' and r.get('type')!='response_item':continue
            if host=='claude' and r.get('type') not in ('user','assistant'):continue
            role=m.get('role')
            if role not in ('user','assistant'):continue
            content=m.get('content','')
            if isinstance(content,list):
                content='\n'.join(b.get('text','') for b in content if b.get('type') in ('input_text','output_text','text'))
            if not isinstance(content,str) or not content.strip(): continue
            if content.lstrip().startswith(('# AGENTS.md instructions','<environment_context>','<system-reminder>')):continue
            yield n,role,scrub(content)

def database():
    HOME.mkdir(mode=0o700,parents=True,exist_ok=True)
    db=sqlite3.connect(HOME/'private.sqlite')
    db.executescript('''
    PRAGMA secure_delete=on;
    CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, signature TEXT, host TEXT, sid TEXT, root TEXT);
    CREATE VIRTUAL TABLE IF NOT EXISTS chunks USING fts5(path UNINDEXED, lineno UNINDEXED, role UNINDEXED, body,tokenize='trigram');
    ''')
    return db

def policy():
    cfg=json.loads((HOME/'scope.json').read_text())
    if cfg['mode'] not in ('all_except','allow_only') or not isinstance(cfg.get('exclude'),list) or not isinstance(cfg.get('include'),list):
        raise ValueError('范围配置无效')
    for p in cfg['include']+cfg['exclude']:
        if not Path(p).expanduser().is_absolute():raise ValueError('请使用绝对目录')
    return cfg

def digest(cfg):
    return hashlib.sha256(json.dumps(cfg,sort_keys=True).encode()).hexdigest()

def sync():
    cfg=policy(); db=database(); seen=set()
    stats=dict(indexed=0,unchanged=0,excluded=0,removed=0,failed=0)
    def forget(key):
        db.execute('DELETE FROM chunks WHERE path=?',(key,))
        db.execute('DELETE FROM files WHERE path=?',(key,))
    with db:
        old=dict(db.execute('select path,signature from files'))
        for host,path in paths():
            key=str(path);seen.add(key)
            try:
                stat=path.stat()
                sig=f'{digest(cfg)}:{stat.st_mtime_ns}:{stat.st_size}:{stat.st_ino}'
                sid,cwd,sub=identify(host,path)
                if not allowed(cwd,cfg) or (sub and not cfg.get('subagents',False)):
                    if key in old:forget(key)
                    stats['excluded']+=1;continue
                if old.get(key)==sig:
                    stats['unchanged']+=1;continue
                if key in old:forget(key)
                db.execute('insert into files values(?,?,?,?,?)',(key,sig,host,sid,cwd))
                db.executemany('insert into chunks values(?,?,?,?)',((key,*e) for e in events(host,path,cfg)))
                stats['indexed']+=1
            except (OSError,ValueError,KeyError,TypeError,AttributeError,EOFError) as exc:
                forget(key);stats['failed']+=1
        for key in old.keys()-seen:
            forget(key);stats['removed']+=1
    db.close()
    return stats

def search(q):
    cfg=policy();db=database()
    if not q.strip():raise ValueError('查询不能为空')
    cond='chunks MATCH ?' if len(q)>=3 else 'instr(body,?)>0'
    arg='"'+q.replace('"','""')+'"' if len(q)>=3 else q
    rows=db.execute('SELECT host,sid,root,lineno,role,body FROM chunks JOIN files ON files.path=chunks.path WHERE '+cond+' AND signature LIKE ? ORDER BY rank',(arg,digest(cfg)+':%'))
    results=[];seen=set()
    for host,sid,root,n,role,text in rows:
        key=(host,sid,n,role,text)
        if key in seen or not allowed(root,cfg):continue
        seen.add(key);start=max(0,text.lower().find(q.lower())-70)
        results.append(dict(host=host,id=sid,root=root,line=n,role=role,excerpt=text[start:start+220]))
        if len(results)==10:break
    db.close()
    return results
