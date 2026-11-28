from core_ai import db,worker

def test_task_directory_over_100_and_filters(signed,work):
    # Seed completed historical runs through the existing queue interface.
    ids=[]
    for n in range(115):
        response=signed.post('/api/v1/runs',json={**work,'prompt':f'Review batch {n:03d}'})
        assert response.status_code==201,response.text
        ident=response.json()['id'];ids.append(ident)
        db.query("UPDATE runs SET status='SUCCEEDED',finished_at=now() WHERE id=%s",(ident,))
    page=signed.get('/api/v1/task-manager?limit=25').json()
    assert page['total']==115 and len(page['items'])==25
    next_page=signed.get('/api/v1/task-manager?limit=25&offset=100').json()
    assert len(next_page['items'])==15
    assert not set(x['id'] for x in page['items'])&set(x['id'] for x in next_page['items'])
    match=signed.get('/api/v1/task-manager?q=Review%20batch%20007').json()
    assert match['total']==1 and match['items'][0]['id']==ids[7]
    assert signed.get('/api/v1/task-manager?status=FAILED').json()['total']==0

def test_metadata_trash_restore_and_immutable_history(signed,work):
    ident=signed.post('/api/v1/runs',json=work).json()['id']
    path='/api/v1/task-manager/'+ident
    assert signed.delete(path).status_code==409
    changed=signed.patch(path,json={'title':'Research alpha','priority':3,'tags':['research'],'notes':'Review later','revision':1})
    assert changed.status_code==200,changed.text
    assert signed.patch(path,json={'title':'stale','revision':1}).status_code==409
    assert signed.get('/api/v1/task-manager?q=Research%20alpha').json()['total']==1
    assert signed.patch(path,json={'title':'Research beta','revision':2}).status_code==200
    detail=signed.get('/api/v1/runs/'+ident).json()
    assert detail['task_priority']==3 and detail['task_tags']==['research'] and detail['task_notes']=='Review later'
    assert signed.get('/api/v1/runs/'+ident).json()['prompt']==work['prompt']
    worker.claim();worker.finish(ident,'SUCCEEDED',output='Evidence')
    assert signed.delete(path).status_code==200
    assert signed.get('/api/v1/task-manager').json()['total']==0
    assert signed.get('/api/v1/task-manager?scope=trash').json()['total']==1
    assert signed.get('/api/v1/runs/'+ident).json()['output']=='Evidence'
    assert signed.post(path+'/restore').status_code==200
    assert signed.get('/api/v1/task-manager').json()['total']==1

def test_edit_queued_configuration_and_freeze_on_claim(signed,work):
    ident=signed.post('/api/v1/runs',json=work).json()['id']
    path='/api/v1/task-manager/'+ident+'/configuration'
    body={**work,'prompt':'Revised task','context_tokens':4096,'max_output_tokens':512,'revision':1}
    assert signed.put(path,json=body).status_code==200
    d=signed.get('/api/v1/runs/'+ident).json()
    assert d['prompt']=='Revised task' and d['context_tokens']==4096
    assert signed.put(path,json=body).status_code==409
    worker.claim()
    assert signed.put(path,json={**body,'revision':2}).status_code==409

def test_understand_anything_requires_git_in_image():
    from pathlib import Path
    import sys
    sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'lab'))
    import package_runtime
    build=package_runtime.RECIPES['understand-anything']['build']
    assert 'apt-get install' in build and 'git' in build
    assert build.index('git --version')<build.index('pnpm --filter @understand-anything/core test')

def test_queue_capacity_policy_and_archive(signed,work):
    policy=signed.get('/api/v1/execution-policy').json()
    policy.update(queue_capacity=25,workspace_queue_reserve=4)
    assert signed.put('/api/v1/execution-policy',json=policy).status_code==200
    ids=[]
    for _ in range(25):
        response=signed.post('/api/v1/runs',json=work)
        assert response.status_code==201,response.text
        ids.append(response.json()['id'])
    assert signed.post('/api/v1/runs',json=work).status_code==409
    ident=ids[0]
    assert signed.post('/api/v1/runs/'+ident+'/cancel').status_code==200
    path='/api/v1/task-manager/'+ident
    assert signed.post(path+'/archive').status_code==200
    assert signed.get('/api/v1/task-manager?scope=archive').json()['total']==1
    assert signed.get('/api/v1/task-manager').json()['total']==24
    assert signed.post(path+'/restore').status_code==200
    assert signed.get('/api/v1/task-manager').json()['total']==25

def test_new_attempt_preserves_original(signed,work):
    original=signed.post('/api/v1/runs',json=work).json()['id']
    worker.claim();worker.finish(original,'SUCCEEDED',output='Original evidence')
    response=signed.post('/api/v1/runs',json={**work,'prompt':'Revised work','retry_of':original,'metadata':{'title':'Second attempt','priority':2,'tags':['review'],'notes':'Follow-up'}})
    assert response.status_code==201,response.text
    new_id=response.json()['id']
    d=signed.get('/api/v1/runs/'+new_id).json()
    assert d['retry_of']==original and d['task_title']=='Second attempt'
    assert signed.get('/api/v1/task-manager?tag=review&priority=2').json()['total']==1
    assert signed.get('/api/v1/runs/'+original).json()['output']=='Original evidence'
    assert signed.post('/api/v1/runs',json={**work,'retry_of':new_id}).status_code==409

def test_task_directory_and_edits_respect_project_access(signed,work):
    from test_workspace import account
    editor,_=account(signed,'task-editor','EDITOR')
    viewer,_=account(signed,'task-viewer','VIEWER')
    try:
        ident=signed.post('/api/v1/runs',json=work).json()['id']
        path='/api/v1/task-manager/'+ident
        assert editor.get('/api/v1/task-manager').json()['total']==0
        assert editor.patch(path,json={'title':'No access','revision':1}).status_code==404
        for name,role in [('task-editor','EDITOR'),('task-viewer','VIEWER')]:
            assert signed.put('/api/v1/projects/'+work['project_id']+'/members',json={'username':name,'role':role}).status_code==200
        assert editor.get('/api/v1/task-manager').json()['total']==1
        assert editor.put(path+'/configuration',json={**work,'revision':1}).status_code==403
        assert not editor.get('/api/v1/runs/'+ident).json()['can_edit_configuration']
        assert viewer.patch(path,json={'title':'Denied','revision':1}).status_code==403
        assert editor.patch(path,json={'title':'Shared metadata','revision':1}).status_code==200
    finally:
        editor.close();viewer.close()
