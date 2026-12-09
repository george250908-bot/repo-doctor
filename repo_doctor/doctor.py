#!/usr/bin/env python3
"""GitHub repository maintenance-health auditor (public unauthenticated REST API)."""
from __future__ import annotations
import argparse, base64, csv, datetime as dt, hashlib, json, os, re, time
from pathlib import Path
from urllib.parse import quote
try:
    import requests
except ImportError:
    requests = None
BASE=Path(__file__).resolve().parents[1]
API='https://api.github.com'
WEIGHTS={'activity':20,'documentation':14,'issues':14,'contributors':12,'pull_requests':12,'releases':10,'tests_ci':10,'license':8}
class RateLimited(Exception): pass
class Client:
    def __init__(self, cache, delay=1.0, token=None):
        self.cache=Path(cache); self.cache.mkdir(parents=True,exist_ok=True); self.delay=max(0,delay); self.calls=0; self.cache_hits=0; self.last_headers={}
        self.token=(token if token is not None else os.environ.get('GITHUB_TOKEN','')).strip() or None
        self.authenticated=bool(self.token)
    def get(self, path, params=None):
        query='&'.join(f'{k}={quote(str(v),safe="")}' for k,v in sorted((params or {}).items()))
        url=API+path+('?' + query if query else '')
        key=hashlib.sha256(url.encode()).hexdigest(); f=self.cache/(key+'.json')
        if f.exists():
            self.cache_hits+=1; obj=json.loads(f.read_text()); body=obj.get('body'); status=obj.get('status'); headers=obj.get('headers',{})
            if status in (403,429) and ('rate limit' in str(body).lower() or headers.get('X-RateLimit-Remaining')=='0' or status==429):
                raise RateLimited(str(body.get('message','GitHub API rate limit exceeded')) if isinstance(body,dict) else 'GitHub API rate limit exceeded')
            return body,status,headers
        if requests is None: raise RuntimeError('请先安装 requests: python -m pip install requests')
        time.sleep(self.delay)
        req_headers={'Accept':'application/vnd.github+json','User-Agent':'repo-doctor/2.0'}
        if self.token: req_headers['Authorization']=f'Bearer {self.token}'
        r=requests.get(url,headers=req_headers,timeout=25)
        self.calls+=1; h={k:v for k,v in r.headers.items() if k.lower().startswith('x-ratelimit-') or k.lower()=='link'}
        try: body=r.json()
        except Exception: body={'message':r.text[:1000]}
        f.write_text(json.dumps({'url':url,'status':r.status_code,'headers':h,'body':body},ensure_ascii=False,indent=2))
        self.last_headers=h
        if r.status_code in (403,429) and ('rate limit' in str(body).lower() or h.get('X-RateLimit-Remaining')=='0' or r.status_code==429):
            raise RateLimited(str(body.get('message','GitHub API rate limit exceeded')))
        return body,r.status_code,h

def readme_metrics(text):
    words=re.findall(r"[\w'-]+",text or ''); low=(text or '').lower()
    return len(words),bool(re.search(r'```|examples?/|quick ?start|getting started|usage',low)),bool(re.search(r'https?://[^\s)]+(docs|documentation)|\bdocs\.',low))
def median(values):
    xs=sorted(values)
    if not xs: return None
    mid=len(xs)//2
    return xs[mid] if len(xs)%2 else (xs[mid-1]+xs[mid])/2

def csv_rows(results, output):
    fields=['repo','category','status','score','coverage','stars','latest_commit_utc','url','flags','dimensions']
    with open(output,'w',newline='',encoding='utf-8') as f:
        w=csv.DictWriter(f,fieldnames=fields); w.writeheader()
        for r in results:
            ev=r.get('evidence',{}); w.writerow({'repo':r.get('repo'),'category':r.get('category'),'status':r.get('status'),'score':r.get('score'),'coverage':r.get('coverage'),'stars':r.get('stars'),'latest_commit_utc':ev.get('pushed_at'),'url':r.get('url'),'flags':json.dumps(r.get('flags',[]),ensure_ascii=False),'dimensions':json.dumps(r.get('dimensions',{}),ensure_ascii=False)})
