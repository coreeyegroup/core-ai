import {useState,type FormEvent} from 'react';
import {api} from './api';
import {useResource} from './Workspace';
import {generationModel,modelLabel,type Model} from './CapabilityFields';
import type {ScopedProject} from './Projects';

type Preview={title:string;objective:string;project_instructions:string;agents:{id:string;name:string;role:string;instructions:string;prompt:string;depends_on:string[]}[]};
export default function TradingTeamPreset({project,tick,refresh,openWorkflows}:{project:ScopedProject;tick:number;refresh:()=>void;openWorkflows:()=>void}){
 const [open,setOpen]=useState(false),[model,setModel]=useState(''),[busy,setBusy]=useState(false),[problem,setProblem]=useState(''),[saved,setSaved]=useState<{mission_id:string;agents:{id:string;name:string}[]}|null>(null);
 const {data:preview,error:previewError}=useResource(open?'agent-teams/trading-preset':'',tick);
 const {data:catalog,error:modelError}=useResource(open?'models?catalog=true':'',tick);
 const blueprint=preview as Preview|undefined;
 const models:Model[]=Array.isArray(catalog?.models)?catalog.models.filter(generationModel):[];
 const selected=model||models.find(m=>m.name===project.default_model)?.name||'';
 async function install(event:FormEvent){
  event.preventDefault();if(project.readOnly||busy||saved||!selected||!models.some(m=>m.name===selected)||!blueprint)return;
  if(!window.confirm('Create nine COREI research agent profiles and a saved mission in this project? Existing instructions are preserved; no task, signal or order is launched.'))return;
  setBusy(true);setProblem('');
  try{const result=await api('agent-teams/trading-preset','POST',{project_id:project.id,model:selected},50000);setSaved(result);refresh();}
  catch(e){setProblem((e as Error).message);}finally{setBusy(false);}
 }
 return <details className="box settings-content" open={open} onToggle={e=>setOpen(e.currentTarget.open)}>
  <summary>COREI Agentic Trading Intelligence · install nine-agent team</summary>
  <p>Review the preconfigured specialists, responsibilities and research mission. Installation is optional, creates new editable profiles, preserves nonempty project instructions and does not attach credentials, skills or executable tools automatically.</p>
  {(problem||previewError||modelError)&&<p className="error" role="alert">{problem||previewError||modelError}</p>}
  {open&&<>{!blueprint&&!previewError?<p role="status">Loading team blueprint…</p>:blueprint&&<>
   <p><strong>{blueprint.title}</strong> · {blueprint.agents.length} agents</p>
   <details><summary>Research objective and default project instructions</summary><p>{blueprint.objective}</p><p style={{whiteSpace:'pre-wrap'}}>{blueprint.project_instructions}</p></details>
   {blueprint.agents.map(a=><details key={a.id}><summary>{a.name} · {a.role}</summary><p>{a.instructions}</p><p><strong>Task:</strong> {a.prompt}</p><p><strong>Dependencies:</strong> {a.depends_on.join(', ')||'None'}</p></details>)}
   <form className="form" onSubmit={install}>
    <label>Initial mission model<select required disabled={busy||project.readOnly||!!saved} value={selected} onChange={e=>setModel(e.target.value)}><option value="">Choose generation model</option>{models.map(m=><option key={m.name} value={m.name}>{modelLabel(m)}</option>)}</select></label>
    {!models.length&&<p className="panel-note">Connect a generation model before installing. Model and skill settings can be adjusted after installation.</p>}
    <button className="primary" disabled={busy||project.readOnly||!!saved||!models.some(m=>m.name===selected)}>{busy?'Installing…':'Install COREI trading team'}</button>
   </form>
  </>}
  {saved&&<div role="status"><p>{saved.agents.length} agents and a research mission saved. No task was queued.</p><button onClick={openWorkflows}>Open Workflows</button></div>}
  <p className="panel-note">After installation, assign reviewed skill collections and qualified programs as required. Edit validate-data with actual source evidence before launching the generic research mission. Use Trading for fresh snapshot analysis and reviewed candidate handoff.</p>
  </>}
 </details>;
}
