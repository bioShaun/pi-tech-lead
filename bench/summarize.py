#!/usr/bin/env python3
import argparse, json, math, os, random, re, statistics, sys
from pathlib import Path
BASE=Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
from runcheck import check as check_run
from native_results import children_with_keys, child_durations, inline_receipt_keys, valid_arm_metadata, model_key
from delivery_ledger import RUN_ID, read_object, discover_attempts, build_ledger, print_ledger
FIELDS=("input","output","cacheRead","cacheWrite")
PRICES=json.loads((BASE/"prices.json").read_text())
COST_ESTIMATE_BASIS='estimate: prices.json (sources unverified)'
ROLE_WEIGHTS=PRICES.get("roleWeights") or {}
WEIGHT_CHOICES=["opus","astra","sol","sonnet","actual",*sorted(ROLE_WEIGHTS)]
LEDGER_FIELDS={'actual_root_known_cost','sim_root_known_cost','actual_child_known_cost',
               'sim_child_known_cost','child_receipts','unpriced_items'}

def price(t,p): return sum(t[k]*p[short] for k,short in zip(FIELDS,("in","out","cacheRead","cacheWrite")))/1e6
def valid_usage(u):
    return isinstance(u,dict) and all(isinstance(u.get(k),(int,float)) and not isinstance(u[k],bool) and math.isfinite(u[k]) and u[k]>=0 for k in FIELDS)
def read_eval(path):
    try: ev=json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError: return {},None
    except (OSError, ValueError) as e: return {},f'invalid eval evidence: {e}'
    if not isinstance(ev,dict): return {},'invalid eval evidence: expected JSON object'
    return ev,None
def child_price_tables(weight,role_name,model_name):
    key=model_key(model_name)
    if not key:
        return None,None,model_name
    actual_table=PRICES['models'][key]
    if weight in ROLE_WEIGHTS:
        tier=(ROLE_WEIGHTS[weight].get('roles') or {}).get(role_name)
        table=PRICES['weights'].get(tier) if tier else None
        if table is None:
            return None,actual_table,f'role:{role_name}'
        return table,actual_table,None
    return actual_table,actual_table,None
