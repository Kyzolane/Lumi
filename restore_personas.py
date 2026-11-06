"""Run while AstrBot is stopped, after its first start has created data_v4.db."""
import datetime,json,shutil,sqlite3
from pathlib import Path

def main():
 root=Path(__file__).resolve().parent/'runtime/astrbot'
 db=root/'data_v4.db'
 if not db.is_file():raise SystemExit('Start AstrBot once to initialize its database, then stop it')
 src=json.loads((root/'personas.json').read_text(encoding='utf-8'))
 backup=db.with_name('data_v4.db.before-personas-'+datetime.datetime.now().strftime('%Y%m%d%H%M%S'))
 with sqlite3.connect(db) as c:
  with sqlite3.connect(backup) as b:c.backup(b)
  for table in ['persona_folders','personas']:
   cols={r[1] for r in c.execute('pragma table_info("'+table+'")')}
   if not cols:raise RuntimeError('Missing table: '+table)
   for row in src.get(table,[]):
    # Let SQLite assign local row IDs; match on the stable persona/folder key.
    row={k:v for k,v in row.items() if k in cols and k!='id'}
    stable='persona_id' if table=='personas' else 'folder_id'
    existing=c.execute('SELECT id FROM '+table+' WHERE '+stable+'=?',(row[stable],)).fetchone()
    names=list(row)
    if existing:
     c.execute('UPDATE '+table+' SET '+','.join('"'+k+'"=?' for k in names)+' WHERE id=?',(*row.values(),existing[0]))
    else:
     c.execute('INSERT INTO '+table+' ('+','.join('"'+k+'"' for k in names)+') VALUES ('+','.join('?' for _ in names)+')',list(row.values()))
 print('Personas restored; chat history was not imported.')

if __name__=='__main__':main()
