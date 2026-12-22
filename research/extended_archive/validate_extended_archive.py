#!/usr/bin/env python3
"""Validate History_War_Extended_Archive_Batch1_enriched.csv against the raw baseline and the 270-film master (read-only)."""
import csv,json,os,re,sys,hashlib,collections
from PIL import Image
HERE=os.path.dirname(os.path.abspath(__file__))
ROOT=os.path.dirname(os.path.dirname(HERE))
BASE=os.path.join(HERE,'History_War_Extended_Archive_Batch1.csv')
ENR=os.path.join(HERE,'History_War_Extended_Archive_Batch1_enriched.csv')
MASTER=os.path.join(ROOT,'data','hw_films_master.csv')
PINNED=os.path.join(HERE,'pinned_c1_c15_master_snapshot.csv')
RATINGS={"","G","PG","PG-13","R","NC-17","TV-G","TV-PG","TV-14","TV-MA","Not Rated","Approved"}
def slug(fid): return re.sub(r'[^a-z0-9]+','_',fid.strip().lower()).strip('_')
base=list(csv.DictReader(open(BASE,encoding='utf-8'))); bcols=list(base[0].keys())
enr=list(csv.DictReader(open(ENR,encoding='utf-8'))); ecols=list(enr[0].keys())
master=list(csv.DictReader(open(MASTER,encoding='utf-8')))
pinned=list(csv.DictReader(open(PINNED,encoding='utf-8')))
errors=[]; warnings=[]
if len(enr)!=225: errors.append(f'rows={len(enr)} != 225')
if ecols!=bcols+['poster_url','poster_source']: errors.append(f'unexpected columns: {len(ecols)}')
for k in ('film_id','imdb_id'):
    d=[x for x,c in collections.Counter(r[k] for r in enr).items() if c>1]
    if d: errors.append(f'duplicate {k}: {d}')
if [r['film_id'] for r in enr]!=[r['film_id'] for r in base]: errors.append('film_id order/set differs from baseline')
# untouched columns identical to baseline
fill={'director','country','language','content_rating','imdb_rating'}
for b,e in zip(base,enr):
    for c in bcols:
        if c in fill:
            if b[c] and b[c]!=e[c]: errors.append(f'{b["film_id"]}: baseline {c} overwritten')
        elif b[c]!=e[c]: errors.append(f'{b["film_id"]}: column {c} changed')
mids={r['imdb_id'] for r in master}|{r['imdb_id'] for r in pinned}
mfids={r['film_id'] for r in master}|{r['film_id'] for r in pinned}
ov_id=[r['imdb_id'] for r in enr if r['imdb_id'] in mids]; ov_f=[r['film_id'] for r in enr if r['film_id'] in mfids]
if ov_id or ov_f: errors.append(f'overlap with master: {ov_id} {ov_f}')
if len(master)!=270: warnings.append(f'master has {len(master)} rows')
unrated=[r['film_id'] for r in enr if any((v or '').strip().lower()=='unrated' for v in r.values())]
if unrated: errors.append(f'"Unrated" present: {unrated}')
badrat=[(r['film_id'],r['content_rating']) for r in enr if r['content_rating'] not in RATINGS]
if badrat: errors.append(f'content_rating outside enum: {badrat}')
badrt=[(r['film_id'],r['imdb_rating']) for r in enr if r['imdb_rating'] and not re.fullmatch(r'\d\.\d',r['imdb_rating'])]
if badrt: errors.append(f'bad imdb_rating: {badrt}')
posters_ok=0; poster_issues=[]
for r in enr:
    p=os.path.join(HERE,'posters',slug(r['film_id'])+'.jpg')
    if r['poster_url']:
        if not os.path.exists(p): poster_issues.append((r['film_id'],'missing file')); continue
        try:
            im=Image.open(p); im.verify(); im=Image.open(p); w,h=im.size
            if im.format!='JPEG': poster_issues.append((r['film_id'],'not JPEG'))
            elif w<150: poster_issues.append((r['film_id'],f'narrow {w}'))
            elif h<=w: poster_issues.append((r['film_id'],f'not portrait {w}x{h}'))
            else: posters_ok+=1
        except Exception as ex: poster_issues.append((r['film_id'],str(ex)))
        if r['poster_source'] not in ('Wikipedia','Wikidata','IMDb','TMDB'): poster_issues.append((r['film_id'],'bad poster_source'))
    elif os.path.exists(p): poster_issues.append((r['film_id'],'file exists but poster_url blank'))
if poster_issues: errors.append(f'poster issues: {poster_issues}')
extra=[f for f in os.listdir(os.path.join(HERE,'posters')) if f.endswith('.jpg') and f not in {slug(r['film_id'])+'.jpg' for r in enr}]
if extra: warnings.append(f'unexpected poster files: {extra}')
cov={k:sum(1 for r in enr if r[k].strip()) for k in ('director','country','language','imdb_rating','content_rating')}
cov['posters']=posters_ok
buckets=collections.Counter(re.search(r'EA1-[A-G]',r['notes']).group(0) for r in enr)
res={'rows':len(enr),'columns':len(ecols),'master_rows':len(master),'overlap_imdb':len(ov_id),'overlap_film_id':len(ov_f),
 'duplicate_film_id':len(enr)-len({r['film_id'] for r in enr}),'duplicate_imdb_id':len(enr)-len({r['imdb_id'] for r in enr}),
 'unrated_cells':len(unrated),'coverage':cov,'poster_sources':dict(collections.Counter(r['poster_source'] or '(blank)' for r in enr)),
 'content_rating_values':dict(collections.Counter(r['content_rating'] or '(blank)' for r in enr)),
 'era_buckets':dict(sorted(buckets.items())),'formats':dict(collections.Counter(r['format'] for r in enr)),
 'gaps':{k:[f"{r['title']} ({r['release_year']})" for r in enr if not r[k].strip()] for k in ('director','country','language','imdb_rating','content_rating')},
 'poster_gaps':[f"{r['title']} ({r['release_year']})" for r in enr if not r['poster_url']],
 'baseline_sha256':hashlib.sha256(open(BASE,'rb').read()).hexdigest(),'errors':errors,'warnings':warnings}
json.dump(res,open(os.path.join(HERE,'validation_enriched_results.json'),'w'),indent=1,ensure_ascii=False)
print(json.dumps({k:v for k,v in res.items() if k!='gaps'},indent=1,ensure_ascii=False))
print('gaps',json.dumps({k:v for k,v in res['gaps'].items() if k!='content_rating'},ensure_ascii=False))
print('ERRORS',len(errors),'WARNINGS',len(warnings))
sys.exit(1 if errors else 0)
