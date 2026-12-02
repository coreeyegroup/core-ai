"""Real PostgreSQL checks for file ingestion, revisions and access boundaries."""
import io
import json
import threading
import uuid
import httpx
from fastapi.testclient import TestClient
from core_ai import db,files,worker,models,agent_runtime
from core_ai.api import app

def account(signed,name='editor',role='EDITOR'):
    r=signed.post('/api/v1/access/users',json={'username':name,'password':'disposable-account-password','role':role})
    assert r.status_code==201,r.text
    c=TestClient(app,raise_server_exceptions=False)
    login=c.post('/api/v1/session',headers={'Origin':'http://testserver'},json={'username':name,'password':'disposable-account-password'})
    assert login.status_code==200,login.text
    c.headers.update({'Origin':'http://testserver','x-core-ai-csrf':login.json()['csrf']})
    return c,r.json()['id']

def test_files_are_processed_then_attached_and_versioned(signed,work):
    r=signed.post('/api/v1/files',data={'project_id':work['project_id']},files={'file':('memo.md',b'# Evidence\nliquidity improved','text/markdown')})
    assert r.status_code==201,r.text
    ident=r.json()['id']
    assert signed.get('/api/v1/files/'+ident).json()['status']=='QUEUED'
    files.process(files.claim())
    detail=signed.get('/api/v1/files/'+ident).json()
    assert detail['status']=='READY' and 'liquidity improved' in detail['text_content']
    assert 'raw' not in detail and detail['document_id']
    document=detail['document_id']
    assert len(signed.get('/api/v1/documents/'+document).json()['versions'])==1
    edit={'title':'Revised','content':'revised evidence','enabled':False,'expected_version':1}
    assert signed.put('/api/v1/documents/'+document,json=edit).json()['version']==2
    assert signed.put('/api/v1/documents/'+document,json=edit).status_code==409
    assert 'liquidity improved' in signed.get('/api/v1/documents/'+document+'?version=1').json()['content']
    chat=signed.post('/api/v1/chat/conversations',json={'model':work['model']}).json()['id']
    response=signed.post('/api/v1/chat/conversations/'+chat+'/messages',json={'content':'summarize','model':work['model'],'request_id':str(uuid.uuid4()),'file_ids':[ident]})
    assert response.status_code==201,response.text
    assert signed.get('/api/v1/chat/conversations/'+chat).json()['messages'][0]['attachments'][0]['file_id']==ident
    assert signed.get('/api/v1/files/'+ident+'/download').content==b'# Evidence\nliquidity improved'

def test_membership_and_global_readonly_are_enforced(signed,work):
    editor,editor_id=account(signed)
    viewer,viewer_id=account(signed,'viewer','VIEWER')
    try:
        assert editor.get('/api/v1/projects').json()==[]
        assert editor.get('/api/v1/documents?project_id='+work['project_id']).status_code==404
        assert signed.put('/api/v1/projects/'+work['project_id']+'/members',json={'username':'editor','role':'VIEWER'}).status_code==200
        assert editor.get('/api/v1/projects').json()[0]['member_role']=='VIEWER'
        assert editor.post('/api/v1/documents',json={'project_id':work['project_id'],'title':'bad','content':'no'}).status_code==403
        assert editor.put('/api/v1/models/config',json={'endpoint':'http://127.0.0.1:11434','model':'test:latest'}).status_code==403
        assert viewer.post('/api/v1/projects',json={'name':'forbidden'}).status_code==403
        assert viewer.post('/api/v1/files',files={'file':('a.txt',b'not permitted')}).status_code==403
        assert editor.get('/api/v1/access/users').status_code==403
        assert signed.put('/api/v1/projects/'+work['project_id']+'/members',json={'username':'editor','role':'EDITOR'}).status_code==200
        assert editor.post('/api/v1/documents',json={'project_id':work['project_id'],'title':'allowed','content':'yes'}).status_code==201
        assert signed.delete('/api/v1/projects/'+work['project_id']+'/members/'+editor_id).status_code==200
        assert editor.get('/api/v1/documents?project_id='+work['project_id']).status_code==404
    finally:editor.close();viewer.close()

