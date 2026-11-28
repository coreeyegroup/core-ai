import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"lab"))
import repository_mcp as m

class RepositoryMcpTests(unittest.TestCase):
    def fixture(self):
        return {"id":"trading-skills","repo":"staskh/trading_skills","commit":"a"*40,
                "image":"sha256:"+"b"*64,"report_id":"c"*32,"state":"built-offline-smoke-passed",
                "tools":["get_version"]}
    def test_review_is_pinned_and_rejects_unknown_tools(self):
        with patch.object(m.package_runtime,"evidence",return_value=[self.fixture()]):
            plan=m.review(Path("/tmp"),"trading-skills","get_version",{},"0.29.1")
            self.assertEqual(plan["image"],self.fixture()["image"])
            self.assertEqual(plan["tool"],"get_version")
            self.assertTrue(m.recipe_id(plan).startswith("mcp-trading-skills-"))
            with self.assertRaises(ValueError):m.review(Path("/tmp"),"trading-skills","not-listed",{},"ok")
            with self.assertRaises(ValueError):m.review(Path("/tmp"),"trading-skills","get_version",{},"")
    def test_qualification_and_catalog_require_actual_fixture_result(self):
        schema={"type":"object","properties":{},"additionalProperties":False}
        with tempfile.TemporaryDirectory() as tmp,patch.object(m.package_runtime,"evidence",return_value=[self.fixture()]):
            root=Path(tmp)
            plan=m.review(root,"trading-skills","get_version",{},"0.29.1")
            digest=m.digest(plan)
            with patch.object(m,"invoke",return_value=(schema,{"content":[{"type":"text","text":"wrong"}]})):
                with self.assertRaises(ValueError):m.qualify(root,plan,digest)
                self.assertEqual(m.catalog(root),[])
            with patch.object(m,"invoke",return_value=(schema,{"content":[{"type":"text","text":"0.29.1"}]})):
                with self.assertRaises(ValueError):m.qualify(root,plan,"bad")
                m.qualify(root,plan,digest)
                rows=m.catalog(root)
                self.assertEqual(len(rows),1)
                self.assertEqual(rows[0]["state"],"qualified-receipt")
                self.assertEqual(rows[0]["example"],[{}])
                result=m.execute(root,rows[0]["id"],[{}],plan["commit"],plan["image"])
                self.assertIn("0.29.1",json.dumps(result["result"]))
                with self.assertRaises(ValueError):m.execute(root,rows[0]["id"],[{}],"bad",plan["image"])
            with patch.object(m,"invoke",return_value=({"type":"object","required":["new"]},{"content":[{"type":"text","text":"0.29.1"}]})):
                with self.assertRaises(ValueError):m.execute(root,rows[0]["id"],[{}],plan["commit"],plan["image"])
            with patch.object(m.package_runtime,"evidence",return_value=[]):
                self.assertEqual(m.catalog(root),[])
    def test_real_stdio_fixture_calls_original_method(self):
        import subprocess
        code="""import json,sys
for line in sys.stdin:
 r=json.loads(line)
 if 'id' not in r: continue
 method=r['method']
 result={'protocolVersion':'2025-11-25'} if method=='initialize' else {'tools':[{'name':'get_version','inputSchema':{'type':'object'}}]} if method=='tools/list' else {'content':[{'type':'text','text':'original result'}]}
 print(json.dumps({'jsonrpc':'2.0','id':r['id'],'result':result}),flush=True)
"""
        with subprocess.Popen([sys.executable,"-u","-c",code],stdin=subprocess.PIPE,stdout=subprocess.PIPE) as proc:
            try:
                peer=m.package_runtime.Stdio(proc,3)
                schema,result=m.call_peer(peer,"get_version",{})
                self.assertEqual(schema,{"type":"object"})
                self.assertEqual(result["content"][0]["text"],"original result")
            finally:
                proc.stdin.close();proc.wait(timeout=3)

if __name__=="__main__":unittest.main()
