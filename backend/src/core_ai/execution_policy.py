"""Administrator-configurable inference budgets and one shared model tool loop."""
import json
import time
from typing import Annotated
import httpx
from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from psycopg.types.json import Jsonb
from . import auth,access,db,models

router=APIRouter(prefix="/api/v1/execution-policy")
ModelName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.:/-]{1,120}$")]
ModelDigest = Annotated[str, StringConstraints(pattern=r"^(sha256:)?[0-9a-fA-F]{64}$")]

class Policy(BaseModel):
    model_config=ConfigDict(extra="forbid")
    model_read_seconds:int=Field(default=120,ge=15,le=600)
    tool_read_seconds:int=Field(default=300,ge=15,le=600)
    chat_seconds:int=Field(default=600,ge=60,le=3600)
    task_seconds:int=Field(default=600,ge=60,le=3600)
    max_turns:int=Field(default=6,ge=1,le=24)
    max_calls:int=Field(default=8,ge=1,le=40)
    max_model_gib:float=Field(default=0,ge=0,le=1024,allow_inf_nan=False)
    inference_slots:int=Field(default=1,ge=1,le=8)
    model_slots:int=Field(default=0,ge=0,le=8)
    verify_model_metadata:bool=False
    expected_model_digests:dict[ModelName,ModelDigest]=Field(default_factory=dict,max_length=32)

def get(conn=None):
    sql = "SELECT value FROM settings WHERE key='execution_policy'"
    row = conn.execute(sql).fetchone() if conn is not None else db.query(sql,one=True)
    return Policy.model_validate(row["value"]) if row else Policy()

@router.get("")
def view(user=Depends(auth.session)):
    return get()

