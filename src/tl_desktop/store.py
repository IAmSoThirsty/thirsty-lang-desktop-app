"""Bounded Linux storage and a Thirsty-Lang decision boundary."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import stat
import subprocess
import uuid

HERE = Path(__file__).resolve().parent
DB = "notes.sqlite3"
RECOVERY = "recovery.sqlite3"
MAX_DB = 32 * 1024 * 1024
MAX_FILE = 65_536
SCHEMA = 2
CAPS = {"open":"write","read":"read","search":"read","create":"write","update":"write",
        "export":"write","import":"read","backup":"write","restore":"write","migrate":"write"}
NOTE_FORMAT = "TL-NOTE-1"


class NotesError(Exception):
    """Stable user-visible error or denial reason."""


def digest(data):
    return hashlib.sha256(data).hexdigest()


def wire(body):
    return json.dumps(body,sort_keys=True,separators=(",",":"),ensure_ascii=True,
                      allow_nan=False).encode("ascii")


def unique(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate field")
        obj[key] = value
    return obj


def decode(raw):
    return json.loads(raw.decode("utf-8"),object_pairs_hook=unique)


def safe_text(value):
    return isinstance(value,str) and all(
        char in "\n\t" or 32 <= ord(char) < 127 or 160 <= ord(char) < 0xD800
        or 0xE000 <= ord(char) <= 0x10FFFF for char in value)


def valid_id(value):
    return isinstance(value,str) and re.fullmatch(r"[0-9a-f]{32}",value) is not None


def exact_path(path):
    raw = os.fspath(path)
    if not raw.startswith("/") or raw != str(Path(raw)) or not safe_text(raw):
        raise NotesError("unsafe_path")
    if any(p in {".",".."} for p in raw.split("/")[1:]) or len(raw) > 4096:
        raise NotesError("unsafe_path")
    if "\n" in raw or "\t" in raw or Path(raw).name in {"",DB,RECOVERY,".tl-notes.lock"}:
        raise NotesError("unsafe_path")
    return Path(raw)


def child_dir(path):
    """Open each absolute component without following symlinks."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open("/",flags)
    try:
        for part in path.parts[1:]:
            if part in {".",".."}:
                raise NotesError("unsafe_path")
            new_fd = os.open(part,flags,dir_fd=fd)
            os.close(fd)
            fd = new_fd
        return fd
    except BaseException:
        os.close(fd)
        raise


def check_file(st, cap):
    if (not stat.S_ISREG(st.st_mode) or st.st_nlink != 1
            or st.st_uid != os.getuid() or st.st_mode & 0o022 or not 0 <= st.st_size <= cap):
        raise NotesError("unsafe_file")


def run(argv, data=b""):
    try:
        return subprocess.run(argv,input=data,capture_output=True,timeout=30,check=False)
    except (OSError,subprocess.TimeoutExpired) as exc:
        raise NotesError("runtime_unavailable") from exc


class Gate:
    def __init__(self, callback=None):
        self.callback = callback
        self.program = HERE / "rules.thirsty"
        self.policy = HERE / "rules.tarl"
        binary = shutil.which("thirsty")
        if binary is None:
            raise NotesError("runtime_unavailable")
        version = run([binary,"--version"])
        if version.returncode or version.stderr or version.stdout != b"Thirsty-Lang 0.9.25\n":
            raise NotesError("runtime_version_mismatch")
        self.binary = binary
        self.adapter_hash = digest(Path(__file__).read_bytes())
        self.policy_hash = digest(self.policy.read_bytes())

    def authorize(self, op, **facts):
        if op not in CAPS:
            raise NotesError("unknown_operation")
        payload = wire({"op":op,**facts})
        if len(payload) >= MAX_FILE:
            raise NotesError("input_limit")
        result = run([self.binary,"run","--policy",str(self.policy),
                      "--authority","desktop-notes","--max-stdin-bytes",str(MAX_FILE),
                      "--max-stdout-bytes","2048","--max-steps","12000",str(self.program)],
                     payload+b"\n")
        try:
            if result.returncode or result.stderr:
                raise ValueError
            answer = decode(result.stdout)
            if (type(answer) is not dict or set(answer)-{"action","reason","title"}
                    or answer["action"] not in {"deny",op} or not isinstance(answer["reason"],str)):
                raise ValueError
            if answer["action"] == op and answer["reason"] != "approved":
                raise ValueError
            if op in {"create","update"} and answer["action"] == op:
                if not isinstance(answer.get("title"),str) or not 1 <= len(answer["title"]) <= 100:
                    raise ValueError
        except (ValueError,KeyError,TypeError) as exc:
            raise NotesError("runtime_decision_invalid") from exc
        ticket = {
            "schema":"HAP-1","request_id":uuid.uuid4().hex,"adapter_id":"tl-notes",
            "capability_id":"notes."+op,"action":CAPS[op],
            "canonical_resource":"operator-selected-file" if op in {"import","export"} else "private-notes-workspace",
            "authority_ref":"exact-file-selection" if facts.get("exact_file_grant") else
                ("none" if op in {"import","export"} else "local-workspace"),
            "adapter_sha256":self.adapter_hash,"input_sha256":digest(payload),
            "policy_sha256":self.policy_hash,"decided_at_utc":datetime.now(timezone.utc).isoformat(),
            "verdict":"DENY" if answer["action"] == "deny" else "ALLOW",
            "reason_code":answer["reason"],"effect_state":"NOT_EXECUTED","audit_ref":None,
        }
        if ticket["verdict"] == "DENY":
            self.finish(ticket,"NOT_EXECUTED")
            raise NotesError(answer["reason"])
        return answer,ticket

    def finish(self,ticket,outcome,reason=None,audit_ref=None):
        if self.callback is not None:
            self.callback({**ticket,"effect_state":outcome,
                           "reason_code":reason or ticket["reason_code"],"audit_ref":audit_ref})

    def registration(self):
        return {
            "schema":"HAP-1","adapter_id":"tl-notes","adapter_version":"0.1.0",
            "host_profile":"linux-offline-desktop","owner":"Thirsty's Projects LLC",
            "adapter_sha256":self.adapter_hash,
            "declared_capabilities":[
                {"capability_id":"notes."+op,"action":effect,"resource_selector":
                 "operator-selected-file" if op in {"import","export"} else "private-notes-workspace",
                 "input_schema_ref":"contracts/workspace.md","output_schema_ref":"contracts/workspace.md",
                 "max_bytes":MAX_FILE,"timeout_ms":30000,"effect_class":effect}
                for op,effect in CAPS.items()],
        }


