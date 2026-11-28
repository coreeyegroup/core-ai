"""Search and lifecycle controls for project tasks. Never delete execution evidence."""
from typing import Literal
import uuid
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator
from psycopg.types.json import Jsonb
from . import auth, access, db

router=APIRouter(prefix='/api/v1/task-manager')
TERMINAL=('SUCCEEDED','FAILED','CANCELLED')
STATUSES=('QUEUED','RUNNING','CANCEL_REQUESTED','SUCCEEDED','FAILED','CANCELLED','PAUSED','WAITING_REVIEW','SCHEDULED')

class Metadata(BaseModel):
    model_config=ConfigDict(extra='forbid')
    title:str=Field(default='',max_length=160)
    priority:int=Field(default=1,ge=0,le=3)
    tags:list[str]=Field(default_factory=list,max_length=12)
    notes:str=Field(default='',max_length=4000)
    @field_validator('title','notes')
    @classmethod
    def clean(cls,v):
        if '\x00' in v:raise ValueError('Invalid text')
        return v.strip()
    @field_validator('tags')
    @classmethod
    def clean_tags(cls,v):
        if any(not x.strip() or len(x)>48 or '\x00' in x for x in v):
            raise ValueError('Tags must contain 1–48 characters')
        return list(dict.fromkeys(x.strip() for x in v))

class Edit(Metadata):
    revision:int=Field(ge=1)

def authorize(conn,ident,user,write=False):
    row=conn.execute('SELECT * FROM runs WHERE id=%s FOR UPDATE' if write else 'SELECT * FROM runs WHERE id=%s',(ident,)).fetchone()
    if not row or not row['project_id'] or not row['agent_id']:
        raise HTTPException(404,'Task not found.')
    access.project(conn,user,row['project_id'],write)
    if user['role']!='ADMIN' and row['requested_by']!=user['id'] and conn.execute('SELECT 1 FROM research_workflows WHERE run_id=%s',(ident,)).fetchone():
        raise HTTPException(404,'Task not found.')
    return row

def apply_metadata(conn,ident,body):
    conn.execute('UPDATE runs SET task_title=%s,task_priority=%s,task_tags=%s,task_notes=%s,task_revision=task_revision+1 WHERE id=%s',
        (body.title,body.priority,Jsonb(body.tags),body.notes,ident))

