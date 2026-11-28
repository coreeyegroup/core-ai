#!/usr/bin/env python3
"""Expose original offline MCP package tools only after an exact reviewed fixture passes."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import uuid

import manager
import package_runtime

MAX_ARGUMENTS=16000
MAX_RESULT=2*1024*1024
MAX_SCHEMA=32000
VERSIONS={"2024-11-05","2025-03-26","2025-06-18","2025-11-25","2026-07-28"}

def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=True,allow_nan=False)

def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()

def implementation():
    return digest([hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                   hashlib.sha256(Path(package_runtime.__file__).read_bytes()).hexdigest()])

def arguments(value):
    if not isinstance(value,dict) or len(canonical(value).encode())>MAX_ARGUMENTS:
        raise ValueError("Expected one bounded JSON argument object")
    return value

def review(root,package,tool,fixture,expected):
    if package not in package_runtime.RECIPES or not isinstance(tool,str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}",tool):
        raise ValueError("Choose an installed package and advertised tool")
    if not isinstance(expected,str) or not expected.strip() or len(expected)>500:
        raise ValueError("Provide a bounded expected result marker")
    fixture=arguments(fixture)
    row=next((x for x in package_runtime.evidence(root) if x["id"]==package and x["state"]=="built-offline-smoke-passed"),None)
    if not row or tool not in row.get("tools",[]):
        raise ValueError("Package build or tool discovery not qualified")
    return {"schema":1,"adapter":"mcp-stdio","package":package,"repository":row["repo"],
            "commit":row["commit"],"image":row["image"],"package_report":row["report_id"],
            "tool":tool,"fixture":fixture,"expected_contains":expected,"implementation":implementation(),
            "network":"none","timeout":90}

def recipe_id(plan):
    return "mcp-"+plan["package"]+"-"+digest(plan)[:24]

def call_peer(peer,tool,args,expected_schema=None):
    hello=peer.request("initialize",{"protocolVersion":"2025-11-25","capabilities":{},
        "clientInfo":{"name":"core-ai-repository-adapter","version":"1.0.0"}})
    if hello.get("protocolVersion") not in VERSIONS:
        raise ValueError("Unsupported MCP protocol")
    peer.send({"jsonrpc":"2.0","method":"notifications/initialized"})
    # Follow upstream pagination; no tool can be invoked until its schema is discovered.
    cursor=None;seen=set();matches=[]
    for _ in range(20):
        page=peer.request("tools/list",{"cursor":cursor} if cursor else {})
        tools=page.get("tools")
        if not isinstance(tools,list):raise ValueError("Invalid MCP inventory")
        matches.extend(x for x in tools if isinstance(x,dict) and x.get("name")==tool)
        cursor=page.get("nextCursor")
        if not cursor:break
        if not isinstance(cursor,str) or len(cursor)>1000 or cursor in seen:raise ValueError("Invalid MCP cursor")
        seen.add(cursor)
    else:raise ValueError("MCP inventory exceeds pagination limit")
    if len(matches)!=1:raise ValueError("Expected a unique advertised MCP tool")
    schema=matches[0].get("inputSchema")
    if not isinstance(schema,dict) or schema.get("type")!="object" or len(canonical(schema))>MAX_SCHEMA:
        raise ValueError("Unsupported MCP input schema")
    if expected_schema is not None and expected_schema!=schema:
        raise ValueError("Tool schema changed; review again")
    result=peer.request("tools/call",{"name":tool,"arguments":arguments(args)})
    if result.get("isError") or not (isinstance(result.get("content"),list) or "structuredContent" in result):
        raise ValueError("Original MCP tool failed")
    if len(canonical(result).encode())>MAX_RESULT:raise ValueError("MCP result exceeds limit")
    return schema,result

def invoke(root,plan,args,*,container=None,signal=None,expected_schema=None):
    # Recheck the source/build receipt and exact image before starting upstream code.
    if plan!=review(root,plan["package"],plan["tool"],plan["fixture"],plan["expected_contains"]):
        raise ValueError("Reviewed package changed")
    p=package_runtime.plan(root,plan["package"])
    name=container or "core-ai-lab-mcp-"+uuid.uuid4().hex
    with subprocess.Popen(package_runtime.container_command(p,plan["image"],name),
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL) as proc:
        try:
            peer=package_runtime.Stdio(proc,plan["timeout"],stop=signal)
            return call_peer(peer,plan["tool"],args,expected_schema)
        finally:
            if proc.stdin:proc.stdin.close()
            try:proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                try:subprocess.run(["docker","kill",name],timeout=15,check=False,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                finally:proc.kill();proc.wait(timeout=5)

def qualify(root,plan,approved):
    if digest(plan)!=approved or plan!=review(root,plan["package"],plan["tool"],plan["fixture"],plan["expected_contains"]):
        raise ValueError("Exact reviewed digest required")
    schema,result=invoke(root,plan,plan["fixture"])
    if plan["expected_contains"] not in json.dumps(result,ensure_ascii=False):
        raise ValueError("Original tool result did not match the fixture assertion")
    record={"plan":plan,"approval":approved,"schema":schema,"result_digest":digest(result),"state":"fixture-passed"}
    path=manager.safe_path(root,"reports","repository-mcp",recipe_id(plan)+".json")
    # Preserve existing evidence; identical requalification is idempotent.
    if path.exists():
        if path.is_symlink() or path.stat().st_size>256*1024:raise ValueError("Invalid receipt path")
        old=json.loads(path.read_text())
        if any(old.get(k)!=record[k] for k in ("plan","approval","schema","state")):
            raise ValueError("Existing receipt differs; review another version")
    else:manager.write_new(path,record)
    return {"id":recipe_id(plan),"state":"fixture-passed","tool":plan["tool"],"report":path.stem}

def receipts(root,packages=None):
    rows=package_runtime.evidence(root) if packages is None else packages
    current={x["id"]:x for x in rows if x["state"]=="built-offline-smoke-passed"}
    folder=manager.safe_path(root,"reports","repository-mcp")
    if not folder.is_dir():return
    for path in sorted(folder.glob("mcp-*.json"))[:500]:
        try:
            if not path.is_file() or path.is_symlink() or path.stat().st_size>256*1024:continue
            record=json.loads(path.read_text());p=record["plan"]
            row=current.get(p["package"])
            if not row or p["schema"]!=1 or p["implementation"]!=implementation():continue
            if (row["repo"],row["commit"],row["image"],row["report_id"])!=(p["repository"],p["commit"],p["image"],p["package_report"]):continue
            if p["tool"] not in row["tools"] or p["adapter"]!="mcp-stdio" or p["network"]!="none":continue
            if p["timeout"]!=90 or record["state"]!="fixture-passed" or record["approval"]!=digest(p) or path.stem!=recipe_id(p):continue
            if not isinstance(record["schema"],dict) or record["schema"].get("type")!="object":continue
            if not re.fullmatch(r"[0-9a-f]{64}",record["result_digest"]):continue
            yield record
        except (OSError,ValueError,TypeError,KeyError,AttributeError):continue

def catalog(root,packages=None):
    return [{"id":recipe_id(p),"repository":p["repository"],"commit":p["commit"],"image":p["image"],
        "runtime":p["package"],"fields":["MCP argument object"],"example":[p["fixture"]],"extensions":[],
        "output_file":False,"mode":"offline-mcp","scope":"Original "+p["tool"]+"; reviewed fixture only",
        "state":"qualified-receipt","tool":p["tool"],"input_schema":r["schema"],
        "package_report":p["package_report"]} for r in receipts(root,packages) for p in [r["plan"]]]

def execute(root,recipe,values,expected_commit=None,expected_image=None,*,container=None,signal=None):
    record=next((r for r in receipts(root) if recipe_id(r["plan"])==recipe),None)
    if record is None:raise ValueError("Original MCP tool is not currently qualified")
    p=record["plan"]
    if expected_commit is not None and expected_commit!=p["commit"] or expected_image is not None and expected_image!=p["image"]:
        raise ValueError("Queued MCP source or image changed")
    if not isinstance(values,list) or len(values)!=1:raise ValueError("Supply one JSON argument object")
    args=arguments(values[0])
    schema,result=invoke(root,p,args,container=container,signal=signal,expected_schema=record["schema"])
    if schema!=record["schema"]:raise ValueError("Original MCP tool schema changed")
    return {"repository":p["repository"],"commit":p["commit"],"image":p["image"],"result":result,
            "file":None,"provenance":"offline-native-mcp","tool":p["tool"]}

def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--root",type=Path,default=Path.home()/"core-ai-lab")
    sub=cli.add_subparsers(dest="action",required=True)
    for action in ("review","qualify"):
        cmd=sub.add_parser(action)
        cmd.add_argument("package",choices=package_runtime.RECIPES)
        cmd.add_argument("tool")
        cmd.add_argument("--fixture",required=True,help="JSON object; use synthetic, non-sensitive data")
        cmd.add_argument("--expect",required=True,help="Expected nonempty marker in actual upstream result")
        if action=="qualify":cmd.add_argument("--approve",required=True)
    sub.add_parser("status")
    a=cli.parse_args()
    if a.action=="status":print(json.dumps(catalog(a.root),indent=2));return
    p=review(a.root,a.package,a.tool,json.loads(a.fixture),a.expect)
    if a.action=="review":print(json.dumps(p,indent=2));print("Approval digest:",digest(p));return
    print(json.dumps(qualify(a.root,p,a.approve),indent=2))

if __name__=="__main__":
    try:main()
    except (ValueError,OSError,KeyError,TypeError,subprocess.SubprocessError):
        print("STOP: Original MCP qualification rejected or failed. Check exact plan, inputs and installed package.",file=sys.stderr)
        sys.exit(1)
