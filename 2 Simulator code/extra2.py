import random, statistics as st
from itertools import accumulate
from collections import defaultdict
import run as R
from cachesim import InodeClass, InodeClassLearned, BcachefsLike, CLASS_HOME
class Damped(InodeClassLearned):
    def __init__(s,*a,margin=1.5,residency=5,budget=512,**kw):
        super().__init__(*a,**kw); s.margin,s.res,s.budget=margin,residency,budget; s.since=defaultdict(lambda:-10**9); s.epoch=0
    def _reclassify(s):
        s.epoch+=1
        files=s.fs.files
        dens={f[0]:s.heat[f[0]]/max(1,min(f[1],64)) for f in files}
        vals=sorted(dens.values(),reverse=True); k=max(1,int(len(vals)*s.hot_frac))
        thr=vals[k-1]; med=st.median(vals) or 1e-9
        moved=0
        for f in sorted(files,key=lambda f:-dens[f[0]]):
            fid,nb=f[0],f[1]; cur=s.learned[fid]
            if cur==3 or s.epoch-s.since[fid]<s.res: continue
            new=cur
            if cur==2 and dens[fid]>=thr and dens[fid]>=s.margin*med: new=1
            elif cur==1 and dens[fid]<med: new=2
            if new==cur: continue
            if CLASS_HOME[new]!=s.home(fid) and moved+nb>s.budget: continue
            old=s.home(fid); s.learned[fid]=new; s.since[fid]=s.epoch
            s.reclass_events+=1; s.inode_writes+=1
            b=[s.fs.blk(fid,o) for o in range(nb)]; s.ram.reclass(b,cur,new); s.ssdc.reclass(b,cur,new)
            if CLASS_HOME[new]!=old: s.home_of[fid]=CLASS_HOME[new]; moved+=nb
        s.migrated_blocks+=moved; s.mig_bytes_by_epoch.append(moved)
        for fid in list(s.heat): s.heat[fid]*=s.decay

def flat_trace(seed):
    rnd=random.Random(seed); fs,hot,normal,stream=R.build_fs(seed)
    flat=normal[:1000]; pools={"flat":(flat,list(accumulate([1.0]*1000)))}
    return fs,R.gen_phase(rnd,[("flat",1.0)],pools,"A")
def shift_trace(seed):
    rnd=random.Random(seed); fs,hot,normal,stream=R.build_fs(seed); newhot=normal[:300]
    pools={"hot":(hot,R.zipf_cum(300)),"normal":(normal,R.zipf_cum(2000,0.8)),"newhot":(newhot,R.zipf_cum(300)),"stream":{"files":stream,"i":0,"off":0}}
    return fs,R.gen_phase(rnd,[("hot",0.7),("normal",0.3)],pools,"A")+R.gen_phase(rnd,[("newhot",0.6),("stream",0.3),("normal",0.1)],pools,"B")
for label,mk in [("flat",flat_trace),("shift",shift_trace)]:
    out=defaultdict(list)
    for seed in (1,2,3):
        fs,tr=mk(seed)
        for name,P in [("learned+hysteresis",lambda fs,a,b:InodeClassLearned(fs,a,b)),("learned+damped",lambda fs,a,b:Damped(fs,a,b))]:
            p=P(fs,R.RAM,R.SSDC)
            for t,(f,o,k) in enumerate(tr): p.access(f,o,k,t)
            out[(name,"migrated")].append(p.migrated_blocks); out[(name,"reclass")].append(p.reclass_events)
            for k,(n,s,_) in p.stats.items(): out[(name,k)].append(s/n)
            fg=sum(s for (n,s,_) in p.stats.values())/1e6
            mig=p.migrated_blocks*6000/1e6
            out[(name,'fg_disk_s')].append(fg); out[(name,'migration_disk_s')].append(mig)
    for k in sorted(out): print("DAMP",label,k,round(st.mean(out[k]),1))
