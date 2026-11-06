"""Expand the sanitized snapshot without overwriting a running deployment."""
import hashlib,json,secrets,shutil,tarfile
from pathlib import Path

def main():
 base=Path(__file__).resolve().parent
 runtime=base/'runtime'
 if runtime.exists():raise SystemExit('runtime already exists; refusing overwrite')
 unpack=base/'lumi'
 if not unpack.exists():
  with tarfile.open(base/'lumi-snapshot.tar.gz') as archive:
   archive.extractall(base,filter='data')
 checks=json.loads((unpack/'file-checksums.json').read_text(encoding='utf-8'))
 for rel,expected in checks.items():
  p=(unpack/rel).resolve()
  if not p.is_relative_to(unpack.resolve()) or hashlib.sha256(p.read_bytes()).hexdigest()!=expected:
   raise SystemExit('Snapshot checksum failed: '+rel)
 runtime.mkdir(mode=0o700)
 shutil.copytree(unpack/'astrbot',runtime/'astrbot')
 snow=runtime/'snowluma/config';snow.mkdir(parents=True)
 cfg=json.loads((unpack/'snowluma/onebot.example.json').read_text(encoding='utf-8'))
 token=secrets.token_urlsafe(32)
 admin_password=secrets.token_urlsafe(24)
 credentials=runtime/'local-credentials.txt'
 credentials.write_text('AstrBot username: astrbot\nAstrBot initial password: '+admin_password+'\n',encoding='utf-8')
 credentials.chmod(0o600)
 for net in cfg.get('networks',{}).values():
  for entry in net:entry['accessToken']=token
 (snow/'onebot.example.json').write_text(json.dumps(cfg,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
 # Account file name is an existing deployment identifier, not a login credential.
 (snow/'onebot_2303810493.json').write_text(json.dumps(cfg,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
 matched=0
 for p in [runtime/'astrbot/cmd_config.json',*(runtime/'astrbot/config').glob('abconf*.json')]:
  data=json.loads(p.read_text(encoding='utf-8'))
  if 'dashboard' in data:
   dashboard=data['dashboard']
   dashboard.update(username='astrbot',password=hashlib.md5(admin_password.encode()).hexdigest(),pbkdf2_password='',password_storage_upgraded=False,password_change_required=True,jwt_secret=secrets.token_urlsafe(48))
  for platform in data.get('platform',[]):
   if platform.get('type')=='aiocqhttp':
    platform['ws_reverse_host']='0.0.0.0'
    platform['ws_reverse_port']=6199
    platform['ws_reverse_token']=token
    matched+=1
  p.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
 if not matched:raise SystemExit('No OneBot adapter found; configure matching tokens manually')
 print('Snapshot verified and prepared. Configure API credentials and logins before use.')

if __name__=='__main__':main()
