import time
import uuid
from core_ai import db,skills,missions,worker
from test_skills import bundle

def test_team_create_assign_launch_and_snapshot(signed,work,monkeypatch):
    entries,_=skills.discover(bundle(),time.monotonic()+5)
    sha="a"*40
    monkeypatch.setattr(skills,"fetch_collection",lambda *args:(sha,entries[:2],[],[],[]))
    ident=signed.post("/api/v1/skills/import",json={"repository":"example/skills"}).json()["id"]
    assert signed.put("/api/v1/skills/collections/"+ident+"/activate",json={"commit":sha}).status_code==200
    choice={"collection_id":ident,"commit":sha,"path":entries[0]["path"]}
    body={"request_id":str(uuid.uuid4()),"title":"Team test","objective":"Review facts","project_id":work["project_id"],
          "agents":[{"id":"research","name":"New researcher","instructions":"Use facts.","model":work["model"],"prompt":"Review case 000","collections":[{"id":ident,"commit":sha}],"skill_selection":{"mode":"manual","selected":[choice]}},
                    {"id":"review","name":"New reviewer","instructions":"Review evidence.","model":work["model"],"prompt":"Check research","depends_on":["research"],"skill_selection":{"mode":"off"}}]}
    r=signed.post("/api/v1/agent-teams",json=body)
    assert r.status_code==201,r.text
    result=r.json()
    assert signed.post("/api/v1/agent-teams",json=body).json()==result
    assert db.query("SELECT count(*) AS n FROM runs",one=True)["n"]==0
    assert signed.get("/api/v1/skills/agents/"+result["agents"][0]["id"]).status_code==200
    run=signed.post("/api/v1/missions/"+result["mission_id"]+"/start",json={"version":1})
    assert run.status_code==201,run.text
    missions.advance()
    child=worker.claim()
    assert child["skill_versions"][0]["commit"]==sha
    assert child["skill_versions"][0]["path"]==choice["path"]
    worker.finish(child["id"],"SUCCEEDED",output="Reviewed facts")
    missions.advance();missions.advance()
    review=worker.claim()
    assert review["skill_versions"]==[]
    assert "Reviewed facts" in review["prompt"]
    worker.finish(review["id"],"SUCCEEDED",output="Accepted")
    missions.advance()
    assert signed.get("/api/v1/missions/runs/"+run.json()["id"]).json()["status"]=="SUCCEEDED"

def test_team_invalid_collection_rolls_back(signed,work):
    before=db.query("SELECT count(*) AS n FROM agents",one=True)["n"]
    body={"request_id":str(uuid.uuid4()),"title":"Bad","objective":"Review","project_id":work["project_id"],"agents":[
        {"id":"first","name":"First","instructions":"Review","model":work["model"],"prompt":"Review"},
        {"id":"second","name":"Second","instructions":"Review","model":work["model"],"prompt":"Review","collections":[{"id":str(uuid.uuid4()),"commit":"a"*40}]}]}
    assert signed.post("/api/v1/agent-teams",json=body).status_code==409
    assert db.query("SELECT count(*) AS n FROM agents",one=True)["n"]==before


def test_trading_preset_creates_nine_agents_and_reviewable_mission(signed,work):
    p=work["project_id"]
    path="/api/v1/agent-teams/trading-preset"
    body={"project_id":p,"model":work["model"]}
    assert signed.post(path,json=body).status_code==409
    assert signed.put("/api/v1/projects/"+p,json={"name":"Trading","trading_enabled":True}).status_code==200
    preview=signed.get(path)
    assert preview.status_code==200,preview.text
    assert len(preview.json()["agents"])==9
    r=signed.post(path,json=body)
    assert r.status_code==201,r.text
    result=r.json()
    assert len(result["agents"])==9
    assert signed.post(path,json=body).json()==result
    roster=signed.get("/api/v1/projects/"+p+"/agents").json()
    assert len(roster)==9
    assert {a["name"] for a in roster}=={a["name"] for a in preview.json()["agents"]}
    assert all(a["runtime_mode"]=="analysis" and not a["tools"] for a in roster)
    assert all(a["project_role"] for a in roster)
    assert db.query("SELECT count(*) AS n FROM runs",one=True)["n"]==0
    mission=signed.get("/api/v1/missions?project_id="+p).json()["templates"][0]
    assert mission["id"]==result["mission_id"]
    assert len(mission["steps"])==9
    assert mission["steps"][-1]["id"]=="master"
    assert "review" in mission["steps"][-1]["depends_on"]
    assert not any(s.get("trading") for s in mission["steps"])
    project=next(x for x in signed.get("/api/v1/projects").json() if x["id"]==p)
    assert "COREI-OS-MINI" in project["instructions"]

def test_trading_preset_preserves_instructions_and_rejects_duplicate_profiles(signed,work):
    p=work["project_id"];path="/api/v1/agent-teams/trading-preset"
    assert signed.put("/api/v1/projects/"+p,json={"name":"Trading","trading_enabled":True,"instructions":"Existing custom rules"}).status_code==200
    body={"project_id":p,"model":work["model"]}
    existing=signed.post("/api/v1/agents",json={"name":"COREI Signal Generation Agent","instructions":"Existing profile","project_id":p})
    assert existing.status_code==201
    assert signed.post(path,json=body).status_code==409
    assert len(signed.get("/api/v1/projects/"+p+"/agents").json())==1
    other=signed.post("/api/v1/projects",json={"name":"Second","trading_enabled":True,"instructions":"Keep my rules"}).json()["id"]
    assert signed.post(path,json={**body,"project_id":other}).status_code==201
    project=next(x for x in signed.get("/api/v1/projects").json() if x["id"]==other)
    assert project["instructions"]=="Keep my rules"
