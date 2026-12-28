import os,sys,subprocess,time,concurrent.futures as cf,hashlib,json
from pathlib import Path
root=Path(__file__).resolve().parents[1]
skill=root.parent/'.agents/skills/academic-paper-audit'
def check():
 m=json.loads((root/'keys/map.json').read_text())
 sha={n:h for h,n in (l.split() for l in (root/'keys/labels/pdf_sha256.txt').read_text().splitlines())}
 assert len(m)==132
 for k,(g,i) in m.items():assert hashlib.sha256((root/'blind'/k/'paper.pdf').read_bytes()).hexdigest()==sha[g+'/'+i+'.pdf']
 print('132 SHA-256 OK',flush=True)
def run(k):
 out=root/'local'/(k+'.json')
 if out.exists():return
 try:
  with (root/'logs'/(k+'.local')).open('w') as f:
   subprocess.run([sys.executable,str(skill/'scripts/scan.py'),str(root/'blind'/k/'paper.pdf'),str(out),'--exclude','citation.verify'],timeout=1200,check=True,stderr=f,stdout=f)
  print(k,'ok',flush=True)
 except Exception as e:print(k,e,flush=True)
if __name__=='__main__':
 check()
 with cf.ThreadPoolExecutor(int(sys.argv[1])) as ex:list(ex.map(run,sorted(p.name for p in (root/'blind').glob('P*'))))
