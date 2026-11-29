import base64
import json
from datetime import datetime,timezone
from uuid import uuid4
from core_ai import external_connections as external, worker, db

def test_project_trading_snapshot_analysis_review_and_risk(signed,work,monkeypatch):
    monkeypatch.setenv(external.key_storage.ENV_KEY,base64.b64encode(b'fixture key'*16).decode())
    snapshot_id=str(uuid4());signal_id=str(uuid4());account=str(uuid4());calls=[]
    def send(url,method,headers,credential,body,*,probe=False):
        assert url.host=='corei-os-mini.coreeye.in'
        assert credential=='fixture-credential'
        path=url.path; payload=json.loads(body) if body else None
        calls.append((path,method,payload))
        if path.endswith('/capabilities'):return 200,{'api_version':'1.0','scopes':[]}
        if path.endswith('/snapshot'):
            return 200,{'schema_version':'corei.snapshot.v1','snapshot_id':snapshot_id,'snapshot_at':datetime.now(timezone.utc).isoformat(),'timeframes':['H1'],'closed_bars_only':True,'items':[{'instrument':{'symbol':'EURUSD'},'data_quality':{'state':'PASS'},'latest_quote':{'age_seconds':0},'timeframes':{'H1':{'freshness':{'state':'FRESH'},'candles':{'closed_only':True,'rows':[[1,2,3,4,5,6]]}}}}]}
        if path.endswith('/signals'):
            assert payload['provenance']['input_snapshot_id']==snapshot_id
            assert payload['instrument']=='EURUSD' and payload['account_id']==account
            return 201,{'id':signal_id,'status':'PROPOSED'}
        if path.endswith('/risk/assess'):
            assert payload['signal_id']==signal_id and payload['mode']=='PAPER'
            return 200,{'decision':'APPROVED'}
        raise AssertionError(path)
    monkeypatch.setattr(external,'send',send)
    p=work['project_id'];path='/api/v1/projects/'+p+'/trading'
    assert signed.put('/api/v1/projects/'+p,json={'name':'Research','trading_enabled':True}).status_code==200
    preset=signed.post('/api/v1/agent-teams/trading-preset',json={'project_id':p,'model':work['model']})
    assert preset.status_code==201,preset.text
    signal_agent=next(a['id'] for a in preset.json()['agents'] if a['step']=='signal')
    c=signed.post('/api/v1/external-connections',json={'name':'COREI','provider':'corei_gateway','endpoint':'https://corei-os-mini.coreeye.in/api/v1/automation/capabilities','method':'GET','auth':'bearer','secret':'fixture-credential'})
    assert c.status_code==201,c.text
    conn=c.json()['id']
    assert signed.put(path+'/connection',json={'connection_id':conn}).status_code==200
    snap=signed.post(path+'/snapshots',json={'instruments':['EURUSD'],'timeframes':['H1'],'candles':10,'max_age_seconds':900})
    assert snap.status_code==201,snap.text
    cycle=snap.json()['id']
    assert signed.get(path+'/snapshots/'+cycle).json()['snapshot']['snapshot_id']==snapshot_id
    analysis=signed.post(path+'/snapshots/'+cycle+'/analyze',json={'instrument':'EURUSD','agent_id':signal_agent,'model':work['model'],'objective':'Test evidence'})
    assert analysis.status_code==201,analysis.text
    ident=analysis.json()['id']
    row=worker.claim();assert row['id']==__import__('uuid').UUID(ident)
    assert str(row['agent_id'])==signal_agent
    assert snapshot_id in row['prompt'] and row['response_schema']['type']=='object'
    worker.finish(row['id'],'SUCCEEDED',output=json.dumps({'direction':'LONG','entry':'1.1','stop_loss':'1.09','targets':['1.12'],'entry_condition':'Breakout confirmation','invalidation':'Below stop','valid_minutes':5,'strategy_ref':'fixture','evidence':['fixture evidence']}))
    review=signed.get(path+'/analyses/'+ident).json()
    assert review['candidate']['direction']=='LONG' and review['digest']
    assert signed.post(path+'/analyses/'+ident+'/submit',json={'account_id':account,'digest':'0'*64,'confirmed':True}).status_code==409
    result=signed.post(path+'/analyses/'+ident+'/submit',json={'account_id':account,'digest':review['digest'],'confirmed':True})
    assert result.status_code==200,result.text
    assert result.json()['signal']['id']==signal_id
    assert signed.post(path+'/analyses/'+ident+'/submit',json={'account_id':account,'digest':review['digest'],'confirmed':True}).json()['duplicate']
    assert len([c for c in calls if c[0].endswith('/signals')])==1
    assert signed.post(path+'/analyses/'+ident+'/risk',json={'account_id':account,'quantity':'1000','mode':'PAPER','confirmed':True}).status_code==200
    assert not any('/orders' in x[0] for x in calls)
    assert 'fixture-credential' not in signed.get(path).text
    # The same snapshot can be analyzed using the durable mission scheduler.
    mission=signed.post(path+'/snapshots/'+cycle+'/mission',json={'title':'Evidence mission','instruments':['EURUSD'],'agent_id':signal_agent,'model':work['model'],'objective':'Review evidence'})
    assert mission.status_code==201,mission.text
    mid=mission.json()['id']
    launched=signed.post('/api/v1/missions/'+mid+'/start',json={'version':1,'parallelism':2})
    assert launched.status_code==201,launched.text
    from core_ai import missions
    missions.advance()
    child=worker.claim()
    assert child and snapshot_id in child['prompt'] and child['response_schema']['type']=='object'
    worker.finish(child['id'],'SUCCEEDED',output=json.dumps({'direction':'FLAT'}))
    missions.advance()
    detail=signed.get('/api/v1/missions/runs/'+launched.json()['id']).json()
    assert detail['status']=='SUCCEEDED' and len(detail['history'])==1
    assert signed.get(path+'/analyses/'+str(child['id'])).json()['candidate']['direction']=='FLAT'
    db.query("UPDATE project_trading_snapshots SET scan_results=%s::jsonb WHERE id=%s",(json.dumps({'items':[]}),cycle))
    assert signed.post('/api/v1/missions/'+mid+'/start',json={'version':1}).status_code==409
    assert len([c for c in calls if c[0].endswith('/signals')])==1

