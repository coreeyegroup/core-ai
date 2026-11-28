import {useEffect,useState,type FormEvent} from 'react';
import {Archive,ChevronLeft,ChevronRight,RefreshCw,Search,Trash2} from 'lucide-react';
import {api} from './api';

type Row=Record<string,any>;
type Page={items:Row[];total:number;counts:Record<string,number>;limit:number;offset:number};
const statuses=['QUEUED','RUNNING','CANCEL_REQUESTED','SCHEDULED','PAUSED','WAITING_REVIEW','SUCCEEDED','FAILED','CANCELLED'];
const terminal=(r:Row)=>['SUCCEEDED','FAILED','CANCELLED'].includes(r.status);
const priorityNames=['Low','Normal','High','Urgent'];
const date=(v:string)=>v?new Date(v).toLocaleString():'—';
const initial={q:'',status:'',project_id:'',agent_id:'',model:'',tag:'',priority:'',kind:'all',scope:'active',sort:'newest'};
export default function TaskDirectory({tick,selected,onSelect,projects,agents,models,readonly,researchOnly,refresh,scopedProjectId}:{
 tick:number;selected:string;onSelect:(id:string)=>void;projects:Row[];agents:Row[];models:Row[];readonly:boolean;researchOnly:boolean;refresh:()=>void;scopedProjectId?:string;
}){
 const [filters,setFilters]=useState({...initial,kind:researchOnly?'research':'all'});
 const [limit,setLimit]=useState(25),[offset,setOffset]=useState(0),[page,setPage]=useState<Page|null>(null);
 const [checked,setChecked]=useState<string[]>([]),[loading,setLoading]=useState(true),[error,setError]=useState(''),[busy,setBusy]=useState(false),[notice,setNotice]=useState('');
 const [reload,setReload]=useState(0);
 const query=new URLSearchParams({...Object.fromEntries(Object.entries(filters).filter(([,v])=>v!=='')),...(scopedProjectId?{project_id:scopedProjectId}:{}),limit:String(limit),offset:String(offset)}).toString();
 useEffect(()=>{
  let alive=true;setLoading(true);
  const timer=window.setTimeout(()=>{void api('task-manager?'+query).then(value=>{
   if(!alive)return;
   if(!Array.isArray(value?.items)||typeof value.total!=='number')throw Error('Task directory response unavailable.');
   setPage(value);setError('');setLoading(false);
   if(offset>=value.total&&offset>0)setOffset(Math.max(0,Math.floor(Math.max(0,value.total-1)/limit)*limit));
  }).catch(e=>{if(alive){setError(e.message);setLoading(false);}});},150);
  return()=>{alive=false;window.clearTimeout(timer);};
 },[query,tick,reload]);
 function filter(key:keyof typeof initial,value:string){setFilters(old=>({...old,[key]:value}));setChecked([]);setOffset(0);}
 function changePage(value:number){setOffset(value);setChecked([]);}
 const rows=page?.items??[];
 const selectedRows=rows.filter(r=>checked.includes(r.id));
 const allChecked=rows.length>0&&rows.every(r=>checked.includes(r.id));
 const available=!loading&&!error&&!busy&&!readonly;
 async function bulk(action:'archive'|'delete'|'restore'|'cancel'){
  const ids=selectedRows.map(r=>r.id);
  if(!ids.length||!available)return;
  if(!window.confirm(action==='delete'?'Move '+ids.length+' selected tasks to recoverable Trash?':action+' '+ids.length+' selected tasks?'))return;
  setBusy(true);setNotice('');let succeeded=0;const failed:string[]=[];
  for(const id of ids){
   try{
    if(action==='delete')await api('task-manager/'+id,'DELETE');
    else if(action==='cancel')await api('runs/'+id+'/cancel','POST',{});
    else await api('task-manager/'+id+'/'+action,'POST',{});
    succeeded++;
   }catch(e){failed.push(id.slice(0,8)+': '+(e as Error).message);}
  }
  setNotice(succeeded+' of '+ids.length+' updated.'+(failed.length?' '+failed.join(' · '):''));
  setChecked([]);setBusy(false);setReload(n=>n+1);refresh();
 }
 function exportPage(){
  const url=URL.createObjectURL(new Blob([JSON.stringify({filters,total:page?.total,items:rows},null,2)],{type:'application/json'}));
  const a=document.createElement('a');a.href=url;a.download='core-ai-task-page.json';a.click();window.setTimeout(()=>URL.revokeObjectURL(url),1000);
 }
 return <section className="box task-directory" aria-label="Task directory">
  <header><b>{researchOnly?'Research directory':'Task directory'}</b><span aria-live="polite">{page? page.total+' matching tasks':'Loading tasks'}</span></header>
  <div className="task-directory-controls">
   <div className="actions task-scope">{(['active','archive','trash'] as const).map(s=><button key={s} type="button" aria-pressed={filters.scope===s} onClick={()=>filter('scope',s)}>{s==='active'?'All tasks':s==='archive'?'Archive':'Trash'}</button>)}<button type="button" onClick={()=>setReload(n=>n+1)} aria-label="Refresh task directory"><RefreshCw size={14}/></button></div>
   <div className="task-stats" aria-label="Filtered status counts">{['QUEUED','RUNNING','SUCCEEDED','FAILED','CANCELLED'].map(s=><button key={s} type="button" aria-pressed={filters.status===s} onClick={()=>filter('status',filters.status===s?'':s)}><small>{s.toLowerCase()}</small><b>{page?.counts[s]??0}</b></button>)}</div>
   <div className="task-filters">
    <label className="task-search"><span><Search size={14}/> Search</span><input type="search" value={filters.q} maxLength={200} onChange={e=>filter('q',e.target.value)} placeholder="Title, prompt, ID, project, agent, tag"/></label>
    <label>Status<select value={filters.status} onChange={e=>filter('status',e.target.value)}><option value="">All statuses</option>{statuses.map(s=><option key={s}>{s}</option>)}</select></label>
    {!scopedProjectId&&<label>Project<select value={filters.project_id} onChange={e=>filter('project_id',e.target.value)}><option value="">All projects</option>{projects.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}</select></label>}
    <label>Agent<select value={filters.agent_id} onChange={e=>filter('agent_id',e.target.value)}><option value="">All agents</option>{agents.map(a=><option key={a.id} value={a.id}>{a.name}</option>)}</select></label>
    <label>Model<select value={filters.model} onChange={e=>filter('model',e.target.value)}><option value="">All models</option>{Array.from(new Set([...models.map(m=>m.name),...rows.map(r=>r.model),...(filters.model?[filters.model]:[])])).sort().map(m=><option key={m}>{m}</option>)}</select></label>
    {!researchOnly&&<label>Type<select value={filters.kind} onChange={e=>filter('kind',e.target.value)}><option value="all">All types</option><option value="agent">Agent task</option><option value="research">Research</option><option value="automation">Automation</option></select></label>}
    <label>Priority<select value={filters.priority} onChange={e=>filter('priority',e.target.value)}><option value="">Any priority</option>{priorityNames.map((s,i)=><option key={s} value={i}>{s}</option>)}</select></label>
    <label>Tag<input value={filters.tag} maxLength={48} placeholder="Exact tag" onChange={e=>filter('tag',e.target.value)}/></label>
    <label>Sort<select value={filters.sort} onChange={e=>filter('sort',e.target.value)}><option value="newest">Newest first</option><option value="oldest">Oldest first</option><option value="priority">Priority</option><option value="status">Status</option></select></label>
    <label>Page size<select value={limit} onChange={e=>{setLimit(Number(e.target.value));changePage(0);}}>{[25,50,100].map(n=><option key={n}>{n}</option>)}</select></label>
   </div>
   <div className="actions"><button type="button" onClick={()=>{setFilters({...initial,kind:researchOnly?'research':'all'});changePage(0);}}>Reset filters</button><button type="button" disabled={!rows.length||loading||!!error} onClick={exportPage}>Export page JSON</button>{!readonly&&selectedRows.length>0&&<><span>{selectedRows.length} selected</span>{filters.scope==='active'&&<><button type="button" disabled={!available||!selectedRows.every(terminal)} onClick={()=>void bulk('archive')}><Archive size={14}/>Archive</button><button type="button" disabled={!available||!selectedRows.every(r=>['QUEUED','RUNNING','SCHEDULED','PAUSED','WAITING_REVIEW'].includes(r.status))} onClick={()=>void bulk('cancel')}>Cancel tasks</button></>}{filters.scope!=='trash'&&<button type="button" disabled={!available||!selectedRows.every(terminal)} onClick={()=>void bulk('delete')}><Trash2 size={14}/>Delete</button>}{filters.scope!=='active'&&<button type="button" disabled={!available} onClick={()=>void bulk('restore')}>Restore</button>}</>}</div>
   {notice&&<p role="status">{notice}</p>}{error&&<div className="error" role="alert">{error}</div>}
  </div>
  <div className="table-scroll task-table" aria-busy={loading}>
   <table><thead><tr>{!readonly&&<th><input type="checkbox" aria-label="Select all tasks on this page" disabled={!available||!rows.length} checked={allChecked} onChange={e=>setChecked(e.target.checked?rows.map(r=>r.id):[])}/></th>}<th>Task / ID</th><th>Status</th><th>Priority</th><th>Project / Agent</th><th>Model</th><th>Created</th><th>Duration</th></tr></thead>
   <tbody>{rows.map(r=><tr key={r.id} aria-selected={selected===r.id}>{!readonly&&<td><input type="checkbox" aria-label={'Select task '+r.id} disabled={!available} checked={checked.includes(r.id)} onChange={e=>setChecked(old=>e.target.checked?[...old,r.id]:old.filter(id=>id!==r.id))}/></td>}
    <td><button type="button" className="link task-title" onClick={()=>onSelect(r.id)}>{r.task_title||r.prompt||'Untitled task'}</button><small className="block">{r.id.slice(0,8)} · {r.research_phase?'Research':r.automation?'Automation':'Agent'}{r.retry_of?' · Retry':''}</small>{r.task_tags?.length>0&&<small className="task-tags">{r.task_tags.join(' · ')}</small>}</td>
    <td><span className={'state '+r.status.toLowerCase()}>{r.status.replaceAll('_',' ')}</span></td><td>{priorityNames[r.task_priority??1]}</td><td>{r.project}<small className="block">{r.agent}</small></td><td>{r.model}</td><td>{date(r.created_at)}</td><td>{r.started_at&&r.finished_at?Math.max(0,Math.round((Date.parse(r.finished_at)-Date.parse(r.started_at))/1000))+' s':'—'}</td>
   </tr>)}</tbody></table>
   {!rows.length&&<p className="empty">{loading?'Loading tasks…':error?'Directory unavailable. Refresh to retry.':'No matching tasks.'}</p>}
  </div>
  <div className="task-pagination"><span>{page?.total?offset+1+'–'+Math.min(offset+rows.length,page.total)+' of '+page.total:'0 tasks'}</span><div className="actions"><button type="button" disabled={offset===0||loading} onClick={()=>changePage(Math.max(0,offset-limit))}><ChevronLeft size={14}/>Previous</button><button type="button" disabled={!page||offset+limit>=page.total||loading} onClick={()=>changePage(offset+limit)}>Next<ChevronRight size={14}/></button></div></div>
  <small className="task-directory-help">Priority organizes the list, not the inference queue. Bulk actions apply only to selected rows on this page. Trash preserves execution evidence.</small>
 </section>;
}

