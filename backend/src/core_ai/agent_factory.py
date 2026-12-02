"""Human-reviewed agent drafts, derived from actual completed tasks."""
import hashlib
import json
import uuid
from fastapi import APIRouter,Depends,HTTPException
from pydantic import BaseModel,ConfigDict,Field
from psycopg.types.json import Jsonb
from . import auth,access,db,capability_policy,agent_runtime,execution_policy,models,runs,workflow_intents

router=APIRouter(prefix="/api/v1/agent-factory")

class Draft(BaseModel):
    model_config=ConfigDict(extra="forbid")
    name:str=Field(min_length=1,max_length=120)
    instructions:str=Field(min_length=1,max_length=16000)
    runtime_mode:str=Field(default="analysis",pattern=r"^(analysis|tools)$")
    tools:list[str]=Field(default_factory=list,max_length=5)
    program_scope:list[str]=Field(default_factory=list,max_length=200)

class Import(BaseModel):
    run_id:uuid.UUID
class Review(BaseModel):
    digest:str=Field(pattern=r"^[0-9a-f]{64}$")
class Qualification(BaseModel):
    run_id:uuid.UUID
    notes:str=Field(min_length=1,max_length=2000)
class Test(Review):
    model_config=ConfigDict(extra="forbid")
    model:str=Field(pattern=r"^[A-Za-z0-9_.:/-]{1,120}$")
    prompt:str=Field(min_length=1,max_length=4000)
    request_id:uuid.UUID|None=None

def draft_for(text):
    raw=text.strip()
    fence=chr(96)*3
    if raw.startswith(fence+"json") and raw.endswith(fence):
        raw=raw[len(fence)+4:-len(fence)].strip()
    draft=Draft.model_validate_json(raw)
    if any(t not in agent_runtime.SCHEMAS for t in draft.tools) or len(set(draft.tools))!=len(draft.tools):
        raise ValueError("Unknown or duplicated tool.")
    capability_policy.validate_scope(draft.program_scope)
    if "*" in draft.program_scope:raise ValueError("Generated drafts must enumerate exact programs.")
    if draft.program_scope and ("program.run" not in draft.tools or draft.runtime_mode!="tools"):
        raise ValueError("Program scope requires Tools mode and program.run.")
    return draft.model_dump(mode="json")

