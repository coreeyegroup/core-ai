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


def test_mission_reads_structured_agent_output_and_deduplicates_start(signed, work):
    from core_ai import missions, program_jobs

    plan = {"title": "Sizing", "objective": "Pass a validated number", "project_id": work["project_id"],
            "steps": [{"id": "estimate", "kind": "agent", "agent_id": work["agent_id"],
                       "model": work["model"], "prompt": "Return the available amount",
                       "output_contract": {"version": 1, "fields": {"amount": "number"}}},
                      {"id": "size", "kind": "program", "recipe": "position-sizing",
                       "depends_on": ["estimate"], "values": [
                           {"$step": "estimate", "path": ["amount"], "type": "number", "version": 1},
                           .01, 100, 95, 0, 0]}]}
    saved = signed.post("/api/v1/missions", json=plan)
    assert saved.status_code == 201, saved.text
    start = "/api/v1/missions/" + saved.json()["id"] + "/start"
    payload = {"version": 1, "request_id": str(uuid.uuid4())}
    with patch.object(program_gateway, "get_catalog", return_value=catalog()):
        launched = signed.post(start, json=payload)
    assert launched.status_code == 201, launched.text
    ident = launched.json()["id"]
    with patch.object(program_gateway, "get_catalog", side_effect=AssertionError("replay must not fetch catalog")):
        assert signed.post(start, json=payload).json()["id"] == ident
        assert signed.post(start, json={**payload, "version": 2}).status_code == 409
    missions.advance()
    child = worker.claim()
    assert "JSON object" in child["prompt"]
    worker.finish(child["id"], "SUCCEEDED", output='{"amount": 10000}')
    missions.advance()
    missions.advance()
    job = program_jobs.claim()
    assert job["input_data"]["values"][0] == 10000
    history = signed.get("/api/v1/missions/runs/" + ident).json()["history"]
    assert history[0]["output_contract_version"] == 1


def test_mission_output_contract_rejects_wrong_type_and_keeps_child_output(signed, work):
    from core_ai import missions

    plan = {"title":"Check", "objective":"Check type", "project_id":work["project_id"],
            "steps":[{"id":"a","kind":"agent","agent_id":work["agent_id"],"model":work["model"],
                      "prompt":"Return the verdict", "output_contract":{"version":1,"fields":{"ok":"boolean"}}}]}
    template = signed.post("/api/v1/missions", json=plan).json()["id"]
    ident = signed.post("/api/v1/missions/"+template+"/start", json={"version":1}).json()["id"]
    missions.advance()
    child = worker.claim()
    worker.finish(child["id"], "SUCCEEDED", output='{"ok": 1}')
    missions.advance()
    result = signed.get("/api/v1/missions/runs/"+ident).json()
    assert result["status"] == "FAILED"
    assert "output contract" in result["error"]
    assert signed.get("/api/v1/runs/"+str(child["id"])).json()["output"] == '{"ok": 1}'


def test_factory_test_before_enable(signed, work):
    source = signed.post("/api/v1/runs", json=work).json()["id"]
    draft = {"name":"Generated reviewer","instructions":"Respond to the sample only"}
    db.query("UPDATE runs SET status='SUCCEEDED',output=%s WHERE id=%s",(json.dumps(draft),source))
    record = signed.post("/api/v1/agent-factory/drafts", json={"run_id":source}).json()
    path = "/api/v1/agent-factory/drafts/" + record["id"]
    review = {"digest":record["digest"]}
    agent = signed.post(path+"/publish",json=review).json()["id"]
    assert signed.post(path+"/enable",json=review).status_code == 409
    assert signed.post("/api/v1/runs",json={**work,"agent_id":agent}).status_code == 422
    body = {**review,"model":work["model"],"prompt":"Review this inert fixture",
            "request_id":str(uuid.uuid4())}
    submission = signed.post(path+"/test",json=body)
    assert submission.status_code == 201, submission.text
    run = submission.json()["id"]
    assert signed.post(path+"/test",json=body).json()["id"] == run
    child = worker.claim()
    assert not child["tools"] and not child["program_scope"]
    assert child["runtime_mode"] == "analysis"
    worker.finish(child["id"],"SUCCEEDED",output="Completed sample")
    assert signed.post(path+"/qualify",json={"run_id":run,"notes":"Reviewed sample"}).status_code == 200
    assert signed.post(path+"/enable",json=review).status_code == 200
    assert db.query("SELECT enabled FROM agents WHERE id=%s",(agent,),one=True)["enabled"]
