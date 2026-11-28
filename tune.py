import json, math, statistics as st, collections
import marrow as M
lr=M._logpos

def build(root):
    labels, recs = M.load_dataset(root)
    enroll=[r for r in recs if r['split']=='enroll']
    band={}
    for style in {r['style'] for r in enroll}:
        rows=[r for r in enroll if r['style']==style]; cols={}
        for name in M.ALL_FEATURES:
            by=collections.defaultdict(list)
            for r in rows:
                v=r['features'].get(name)
                if v is not None: by[r['person']].append(lr(v))
            if len(by)<4: continue
            w=st.median([st.pstdev(v) for v in by.values() if len(v)>1] or [1e-9])
            b=st.pstdev([st.mean(v) for v in by.values()])
            cols[name]=(max(w,1e-3), b/max(w,1e-3))
        band[style]=cols
    def center(rows):
        style=rows[0]['style']; acc=collections.defaultdict(list)
        for r in rows:
            for n in band[style]:
                v=r['features'].get(n)
                if v is not None: acc[n].append(lr(v))
        return style,{n:st.median(v) for n,v in acc.items() if len(v)>=2}
    def score(feat,style,c,relmin=1.2):
        t=[]
        for n,cc in c.items():
            w,rel=band[style].get(n,(None,None))
            if w is None or rel<relmin: continue
            v=feat.get(n)
            if v is None: continue
            t.append((abs(lr(v)-cc)/w, min(rel,5.0)))
        if len(t)<4: return None
        return sum(z*wt for z,wt in t)/sum(wt for _,wt in t)
    return labels, recs, enroll, center, score

def evaluate(root, q, relmin=1.2):
    labels,recs,enroll,center,score=build(root)
    owners=sorted({r['person'] for r in recs if r['kind']=='owner'})
    G=[];I=[];kinds={};swaps=0;swapsn=0
    for o in owners:
        mine=[r for r in enroll if r['person']==o]; style,c=center(mine)
        cross=sorted(x for x in (score(r['features'],r['style'],c,relmin) for r in enroll if r['person']!=o) if x is not None)
        thr=cross[min(len(cross)-1,int(len(cross)*q))]
        for r in recs:
            if r['split']!='test': continue
            s=score(r['features'],r['style'],c,relmin)
            if s is None: continue
            if r['person']==o: G.append(s<=thr)
            else:
                I.append(s<=thr); d=kinds.setdefault(r['kind'],[0,0]); d[1]+=1; d[0]+=s<=thr
        # swap: foreign profile vs this owner
        for other in owners:
            if other==o: continue
            om=[r for r in enroll if r['person']==other]; os_,oc=center(om)
            ocross=sorted(x for x in (score(r['features'],r['style'],oc,relmin) for r in enroll if r['person']!=other) if x is not None)
            othr=ocross[min(len(ocross)-1,int(len(ocross)*q))]
            for r in recs:
                if r['person']!=o or r['split']!='test': continue
                s=score(r['features'],r['style'],oc,relmin)
                if s is None: continue
                swapsn+=1; swaps+= s<=othr
    return dict(frr=1-sum(G)/len(G), far=sum(I)/len(I), kinds={k:round(v[0]/v[1],3) for k,v in kinds.items()},
                n=(len(G),len(I)), swap=round(swaps/swapsn,4), swapn=swapsn)

if __name__=='__main__':
    import sys
    for root in ('data','data_long'):
        for q in (0.0,0.01,0.02,0.05,0.10):
            r=evaluate(root,q)
            print('%-10s q=%.2f FRR %.3f FAR %.3f swap %.4f n=%s'%(root,q,r['frr'],r['far'],r['swap'],r['n']), r['kinds'])
