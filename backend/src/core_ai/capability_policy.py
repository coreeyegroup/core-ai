"""Current permission intersection, shared by chat, tasks, and program jobs."""
import re
from fastapi import HTTPException
from . import access, db

def validate_scope(scope):
    if scope is None: return None
    if len(scope)>200 or len(set(scope))!=len(scope):
        raise HTTPException(422,"Select distinct program IDs.")
    if "*" in scope and scope!=["*"]:
        raise HTTPException(422,"All-program access must be selected by itself.")
    if any(s!="*" and not re.fullmatch(r"[a-z0-9-]{1,80}",s) for s in scope):
        raise HTTPException(422,"Invalid program ID.")
    return scope

def current_actor(run,write=False):
    with db.connect() as conn:
        if run.get("connection_id"):
            from .connections import authorize_execution
            return authorize_execution(conn,run)
        user=conn.execute("SELECT id,role FROM users WHERE id=%s AND enabled",(run["requested_by"],)).fetchone()
        if not user: raise ValueError("The requesting account is inactive.")
        access.writer(user)
        if run.get("project_id") is not None: access.project(conn,user,run["project_id"],write)
        return user

def verify_profile(run,user):
    if not run.get("agent_id") or run.get("connection_id"):
        return None
    with db.connect() as conn:
        profile=access.agent_for_project(conn,user,run["agent_id"],run.get("project_id"))
    if profile.get("deleted_at") or not profile["enabled"]:
        raise ValueError("The agent was disabled or the project grant was revoked.")
    if profile["owner_id"]!=user["id"] and user["role"]!="ADMIN":
        version=run.get("agent_version")
        if version is not None and profile["version"]!=version:
            raise ValueError("The shared agent version changed. Review and submit again.")
    return profile

def current_profile(run,user):
    profile=verify_profile(run,user)
    if not profile or profile["runtime_mode"]!="tools":
        raise ValueError("Agent tool permission was revoked.")
    return profile

def permitted_tools(run,user):
    profile=current_profile(run,user)
    snapshot=run.get("program_tools",[]) if run.get("chat_generation") else run.get("tools",[])
    return [t for t in snapshot if t in profile["tools"]]

def require_tool(run,user,name):
    if name not in permitted_tools(run,user):
        raise ValueError("This tool is not authorized for the agent.")

def scope_allows(scope,recipe):
    return "*" in scope or recipe in scope

def program_allowed(run,user,recipe):
    profile=current_profile(run,user)
    snapshot=run.get("program_tools",[]) if run.get("chat_generation") else run.get("tools",[])
    return ("program.run" in snapshot and "program.run" in profile["tools"]
            and scope_allows(run.get("program_scope",[]),recipe)
            and scope_allows(profile.get("program_scope",[]),recipe))