def parse_run(directory,rid,weight,bundle=None):
    m=RUN_ID.fullmatch(rid)
    task,arm,rep=(m.group(1),m.group(2),int(m.group(3))) if m else (None,None,None)
    evp=directory/(rid+'.eval.json')
    ev,_=read_eval(evp)
    meta=read_object(directory/(rid+'.meta.json')) or {}
    metadata_valid=valid_arm_metadata(meta)
    if not isinstance(meta,dict): meta={}
    if not isinstance(meta.get('arm',{}),dict): meta={**meta,'arm':{}}
    arm=(ev.get('arm') or (meta.get('arm') or {}).get('name') or arm)
    if isinstance(arm,dict): arm=arm.get('name') or (m.group(2) if m else None)
    rec=dict(id=rid,task=ev.get('task') or task,arm=arm,rep=ev.get('rep',rep),mode=(meta.get('arm') or {}).get('mode'),exit=None,passed=ev.get('pass'),wall=None,root_turns=0,delegates=0,children=0,root={k:0 for k in FIELDS},child_cost=0,root_cost=0,total_cost=0,refused=0,detached=0,truncated=0,root_reads=0,root_bash=0,root_cache_read=0,extra_tools=0,turns_per_delegate=None)
    for ext,key,cast in [('exit','exit',int),('wall','wall',int)]:
        p=directory/(rid+'.'+ext)
        if p.exists():
            try: rec[key]=cast(p.read_text().strip())
            except ValueError: rec[key]=p.read_text().strip()
    unknown=[]; events=[]; root_usage_complete=True; child_usage_complete=True; transcript_complete=True; actual_child_cost=0
    issues={'actual':[], 'simulated':[]}
    receipts=[]

    def issue(text, *bases):
        for basis in bases or tuple(issues):
            if text not in issues[basis]:
                issues[basis].append(text)

    def receipt(child, agent, table, actual_table, err_token, key=None, duration=None, attributable=True):
        model=child.get('model')
        usage=child.get('usage')
        if not valid_usage(usage):
            issue('child usage missing')
        if not actual_table:
            issue(f'child model unpriced: {model}' if model else 'native accounting: child model missing')
        elif err_token:
            issue(f'role unpriced: {agent}', 'simulated')
        counted=valid_usage(usage) and attributable
        receipts.append(dict(key=list(key) if key else None, agent=agent, model=model, usage=usage,
                             actual_cost=price(usage,actual_table) if counted and actual_table else None,
                             sim_cost=price(usage,table) if counted and table else None, duration_ms=duration))

    native=(meta.get('arm') or {}).get('mode')=='native'
    jp=directory/(rid+'.jsonl')
    if jp.exists():
        try: lines=jp.read_text(encoding='utf-8').splitlines()
        except (OSError, UnicodeError):
            transcript_complete=False
            lines=[]
        for line in lines:
            try:e=json.loads(line)
            except (ValueError,TypeError):
                transcript_complete=False
                continue
            if not isinstance(e,dict):
                transcript_complete=False
                continue
            if native: events.append(e)
            if e.get('type')=='message_end' and (e.get('message') or {}).get('role')=='assistant':
                msg=e['message']; rec['root_turns']+=1; u=msg.get('usage') or {}
                if not valid_usage(u): root_usage_complete=False
                if not isinstance(u,dict): u={}
                for k in FIELDS:
                    if isinstance(u.get(k),(int,float)) and not isinstance(u[k],bool) and math.isfinite(u[k]) and u[k]>=0: rec['root'][k]+=int(u[k])
                rec['root_cache_read']+=int(u['cacheRead']) if isinstance(u.get('cacheRead'),(int,float)) and not isinstance(u['cacheRead'],bool) and math.isfinite(u['cacheRead']) and u['cacheRead']>=0 else 0
                for call in msg.get('content') or []:
                    if isinstance(call,dict) and call.get('type')=='toolCall':
                        name=call.get('name')
                        if name=='read': rec['root_reads']+=1
                        elif name=='bash': rec['root_bash']+=1
                        if name in ('subagent_supervisor','bg_wait'): rec['extra_tools']+=1
            elif e.get('type')=='tool_execution_end' and e.get('toolName')=='delegate':
                result=e.get('result') or {}
                txt=''.join(x.get('text','') for x in result.get('content',[]) if isinstance(x,dict))
                if 'still running' in txt: rec['refused']+=1
                if 'Detached for intercom' in txt: rec['detached']+=1
                if 'chars omitted' in txt: rec['truncated']+=1
                d=result.get('details') or {}
                # A refused delegate launched no child: no model, no usage, no cost.
                if d.get('status')=='refused' and not d.get('usage'): continue
                rec['delegates']+=1; u=d.get('usage')
                agent=d.get('role') or d.get('agent')
                table,actual_table,err_token=child_price_tables(weight,agent,d.get('model'))
                if not native: receipt(d,agent or 'unknown',table,actual_table,err_token)
                if err_token:
                    child_usage_complete=False
                    unknown.append(err_token)
                elif valid_usage(u) and table:
                    rec['child_cost']+=price(u,table)
                    actual_child_cost+=price(u,actual_table)
                else:
                    child_usage_complete=False
    if native:
        rec['refused']=rec['detached']=rec['truncated']=None
        children,problems,rec['delegates'],rec['rejected_duplicates']=children_with_keys(events, main=jp, bundle=bundle)
        durations=child_durations(events)
        sealed=bundle is not None and not any(p.startswith('invalid native terminal evidence:') for p in problems)
        inline_keys=inline_receipt_keys(events) if not sealed else set()
        rec['children']=len(children)
        rec['child_cost']=0
        actual_child_cost=0
        by_agent={}
        for key,child in children:
            agent_name=child.get('agent') or 'unknown'
            bucket=by_agent.setdefault(agent_name,{'runs':0,'input':0,'output':0,'cacheRead':0,'cacheWrite':0,'cost':0.0,'actual_cost':0.0})
            if weight in ROLE_WEIGHTS:
                tier=(ROLE_WEIGHTS[weight].get('roles') or {}).get(agent_name)
                if tier: bucket['tier']=tier
            bucket['runs']+=1
            table,actual_table,err_token=child_price_tables(weight,agent_name,child.get('model'))
            receipt(child,agent_name,table,actual_table,err_token,key,durations.get(key),sealed or key in inline_keys)
            if not table:
                if err_token: unknown.append(err_token)
                bucket['cost']=None
                bucket['actual_cost']=None
                continue
            u=child.get('usage') or {}
            if not valid_usage(u):
                problems.append('child usage missing or malformed')
                bucket['cost']=None
                bucket['actual_cost']=None
                continue
            for k in FIELDS:
                bucket[k]+=int(u[k])
            c=price(u,table)
            ac=price(u,actual_table)
            rec['child_cost']+=c
            actual_child_cost+=ac
            if bucket['cost'] is not None:
                bucket['cost']+=c
            if bucket['actual_cost'] is not None:
                bucket['actual_cost']+=ac
        rec['by_agent']=by_agent
        uncertain={'subagent result has no child results array','launched subagent has no terminal child results','nonterminal/asynchronous subagent result','failed or nonterminal async completion','malformed child result','conflicting duplicate child result','nonterminal child result','child usage missing or malformed','child model missing','nested child usage cannot be fully priced','tool call has no terminal result','conflicting child partial and terminal'}
        uncertain.update({'unsupported subagent action', 'conflicting status observation', 'conflicting subagent steering', 'subagent management call missing start'})
        accounting_problems=[p for p in problems if p in uncertain or p.startswith(('invalid native terminal evidence:', 'invalid async notification:')) or not children]
        if unknown or accounting_problems:
            rec['child_cost']=None
            actual_child_cost=None
        for problem in accounting_problems:
            issue(f'native accounting: {problem}')
        if bundle is None and (children or rec['delegates']):
            issue('native accounting: missing frozen child evidence')
    elif not child_usage_complete:
        rec['child_cost']=None
        actual_child_cost=None
    if not metadata_valid:
        rec['child_cost']=None
        actual_child_cost=None
    rec['turns_per_delegate']=rec['root_turns']/rec['delegates'] if rec['delegates'] else None
    root_model=(meta.get('arm') or {}).get('rootModel') or (meta.get('arm') or {}).get('root_model')
    actual_root_table=PRICES['models'].get(model_key(root_model))
    if weight=='actual':
        table=actual_root_table
    elif weight in ROLE_WEIGHTS:
        rw=ROLE_WEIGHTS[weight]
        root_tier=(rw.get('modeRoot') or {}).get(rec['mode'],rw['root']) if metadata_valid else rw['root']
        table=PRICES['weights'].get(root_tier)
    else:
        table=PRICES['weights'].get(weight)
    rec['root_cost']=price(rec['root'],table) if table and root_usage_complete and rec['root_turns'] else None
    rec['actual_root_cost']=price(rec['root'],actual_root_table) if actual_root_table and root_usage_complete and rec['root_turns'] else None
    rec['actual_child_cost']=actual_child_cost
    rec['known_cost_lower_bound']=sum(x for x in (rec['root_cost'],rec['child_cost']) if x is not None)
    complete_gate=metadata_valid and transcript_complete and rec['exit']==0
    rec['total_cost']=rec['root_cost']+rec['child_cost'] if complete_gate and rec['root_cost'] is not None and rec['child_cost'] is not None else None
    rec['actual_total_cost']=rec['actual_root_cost']+rec['actual_child_cost'] if complete_gate and rec['actual_root_cost'] is not None and rec['actual_child_cost'] is not None else None
    if not metadata_valid: issue('metadata invalid')
    if not transcript_complete: issue('transcript incomplete')
    if rec['exit']!=0: issue('pi exit nonzero or missing')
    if not rec['root_turns']: issue('no root assistant message')
    if not root_usage_complete: issue('root usage missing')
    if isinstance(root_model,str) and root_model.strip() and not actual_root_table:
        issue(f'root model unpriced: {root_model}', 'actual')
    rec['actual_root_known_cost']=price(rec['root'],actual_root_table) if actual_root_table and rec['root_turns'] else 0
    rec['sim_root_known_cost']=price(rec['root'],table) if table and rec['root_turns'] else 0
    rec['actual_child_known_cost']=sum(c['actual_cost'] for c in receipts if c['actual_cost'] is not None)
    rec['sim_child_known_cost']=sum(c['sim_cost'] for c in receipts if c['sim_cost'] is not None)
    rec['child_receipts']=receipts
    rec['unpriced_items']=list(dict.fromkeys(issues['actual']+issues['simulated']))
    return rec,unknown