def score_repo(client, name, category='uncategorized'):
    res={'repo':name,'category':category,'status':'partial','dimensions':{},'flags':[],'evidence':{},'stars':None}
    body,status,h=client.get('/repos/'+quote(name,safe='/'))
    if status!=200 or not isinstance(body,dict):
        res.update(status='fetch_failed',error=body.get('message') if isinstance(body,dict) else f'HTTP {status}'); return res
    res['url']=body.get('html_url'); res['stars']=body.get('stargazers_count'); res['forks']=body.get('forks_count'); res['default_branch']=body.get('default_branch')
    pushed=body.get('pushed_at'); lic=(body.get('license') or {}).get('spdx_id')
    res['evidence'].update({'stars':res['stars'],'pushed_at':pushed,'license':lic,'description':body.get('description'),'source_url':res['url'],'measurement':'GitHub REST repository endpoint'})
    days=None
    if pushed:
        try: days=max(0,(dt.datetime.now(dt.timezone.utc)-dt.datetime.fromisoformat(pushed.replace('Z','+00:00'))).days)
        except ValueError: pass
    res['dimensions']['activity']={'score':None if days is None else (20 if days<=30 else 16 if days<=90 else 10 if days<=180 else 5 if days<=365 else 0),'max':20,'evidence':f'GitHub pushed_at {pushed}; {days} 天前' if days is not None else '缺少或无法解析 pushed_at'}
    res['dimensions']['license']={'score':8 if lic and lic not in ('NOASSERTION','Other') else (0 if not lic else 3),'max':8,'evidence':f'SPDX: {lic}' if lic else '未检测到许可证'}
    # README is fetched through the repository's public readme endpoint and scored from its actual content.
    docscore=None; docev='README 缺失或不可读'
    try:
        rb,rs,_=client.get('/repos/'+quote(name,safe='/')+'/readme')
        if rs==200 and isinstance(rb,dict):
            raw=base64.b64decode(rb.get('content','')).decode('utf-8','replace')
            words,examples,docs=readme_metrics(raw)
            docscore=min(8,round(words/250*8))+ (3 if examples else 0)+(3 if docs else 0)
            docev=f'测得 README {words} 词；示例={examples}；文档链接={docs}'
    except RateLimited: raise
    res['dimensions']['documentation']={'score':docscore,'max':14,'evidence':docev}
    # Inspect tracked repository paths for tests and GitHub Actions configuration.
    treescore=None; treeev='仓库树未读取'
    try:
        tb,ts,_=client.get('/repos/'+quote(name,safe='/')+'/git/trees/'+quote(str(body.get('default_branch') or 'HEAD'),safe=''),{'recursive':1})
        if ts==200 and isinstance(tb,dict):
            paths=[x.get('path','').lower() for x in tb.get('tree',[]) if x.get('type')=='blob']
            testfound=any(re.search(r'(^|/)(tests?|spec)(/|$)|(^|/)(test_|spec_)[^/]+',x) for x in paths)
            cifound=any(x.startswith('.github/workflows/') and x.endswith(('.yml','.yaml')) for x in paths)
            treescore=(5 if testfound else 0)+(5 if cifound else 0)
            treeev=f'递归仓库树 {len(paths)} 个文件；测试路径={testfound}；Actions workflow={cifound}'
    except RateLimited: raise
    res['dimensions']['tests_ci']={'score':treescore,'max':10,'evidence':treeev}
    # Contributors endpoint returns week-bucketed contribution counts; use only buckets within 90 days.
    cscore=None; cev='贡献统计暂不可用'
    try:
        cb,cs,_=client.get('/repos/'+quote(name,safe='/')+'/stats/contributors')
        if cs==200 and isinstance(cb,list):
            cutoff=int((dt.datetime.now(dt.timezone.utc)-dt.timedelta(days=90)).timestamp())
            vals=[]
            for contributor in cb:
                n=sum(w.get('c',0) for w in contributor.get('weeks',[]) if w.get('w',0)>=cutoff)
                if n: vals.append(n)
            total=sum(vals); share=max(vals)/total if total else None
            if total:
                cscore=12 if share<=.30 else 9 if share<=.50 else 5 if share<=.75 else 2
                cev=f'近 90 天样本 {len(vals)} 名贡献者、{total} 次提交；最大份额 {share:.1%}'
            else: cev='近 90 天没有可测贡献者提交'
    except RateLimited: raise
    res['dimensions']['contributors']={'score':cscore,'max':12,'evidence':cev}
    if cscore is not None and 'vals' in locals() and len(vals)==1 and days is not None and days>90:
        res['flags'].append({'level':'red','text':'唯一近 90 天活跃贡献者且超过 90 天未推送'})
    # Closed PR sample: ratio of merged PRs plus median merge time, explicitly limited to returned sample.
    pscore=None; pev='PR 样本暂不可用'
    try:
        pb,ps,_=client.get('/repos/'+quote(name,safe='/')+'/pulls',{'state':'closed','sort':'updated','direction':'desc','per_page':100})
        if ps==200 and isinstance(pb,list):
            cutoff=dt.datetime.now(dt.timezone.utc)-dt.timedelta(days=90); sample=[]
            for pr in pb:
                try: created=dt.datetime.fromisoformat(pr['created_at'].replace('Z','+00:00'))
                except (KeyError,ValueError): continue
                if created>=cutoff: sample.append(pr)
            merged=[pr for pr in sample if pr.get('merged_at')]
            if sample:
                ratio=len(merged)/len(sample); durations=[]
                for pr in merged:
                    try: durations.append((dt.datetime.fromisoformat(pr['merged_at'].replace('Z','+00:00'))-dt.datetime.fromisoformat(pr['created_at'].replace('Z','+00:00'))).total_seconds()/86400)
                    except (KeyError,ValueError): pass
                median_value=median(durations)
                pscore=(6 if ratio>=.7 else 4 if ratio>=.4 else 2)+(6 if median_value is not None and median_value<=7 else 4 if median_value is not None and median_value<=30 else 1 if median_value is not None else 0)
                pev=f'近 90 天 closed PR 样本 {len(sample)}；合并比例 {ratio:.1%}；合并时长中位数 {median_value:.1f} 天' if median_value is not None else f'近 90 天 closed PR 样本 {len(sample)}；合并比例 {ratio:.1%}；缺少可计算合并时长'
    except RateLimited: raise
    res['dimensions']['pull_requests']={'score':pscore,'max':12,'evidence':pev}
    # One-year releases sample and median interval.
    rscore=None; rev='发布列表暂不可用'
    try:
        rb,rs,_=client.get('/repos/'+quote(name,safe='/')+'/releases',{'per_page':100})
        if rs==200 and isinstance(rb,list):
            cutoff=dt.datetime.now(dt.timezone.utc)-dt.timedelta(days=365); dates=[]
            for rel in rb:
                stamp=rel.get('published_at') or rel.get('created_at')
                try: d=dt.datetime.fromisoformat(stamp.replace('Z','+00:00'))
                except (AttributeError,ValueError): continue
                if d>=cutoff: dates.append(d)
            dates.sort(); intervals=[(dates[i]-dates[i-1]).days for i in range(1,len(dates))]
            if dates:
                median_value=median(intervals)
                rscore=10 if len(dates)>=4 and median_value is not None and median_value<=60 else 7 if len(dates)>=2 and median_value is not None and median_value<=120 else 4 if len(dates)>=2 else 2
                rev=f'近 1 年发布 {len(dates)} 次；间隔中位数 {median_value} 天' if median_value is not None else f'近 1 年发布 {len(dates)} 次，间隔样本不足'
            else: rev='近 1 年没有公开发行记录'
    except RateLimited: raise
    res['dimensions']['releases']={'score':rscore,'max':10,'evidence':rev}
    # Issue response and open backlog: bounded public samples, with the 90-day window stated.
    iscore=None; iev='issues 或 comments 样本不可用'
    try:
        cutoff_dt=dt.datetime.now(dt.timezone.utc)-dt.timedelta(days=90)
        cutoff_iso=cutoff_dt.isoformat(timespec='seconds').replace('+00:00','Z')
        ib,is_,_=client.get('/repos/'+quote(name,safe='/')+'/issues',{'state':'all','sort':'created','direction':'desc','per_page':100})
        comments,cs,_=client.get('/repos/'+quote(name,safe='/')+'/issues/comments',{'since':cutoff_iso,'sort':'created','direction':'asc','per_page':100})
        open_items,os_,_=client.get('/repos/'+quote(name,safe='/')+'/issues',{'state':'open','per_page':100})
        if is_==200 and cs==200 and os_==200 and isinstance(ib,list) and isinstance(comments,list) and isinstance(open_items,list):
            recent={}
            for issue in ib:
                if issue.get('pull_request'): continue
                try: created=dt.datetime.fromisoformat(issue['created_at'].replace('Z','+00:00'))
                except (KeyError,ValueError): continue
                if created>=cutoff_dt: recent[issue.get('url')]=created
            latencies=[]
            for comment in comments:
                url=comment.get('issue_url'); created=recent.get(url)
                assoc=comment.get('author_association')
                if created and assoc in ('OWNER','MEMBER','COLLABORATOR') and url not in {x[0] for x in latencies}:
                    try:
                        replied=dt.datetime.fromisoformat(comment['created_at'].replace('Z','+00:00'))
                        latencies.append((url,max(0,(replied-created).total_seconds()/86400)))
                    except (KeyError,ValueError): pass
            response_days=median([v for _,v in latencies])
            if not recent: response_points=7
            elif response_days is None: response_points=0
            else: response_points=7 if response_days<=1 else 5 if response_days<=3 else 3 if response_days<=7 else 1
            open_count=sum(1 for issue in open_items if isinstance(issue,dict) and not issue.get('pull_request'))
            complete_backlog=len(open_items)<100
            backlog_points=(7 if open_count<=10 else 5 if open_count<=30 else 3 if open_count<=70 else 1) if complete_backlog else 1
            iscore=response_points+backlog_points
            if not recent:
                response_text=f'近 90 天未发现普通 issue（检查样本 {len(ib)} 条）；首次响应不适用，按 7/7 计'
            elif response_days is not None:
                response_text=f'近 90 天 issue 样本 {len(recent)}；comments 返回 {len(comments)} 条'+('（每页 100 条上限）' if len(comments)>=100 else '')+f'；维护者首次回复样本 {len(latencies)}，中位数 {response_days:.1f} 天'
            else:
                response_text=f'近 90 天 issue 样本 {len(recent)}；comments 返回 {len(comments)} 条'+('（每页 100 条上限）' if len(comments)>=100 else '')+'；未观察到可测的维护者回复'
            backlog_text=f'当前 open 接口返回 {len(open_items)} 条，其中非 PR issue {open_count} 个'+('（响应未达 100 条）' if complete_backlog else '（每页最多 100 条，可能截断；按高积压保守计分）')
            iev=response_text+'；'+backlog_text+'。两项各占 7/14 分。'
    except RateLimited: raise
    res['dimensions']['issues']={'score':iscore,'max':14,'evidence':iev}
    if days is not None and days>90: res['flags'].append({'level':'red' if days>180 else 'yellow','text':f'{days} 天未推送'})
    if not lic: res['flags'].append({'level':'yellow','text':'未声明许可证'})
    measured=[(k,v) for k,v in res['dimensions'].items() if v.get('score') is not None]
    denom=sum(WEIGHTS[k] for k,_ in measured); earned=sum(v['score'] for _,v in measured)
    res['coverage']=len(measured); res['coverage_weight']=denom; res['coverage_percent']=round(denom,1)
    res['score']=round(100*earned/denom,1) if denom else None
    res['evidence']['score_formula']=f'{earned}/{denom} measured weight; normalized to 100; {len(measured)}/{len(WEIGHTS)} dimensions'
    return res