def digest(draft):
    return hashlib.sha256(json.dumps(draft,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()

def owned(conn,user,ident):
    row=conn.execute("SELECT * FROM agent_factory_records WHERE id=%s AND owner_id=%s FOR UPDATE",(ident,user["id"])).fetchone()
    if not row:raise HTTPException(404,"Agent draft not found.")
    access.project(conn,user,row["project_id"],True)
    return row

@router.get("")
def listing(user=Depends(auth.session)):
    ids=[p["id"] for p in access.allowed_projects(user)]
    return db.query("""SELECT f.*,a.enabled AS agent_enabled,a.version AS current_version,
        t.id AS test_run,t.status AS test_status,t.agent_version AS test_version
        FROM agent_factory_records f LEFT JOIN agents a ON a.id=f.agent_id
        LEFT JOIN LATERAL (
            SELECT r.id,r.status,r.agent_version FROM agent_factory_tests ft JOIN runs r ON r.id=ft.run_id
            WHERE ft.record_id=f.id AND r.agent_version=a.version ORDER BY r.created_at DESC,r.id DESC LIMIT 1
        ) t ON true
        WHERE f.owner_id=%s AND f.project_id=ANY(%s::uuid[]) ORDER BY f.created_at DESC LIMIT 100""",(user["id"],ids))

@router.post("/drafts",status_code=201)
def import_draft(body:Import,user=Depends(auth.session)):
    access.writer(user)
    with db.connect() as conn:
        run=conn.execute("SELECT * FROM runs WHERE id=%s AND requested_by=%s AND status='SUCCEEDED' AND connection_id IS NULL",(body.run_id,user["id"])).fetchone()
        if not run or not run["project_id"]:raise HTTPException(404,"Choose your successful project task.")
        access.project(conn,user,run["project_id"],True)
        try: draft=draft_for(run["output"] or "")
        except (ValueError,HTTPException):raise HTTPException(422,"Task output must contain valid agent JSON with supported tools and explicit scope.") from None
        row=conn.execute("""INSERT INTO agent_factory_records(id,owner_id,project_id,source_run,digest,draft)
           VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT(owner_id,source_run) DO NOTHING RETURNING *""",
           (uuid.uuid4(),user["id"],run["project_id"],body.run_id,digest(draft),Jsonb(draft))).fetchone()
        return row or conn.execute("SELECT * FROM agent_factory_records WHERE owner_id=%s AND source_run=%s",(user["id"],body.run_id)).fetchone()

@router.post("/drafts/{ident}/publish",status_code=201)
def publish(ident:uuid.UUID,body:Review,user=Depends(auth.session)):
    access.writer(user)
    with db.connect() as conn:
        row=owned(conn,user,ident)
        if body.digest!=row["digest"] or digest(row["draft"])!=row["digest"]:raise HTTPException(409,"Review the exact draft digest.")
        if row["agent_id"]:return {"id":row["agent_id"],"already_published":True}
        draft=row["draft"];agent=uuid.uuid4()
        conn.execute("""INSERT INTO agents(id,name,instructions,owner_id,enabled,runtime_mode,tools,program_scope)
                     VALUES (%s,%s,%s,%s,false,%s,%s,%s)""",(agent,draft["name"],draft["instructions"],user["id"],draft["runtime_mode"],Jsonb(draft["tools"]),Jsonb(draft["program_scope"])))
        conn.execute("UPDATE agent_factory_records SET agent_id=%s,published_at=now() WHERE id=%s",(agent,ident))
        db.event("agent.factory.published",user["id"],{"agent_id":str(agent),"draft_id":str(ident)},conn=conn)
        return {"id":agent,"enabled":False}

def require_factory_activation(conn, ident, enabled):
    if enabled and conn.execute("SELECT id FROM agent_factory_records WHERE agent_id=%s",(ident,)).fetchone():
        raise HTTPException(409,"Disable and edit this profile, then test and enable it from Agent Factory.")


def reviewed_agent(conn,user,row,body=None):
    if body and (body.digest!=row["digest"] or digest(row["draft"])!=row["digest"]):
        raise HTTPException(409,"Review the exact draft digest.")
    if not row["agent_id"]:
        raise HTTPException(409,"Publish and review the disabled agent first.")
    conn.execute("SELECT id FROM agents WHERE id=%s FOR UPDATE",(row["agent_id"],))
    profile=access.agent(conn,user,row["agent_id"])
    if profile["deleted_at"]:
        raise HTTPException(409,"Restore the profile before testing it.")
    return profile


@router.post("/drafts/{ident}/test",status_code=201)
def submit_test(ident:uuid.UUID,body:Test,user=Depends(auth.session)):
    access.writer(user)
    if not body.prompt.strip() or "\x00" in body.prompt or not models.supports_generation({"name":body.model}):
        raise HTTPException(422,"Enter a nonempty test fixture and select a generation model.")
    fingerprint=workflow_intents.fingerprint(body,ident)
    with db.connect() as conn:
        row=owned(conn,user,ident)
        previous=workflow_intents.replay(conn,user["id"],"agent-factory-test",body.request_id,fingerprint,lock=True)
        if previous:return previous
        agent=reviewed_agent(conn,user,row,body)
        if agent["enabled"]:
            raise HTTPException(409,"Disable this agent before running a factory qualification.")
        if conn.execute("""SELECT 1 FROM agent_factory_tests t JOIN runs r ON r.id=t.run_id
            WHERE t.record_id=%s AND r.status IN ('QUEUED','RUNNING','CANCEL_REQUESTED') LIMIT 1""",(ident,)).fetchone():
            raise HTTPException(409,"Finish or cancel the active qualification test first.")
        # Disabled profiles can be evaluated here without granting operational tools.
        run=runs.enqueue(conn,project_id=row["project_id"],agent={**agent,"runtime_mode":"analysis","tools":[],"program_scope":[]},
            prompt=body.prompt,model=body.model,user_id=user["id"],timeout_seconds=min(120,execution_policy.get().task_seconds),
            max_output_tokens=1024,context_tokens=8192,skill_snapshot=("",[]))
        conn.execute("INSERT INTO agent_factory_tests(run_id,record_id) VALUES (%s,%s)",(run,ident))
        db.event("agent.factory.test_queued",user["id"],{"draft_id":str(ident),"version":agent["version"],"mode":"analysis-only"},
            run_id=run,conn=conn)
        return workflow_intents.remember(conn,user["id"],"agent-factory-test",body.request_id,fingerprint,
            {"id":str(run),"mode":"analysis-only"})


def check_test(run):
    with db.connect() as conn:
        record=conn.execute("""SELECT f.* FROM agent_factory_tests t JOIN agent_factory_records f ON f.id=t.record_id
            WHERE t.run_id=%s""",(run["id"],)).fetchone()
        if not record:
            return False
        user=conn.execute("SELECT id,role FROM users WHERE id=%s AND enabled",(run["requested_by"],)).fetchone()
        if not user or record["owner_id"]!=user["id"] or record["project_id"]!=run["project_id"]:
            raise ValueError("Qualification authority changed.")
        access.project(conn,user,record["project_id"],True)
        profile=access.agent(conn,user,run["agent_id"])
        if (profile["id"]!=record["agent_id"] or profile["enabled"] or profile["deleted_at"]
            or profile["version"]!=run["agent_version"] or run["runtime_mode"]!="analysis"
            or run["tools"] or run["program_scope"]):
            raise ValueError("The disabled qualification profile or the test scope changed.")
        return True


@router.post("/drafts/{ident}/qualify")
def qualify(ident:uuid.UUID,body:Qualification,user=Depends(auth.session)):
    access.writer(user)
    if not body.notes.strip():
        raise HTTPException(422,"Record what you reviewed in the test response.")
    with db.connect() as conn:
        row=owned(conn,user,ident)
        agent=reviewed_agent(conn,user,row)
        test=conn.execute("""SELECT r.agent_id,r.agent_version,r.project_id,r.status FROM runs r
            JOIN agent_factory_tests t ON t.run_id=r.id WHERE r.id=%s AND r.requested_by=%s AND t.record_id=%s""",
            (body.run_id,user["id"],ident)).fetchone()
        if agent["enabled"] or not test or test["agent_id"]!=agent["id"] or test["agent_version"]!=agent["version"] or test["project_id"]!=row["project_id"] or test["status"]!="SUCCEEDED":
            raise HTTPException(422,"Select a successful factory test of this exact disabled agent version.")
        conn.execute("UPDATE agent_factory_records SET qualification_run=%s,qualification_version=%s,reviewer_notes=%s,qualified_at=now() WHERE id=%s",(body.run_id,agent["version"],body.notes,ident))
        db.event("agent.factory.reviewed",user["id"],{"agent_id":str(agent["id"]),"test_mode":"analysis-only","version":agent["version"],"test_run":str(body.run_id)},conn=conn)
        return {"reviewed":True,"version":agent["version"]}


@router.post("/drafts/{ident}/enable")
def enable(ident:uuid.UUID,body:Review,user=Depends(auth.session)):
    access.writer(user)
    with db.connect() as conn:
        row=owned(conn,user,ident)
        agent=reviewed_agent(conn,user,row,body)
        if row["qualification_version"]!=agent["version"] or not row["qualification_run"]:
            raise HTTPException(409,"Review a successful test of this profile version before enabling it.")
        if agent["enabled"]:
            return {"id":agent["id"],"enabled":True,"version":agent["version"]}
        version=conn.execute("UPDATE agents SET enabled=true,version=version+1 WHERE id=%s RETURNING version",
            (agent["id"],)).fetchone()["version"]
        conn.execute("UPDATE agent_factory_records SET qualification_version=%s WHERE id=%s",(version,ident))
        db.event("agent.factory.enabled",user["id"],{"agent_id":str(agent["id"]),"version":version,
            "tested_version":agent["version"],"test_mode":"analysis-only"},conn=conn)
        return {"id":agent["id"],"enabled":True,"version":version}
