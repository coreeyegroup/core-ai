import json
import uuid
from unittest.mock import patch
import pytest
from core_ai import db, worker, program_gateway

def example():
    return {"recipe":"position-sizing","values":[10000,.01,100,95,0,0],
            "extension":None,"file_data":None}

def catalog():
    return {"schema":1,"programs":[{"id":"position-sizing","state":"qualified-receipt",
            "commit":"a"*40,"image":"sha256:"+"b"*64,"fields":["account"],"example":[10000],
            "extensions":[],"mode":"offline"}],"repositories":[]}

def result():
    return {"id":"fixture-execution","recipe":"position-sizing","state":"succeeded",
            "commit":"a"*40,"image":"sha256:"+"b"*64,"provenance":"offline-program",
            "result":{"units":20},"file":None}

def test_program_job_persists_and_retries(signed):
    from core_ai import program_jobs
    with patch.object(program_gateway,"get_catalog",return_value=catalog()),patch.object(program_gateway,"invoke",return_value=result()):
        payload={**example(),"request_id":str(uuid.uuid4())}
        first=signed.post("/api/v1/programs/jobs",json=payload)
        assert first.status_code==201,first.text
        ident=first.json()["id"]
        assert signed.post("/api/v1/programs/jobs",json=payload).json()["id"]==ident
        assert signed.post("/api/v1/programs/jobs",json={**payload,"values":[1]}).status_code==409
        row=program_jobs.claim()
        assert str(row["id"])==ident
        program_jobs.process(row)
        detail=signed.get("/api/v1/programs/jobs/"+ident).json()
        assert detail["status"]=="SUCCEEDED" and detail["result"]["result"]["units"]==20
        assert "input_data" not in detail
        assert signed.post("/api/v1/programs/jobs/"+ident+"/retry",json={}).status_code==409

def test_program_cancel_and_expired_lease(signed):
    from core_ai import program_jobs
    with patch.object(program_gateway,"get_catalog",return_value=catalog()):
        ident=signed.post("/api/v1/programs/jobs",json={**example(),"request_id":str(uuid.uuid4())}).json()["id"]
        assert signed.post("/api/v1/programs/jobs/"+ident+"/cancel",json={}).json()["status"]=="CANCELLED"
        assert program_jobs.claim() is None
        ident=signed.post("/api/v1/programs/jobs",json={**example(),"request_id":str(uuid.uuid4())}).json()["id"]
        row=program_jobs.claim()
        db.query("UPDATE program_jobs SET lease_until=now()-interval '1 minute' WHERE id=%s",(row["id"],))
        assert program_jobs.claim() is None
        assert signed.get("/api/v1/programs/jobs/"+ident).json()["status"]=="FAILED"
        retry=signed.post("/api/v1/programs/jobs/"+ident+"/retry",json={})
        assert retry.status_code==201,retry.text
        assert retry.json()["id"]!=ident

def test_agent_scope_revalidation(signed,work):
    from core_ai import capability_policy
    agent=work["agent_id"]
    payload={"name":"Scoped agent","instructions":"Use sizing only.","runtime_mode":"tools",
             "tools":["program.list","program.run"],"program_scope":["position-sizing"]}
    assert signed.put("/api/v1/agents/"+agent,json=payload).status_code==200
    ident=signed.post("/api/v1/runs",json=work).json()["id"]
    run=worker.claim()
    user=capability_policy.current_actor(run)
    assert capability_policy.program_allowed(run,user,"position-sizing")
    assert not capability_policy.program_allowed(run,user,"black-scholes")
    assert signed.put("/api/v1/agents/"+agent,json={**payload,"program_scope":[]}).status_code==200
    assert not capability_policy.program_allowed(run,user,"position-sizing")
    assert signed.get("/api/v1/runs/"+ident).json()["program_scope"]==["position-sizing"]