def attempt_validity(directory, stem, bundle):
    validity=check_run(directory/(stem+'.jsonl'),bundle=bundle)
    frozen_eval=read_object(directory/(stem+'.eval.json')) if bundle else None
    if frozen_eval is not None and frozen_eval.get('valid') is False:
        return {'valid':False,'reasons':validity['reasons']+['historical eval.valid=false (not retroactively eligible)']}
    return validity

def attempt_bundle(directory, rid):
    bundle=directory/(rid+'.native-evidence')
    return bundle if bundle.exists() else None

def campaign_ledger(directory, campaign_runs, weight):
    attempts, ignored, conflicts=discover_attempts(directory)
    unpriced=[]
    for attempt in attempts:
        if not attempt['ran_pi']:
            continue
        folder,rid=attempt['directory'],attempt['rid']
        if attempt['source']=='runs':
            record,validity=campaign_runs[rid]
        else:
            bundle=attempt_bundle(folder,rid)
            record,_=parse_run(folder,rid,weight,bundle=bundle)
            validity=attempt_validity(folder,rid,bundle)
        attempt.update(record=record,validity=validity)
        unpriced.extend((attempt['attempt_id'], item) for item in record['unpriced_items']
                        if item.startswith(('root model unpriced:', 'child model unpriced:', 'role unpriced:')))
    ledger=build_ledger(attempts,ignored,conflicts,read_object(directory/'campaign.json'),weight,
                        directory.name,sum(p.is_file() for p in directory.glob('STOP.*')),
                        ROLE_WEIGHTS.get(weight))
    return ledger,unpriced

