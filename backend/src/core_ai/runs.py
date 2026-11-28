"""Shared queue admission for workspace and automation jobs."""
import os
import uuid

from fastapi import HTTPException
from psycopg.types.json import Jsonb

from . import db, skills, execution_policy, access


def enqueue(conn, *, project_id, agent, prompt, model, user_id, connection_id=None, request_id=None,
            timeout_seconds=300, max_output_tokens=2048, context_tokens=8192, retry_of=None, skill_snapshot=None, operation='generation', scheduled=False, project_instructions=None, project_agent_context=None):
    if scheduled:
        conn.execute('SELECT pg_advisory_xact_lock(187875435)')
    else:
        admit(conn, automation=connection_id is not None)

    context, versions = skill_snapshot if skill_snapshot is not None else (
        skills.snapshot(conn, agent.get('id'), prompt)
        if operation == 'generation' and connection_id is None else ('', [])
    )
    if project_instructions is None and project_id is not None:
        project=conn.execute('SELECT instructions FROM projects WHERE id=%s',(project_id,)).fetchone()
        project_instructions=project['instructions'] if project else ''
    if project_agent_context is None:
        project_agent_context=access.project_agent_guidance(conn,project_id,agent.get('id')) if operation=='generation' else ''
    ident = uuid.uuid4()
    conn.execute("""
        INSERT INTO runs(id,project_id,agent_id,agent_version,instructions,prompt,model,status,
                         requested_by,runtime_mode,tools,connection_id,request_id,timeout_seconds,max_output_tokens,context_tokens,retry_of,operation,skill_context,skill_versions,program_scope,project_instructions)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
    """, (ident, project_id, agent.get('id'), agent.get('version'), agent.get('instructions', ''), prompt, model,
          'SCHEDULED' if scheduled else 'QUEUED', user_id, agent.get('runtime_mode', 'analysis'), Jsonb(agent.get('tools', [])), connection_id, request_id,
          timeout_seconds, max_output_tokens, context_tokens, retry_of, operation, context, Jsonb(versions),Jsonb(agent.get('program_scope',[])),project_instructions))
    conn.execute('UPDATE runs SET project_agent_context=%s WHERE id=%s',(project_agent_context,ident))
    detail = {'agent_version': agent.get('version')}
    if connection_id is not None:
        detail['connection_id'] = str(connection_id)
    db.event('run.scheduled' if scheduled else 'run.queued', user_id, detail, ident, conn)
    return ident

def admit(conn, *, automation=False):
    conn.execute('SELECT pg_advisory_xact_lock(187875435)')
    usage = conn.execute("""
        SELECT count(*) + (SELECT count(*) FROM chat_generations
            WHERE status IN ('QUEUED','RUNNING','CANCEL_REQUESTED')) AS total,
            count(*) FILTER (WHERE connection_id IS NOT NULL) AS automation
        FROM runs WHERE status IN ('QUEUED','RUNNING','CANCEL_REQUESTED')
    """).fetchone()
    policy=execution_policy.get(conn)
    total=policy.queue_capacity
    reserve=min(policy.workspace_queue_reserve,total-1)
    if usage['total'] >= total:
        raise HTTPException(409, 'The inference queue is full. Wait or cancel an existing task.')
    if automation and usage['automation'] >= total-reserve:
        raise HTTPException(409, 'The API queue is full. Wait or cancel an existing API job.')


def queue_setting(name, *, default, minimum, maximum):
    try:
        value = int(os.environ.get(name, default))
    except ValueError:
        value = default
    return min(maximum, max(minimum, value))


def cancel(conn, ident, actor, *, connection_id):
    row = conn.execute('SELECT status FROM runs WHERE id=%s AND connection_id=%s FOR UPDATE',
                       (ident, connection_id)).fetchone()
    if not row:
        raise HTTPException(404, 'Job not found.')
    if row['status'] in ('CANCELLED', 'CANCEL_REQUESTED'):
        return row
    if row['status'] not in ('QUEUED', 'RUNNING'):
        raise HTTPException(409, 'The job has already finished.')
    status = 'CANCELLED' if row['status'] == 'QUEUED' else 'CANCEL_REQUESTED'
    conn.execute("""UPDATE runs SET status=%s, finished_at=CASE WHEN %s='CANCELLED' THEN now() END
                    WHERE id=%s""", (status, status, ident))
    db.event('run.cancel_requested', actor, {'connection_id': str(connection_id)}, ident, conn)
    return {'status': status}
