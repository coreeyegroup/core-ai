#!/usr/bin/env python3
"""Repository-neutral offline command adapter. No model-supplied command or installation."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time
import uuid

import manager

MAX_OUTPUT=2*1024*1024
MAX_PARAMS=24

def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=True,allow_nan=False)

def implementation():
    return hashlib.sha256(Path(__file__).read_bytes()+Path(manager.__file__).read_bytes()).hexdigest()

def digest(plan):
    return hashlib.sha256(canonical({"plan":plan,"implementation":implementation()}).encode()).hexdigest()

def recipe_id(plan):
    return "cli-"+digest(plan)[:32]

def checked_values(parameters,values):
    if not isinstance(values,list) or len(values)!=len(parameters):
        raise ValueError("Supply exactly the reviewed positional values")
    out=[]
    for p,value in zip(parameters,values):
        kind=p["type"]
        if kind=="string":
            if not isinstance(value,str) or not value or len(value)>2000 or "\x00" in value or value.startswith("-"):
                raise ValueError("Invalid text argument; leading flags are not permitted")
            out.append(value)
        elif kind=="integer":
            if type(value) is not int or abs(value)>10**15:raise ValueError("Invalid integer argument")
            out.append(str(value))
        elif kind=="number":
            if type(value) not in (int,float) or not math.isfinite(value) or abs(value)>10**15:raise ValueError("Invalid numeric argument")
            out.append(str(value))
        else:
            if type(value) is not bool:raise ValueError("Invalid boolean argument")
            out.append("true" if value else "false")
    return out

def validate(p):
    if not isinstance(p,dict) or set(p)!={"schema","repository","commit","image","name","argv","parameters","fixture","expect","timeout"} or p["schema"]!=1:
        raise ValueError("Invalid repository command descriptor")
    manager.valid(p["repository"],p["commit"])
    if not isinstance(p["image"],str) or not manager.IMAGE.fullmatch(p["image"]):
        raise ValueError("Use exact local image ID")
    for key,limit in (("name",160),("expect",500)):
        if not isinstance(p[key],str) or not p[key].strip() or len(p[key])>limit:raise ValueError("Invalid descriptor text")
    if type(p["timeout"]) is not int or not 1<=p["timeout"]<=120:raise ValueError("Deadline must be 1–120 seconds")
    params=p["parameters"]
    if not isinstance(params,list) or len(params)>MAX_PARAMS:raise ValueError("Invalid parameter count")
    for param in params:
        if not isinstance(param,dict) or set(param)!={"name","type"} or not isinstance(param["name"],str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}",param["name"]) or param["type"] not in ("string","integer","number","boolean"):
            raise ValueError("Invalid parameter descriptor")
    if len({x["name"] for x in params})!=len(params):raise ValueError("Duplicate parameter name")
    argv=p["argv"]
    if not isinstance(argv,list) or not 1<=len(argv)<=32 or not isinstance(argv[0],str):raise ValueError("Executable must be fixed")
    placeholders=[]
    dynamic=False
    # Disallow parameterized shell/interpreter source, dynamic executable, script or module.
    interpreters=("python","pypy","node","bun","deno","ruby","perl","php","lua","bash","dash","zsh","sh","pwsh","powershell","cmd")
    base=Path(argv[0]).name.lower()
    interpreter=any(base.startswith(x) for x in interpreters)
    # For interpreters require a fixed script/module before any parameter and reject eval switches.
    for index,item in enumerate(argv):
        if isinstance(item,str):
            if not item or len(item)>2000 or "\x00" in item:raise ValueError("Invalid fixed argument")
            if interpreter and (item in ("-c","-e","-r","--eval","--print","-Command","/c") or item.startswith("--eval=")):
                raise ValueError("Interpreter eval is outside the command adapter")
        elif isinstance(item,dict) and set(item)=={"parameter"} and type(item["parameter"]) is int and 0<=item["parameter"]<len(params):
            if index==0 or interpreter and (index==1 or (index==2 and argv[1]=="-m")):
                raise ValueError("Script/module identity must be fixed")
            placeholders.append(item["parameter"]);dynamic=True
        else:raise ValueError("Invalid argument template")
    if sorted(set(placeholders))!=list(range(len(params))):raise ValueError("Each reviewed parameter must appear in argv")
    checked_values(params,p["fixture"])
    if len(canonical(p))>64000:raise ValueError("Descriptor too large")
    return p

def command_plan(plan,values):
    validate(plan)
    args=checked_values(plan["parameters"],values)
    argv=[item if isinstance(item,str) else args[item["parameter"]] for item in plan["argv"]]
    return manager.validate_plan({"repo":plan["repository"],"commit":plan["commit"],"image":plan["image"],"steps":[argv],"timeout":plan["timeout"]})

def verify_runtime(root,plan):
    source=manager.source(root,plan["repository"],plan["commit"])
    manager.verify(source,plan["commit"])
    image=subprocess.check_output(["docker","image","inspect","--format","{{.Id}}",plan["image"]],timeout=15,text=True,stderr=subprocess.DEVNULL).strip()
    if image!=plan["image"]:raise ValueError("Exact local image unavailable")
    return source

def invoke(root,plan,values,*,container=None,signal=None):
    source=verify_runtime(root,plan)
    name=container or "core-ai-lab-cli-"+uuid.uuid4().hex
    cmd=manager.docker_args(source,command_plan(plan,values),name)
    stop=signal or threading.Event()
    deadline=time.monotonic()+plan["timeout"]
    with tempfile.TemporaryFile() as out,tempfile.TemporaryFile() as err:
        with subprocess.Popen(["prlimit","--fsize="+str(MAX_OUTPUT+1),"--",*cmd],stdout=out,stderr=err) as proc:
            try:
                while proc.poll() is None:
                    if stop.is_set() or time.monotonic()>=deadline:raise ValueError("Command cancelled or deadline exceeded")
                    stop.wait(.1)
                if proc.returncode!=0:raise ValueError("Original command returned nonzero exit status")
                if out.seek(0,2)>MAX_OUTPUT:raise ValueError("Original command result too large")
                out.seek(0);raw=out.read().decode("utf-8")
                try:return json.loads(raw)
                except ValueError:return {"text":raw}
            finally:
                if proc.poll() is None:
                    proc.kill();proc.wait(timeout=5)
                    subprocess.run(["docker","kill",name],timeout=15,check=False,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

def qualify(root,p,approved):
    validate(p)
    if approved!=digest(p):raise ValueError("Exact reviewed digest required")
    verify_runtime(root,p)
    result=invoke(root,p,p["fixture"])
    if p["expect"] not in json.dumps(result,ensure_ascii=False):raise ValueError("Original command result did not match fixture assertion")
    path=manager.safe_path(root,"reports","repository-cli",recipe_id(p)+".json")
    record={"plan":p,"approval":approved,"result_digest":hashlib.sha256(canonical(result).encode()).hexdigest(),"state":"fixture-passed"}
    if path.exists():
        if path.is_symlink() or path.stat().st_size>128*1024:raise ValueError("Invalid receipt")
        old=json.loads(path.read_text())
        if any(old.get(k)!=record[k] for k in ("plan","approval","state")):raise ValueError("Existing receipt differs")
    else:manager.write_new(path,record)
    return {"id":recipe_id(p),"state":"fixture-passed","repository":p["repository"],"report":path.stem}

def receipts(root):
    folder=manager.safe_path(root,"reports","repository-cli")
    if not folder.is_dir():return
    for path in sorted(folder.glob("cli-*.json"))[:500]:
        try:
            if not path.is_file() or path.is_symlink() or path.stat().st_size>128*1024:continue
            record=json.loads(path.read_text());p=validate(record["plan"])
            if record["state"]!="fixture-passed" or record["approval"]!=digest(p) or path.stem!=recipe_id(p) or not re.fullmatch(r"[0-9a-f]{64}",record["result_digest"]):continue
            verify_runtime(root,p)
            yield p
        except (OSError,ValueError,TypeError,KeyError,OverflowError,subprocess.SubprocessError):continue

def catalog(root):
    return [{"id":recipe_id(p),"repository":p["repository"],"commit":p["commit"],"image":p["image"],"runtime":p["image"],
        "fields":[x["name"] for x in p["parameters"]],"example":p["fixture"],"extensions":[],"output_file":False,
        "mode":"offline-cli","scope":"Original reviewed command: "+p["name"]+"; fixture-qualified only","state":"qualified-receipt",
        "tool":p["name"],"input_schema":{"parameters":p["parameters"]}} for p in receipts(root)]

def execute(root,recipe,values,expected_commit=None,expected_image=None,*,container=None,signal=None):
    plan=next((p for p in receipts(root) if recipe_id(p)==recipe),None)
    if plan is None:raise ValueError("Original command is not currently qualified")
    if expected_commit is not None and expected_commit!=plan["commit"] or expected_image is not None and expected_image!=plan["image"]:
        raise ValueError("Queued command version changed")
    result=invoke(root,plan,values,container=container,signal=signal)
    return {"repository":plan["repository"],"commit":plan["commit"],"image":plan["image"],"result":result,
        "file":None,"provenance":"offline-native-cli","tool":plan["name"]}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,default=Path.home()/"core-ai-lab")
    sub=parser.add_subparsers(dest="action",required=True)
    for action in ("review","qualify"):
        q=sub.add_parser(action);q.add_argument("descriptor",type=Path)
        if action=="qualify":q.add_argument("--approve",required=True)
    sub.add_parser("status")
    a=parser.parse_args()
    if a.action=="status":print(json.dumps(catalog(a.root),indent=2));return
    p=validate(json.loads(a.descriptor.read_text()))
    verify_runtime(a.root,p)
    if a.action=="review":print(json.dumps(p,indent=2));print("Approval digest:",digest(p));return
    print(json.dumps(qualify(a.root,p,a.approve),indent=2))

if __name__=="__main__":
    try:main()
    except (ValueError,OSError,KeyError,TypeError,OverflowError,subprocess.SubprocessError):
        print("STOP: Original CLI qualification rejected or failed. Review exact source, image, command and fixture.",file=sys.stderr)
        sys.exit(1)