def test_project_gateway_candidate_validation():
    from core_ai.project_trading import Candidate
    import pytest
    with pytest.raises(ValueError):Candidate.model_validate({'direction':'LONG','entry':'1.1','stop_loss':'1.2','targets':['1.3'],'entry_condition':'test','invalidation':'test','valid_minutes':5})
    assert Candidate.model_validate({'direction':'FLAT'}).direction=='FLAT'

def test_snapshot_upstream_size_rejection_is_actionable(signed,work,monkeypatch):
    monkeypatch.setenv(external.key_storage.ENV_KEY,base64.b64encode(b'fixture key'*16).decode())
    def reject(url,method,headers,credential,body,*,probe=False):
        assert url.path.endswith('/market-data/snapshot')
        raise external.UpstreamError('upstream_rejected',413)
    monkeypatch.setattr(external,'send',reject)
    p=work['project_id'];path='/api/v1/projects/'+p+'/trading'
    assert signed.put('/api/v1/projects/'+p,json={'name':'Research','trading_enabled':True}).status_code==200
    c=signed.post('/api/v1/external-connections',json={'name':'COREI','provider':'corei_gateway','endpoint':'https://corei-os-mini.coreeye.in/api/v1/automation/capabilities','method':'GET','auth':'bearer','secret':'fixture-credential'})
    assert c.status_code==201,c.text
    assert signed.put(path+'/connection',json={'connection_id':c.json()['id']}).status_code==200
    response=signed.post(path+'/snapshots',json={'instruments':['EURUSD'],'timeframes':['H1'],'candles':10})
    assert response.status_code==413,response.text
    assert 'snapshot size' in response.json()['detail'].lower()
    assert 'fixture-credential' not in response.text
    assert signed.get(path).json()['total']==0
    activity=db.query('SELECT outcome,upstream_status FROM external_api_activity WHERE connection_id=%s ORDER BY id DESC LIMIT 1',(c.json()['id'],),one=True)
    assert activity=={'outcome':'upstream_rejected','upstream_status':413}
