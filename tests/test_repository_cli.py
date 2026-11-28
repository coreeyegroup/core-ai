import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"lab"))
import repository_cli as c

def descriptor():
    return {"schema":1,"repository":"example/original","commit":"a"*40,
            "image":"sha256:"+"b"*64,"name":"Original calculation",
            "argv":["python3","calculate.py",{"parameter":0},{"parameter":1}],
            "parameters":[{"name":"value","type":"number"},{"name":"label","type":"string"}],
            "fixture":[2,"example"],"expect":"result","timeout":30}

class RepositoryCliTests(unittest.TestCase):
    def test_fixed_argv_and_typed_input(self):
        p=c.validate(descriptor())
        self.assertEqual(c.command_plan(p,[3,"a; echo unexpected"])["steps"],
                         [["python3","calculate.py","3","a; echo unexpected"]])
        for bad in ([True,"x"],[3],["3","x"],[3,"\x00"],[3,{}]):
            with self.assertRaises(ValueError):c.command_plan(p,bad)
        for argv in ([{"parameter":0},"x"],["python",{"parameter":1}],["sh","-c",{"parameter":1}],["python","-c",{"parameter":1}]):
            with self.assertRaises(ValueError):c.validate({**p,"argv":argv})
    def test_exact_receipt_and_catalog(self):
        p=c.validate(descriptor())
        with tempfile.TemporaryDirectory() as temp,patch.object(c,"verify_runtime"),patch.object(c,"invoke") as invoke:
            root=Path(temp)
            invoke.return_value={"text":"wrong"}
            with self.assertRaises(ValueError):c.qualify(root,p,c.digest(p))
            self.assertEqual(c.catalog(root),[])
            invoke.return_value={"result":7}
            with self.assertRaises(ValueError):c.qualify(root,p,"wrong")
            c.qualify(root,p,c.digest(p))
            row=c.catalog(root)[0]
            self.assertEqual(row["id"],c.recipe_id(p))
            self.assertEqual(row["state"],"qualified-receipt")
            self.assertEqual(c.execute(root,row["id"],[3,"x"],p["commit"],p["image"])["result"],{"result":7})
            with self.assertRaises(ValueError):c.execute(root,row["id"],[3,"x"],"bad",p["image"])
            with patch.object(c,"verify_runtime",side_effect=ValueError("runtime changed")):
                self.assertEqual(c.catalog(root),[])
    def test_real_command_plan_retains_isolation(self):
        p=c.validate(descriptor())
        cmd=c.manager.docker_args(Path("/fixture"),c.command_plan(p,[2,"x"]),"fixture")
        self.assertIn("--network=none",cmd)
        self.assertIn("--read-only",cmd)
        self.assertNotIn("docker.sock",str(cmd))

if __name__=="__main__":unittest.main()
