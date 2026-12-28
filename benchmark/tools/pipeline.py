from batch import *
from collections import Counter
if __name__=='__main__':
 n=int(sys.argv[1]);tried=Counter();pending={}
 with cf.ProcessPoolExecutor(n) as pool:
  while True:
   for f in list(pending):
    if f.done():print(time.strftime('%H:%M:%S'),pending.pop(f),f.result(),flush=True)
   keys=lambda d:{p.stem for p in (root/d).glob('P*.json')}
   ready=sorted((keys('local')&keys('fullrefs'))-keys('results')-set(pending.values()))
   for k in [k for k in ready if tried[k]<2][:n-len(pending)]:
    tried[k]+=1;pending[pool.submit(one,k)]=k
   if not pending and (len(keys('results'))==132 or 'once' in sys.argv):break
   time.sleep(3)