def test_artifact_versions_sharing_and_conflicts(signed,work):
    editor,_=account(signed)
    try:
        body={'title':'Analysis','kind':'markdown','content':'original','project_id':work['project_id']}
        r=signed.post('/api/v1/library/artifacts',json=body)
        assert r.status_code==201,r.text
        ident=r.json()['id'];path='/api/v1/library/artifacts/'+ident
        assert editor.get(path).status_code==404
        signed.put('/api/v1/projects/'+work['project_id']+'/members',json={'username':'editor','role':'EDITOR'})
        assert editor.get(path).status_code==404 # private remains private
        update={**body,'visibility':'PROJECT','expected_version':1,'content':'shared revision'}
        assert signed.put(path,json=update).json()['version']==2
        assert signed.put(path,json=update).status_code==409
        assert editor.get(path).json()['can_edit']
        assert editor.put(path,json={**update,'expected_version':2,'content':'editor revision'}).json()['version']==3
        assert editor.put(path,json={**update,'expected_version':3,'visibility':'PRIVATE'}).status_code==403
        detail=signed.get(path).json()
        assert len(detail['versions'])==3 and detail['content']=='editor revision'
        assert signed.get(path+'?version=1').json()['content']=='original'
        assert signed.post('/api/v1/library/artifacts',json={'title':'Invalid','kind':'json','content':'invalid'}).status_code==422
    finally:editor.close()

def test_agent_selects_and_executes_only_authorized_tools(signed,work,monkeypatch):
    signed.put('/api/v1/agents/'+work['agent_id'],json={'name':'Tool agent','instructions':'Inspect then answer.','runtime_mode':'tools','tools':['project.inspect','artifact.create']})
    ident=signed.post('/api/v1/runs',json=work).json()['id'];run=worker.claim()
    real_client=httpx.Client;seen=[]
    def handler(request):
        body=json.loads(request.content);seen.append(body)
        if len(seen)==1:return httpx.Response(200,json={'message':{'role':'assistant','content':'','tool_calls':[{'function':{'name':'project_inspect','arguments':{}}}]}})
        assert body['messages'][-1]['role']=='tool'
        return httpx.Response(200,json={'message':{'role':'assistant','content':'Project inspected.'},'done':True,'eval_count':5,'eval_duration':1000000000})
    monkeypatch.setattr(models,'inspect_model',lambda _: {'capabilities':['tools']})
    monkeypatch.setattr(agent_runtime.httpx,'Client',lambda **kwargs:real_client(transport=httpx.MockTransport(handler)))
    worker.execute(run)
    detail=signed.get('/api/v1/runs/'+ident).json()
    assert detail['status']=='SUCCEEDED' and detail['output']=='Project inspected.'
    assert any(s['tool']=='project.inspect' for s in detail['steps'])
    assert detail['metrics']['eval_count']==5
    try:agent_runtime.dispatch(run,'knowledge.search',{'query':'test'},4)
    except ValueError:pass
    else:raise AssertionError('Unselected tool was executed')

def test_model_without_tool_capability_is_rejected(signed,work,monkeypatch):
    signed.put('/api/v1/agents/'+work['agent_id'],json={'name':'Tools','instructions':'Inspect','runtime_mode':'tools','tools':['project.inspect']})
    signed.post('/api/v1/runs',json=work);run=worker.claim()
    monkeypatch.setattr(models,'inspect_model',lambda _: {'capabilities':['completion']})
    import pytest
    with pytest.raises(ValueError,match='tool support'):agent_runtime.execute(run,threading.Event())