def connection(path, ro=False):
    uri = Path(path).as_uri()
    conn = sqlite3.connect(uri + ("?mode=ro" if ro else "?mode=rw"),uri=True,
                           timeout=2,isolation_level=None)
    conn.row_factory = sqlite3.Row
    return conn


@contextmanager
def writing(conn):
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


class Store:
    def __init__(self, root, gate, *, open_db=True):
        self.gate = gate
        self.root = Path(root).absolute()
        self.fd = self.lock = self.conn = None
        if not hasattr(os,"O_NOFOLLOW") or not Path("/proc/self/fd").is_dir():
            raise NotesError("linux_required")
        _, ticket = gate.authorize("open",valid_workspace=all(p!=".." for p in self.root.parts))
        try:
            self.fd = child_dir(self.root)
            st = os.fstat(self.fd)
            if st.st_uid != os.getuid() or st.st_mode & 0o077:
                raise NotesError("workspace_must_be_private")
            self.lock = os.open(".tl-notes.lock",os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,
                                0o600,dir_fd=self.fd)
            check_file(os.fstat(self.lock),0)
            try:
                fcntl.flock(self.lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise NotesError("workspace_locked") from exc
            if open_db:
                self.open_database()
        except BaseException:
            gate.finish(ticket,"FAILED","workspace_unavailable")
            self.close()
            raise
        gate.finish(ticket,"COMMITTED")

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        if self.conn is not None:
            self.conn.close()
            self.conn = None
        if self.lock is not None:
            os.close(self.lock)
            self.lock = None
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    def dbpath(self, name):
        return Path(f"/proc/self/fd/{self.fd}",name)

    def check_internal(self, name, optional=False):
        try:
            check_file(os.stat(name,dir_fd=self.fd,follow_symlinks=False),MAX_DB)
        except FileNotFoundError:
            if optional:
                return False
            raise
        return True

    def open_database(self):
        if not self.check_internal(DB,optional=True):
            descriptor = os.open(DB,os.O_WRONLY|os.O_EXCL|os.O_CREAT|os.O_NOFOLLOW,0o600,dir_fd=self.fd)
            os.close(descriptor)
        for sidecar in (DB+"-journal",DB+"-shm",DB+"-wal"):
            self.check_internal(sidecar,optional=True)
        self.conn = connection(self.dbpath(DB))
        version = self.conn.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            if self.conn.execute("SELECT count(*) FROM sqlite_master").fetchone()[0]:
                raise NotesError("unsupported_schema")
            with writing(self.conn):
                self.conn.execute("CREATE TABLE notes(id TEXT PRIMARY KEY,title TEXT NOT NULL,body TEXT NOT NULL,rev INTEGER NOT NULL CHECK(rev>=1))")
                self.conn.execute("CREATE TABLE audit(request_id TEXT PRIMARY KEY, op TEXT NOT NULL, note_id TEXT NOT NULL)")
                self.conn.execute("PRAGMA user_version=2")
        elif version == 1:
            self.migrate()
        elif version != SCHEMA:
            raise NotesError("unsupported_schema")
        self.conn.execute("SELECT id,title,body,rev FROM notes LIMIT 0")
        self.conn.execute("SELECT request_id,op,note_id FROM audit LIMIT 0")

    def snapshot(self, source, dest):
        self.check_internal(dest,optional=True)
        temp = ".recovery-"+secrets.token_hex(12)
        descriptor = os.open(temp,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600,dir_fd=self.fd)
        os.close(descriptor)
        try:
            target=connection(self.dbpath(temp))
            try:
                source.backup(target)
                if target.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok":
                    raise NotesError("backup_invalid")
            finally:
                target.close()
            fd=os.open(temp,os.O_RDONLY|os.O_NOFOLLOW,dir_fd=self.fd)
            try:
                check_file(os.fstat(fd),MAX_DB)
                os.fsync(fd)
            finally:
                os.close(fd)
            os.replace(temp,dest,src_dir_fd=self.fd,dst_dir_fd=self.fd)
            try:
                os.fsync(self.fd)
            except OSError as exc:
                raise NotesError("snapshot_durability_unknown") from exc
        finally:
            try:
                os.unlink(temp,dir_fd=self.fd)
            except FileNotFoundError:
                pass

    def migrate(self):
        _,ticket=self.gate.authorize("migrate",from_schema=1,to_schema=2)
        try:
            self.snapshot(self.conn,RECOVERY)
            with writing(self.conn):
                self.conn.execute("ALTER TABLE notes ADD COLUMN rev INTEGER NOT NULL DEFAULT 1 CHECK(rev>=1)")
                self.conn.execute("CREATE TABLE audit(request_id TEXT PRIMARY KEY, op TEXT NOT NULL, note_id TEXT NOT NULL)")
                self.conn.execute("PRAGMA user_version=2")
        except (sqlite3.Error,OSError,NotesError) as exc:
            self.gate.finish(ticket,"FAILED","migration_failed")
            raise NotesError("migration_failed_recovery_retained") from exc
        self.gate.finish(ticket,"COMMITTED")

    def backup(self, approved):
        _,ticket=self.gate.authorize("backup",approved=approved)
        try:
            self.snapshot(self.conn,RECOVERY)
        except (OSError,NotesError,sqlite3.Error) as exc:
            self.gate.finish(ticket,"UNKNOWN" if str(exc)=="snapshot_durability_unknown" else "FAILED","backup_failed")
            raise NotesError("backup_failed") from exc
        self.gate.finish(ticket,"COMMITTED")

    def restore(self, approved):
        _,ticket=self.gate.authorize("restore",approved=approved)
        backup=None
        try:
            self.check_internal(RECOVERY)
            for name in (RECOVERY+"-journal",RECOVERY+"-shm",RECOVERY+"-wal"):
                if self.check_internal(name,optional=True):
                    raise NotesError("backup_not_quiescent")
            backup=connection(self.dbpath(RECOVERY),ro=True)
            version=backup.execute("PRAGMA user_version").fetchone()[0]
            if version not in {1,2} or backup.execute("PRAGMA quick_check(1)").fetchone()[0]!="ok":
                raise NotesError("backup_invalid")
            backup.execute("SELECT id,title,body FROM notes LIMIT 0")
            if version==2:
                backup.execute("SELECT rev FROM notes LIMIT 0")
                backup.execute("SELECT request_id,op,note_id FROM audit LIMIT 0")
            if self.conn is not None:
                self.conn.close()
                self.conn=None
            for name in (DB+"-journal",DB+"-shm",DB+"-wal"):
                if self.check_internal(name,optional=True):
                    raise NotesError("database_not_quiescent")
            self.snapshot(backup,DB)
        except (OSError,NotesError,sqlite3.Error) as exc:
            self.gate.finish(ticket,"UNKNOWN" if str(exc)=="snapshot_durability_unknown" else "FAILED","restore_failed")
            raise NotesError("restore_failed") from exc
        finally:
            if backup is not None:
                backup.close()
        self.gate.finish(ticket,"COMMITTED")

    def record(self,ticket,note_id):
        self.conn.execute("INSERT INTO audit(request_id,op,note_id) VALUES(?,?,?)",
                          (ticket["request_id"],ticket["capability_id"],note_id))

    def write_note(self,title,body,*,note_id=None,rev=None):
        op = "create" if note_id is None else "update"
        reply,ticket=self.gate.authorize(op,title=title,body=body,valid_id=valid_id(note_id),rev=rev,
            safe_encoding=safe_text(title) and safe_text(body))
        try:
            with writing(self.conn):
                if op=="create":
                    note_id=uuid.uuid4().hex
                    new_rev=1
                    self.conn.execute("INSERT INTO notes(id,title,body,rev) VALUES(?,?,?,?)",
                                      (note_id,reply["title"],body,new_rev))
                else:
                    cursor=self.conn.execute("UPDATE notes SET title=?,body=?,rev=rev+1 WHERE id=? AND rev=?",
                                             (reply["title"],body,note_id,rev))
                    if cursor.rowcount!=1:
                        raise NotesError("revision_conflict")
                    new_rev=rev+1
                self.record(ticket,note_id)
        except (sqlite3.Error,NotesError) as exc:
            reason=str(exc) if isinstance(exc,NotesError) else "transaction_rolled_back"
            self.gate.finish(ticket,"FAILED",reason)
            raise NotesError(reason) from exc
        self.gate.finish(ticket,"COMMITTED",audit_ref=ticket["request_id"])
        return {"id":note_id,"title":reply["title"],"body":body,"rev":new_rev}

    def get(self,note_id):
        _,ticket=self.gate.authorize("read",valid_id=valid_id(note_id))
        row=self.conn.execute("SELECT id,title,body,rev FROM notes WHERE id=?",(note_id,)).fetchone()
        if row is None:
            self.gate.finish(ticket,"FAILED","note_not_found")
            raise NotesError("note_not_found")
        self.gate.finish(ticket,"COMMITTED")
        return dict(row)

    def search(self,query=""):
        _,ticket=self.gate.authorize("search",query=query,safe_encoding=safe_text(query))
        # SQLite instr treats %, _ and quotes as ordinary text, not a wildcard or SQL.
        result=self.conn.execute(
            "SELECT id,title,rev FROM notes WHERE instr(lower(title),lower(?))>0 "
            "OR instr(lower(body),lower(?))>0 ORDER BY lower(title),id LIMIT 100",(query,query))
        self.gate.finish(ticket,"COMMITTED")
        return [dict(row) for row in result]

    def file_ticket(self,op,path,grant,note_id=None):
        prepared=None
        try:
            prepared=exact_path(path)
        except NotesError:
            pass
        actual=digest(os.fsencode(prepared)) if prepared is not None else "invalid"
        expected=digest(os.fsencode(grant)) if grant is not None else ""
        _,ticket=self.gate.authorize(op,exact_file_grant=actual==expected,safe_path=prepared is not None,
                                     valid_id=valid_id(note_id),path_sha256=actual,grant_sha256=expected)
        if prepared is None or actual!=expected:
            raise NotesError("approval_required")
        return prepared,ticket

    def export_note(self,note_id,target,grant):
        path,ticket=self.file_ticket("export",target,grant,note_id)
        parent=None
        temp=".tl-export-"+secrets.token_hex(12)
        temp_created=False
        exported=False
        try:
            note=self.get(note_id)
            raw=wire({"schema":NOTE_FORMAT,"title":note["title"],"body":note["body"]})+b"\n"
            if len(raw)>MAX_FILE:
                raise NotesError("external_file_limit")
            parent=child_dir(path.parent)
            descriptor=os.open(temp,os.O_CREAT|os.O_WRONLY|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=parent)
            temp_created=True
            with os.fdopen(descriptor,"wb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            # link never overwrites an already-existing destination, even after a race.
            os.link(temp,path.name,src_dir_fd=parent,dst_dir_fd=parent,follow_symlinks=False)
            exported=True
            os.unlink(temp,dir_fd=parent)
            temp_created=False
            os.fsync(parent)
        except (OSError,NotesError) as exc:
            self.gate.finish(ticket,"UNKNOWN" if exported else "FAILED","export_failed")
            reason="export_durability_unknown" if exported else "export_failed"
            raise NotesError(reason) from exc
        finally:
            if parent is not None:
                if temp_created:
                    try:
                        os.unlink(temp,dir_fd=parent)
                    except OSError:
                        pass
                os.close(parent)
        self.gate.finish(ticket,"COMMITTED")

    def import_note(self,target,grant):
        path,ticket=self.file_ticket("import",target,grant)
        parent=None
        try:
            parent=child_dir(path.parent)
            descriptor=os.open(path.name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=parent)
            with os.fdopen(descriptor,"rb") as stream:
                check_file(os.fstat(stream.fileno()),MAX_FILE)
                raw=stream.read(MAX_FILE+1)
            if len(raw)>MAX_FILE:
                raise NotesError("external_file_limit")
            note=decode(raw)
            if type(note) is not dict or note.keys()!={"schema","title","body"} or note["schema"]!=NOTE_FORMAT:
                raise NotesError("invalid_external_note")
            result=self.write_note(note["title"],note["body"])
        except (OSError,NotesError,ValueError,RecursionError) as exc:
            self.gate.finish(ticket,"FAILED","import_failed")
            raise NotesError("import_failed") from exc
        finally:
            if parent is not None:
                os.close(parent)
        self.gate.finish(ticket,"COMMITTED")
        return result