@router.put("")
def configure(body:Policy,user=Depends(auth.session)):
    access.admin(user)
    db.query("INSERT INTO settings(key,value) VALUES ('execution_policy',%s) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(Jsonb(body.model_dump()),))
    db.event("execution.policy.updated",user["id"],body.model_dump())
    return body

def digest_id(value):
    return value.lower().removeprefix('sha256:') if isinstance(value, str) else None

def admit_model(name,policy,*,context_tokens=None,operation='generation'):
    expected = policy.expected_model_digests.get(name)
    verify = policy.verify_model_metadata or bool(expected)
    if not verify and operation == 'generation' and not models.supports_generation({'name':name}):
        raise ValueError('Choose a generation model, not an embedding-only model.')
    if not (verify or policy.max_model_gib):
        return None
    items = models.list_models()['models']
    item = next((model for model in items if model.get('name') == name), None)
    if item is None:
        raise ValueError('Selected model is unavailable in the provider catalog.')
    if expected and digest_id(item.get('digest')) != digest_id(expected):
        raise ValueError('Selected model digest changed. Review the model pin before retrying.')
    if policy.max_model_gib:
        size = item.get('size')
        if type(size) is not int or size <= 0:
            raise ValueError('Model size unavailable for configured admission policy.')
        if size > policy.max_model_gib * 1024**3:
            raise ValueError('Model exceeds configured size limit.')
    if verify:
        info = models.inspect_model(name)
        capability = 'embedding' if operation == 'embedding' else 'completion'
        if capability not in info['capabilities']:
            raise ValueError(f'Selected model does not advertise {capability} capability.')
        if context_tokens is not None:
            windows = [v for v in info['context_windows'].values() if type(v) is int and v > 0]
            if not windows or context_tokens > max(windows):
                raise ValueError('Requested context exceeds the verified model limit or the limit is unavailable.')
        return {'model': name, 'digest': digest_id(item.get('digest')),
                'capabilities': info['capabilities'], 'context_windows': info['context_windows']}
    return None

INFERENCE_QUEUE = """SELECT id,model,status,created_at,started_at,finished_at,metrics,
        CASE WHEN connection_id IS NULL THEN 'task' ELSE 'automation' END AS kind,
        coalesce('connection:'||connection_id::text,'project:'||project_id::text,'user:'||requested_by::text) AS scope
    FROM runs
    UNION ALL
    SELECT id,model,status,created_at,started_at,finished_at,metrics,'chat' AS kind,
        coalesce('project:'||project_id::text,'user:'||requested_by::text) AS scope
    FROM chat_generations"""

def next_job(conn, *, kinds=None, last_automation=None):
    # The scheduler and direct claim callers share the same transaction lock.
    conn.execute('SELECT pg_advisory_xact_lock(187875436)')
    policy = get(conn)
    limit = min(policy.model_slots or policy.inference_slots, policy.inference_slots)
    return conn.execute(f"""
        WITH jobs AS NOT MATERIALIZED ({INFERENCE_QUEUE}),
        active AS (SELECT model,count(*) AS slots FROM jobs
            WHERE status IN ('RUNNING','CANCEL_REQUESTED') GROUP BY model),
        served AS (SELECT scope,max(started_at) AS last_start FROM jobs
            WHERE started_at > now()-interval '5 minutes' GROUP BY scope)
        SELECT j.id,j.kind FROM jobs j
        LEFT JOIN active a ON a.model=j.model
        LEFT JOIN served s ON s.scope=j.scope
        WHERE j.status='QUEUED' AND (%s::text[] IS NULL OR j.kind=ANY(%s::text[]))
          AND (SELECT coalesce(sum(slots),0) FROM active)<%s AND coalesce(a.slots,0)<%s
        ORDER BY ((j.kind='automation')=%s) NULLS LAST,
            CASE WHEN %s>1 THEN s.last_start END NULLS FIRST,j.created_at,j.id
        LIMIT 1""", (kinds, kinds, policy.inference_slots, limit, last_automation,
                     policy.inference_slots)).fetchone()

@router.get("/provider")
def provider(user=Depends(auth.session)):
    access.admin(user)
    policy = get()
    queue = db.query(f"""
        WITH jobs AS NOT MATERIALIZED ({INFERENCE_QUEUE})
        SELECT count(*) FILTER (WHERE status='QUEUED') AS waiting,
               count(*) FILTER (WHERE status IN ('RUNNING','CANCEL_REQUESTED')) AS running,
               extract(epoch FROM now()-min(created_at) FILTER (WHERE status='QUEUED'))::float AS oldest_wait_seconds,
               percentile_cont(0.95) WITHIN GROUP (ORDER BY extract(epoch FROM started_at-created_at))
                   FILTER (WHERE started_at IS NOT NULL AND started_at>=created_at AND status<>'SCHEDULED') AS p95_wait_seconds,
               percentile_cont(0.95) WITHIN GROUP (ORDER BY (metrics->>'first_token_ms')::float)
                   FILTER (WHERE jsonb_typeof(metrics->'first_token_ms')='number') AS p95_first_token_ms
        FROM jobs WHERE status IN ('QUEUED','RUNNING','CANCEL_REQUESTED')
            OR (finished_at > now()-interval '1 hour' AND started_at IS NOT NULL)""", one=True)
    installed = models.provider_status()
    return {**installed, 'queue': queue, 'inference_slots': policy.inference_slots,
            'slots_saturated': queue['running'] >= policy.inference_slots}

def timeout(read):
    return httpx.Timeout(max(1,read),connect=8)

def bounded(value,limit=12000):
    text=json.dumps(value,default=str,ensure_ascii=False)
    return value if len(text)<=limit else {"preview":text[:limit-200],"truncated":True}

def loop(*,model,messages,allowed,schemas,check,dispatch,record_model,record_metrics,options,budget,policy):
    if "tools" not in models.inspect_model(model)["capabilities"]:
        raise ValueError("Selected model does not advertise tool support.")
    admit_model(model,policy,context_tokens=options.get('num_ctx'))
    if not allowed: raise ValueError("Enable at least one permitted tool.")
    specs=[{"type":"function","function":{"name":schemas[t][0],"description":schemas[t][1],
            "parameters":schemas[t][2].model_json_schema()}} for t in allowed]
    mapping={schemas[t][0]:t for t in allowed}
    started=time.monotonic()
    calls=0
    def gate():
        check()
        remaining=budget-(time.monotonic()-started)
        if remaining<=0: raise TimeoutError("Agent execution budget exhausted.")
        return remaining
    for turn in range(1,policy.max_turns+1):
        remaining=gate()
        record_model(turn)
        with httpx.Client(timeout=timeout(min(policy.tool_read_seconds,remaining)),trust_env=False,follow_redirects=False) as client:
            response=client.post(models.config()["endpoint"]+"/api/chat",json={"model":model,"messages":messages,
                "tools":specs,"stream":False,"options":options})
            response.raise_for_status()
            data=response.json()
        if data.get("error"): raise ValueError("Model request failed.")
        gate()
        answer=data.get("message",{})
        tool_calls=answer.get("tool_calls") or []
        if not tool_calls:
            output=answer.get("content","").strip()
            if not output: raise ValueError("The agent returned no final answer.")
            record_metrics(models.metrics(data,started))
            return output[:100000]
        if not isinstance(tool_calls,list) or calls+len(tool_calls)>policy.max_calls:
            raise ValueError("Agent tool-call limit reached.")
        messages.append({"role":"assistant","content":answer.get("content",""),"tool_calls":tool_calls})
        for call in tool_calls:
            gate()
            calls+=1
            fn=call.get("function",{})
            name=mapping.get(fn.get("name"))
            if not name: raise ValueError("Model requested an unauthorized tool.")
            args=fn.get("arguments",{})
            if isinstance(args,str): args=json.loads(args)
            result=dispatch(name,args,calls)
            gate()
            messages.append({"role":"tool","tool_name":fn["name"],"content":json.dumps(bounded(result),default=str)})
        # Retain full tool exchanges; never truncate half a tool-call group.
        # Context limits are enforced by the provider. The loop is bounded by policy.
    raise ValueError("Agent model-step limit reached. Review recorded tool calls.")