def test_project_workspace_filters_chat_movement_and_archive(signed, work):
    project = work['project_id']
    other = signed.post('/api/v1/projects', json={'name': 'Other project'}).json()['id']
    settings = {'name': 'Workspace', 'instructions': 'Use project context.', 'default_mode': 'research',
                'default_model': work['model']}
    assert signed.put(f'/api/v1/projects/{project}', json=settings).status_code == 200
    detail = next(item for item in signed.get('/api/v1/projects').json() if item['id'] == project)
    assert detail['default_model'] == work['model'] and detail['default_mode'] == 'research'

    chat = signed.post('/api/v1/chat/conversations', json={'title': 'Existing chat', 'model': work['model']}).json()['id']
    path = f'/api/v1/chat/conversations/{chat}/project'
    assert signed.put(path, json={'project_id': project}).status_code == 200
    assert [item['id'] for item in signed.get('/api/v1/chat/conversations', params={'project_id': project}).json()] == [chat]
    assert signed.get('/api/v1/chat/conversations', params={'project_id': other}).json() == []

    source = signed.post('/api/v1/documents', json={
        'project_id':project,'title':'Matching reference','content':'matching reference',
    }).json()['id']
    submitted = signed.post(f'/api/v1/chat/conversations/{chat}/messages', json={
        'content':'matching reference','project_id':project,'model':work['model'],'request_id':str(uuid.uuid4()),
    }).json()
    db.event('chat.sources', detail={'generation_id':submitted['id'],'sources':[source]})
    reply = signed.get(f'/api/v1/chat/conversations/{chat}').json()['messages'][-1]
    assert reply['sources'] == [{'id':source,'title':'Matching reference'}]
    assert signed.put(path,json={'project_id':other}).status_code == 409
    assert signed.post(f'/api/v1/chat/conversations/{chat}/stop').status_code == 200

    assert signed.put(f'/api/v1/projects/{project}/instructions', json={
        'instructions':'New instructions','default_mode':'coding',
    }).status_code == 200
    assert signed.put(f'/api/v1/projects/{project}', json={'name':'Renamed'}).status_code == 200
    detail = next(item for item in signed.get('/api/v1/projects').json() if item['id'] == project)
    assert detail['instructions'] == 'New instructions' and detail['default_mode'] == 'coding'

    for ident in (project, other):
        assert signed.post('/api/v1/library/artifacts', json={
            'title': ident, 'kind': 'markdown', 'content': 'Output', 'project_id': ident,
        }).status_code == 201
    artifacts = signed.get('/api/v1/library/artifacts', params={'project_id': project}).json()
    assert [item['project_id'] for item in artifacts] == [project]
    assert signed.get('/api/v1/files', params={'project_id': project}).json() == []

    assert signed.put(f'/api/v1/projects/{project}/archive', json={'archived': True}).status_code == 200
    assert signed.post('/api/v1/chat/conversations', json={'project_id': project, 'model': work['model']}).status_code == 409
    assert signed.put(path, json={'project_id': None}).status_code == 200
    assert signed.put(path, json={'project_id': project}).status_code == 409
    assert signed.put(f'/api/v1/projects/{project}/archive', json={'archived': False}).status_code == 200
    assert signed.put(path, json={'project_id': project}).status_code == 200


def test_document_creation_rolls_back_when_audit_insert_fails(signed, work, monkeypatch):
    from core_ai import db

    event = db.event

    def fail_created(action, *args, **kwargs):
        if action == 'document.created':
            raise RuntimeError('simulated audit error')
        return event(action, *args, **kwargs)

    monkeypatch.setattr(db, 'event', fail_created)
    response = signed.post('/api/v1/documents', json={
        'project_id': work['project_id'], 'title': 'Atomic source', 'content': 'Rollback probe',
    })
    assert response.status_code == 500
    assert not db.query("SELECT id FROM documents WHERE title='Atomic source'")
    assert not db.query("SELECT document_id FROM document_versions WHERE title='Atomic source'")