export function TaskMetadata({detail,readonly,refresh,onClose}:{detail:Row;readonly:boolean;refresh:()=>void;onClose:()=>void}){
 const [title,setTitle]=useState<string>(detail.task_title||''),[priority,setPriority]=useState<number>(detail.task_priority??1),[tags,setTags]=useState<string>((detail.task_tags||[]).join(', ')),[notes,setNotes]=useState<string>(detail.task_notes||'');
 const [busy,setBusy]=useState(false),[error,setError]=useState('');
 const [editing,setEditing]=useState(false),[revision,setRevision]=useState(detail.task_revision??1);
 function toggleEditor(){if(editing){setEditing(false);return;}setTitle(detail.task_title||'');setPriority(detail.task_priority??1);setTags((detail.task_tags||[]).join(', '));setNotes(detail.task_notes||'');setRevision(detail.task_revision??1);setEditing(true);}
 async function submit(e:FormEvent){e.preventDefault();setBusy(true);setError('');
  try{await api('task-manager/'+detail.id,'PATCH',{title,priority,tags:tags.split(',').map(t=>t.trim()).filter(Boolean),notes,revision});setEditing(false);refresh();}catch(e){setError((e as Error).message);}finally{setBusy(false);}
 }
 async function action(name:'delete'|'archive'|'restore'){
  if(!window.confirm(name==='delete'?'Move this task to recoverable Trash? Its output and history will be retained.':name+' this task?'))return;
  setBusy(true);setError('');try{await api('task-manager/'+detail.id+(name==='delete'?'':'/'+name),name==='delete'?'DELETE':'POST',name==='delete'?undefined:{});onClose();refresh();}catch(e){setError((e as Error).message);}finally{setBusy(false);}
 }
 return <div className="task-metadata settings-content">
  <div className="actions"><strong>{detail.task_title||'Untitled task'}</strong><small>{priorityNames[detail.task_priority??1]} priority{detail.task_archived_at?' · Archived':''}{detail.task_deleted_at?' · Trash':''}</small>{!readonly&&!detail.task_deleted_at&&<button type="button" disabled={busy} onClick={toggleEditor}>{editing?'Close editor':'Edit details'}</button>}
   {!readonly&&terminal(detail)&&<>{!detail.task_deleted_at&&!detail.task_archived_at&&<button type="button" disabled={busy} onClick={()=>void action('archive')}>Archive</button>}{!detail.task_deleted_at&&<button type="button" disabled={busy} onClick={()=>void action('delete')}>Delete task</button>}{(detail.task_deleted_at||detail.task_archived_at)&&<button type="button" disabled={busy} onClick={()=>void action('restore')}>Restore task</button>}</>}
  </div>
  {detail.task_tags?.length>0&&<p>Tags: {detail.task_tags.join(', ')}</p>}{detail.task_notes&&<p>{detail.task_notes}</p>}
  {editing&&<form className="form" onSubmit={submit}><label>Task title<input value={title} maxLength={160} onChange={e=>setTitle(e.target.value)}/></label><label>Priority<select value={priority} onChange={e=>setPriority(Number(e.target.value))}>{priorityNames.map((s,i)=><option key={s} value={i}>{s}</option>)}</select></label><label>Tags (comma separated)<input value={tags} maxLength={600} onChange={e=>setTags(e.target.value)}/></label><label>Notes<textarea rows={3} value={notes} maxLength={4000} onChange={e=>setNotes(e.target.value)}/></label><button type="submit" disabled={busy} className="primary">Save details</button></form>}
  {error&&<div className="error" role="alert">{error}</div>}
 </div>;
}
