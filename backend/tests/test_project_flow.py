from core_ai import db

def test_project_agent_assignment_and_access(signed,work):
    from test_workspace import account
    path='/api/v1/projects/'+work['project_id']+'/agents'
    assert signed.get(path).json()==[]
    body={'agent_id':work['agent_id'],'role':'Technical analyst'}
    assert signed.put(path+'/'+work['agent_id'],json=body).status_code==200
    rows=signed.get(path).json()
    assert len(rows)==1 and rows[0]['id']==work['agent_id'] and rows[0]['project_role']=='Technical analyst'
    assert signed.put(path+'/'+work['agent_id'],json={**body,'role':'Master agent'}).status_code==200
    assert signed.get(path).json()[0]['project_role']=='Master agent'
    editor,_=account(signed,'project-editor','EDITOR')
    try:
        assert editor.get(path).status_code==404
        signed.put('/api/v1/projects/'+work['project_id']+'/members',json={'username':'project-editor','role':'EDITOR'})
        assert editor.get(path).json()==[]
        assert editor.put(path+'/'+work['agent_id'],json=body).status_code==404
        assert editor.delete(path+'/'+work['agent_id']).status_code==404
    finally:editor.close()
    assert signed.delete(path+'/'+work['agent_id']).status_code==200
    assert signed.get(path).json()==[]
    assert signed.get('/api/v1/agents').json()[0]['id']==work['agent_id']

def test_project_task_and_mission_scope(signed,work):
    p=work['project_id']
    other=signed.post('/api/v1/projects',json={'name':'Other'}).json()['id']
    for project in [p,other]:
        assert signed.post('/api/v1/runs',json={**work,'project_id':project}).status_code==201
        payload={'title':'Check','objective':'Review','project_id':project,'steps':[{'id':'analysis','kind':'agent','agent_id':work['agent_id'],'model':work['model'],'prompt':'Review'}]}
        assert signed.post('/api/v1/missions',json=payload).status_code==201
    assert signed.get('/api/v1/task-manager?project_id='+p).json()['total']==1
    missions=signed.get('/api/v1/missions?project_id='+p).json()
    assert len(missions['templates'])==1 and missions['templates'][0]['project_id']==p

def test_project_research_instructions_are_snapshotted(signed,work):
    p=work['project_id']
    assert signed.put('/api/v1/projects/'+p+'/instructions',json={'instructions':'Use verified project evidence only.'}).status_code==200
    ident=signed.post('/api/v1/runs',json=work).json()['id']
    row=signed.get('/api/v1/runs/'+ident).json()
    assert row['project_instructions']=='Use verified project evidence only.'
    signed.put('/api/v1/projects/'+p+'/instructions',json={'instructions':'Changed later.'})
    assert signed.get('/api/v1/runs/'+ident).json()['project_instructions']=='Use verified project evidence only.'

def test_create_agent_inside_project_is_atomic(signed,work):
    response=signed.post('/api/v1/agents',json={'name':'Risk specialist','instructions':'Review risk','project_id':work['project_id'],'project_role':'Risk'})
    assert response.status_code==201,response.text
    rows=signed.get('/api/v1/projects/'+work['project_id']+'/agents').json()
    assert rows[0]['id']==response.json()['id'] and rows[0]['project_role']=='Risk'


def test_optional_project_capability(signed,work):
    p=work['project_id']; path='/api/v1/projects/'+p
    def state():return next(x for x in signed.get('/api/v1/projects').json() if x['id']==p)
    assert state()['category']=='General' and state()['trading_enabled'] is False
    assert signed.get(path+'/trading').status_code==409
    assert signed.get(path+'/trading/catalog/capabilities').status_code==409
    assert signed.put(path+'/trading/connection',json={'connection_id':str(__import__('uuid').uuid4())}).status_code==409
    assert signed.put(path,json={'name':'Research','category':'Web development','trading_enabled':True}).status_code==200
    assert state()['category']=='Web development' and state()['trading_enabled'] is True
    assert signed.get(path+'/trading').status_code==200
    assert signed.put(path,json={'name':'Updated'}).status_code==200
    assert state()['category']=='Web development' and state()['trading_enabled'] is True
    assert signed.put(path,json={'name':'Updated','trading_enabled':False}).status_code==200
    assert signed.get(path+'/trading').status_code==409
    other=signed.post('/api/v1/projects',json={'name':'Trading research','category':'Trading','trading_enabled':True}).json()['id']
    assert signed.get('/api/v1/projects/'+other+'/trading').status_code==200
    assert state()['trading_enabled'] is False


def test_project_agent_guidance_is_local_and_frozen(signed,work):
    p=work['project_id'];a=work['agent_id'];path='/api/v1/projects/'+p+'/agents/'+a
    assert signed.put(path,json={'role':'Reviewer','instructions':'Local review checklist'}).status_code==200
    assert signed.put(path,json={'role':'Lead reviewer'}).status_code==200
    assert signed.get('/api/v1/projects/'+p+'/agents').json()[0]['project_agent_instructions']=='Local review checklist'
    ident=signed.post('/api/v1/runs',json=work).json()['id']
    assert signed.get('/api/v1/runs/'+ident).json()['project_agent_context']=='Local review checklist'
    other=signed.post('/api/v1/projects',json={'name':'Other project'}).json()['id']
    another=signed.post('/api/v1/runs',json={**work,'project_id':other}).json()['id']
    assert signed.get('/api/v1/runs/'+another).json()['project_agent_context']==''
    assert signed.put(path,json={'role':'Lead reviewer','instructions':''}).status_code==200
    assert signed.get('/api/v1/projects/'+p+'/agents').json()[0]['project_agent_instructions']==''
    assert signed.get('/api/v1/runs/'+ident).json()['project_agent_context']=='Local review checklist'