def load_names(arg):
    p=Path(arg)
    if p.exists():
        if p.suffix.lower()=='.json':
            data=json.loads(p.read_text()); return data if isinstance(data,list) else data.get('repositories',[])
        out=[]
        for x in p.read_text().splitlines():
            x=x.strip()
            if not x or x.startswith('#'): continue
            parts=x.split(',',1); out.append({'repo':parts[0].strip(),'category':parts[1].strip() if len(parts)>1 else 'uncategorized'})
        return out
    return [arg]
def main():
    ap=argparse.ArgumentParser(description='Measure GitHub maintenance health from public REST API data.')
    ap.add_argument('input',help='owner/repo or .txt/.json manifest'); ap.add_argument('-o','--output',default='health.json'); ap.add_argument('--csv',help='optional CSV output'); ap.add_argument('--cache',default=str(BASE/'data/cache')); ap.add_argument('--delay',type=float,default=1.0)
    a=ap.parse_args(); c=Client(a.cache,a.delay); names=load_names(a.input); out=[]; stopped=None
    for item in names:
        name=item['repo'] if isinstance(item,dict) else item; category=item.get('category','uncategorized') if isinstance(item,dict) else 'uncategorized'
        try: out.append(score_repo(c,name,category))
        except RateLimited as e:
            stopped=str(e); out.append({'repo':name,'category':category,'status':'rate_limited','score':None,'coverage':0,'dimensions':{},'flags':[],'error':stopped}); break
    p=Path(a.output); p.parent.mkdir(parents=True,exist_ok=True); p.write_text(json.dumps(out,ensure_ascii=False,indent=2))
    if a.csv: csv_rows(out,a.csv)
    print(json.dumps({'requested':len(names),'returned':len(out),'requests':c.calls,'cache_hits':c.cache_hits,'authenticated':c.authenticated,'rate_limit_per_hour':5000 if c.authenticated else 60,'stopped':bool(stopped),'reason':stopped,'output':str(p),'csv':a.csv},ensure_ascii=False,indent=2))
if __name__=='__main__': main()