def test_project_trash_requires_confirmation_and_restores_contents(signed, work):
    project = work['project_id']
    path = f'/api/v1/projects/{project}'
    editor, _ = account(signed, 'trash-editor')
    assert signed.put(path+'/members', json={'username':'trash-editor','role':'EDITOR'}).status_code == 200
    chat = signed.post('/api/v1/chat/conversations', json={
        'project_id':project,'model':work['model'],'title':'Project discussion',
    }).json()['id']
    source = signed.post('/api/v1/documents', json={
        'project_id':project,'title':'Notes','content':'Keep after restore',
    }).json()['id']
    artifact = signed.post('/api/v1/library/artifacts', json={
        'project_id':project,'title':'Report','kind':'markdown','content':'Keep',
    }).json()['id']
    assert signed.request('DELETE', path, json={'name':'Wrong name'}).status_code == 422
    assert editor.request('DELETE', path, json={'name':'Research'}).status_code == 403
    assert signed.put(path+'/archive', json={'archived':True}).status_code == 200
    assert signed.request('DELETE', path, json={'name':'Research'}).status_code == 200
    assert not signed.get('/api/v1/projects').json()
    assert [item['id'] for item in signed.get('/api/v1/projects?deleted=true').json()] == [project]
    assert not editor.get('/api/v1/projects?deleted=true').json()
    assert not signed.get('/api/v1/chat/conversations').json()
    assert not signed.get('/api/v1/documents').json()
    assert not signed.get('/api/v1/library/artifacts').json()
    assert signed.get('/api/v1/chat/conversations/'+chat).status_code == 404
    assert signed.get('/api/v1/documents/'+source).status_code == 404
    assert signed.get('/api/v1/library/artifacts/'+artifact).status_code == 404
    assert editor.post(path+'/restore').status_code == 403
    assert signed.post(path+'/restore').status_code == 200
    assert signed.get('/api/v1/projects').json()[0]['archived_at']
    assert signed.get('/api/v1/chat/conversations/'+chat).status_code == 200
    assert signed.get('/api/v1/documents/'+source).status_code == 200
    assert signed.get('/api/v1/library/artifacts/'+artifact).status_code == 200


def test_workbench_library_cursor_paginates_and_preserves_scope(signed, work):
    for title in ('First receipt','Second receipt','Other result'):
        assert signed.post('/api/v1/library/artifacts',json={'title':title,'project_id':work['project_id']}).status_code==201
        assert signed.post('/api/v1/files',data={'project_id':work['project_id']},
                           files={'file':(title+'.txt',b'fixture','text/plain')}).status_code==201
    for path in ('/api/v1/library/artifacts','/api/v1/files'):
        params={'project_id':work['project_id'],'q':'receipt','limit':1}
        first=signed.get(path,params=params)
        assert first.status_code==200 and len(first.json())==1
        second=signed.get(path,params={**params,'before':first.json()[0]['id']})
        assert second.status_code==200 and len(second.json())==1
        assert second.json()[0]['id']!=first.json()[0]['id']
        assert signed.get(path,params={**params,'before':second.json()[0]['id']}).json()==[]


def test_shared_agent_can_start_project_chat_without_exposing_instructions(signed, work):
    editor,_=account(signed)
    project,profile=work['project_id'],work['agent_id']
    try:
        assert signed.put(f'/api/v1/projects/{project}/members',json={'username':'editor','role':'EDITOR'}).status_code==200
        grant=f'/api/v1/projects/{project}/agents/{profile}'
        assert signed.put(grant,json={'version':1}).status_code==200
        visible=editor.get('/api/v1/agents',params={'project_id':project}).json()
        assert visible[0]['id']==profile and visible[0]['editable'] is False
        assert 'instructions' not in visible[0] and 'program_scope' not in visible[0]
        conversation=editor.post('/api/v1/chat/conversations',json={'project_id':project,'agent_id':profile,'model':work['model']})
        assert conversation.status_code==201,conversation.text
        assert editor.post('/api/v1/skills/chat/preview',json={'project_id':project,'agent_id':profile}).status_code==200
        assert signed.delete(grant).status_code==200
        assert editor.post('/api/v1/skills/chat/preview',json={'project_id':project,'agent_id':profile}).status_code==404
    finally:
        editor.close()