def test_mission_checkpoint_and_resume(signed,work):
    from core_ai import missions,program_jobs
    with patch.object(program_gateway,"get_catalog",return_value=catalog()),patch.object(program_gateway,"invoke",return_value=result()):
        plan={"title":"Review","objective":"Calculate and review","project_id":work["project_id"],
              "steps":[{"id":"size","kind":"program","recipe":"position-sizing","values":[10000,.01,100,95,0,0]},
                       {"id":"review","kind":"agent","agent_id":work["agent_id"],"model":work["model"],"prompt":"Review sizing","depends_on":["size"]}]}
        saved=signed.post("/api/v1/missions",json=plan)
        assert saved.status_code==201,saved.text
        launched=signed.post("/api/v1/missions/"+saved.json()["id"]+"/start",json={"version":1})
        assert launched.status_code==201,launched.text
        ident=launched.json()["id"]
        missions.advance()
        child=program_jobs.claim()
        program_jobs.process(child)
        missions.advance()
        missions.advance()
        run=worker.claim()
        assert "units" in run["prompt"]
        worker.finish(run["id"],"SUCCEEDED",output="Reviewed")
        missions.advance()
        detail=signed.get("/api/v1/missions/runs/"+ident).json()
        assert detail["status"]=="SUCCEEDED" and len(detail["history"])==2

def test_mission_rejects_forward_dependency(signed,work):
    payload={"title":"Invalid","objective":"Test","project_id":work["project_id"],
             "steps":[{"id":"a","kind":"program","recipe":"position-sizing","values":[],"depends_on":["b"]},
                      {"id":"b","kind":"program","recipe":"position-sizing","values":[]}]}
    assert signed.post("/api/v1/missions",json=payload).status_code==422

def test_factory_publish_disabled_and_scoped(signed,work):
    from core_ai import agent_factory
    run=signed.post("/api/v1/runs",json=work).json()["id"]
    draft={"name":"Generated agent","instructions":"Use sizing only","runtime_mode":"tools",
           "tools":["program.run"],"program_scope":["position-sizing"]}
    db.query("UPDATE runs SET status='SUCCEEDED',output=%s WHERE id=%s",(json.dumps(draft),run))
    r=signed.post("/api/v1/agent-factory/drafts",json={"run_id":run})
    assert r.status_code==201,r.text
    row=r.json()
    assert signed.post("/api/v1/agent-factory/drafts/"+row["id"]+"/publish",json={"digest":"a"*64}).status_code==409
    p=signed.post("/api/v1/agent-factory/drafts/"+row["id"]+"/publish",json={"digest":row["digest"]})
    assert p.status_code==201,p.text
    agent=db.query("SELECT enabled,program_scope FROM agents WHERE id=%s",(p.json()["id"],),one=True)
    assert not agent["enabled"] and agent["program_scope"]==["position-sizing"]
    with pytest.raises(ValueError):agent_factory.draft_for(json.dumps({**draft,"program_scope":["*"]}))

def test_automation_program_key_scope(signed):
    c=signed.post("/api/v1/connections",json={"name":"Program client","model":"test:latest","can_cancel":True})
    assert c.status_code==201,c.text
    key={"Authorization":"Bearer "+c.json()["token"]}
    cat=catalog();cat["programs"][0]["output_file"]=False
    with patch.object(program_gateway,"get_catalog",return_value=cat),patch.object(program_gateway,"invoke",return_value=result()):
        submit={"recipe":"position-sizing","values":[10000,.01,100,95,0,0],"request_id":str(uuid.uuid4())}
        assert signed.post("/api/v1/automation/programs/jobs",headers=key,json=submit).status_code==403
        scope=signed.put("/api/v1/connections/"+c.json()["id"]+"/program-scope",json={"recipes":["position-sizing"]})
        assert scope.status_code==200,scope.text
        job=signed.post("/api/v1/automation/programs/jobs",headers=key,json=submit)
        assert job.status_code==202,job.text
        from core_ai import program_jobs
        row=program_jobs.claim()
        assert str(row["id"])==job.json()["id"]
        program_jobs.process(row)
        r=signed.get("/api/v1/automation/programs/jobs/"+job.json()["id"],headers=key)
        assert r.status_code==200 and r.json()["status"]=="SUCCEEDED"

def test_cancel_claimed_job_before_gateway_start(signed):
    from core_ai import program_jobs
    with patch.object(program_gateway,"get_catalog",return_value=catalog()),patch.object(program_gateway,"invoke",return_value=result()) as invoke:
        response=signed.post("/api/v1/programs/jobs",json={**example(),"request_id":str(uuid.uuid4())})
        assert response.status_code==201,response.text
        ident=response.json()["id"]
        row=program_jobs.claim()
        assert signed.post("/api/v1/programs/jobs/"+ident+"/cancel",json={}).json()["status"]=="CANCEL_REQUESTED"
        program_jobs.process(row)
        invoke.assert_not_called()
        assert signed.get("/api/v1/programs/jobs/"+ident).json()["status"]=="CANCELLED"

