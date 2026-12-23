"""Clean Linux integration tests using the real CLI and runtime."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from tl_desktop.store import DB, RECOVERY, Gate, Store

APP=([str(Path(sys.executable).parent/"tl-notes")] if os.environ.get("NOTES_INSTALLED")
     else [sys.executable,"-m","tl_desktop.cli"])


class Verify(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.ws=self.root/"ws"
        self.ws.mkdir(mode=0o700)

    def app(self,*args,code=0,receipts=False):
        call=[*APP,"--workspace",str(self.ws)]
        if receipts:
            call.append("--receipts")
        result=subprocess.run([*call,*map(str,args)],capture_output=True,check=False,timeout=120)
        self.assertEqual(result.returncode,code,result.stderr)
        return (json.loads(result.stdout) if result.stdout else None,
                result.stderr.decode("utf-8"))

    def v1(self, hostile=False):
        with sqlite3.connect(self.ws/DB) as c:
            c.execute("CREATE TABLE notes(id TEXT PRIMARY KEY,title TEXT NOT NULL,body TEXT NOT NULL)")
            c.execute("INSERT INTO notes VALUES(?,?,?)",("a"*32,"Old notebook","still readable"))
            if hostile:
                c.execute("CREATE TABLE audit(dummy INTEGER)")
            c.execute("PRAGMA user_version=1")

    def test_01_lifecycle(self):
        made,err=self.app("create","  Field Notes  ","Value: 5%.",receipts=True)
        self.assertEqual(made["title"],"Field Notes")
        final=json.loads(err.splitlines()[-1])
        self.assertTrue(final["audit_ref"])
        self.assertEqual(final["effect_state"],"COMMITTED")
        found,_=self.app("search","5%")
        self.assertEqual([r["id"] for r in found],[made["id"]])
        missing,_=self.app("search","_")
        self.assertEqual(missing,[])
        updated,_=self.app("update",made["id"],1,"New title","Fresh body")
        self.assertEqual(updated["rev"],2)
        self.assertEqual(self.app("get",made["id"])[0],updated)
        _,reason=self.app("update",made["id"],1,"Stale","Should not commit",code=2)
        self.assertIn("revision_conflict",reason)
        self.assertEqual(self.app("get",made["id"])[0]["body"],"Fresh body")

    def test_02_runtime_denial_and_audit_failure(self):
        _,err=self.app("create"," ","secret",code=2,receipts=True)
        denied=json.loads(err.splitlines()[-2])
        self.assertEqual((denied["verdict"],denied["effect_state"]),("DENY","NOT_EXECUTED"))
        with sqlite3.connect(self.ws/DB) as c:
            c.execute("CREATE TRIGGER fail_audit BEFORE INSERT ON audit BEGIN SELECT RAISE(ABORT,'fixture'); END")
        _,err=self.app("create","Valid","Do not persist",code=2)
        self.assertIn("transaction_rolled_back",err)
        with sqlite3.connect(self.ws/DB) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM notes").fetchone()[0],0)
            self.assertEqual(c.execute("SELECT count(*) FROM audit").fetchone()[0],0)

    def test_03_external_file_approval(self):
        note,_=self.app("create","Export title","Body")
        path=self.root/"sample.json"
        _,deny=self.app("export-file",note["id"],path,code=2,receipts=True)
        self.assertIn('"verdict":"DENY"',deny)
        self.assertFalse(path.exists())
        _,deny=self.app("export-file",note["id"],path,"--approve-file",self.root/"different",code=2)
        self.assertIn("approval_required",deny)
        self.assertFalse(path.exists())
        self.app("export-file",note["id"],path,"--approve-file",path)
        raw=path.read_bytes()
        self.assertEqual(json.loads(raw)["schema"],"TL-NOTE-1")
        self.app("export-file",note["id"],path,"--approve-file",path,code=2)
        self.assertEqual(path.read_bytes(),raw)
        self.app("import-file",path,code=2)
        imported,_=self.app("import-file",path,"--approve-file",path)
        self.assertNotEqual(imported["id"],note["id"])
        self.assertEqual(imported["body"],"Body")

    def test_04_symlink_and_lock(self):
        with Store(self.ws,Gate()):
            _,err=self.app("search",code=2)
            self.assertIn("workspace_locked",err)
        outside=self.root/"original"
        outside.write_text("unchanged")
        link=self.root/"link"
        link.symlink_to(outside)
        _,err=self.app("import-file",link,"--approve-file",link,code=2)
        self.assertIn("import_failed",err)
        self.assertEqual(outside.read_text(),"unchanged")
        self.assertEqual(self.app("search")[0],[])

    def test_05_offline_schema_migration_and_restore(self):
        self.v1()
        info,_=self.app("check-update")
        self.assertEqual(info["status"],"migration_available")
        self.assertFalse((self.ws/RECOVERY).exists())
        status,_=self.app("migrate")
        self.assertEqual(status["local_schema"],2)
        self.assertTrue((self.ws/RECOVERY).is_file())
        self.assertEqual(self.app("get","a"*32)[0]["rev"],1)
        new,_=self.app("create","Current","Unbacked current data")
        self.app("restore",code=2)
        self.assertEqual(self.app("get",new["id"])[0]["title"],"Current")
        self.app("restore","--approve")
        self.assertEqual(self.app("check-update")[0]["local_schema"],1)
        self.assertEqual(self.app("get","a"*32)[0]["body"],"still readable")
        self.app("get",new["id"],code=2)

    def test_06_failed_schema_rollback(self):
        self.v1(hostile=True)
        _,err=self.app("migrate",code=2)
        self.assertIn("migration_failed_recovery_retained",err)
        self.assertTrue((self.ws/RECOVERY).exists())
        for db in (self.ws/DB,self.ws/RECOVERY):
            with sqlite3.connect(db) as c:
                self.assertEqual(c.execute("PRAGMA user_version").fetchone()[0],1)
                self.assertEqual(len(c.execute("PRAGMA table_info(notes)").fetchall()),3)
                self.assertEqual(c.execute("SELECT title FROM notes").fetchone()[0],"Old notebook")

    def test_07_package_boundaries_and_registration(self):
        register,_=self.app("register")
        self.assertEqual(register["schema"],"HAP-1")
        capabilities={x["capability_id"]:x for x in register["declared_capabilities"]}
        self.assertEqual(capabilities["notes.export"]["effect_class"],"write")
        self.assertEqual(capabilities["notes.import"]["resource_selector"],"operator-selected-file")
        if not os.environ.get("DISPLAY"):
            _,err=self.app("gui",code=2)
            self.assertIn("desktop_display_unavailable",err)
            self.assertFalse((self.ws/DB).exists())


if __name__=="__main__":
    unittest.main(verbosity=2)