def med(xs): return statistics.median(xs) if xs else None
def mean(xs): return statistics.mean(xs) if xs else None
def main():
    ap=argparse.ArgumentParser(); ap.add_argument('runs',nargs='*'); ap.add_argument('--campaign',type=Path,metavar='DIR'); ap.add_argument('--weight',choices=WEIGHT_CHOICES,default='opus'); ap.add_argument('--baseline'); ap.add_argument('--metric',choices=['cost','root_cache_read','root_reads','refused','detached','truncated','root_turns'],default='cost'); ap.add_argument('--json',dest='json_out'); ap.add_argument('--bundle',help='explicit frozen bundle (requires one run JSONL in the runs directory)'); a=ap.parse_args()
    if bool(a.runs)==bool(a.campaign): ap.error('provide runs directories or --campaign DIR')
    if a.campaign and a.bundle: ap.error('--campaign cannot be used with --bundle')
    campaign_runs={}
    records=[]; incomplete=[]; unknown=[]; invalid=[]; plugin_shas={}; attempt_spend=[]
    for folder in [a.campaign/'runs'] if a.campaign else a.runs:
        directory=Path(folder)
        for p in sorted(directory.glob('*.jsonl')):
            bundle=Path(a.bundle) if a.bundle else attempt_bundle(directory,p.stem)
            validity=attempt_validity(directory,p.stem,bundle)
            r,u=parse_run(directory,p.stem,a.weight,bundle=bundle)
            if a.campaign: campaign_runs[p.stem]=(r,validity)
            _,eval_error=read_eval(directory/(p.stem+'.eval.json'))
            run_validity={'valid':False,'reasons':list(validity['reasons'])+[eval_error]} if eval_error else validity
            if not run_validity['valid']:
                print(f"{p.stem}: INVALID {'; '.join(run_validity['reasons'])}")
                invalid.append({'id':p.stem,'reasons':run_validity['reasons']})
                if r: attempt_spend.append({'id':p.stem,'cost':r['total_cost'],'actual_cost':r['actual_total_cost'],'known_cost_lower_bound':r['known_cost_lower_bound'],'valid':False})
                unknown.extend((p.stem,m) for m in u)
                continue
            if read_object(directory/(p.stem+'.eval.json')) is None:
                print(f'{p.stem}: INCOMPLETE'); incomplete.append(p.stem)
                if r: attempt_spend.append({'id':p.stem,'cost':r['total_cost'],'actual_cost':r['actual_total_cost'],'known_cost_lower_bound':r['known_cost_lower_bound'],'valid':True})
                unknown.extend((p.stem,m) for m in u)
                continue
            records.append(r); unknown.extend((p.stem,m) for m in u)
            attempt_spend.append({'id':p.stem,'cost':r['total_cost'],'actual_cost':r['actual_total_cost'],'known_cost_lower_bound':r['known_cost_lower_bound'],'valid':True})
            plugin_sha=(read_object(directory/(p.stem+'.meta.json')) or {}).get('pluginSha')
            if isinstance(plugin_sha,str) and plugin_sha: plugin_shas.setdefault(r['arm'],[]).append(plugin_sha)
    mixed_plugin={}
    for arm,shas in plugin_shas.items():
        counts={sha:shas.count(sha) for sha in sorted(set(shas))}
        if len(counts)>1:
            mixed_plugin[arm]=counts
            detail=', '.join(f'{sha[:7]} ({count})' for sha,count in counts.items())
            print(f'MIXED pluginSha {arm}: {detail}')
    for rid,m in unknown: print(f'{rid}: UNPRICED child model: {m}')
    print(f'ATTEMPT SPEND (current runs only, archived void excluded): '+(f'${sum(x["cost"] for x in attempt_spend):.4f}' if not incomplete and all(x['cost'] is not None for x in attempt_spend) else 'INCOMPLETE/UNPRICED'))
    cost_basis={'root':COST_ESTIMATE_BASIS if a.weight=='actual' else f'weight:{a.weight}', 'child':COST_ESTIMATE_BASIS, 'billed':False}
    attempt_spend_known_lower_bound=sum(x['known_cost_lower_bound'] for x in attempt_spend)
    print(f"COST BASIS: root={cost_basis['root']} child={cost_basis['child']} billed=false")
    print(f'ATTEMPT SPEND KNOWN LOWER BOUND (incomplete, not a total): ${attempt_spend_known_lower_bound:.4f}')
    for r in records:
        print(f"{r['task']} {r['arm']} {r['rep']}: exit={r['exit']} pass={r['passed']} wall={r['wall']} root_turns={r['root_turns']} delegates={r['delegates']} rejected_duplicates={r.get('rejected_duplicates')} tokens(in/out/cacheRead/cacheWrite)="+"/".join(str(r['root'][k]) for k in FIELDS)+f" root_cost=${r['root_cost']:.4f}" if r['root_cost'] is not None else f"{r['task']} {r['arm']} {r['rep']}: root_cost=UNPRICED")
        if r['root_cost'] is not None: print(f"  child_cost=${r['child_cost']:.4f} total_cost=${r['total_cost']:.4f}" if r['total_cost'] is not None else '  child_cost=UNPRICED total_cost=UNPRICED')
    arms=sorted({r['arm'] for r in records if r['arm']}); aggs={}; task_aggs={}
    for arm in arms:
        rs=[r for r in records if r['arm']==arm]; passed=[r for r in rs if r['passed'] is True]
        costs=[r['total_cost'] for r in passed if r['total_cost'] is not None]
        aggs[arm]={'runs':len(rs),'pass':sum(r['passed'] is True for r in rs),'pass_rate':sum(r['passed'] is True for r in rs)/len(rs) if rs else None,'median_cost':med(costs),'mean_cost':mean(costs),'median_root_turns':med([r['root_turns'] for r in rs]),'median_wall':med([r['wall'] for r in rs if isinstance(r['wall'],int)]),'root_tokens':{k:sum(r['root'][k] for r in rs) for k in FIELDS}}
        aggs[arm]['mechanism']={'refused':sum(r['refused'] for r in rs if r['refused'] is not None) if all(r['refused'] is not None for r in rs) else None,'detached':sum(r['detached'] for r in rs if r['detached'] is not None) if all(r['detached'] is not None for r in rs) else None,'truncated':sum(r['truncated'] for r in rs if r['truncated'] is not None) if all(r['truncated'] is not None for r in rs) else None,'rejected_duplicates':sum(r.get('rejected_duplicates') or 0 for r in rs) if all(r.get('rejected_duplicates') is not None for r in rs) else None,'root_reads_med':med([r['root_reads'] for r in rs]),'root_bash_med':med([r['root_bash'] for r in rs]),'cache_read_med':med([r['root_cache_read'] for r in rs]),'turns_per_delegate_med':med([r['turns_per_delegate'] for r in rs if r['turns_per_delegate'] is not None]),'extra_tools':sum(r['extra_tools'] for r in rs)}
        cost_null=[r for r in passed if r['total_cost'] is None]
        aggs[arm].update(cost_n=len(costs), cost_null_n=len(cost_null),
                         cost_null_known_cost_lower_bound=sum(r['known_cost_lower_bound'] for r in cost_null) if cost_null else None)
    tasks=sorted({r['task'] for r in records},key=lambda task: task or '')
    for t in tasks:
        for arm in arms:
            rs=[r for r in records if r['task']==t and r['arm']==arm]; costs=[r['total_cost'] for r in rs if r['passed'] is True and r['total_cost'] is not None]
            if rs: task_aggs[(t,arm)]={'n':len(rs),'pass':sum(r['passed'] is True for r in rs),'median_cost':med(costs),'min_cost':min(costs) if costs else None,'max_cost':max(costs) if costs else None}
    print('AGGREGATES')
    for arm,x in aggs.items(): print(f"{arm}: runs={x['runs']} pass={x['pass']}/{x['runs']} median=${x['median_cost']:.4f} mean=${x['mean_cost']:.4f}" if x['median_cost'] is not None else f'{arm}: runs={x["runs"]} pass={x["pass"]}/{x["runs"]} cost=NA')
    for arm,x in aggs.items():
        lower_bound=x['cost_null_known_cost_lower_bound']
        shown_lower_bound='NA' if lower_bound is None else f'${lower_bound:.4f}'
        print(f"COST COVERAGE {arm}: cost_n={x['cost_n']} cost_null_n={x['cost_null_n']} cost_null_known_cost_lower_bound={shown_lower_bound} (incomplete, not a total)")
    for (t,arm),x in task_aggs.items(): print(f"{t} {arm}: n={x['n']} pass={x['pass']} median_cost={x['median_cost']}")
    for arm,x in aggs.items():
        m=x['mechanism']; print(f"MECH {arm}: refused={m['refused'] if m['refused'] is not None else 'NA'} detached={m['detached'] if m['detached'] is not None else 'NA'} truncated={m['truncated'] if m['truncated'] is not None else 'NA'} rejected_duplicates={m['rejected_duplicates'] if 'rejected_duplicates' in m and m['rejected_duplicates'] is not None else 'NA'} root_reads_med={m['root_reads_med']} root_bash_med={m['root_bash_med']} cache_read_med={m['cache_read_med']} turns_per_delegate_med={m['turns_per_delegate_med']} extra_tools={m['extra_tools']}")
    comparisons={}
    if a.baseline:
        base=a.baseline; metric_key={'cost':'total_cost'}.get(a.metric,a.metric)
        comparisons={'baseline':base,'arms':{}}
        if a.metric=='cost':
            passing_task_arms={(r['task'],r['arm']) for r in records if r['passed'] is True}
        for arm in arms:
            if arm==base:continue
            pairs=[]; allpairs=[]
            cost_null_arm=cost_null_base=0
            for t in tasks:
                aa=[r[metric_key] for r in records if r['task']==t and r['arm']==arm and r.get(metric_key) is not None]; bb=[r[metric_key] for r in records if r['task']==t and r['arm']==base and r.get(metric_key) is not None]
                pa=[r[metric_key] for r in records if r['task']==t and r['arm']==arm and r['passed'] is True and r.get(metric_key) is not None]; pb=[r[metric_key] for r in records if r['task']==t and r['arm']==base and r['passed'] is True and r.get(metric_key) is not None]
                if pa and pb: pairs.append((t,pa,pb))
                if aa and bb: allpairs.append((t,aa,bb))
                if a.metric=='cost':
                    cost_null_arm+=not pa and (t,arm) in passing_task_arms
                    cost_null_base+=not pb and (t,base) in passing_task_arms
            def ratio(ps,bootstrap=False):
                den=sum(mean(y) for _,_,y in ps); num=sum(mean(x) for _,x,_ in ps)
                point=num/den if den else None
                if not bootstrap or not ps:return point,None
                rng=random.Random(0); vals=[]
                for _ in range(2000):
                    n=d=0
                    for _,x,y in ps:
                        n+=mean([rng.choice(x) for i in x]); d+=mean([rng.choice(y) for i in y])
                    if d: vals.append(n/d)
                if not vals: return point,None
                vals.sort(); return point,[vals[int(.05*(len(vals)-1))],vals[int(.95*(len(vals)-1))]]
            point,ci=ratio(pairs,True); allpoint,_=ratio(allpairs)
            tr={t:med(x)/med(y) for t,x,y in pairs if med(y)}
            if a.metric=='cost': print(f'{arm}/{base} passing task ratios={tr} overall={point} CI90={ci}; all-runs={allpoint}')
            else: print(f'{arm}/{base} {a.metric} passing task ratios={tr} overall={point} CI90={ci}; all-runs={allpoint}')
            comparisons['arms'][arm]={'passing_task_ratios':tr,'passing_overall_ratio':point,'passing_ci90':ci,'all_runs_task_ratios':{t:med(x)/med(y) for t,x,y in allpairs if med(y)},'all_runs_overall_ratio':allpoint}
            if a.metric=='cost':
                comparisons['arms'][arm].update(cost_null_arm=cost_null_arm, cost_null_base=cost_null_base)
                print(f'{arm}/{base} cost_null_tasks arm={cost_null_arm} base={cost_null_base}')
    ledger=None
    if a.campaign:
        ledger,ledger_unpriced=campaign_ledger(a.campaign,campaign_runs,a.weight)
        for attempt_id,item in ledger_unpriced: print(f'{attempt_id}: UNPRICED {item}')
        unknown.extend(ledger_unpriced)
        print_ledger(ledger)
    if a.json_out:
        actual_spend_total=sum(x['actual_cost'] for x in attempt_spend) if not incomplete and all(x.get('actual_cost') is not None for x in attempt_spend) else None
        data={'weight':a.weight,'runs':records,'incomplete':incomplete,'invalid':invalid,'attempt_spend':attempt_spend,'attempt_spend_total':sum(x['cost'] for x in attempt_spend) if not incomplete and all(x['cost'] is not None for x in attempt_spend) else None,'actual_attempt_spend_total':actual_spend_total,'attempt_spend_scope':'current runs directory only; archived void attempts excluded','aggregates':aggs,'task_aggregates':{f'{t}|{arm}':v for (t,arm),v in task_aggs.items()},'comparisons':comparisons,'mixed_plugin':mixed_plugin}
        data.update(cost_basis=cost_basis, attempt_spend_known_lower_bound=attempt_spend_known_lower_bound)
        data['runs']=[{k:v for k,v in r.items() if k not in LEDGER_FIELDS} for r in records]
        if ledger is not None: data['delivery_ledger']=ledger
        Path(a.json_out).write_text(json.dumps(data,indent=2)+'\n')
    return 1 if unknown else 0
if __name__=='__main__': sys.exit(main())