def test_generation_model_admission():
    from core_ai import execution_policy
    with pytest.raises(ValueError,match="embedding-only"):
        execution_policy.admit_model("nomic-embed-text",execution_policy.Policy())

def parallel_plan(signed,work):
    from core_ai import execution_policy
    policy=execution_policy.Policy().model_dump()
    policy.update(max_parallel_inference=2)
    assert signed.put('/api/v1/execution-policy',json=policy).status_code==200
    base={"kind":"agent","agent_id":work["agent_id"],"model":work["model"],"prompt":"Review supplied evidence."}
    plan={"title":"Parallel review","objective":"Compare independent reviews","project_id":work["project_id"],
          "steps":[{"id":"a",**base},{"id":"b",**base},{"id":"join",**base,"depends_on":["a","b"]}]}
    saved=signed.post('/api/v1/missions',json=plan)
    assert saved.status_code==201,saved.text
    started=signed.post('/api/v1/missions/'+saved.json()['id']+'/start',json={"version":1,"parallelism":2})
    assert started.status_code==201,started.text
    return '/api/v1/missions/runs/'+started.json()['id']

def test_parallel_mission_dependency_join(signed,work):
    from core_ai import missions
    path=parallel_plan(signed,work)
    missions.advance()
    d=signed.get(path).json()
    assert {x["step"] for x in d["active_children"]}=={"a","b"}
    a,b=worker.claim(),worker.claim()
    assert a and b and a["id"]!=b["id"]
    worker.finish(a["id"],"SUCCEEDED",output="First evidence")
    missions.advance()
    assert worker.claim() is None
    worker.finish(b["id"],"SUCCEEDED",output="Second evidence")
    missions.advance()
    joined=worker.claim()
    assert joined and "First evidence" in joined["prompt"] and "Second evidence" in joined["prompt"]
    worker.finish(joined["id"],"SUCCEEDED",output="Joined")
    missions.advance()
    d=signed.get(path).json()
    assert d["status"]=="SUCCEEDED" and d["cursor"]==3 and not d["active_children"]

def test_parallel_mission_pause_and_cancel(signed,work):
    from core_ai import missions
    path=parallel_plan(signed,work)
    missions.advance()
    assert signed.post(path+'/control',json={"action":"pause"}).json()["status"]=="PAUSE_REQUESTED"
    a,b=worker.claim(),worker.claim()
    worker.finish(a["id"],"SUCCEEDED",output="A")
    worker.finish(b["id"],"SUCCEEDED",output="B")
    missions.advance()
    d=signed.get(path).json()
    assert d["status"]=="PAUSED" and d["cursor"]==2
    assert worker.claim() is None
    assert signed.post(path+'/control',json={"action":"resume"}).json()["status"]=="QUEUED"
    missions.advance()
    assert signed.post(path+'/control',json={"action":"cancel"}).json()["status"]=="CANCEL_REQUESTED"
    missions.advance()
    assert signed.get(path).json()["status"]=="CANCELLED"
    assert worker.claim() is None

def test_parallel_mission_failure_drains_siblings_before_retry(signed,work):
    from core_ai import missions
    path=parallel_plan(signed,work)
    missions.advance()
    a,b=worker.claim(),worker.claim()
    worker.finish(a["id"],"FAILED",error="fixture failure")
    missions.advance()
    assert signed.get(path).json()["status"]=="RUNNING"
    assert db.query("SELECT status FROM runs WHERE id=%s",(b["id"],),one=True)["status"]=="CANCEL_REQUESTED"
    worker.finish(b["id"],"SUCCEEDED",output="late")
    missions.advance()
    d=signed.get(path).json()
    assert d["status"]=="FAILED" and not d["active_children"]
    assert signed.post(path+'/control',json={"action":"retry"}).json()["status"]=="QUEUED"
    missions.advance()
    assert len(signed.get(path).json()["active_children"])==2