@router.get('')
def directory(user=Depends(auth.session),q:str=Query('',max_length=200),
        status:str=Query('',max_length=30),project_id:uuid.UUID|None=None,agent_id:uuid.UUID|None=None,
        model:str=Query('',max_length=120),tag:str=Query('',max_length=48),priority:int|None=Query(None,ge=0,le=3),
        kind:Literal['all','agent','research','automation']='all',
        scope:Literal['active','archive','trash']='active',sort:Literal['newest','oldest','priority','status']='newest',
        offset:int=Query(0,ge=0,le=1000000),limit:int=Query(25,ge=1,le=100)):
    if status and status not in STATUSES:raise HTTPException(422,'Invalid task status.')
    filters=['p.deleted_at IS NULL',"""(%s='ADMIN' OR (EXISTS(SELECT 1 FROM project_members m WHERE m.project_id=r.project_id AND m.user_id=%s)
                         AND (w.run_id IS NULL OR r.requested_by=%s)))"""]
    params=[user['role'],user['id'],user['id']]
    filters.append({'active':'r.task_deleted_at IS NULL AND r.task_archived_at IS NULL',
                    'archive':'r.task_deleted_at IS NULL AND r.task_archived_at IS NOT NULL',
                    'trash':'r.task_deleted_at IS NOT NULL'}[scope])
    if q.strip():
        # Literal substring match, not user-controlled SQL wildcard syntax.
        filters.append("strpos(lower(concat_ws(' ',r.task_title,r.prompt,r.id::text,p.name,a.name,r.task_tags::text)),lower(%s))>0")
        params.append(q.strip())
    for col,value in [('r.project_id',project_id),('r.agent_id',agent_id),('r.status',status),('r.model',model),('r.task_priority',priority)]:
        if value is not None and value!='':filters.append(col+'=%s');params.append(value)
    if tag:filters.append('r.task_tags ? %s');params.append(tag)
    if kind!='all':filters.append({'research':'w.run_id IS NOT NULL','automation':'r.connection_id IS NOT NULL','agent':'w.run_id IS NULL AND r.connection_id IS NULL'}[kind])
    source=' FROM runs r JOIN projects p ON p.id=r.project_id JOIN agents a ON a.id=r.agent_id LEFT JOIN research_workflows w ON w.run_id=r.id WHERE '+' AND '.join(filters)
    ordering={'newest':'r.created_at DESC,r.id DESC','oldest':'r.created_at,r.id','priority':'r.task_priority DESC,r.created_at DESC,r.id DESC','status':'r.status,r.created_at DESC,r.id DESC'}[sort]
    with db.connect() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        counts=conn.execute('SELECT r.status,count(*) AS n'+source+' GROUP BY r.status',params).fetchall()
        items=conn.execute("""SELECT r.id,r.project_id,p.name AS project,r.agent_id,a.name AS agent,r.model,r.status,
             r.created_at,r.started_at,r.finished_at,left(r.prompt,200) AS prompt,w.phase AS research_phase,
             r.task_title,r.task_priority,r.task_tags,r.task_revision,r.task_archived_at,r.task_deleted_at,r.task_workspace,
             r.connection_id IS NOT NULL AS automation,r.retry_of"""+source+' ORDER BY '+ordering+' LIMIT %s OFFSET %s',(*params,limit,offset)).fetchall()
    summary={x['status']:x['n'] for x in counts}
    return {'items':items,'total':sum(summary.values()),'counts':summary,'limit':limit,'offset':offset}

@router.patch('/{ident}')
def edit(ident:uuid.UUID,body:Edit,user=Depends(auth.session)):
    with db.connect() as conn:
        row=authorize(conn,ident,user,True)
        if row['task_deleted_at']:raise HTTPException(409,'Restore the task first.')
        if row['task_revision']!=body.revision:raise HTTPException(409,'Task changed. Refresh before editing.')
        current={k:row['task_'+k] for k in ('title','priority','tags','notes')}
        current.update(body.model_dump(exclude_unset=True,exclude={'revision'}))
        apply_metadata(conn,ident,Metadata.model_validate(current))
        db.event('task.metadata.updated',user['id'],run_id=ident,conn=conn)
    return {'id':ident,'revision':body.revision+1}

def lifecycle(conn,ident,user,action):
    row=authorize(conn,ident,user,True)
    if row['status'] not in TERMINAL:raise HTTPException(409,'Finish or cancel the task before archiving or deleting it.')
    if action=='delete':
        conn.execute('UPDATE runs SET task_deleted_at=COALESCE(task_deleted_at,now()),task_revision=task_revision+1 WHERE id=%s',(ident,))
    elif action=='archive':
        if row['task_deleted_at']:raise HTTPException(409,'Restore the task first.')
        conn.execute('UPDATE runs SET task_archived_at=COALESCE(task_archived_at,now()),task_revision=task_revision+1 WHERE id=%s',(ident,))
    else:
        conn.execute('UPDATE runs SET task_deleted_at=NULL,task_archived_at=NULL,task_revision=task_revision+1 WHERE id=%s',(ident,))
    db.event('task.'+action,user['id'],run_id=ident,conn=conn)
    return {'id':ident,'ok':True}

@router.delete('/{ident}')
def trash(ident:uuid.UUID,user=Depends(auth.session)):
    with db.connect() as conn:return lifecycle(conn,ident,user,'delete')

@router.post('/{ident}/archive')
def archive(ident:uuid.UUID,user=Depends(auth.session)):
    with db.connect() as conn:return lifecycle(conn,ident,user,'archive')

@router.post('/{ident}/restore')
def restore(ident:uuid.UUID,user=Depends(auth.session)):
    with db.connect() as conn:return lifecycle(conn,ident,user,'restore')
