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
    body={**work,'prompt':'Revised task','context_tokens':4096,'max_output_tokens':512}
    assert signed.put(path,json=body).status_code==200
    d=signed.get('/api/v1/runs/'+ident).json()
    assert d['prompt']=='Revised task' and d['context_tokens']==4096
    worker.claim()
    assert signed.put(path,json=body).status_code==409

def test_understand_anything_requires_git_in_image():
    from pathlib import Path
    import sys
    sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'lab'))
    import package_runtime
    build=package_runtime.RECIPES['understand-anything']['build']
    assert 'apt-get install' in build and 'git' in build
    assert build.index('git --version')<build.index('pnpm --filter @understand-anything/core test')
