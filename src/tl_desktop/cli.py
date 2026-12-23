"""Desktop and terminal entry points share a single governed store."""
from __future__ import annotations

import argparse
from importlib.metadata import version
from pathlib import Path
import sqlite3
import sys

from .store import DB, SCHEMA, Gate, NotesError, Store, connection, wire


def write_json(data, file=sys.stdout):
    print(wire(data).decode(),file=file)


def parser():
    p=argparse.ArgumentParser(description="Offline desktop notes. Linux workspace and Thirsty-Lang 0.9.25 required.")
    p.add_argument("--workspace",type=Path,help="An existing private directory (mode 700).")
    p.add_argument("--receipts",action="store_true",help="Emit HAP-1 results on stderr.")
    sub=p.add_subparsers(dest="op",required=True)
    sub.add_parser("register",help="Display the host capability registration.")
    gui=sub.add_parser("gui",help="Open the Tk desktop app.")
    gui.add_argument("--tray",action="store_true",help="Enable the optional native system tray integration.")
    for action in ("create","update"):
        s=sub.add_parser(action)
        if action=="update":
            s.add_argument("id")
            s.add_argument("revision",type=int)
        s.add_argument("title")
        s.add_argument("body")
    sub.add_parser("get").add_argument("id")
    sub.add_parser("search").add_argument("query",nargs="?",default="")
    for action in ("import","export"):
        s=sub.add_parser(action+"-file")
        if action=="export":
            s.add_argument("id")
        s.add_argument("file",help="Exact absolute path, no symlink or parent component.")
        s.add_argument("--approve-file",metavar="SAME_ABSOLUTE_PATH")
    for action in ("backup","restore"):
        sub.add_parser(action).add_argument("--approve",action="store_true")
    sub.add_parser("check-update",help="Check local format and installed version without network or migration.")
    sub.add_parser("migrate",help="Apply a supported local storage-format migration with a recovery copy.")
    return p


def update_status(store):
    if not store.check_internal(DB,optional=True):
        state="new_workspace"
        schema=None
    else:
        conn=connection(store.dbpath(DB),ro=True)
        try:
            schema=conn.execute("PRAGMA user_version").fetchone()[0]
        finally:
            conn.close()
        state={0:"uninitialized",1:"migration_available",SCHEMA:"current"}.get(schema,"unsupported")
    try:
        app=version("tl-desktop-notes")
    except Exception:
        app="0.1.0"
    return {"app_version":app,"local_schema":schema,"supported_schema":SCHEMA,"status":state}


def main(ar=None):
    p=parser()
    args=p.parse_args(ar)
    if args.op!="register" and args.workspace is None:
        p.error("--workspace is required")
    # GUI availability is checked before opening or creating database files.
    gui_root=None
    try:
        if args.op=="gui":
            from .ui import create_root
            gui_root=create_root()
        gate=Gate((lambda item: write_json(item,sys.stderr)) if args.receipts else None)
        if args.op=="register":
            write_json(gate.registration())
            return 0
        with Store(args.workspace,gate,open_db=args.op not in {"restore","check-update"}) as store:
            if args.op=="gui":
                from .ui import launch
                return launch(gui_root,store,args.tray)
            if args.op=="create":
                value=store.write_note(args.title,args.body)
            elif args.op=="update":
                value=store.write_note(args.title,args.body,note_id=args.id,rev=args.revision)
            elif args.op=="get":
                value=store.get(args.id)
            elif args.op=="search":
                value=store.search(args.query)
            elif args.op=="import-file":
                value=store.import_note(args.file,args.approve_file)
            elif args.op=="export-file":
                store.export_note(args.id,args.file,args.approve_file)
                value={"status":"exported"}
            elif args.op=="backup":
                store.backup(args.approve)
                value={"status":"backed_up"}
            elif args.op=="restore":
                store.restore(args.approve)
                value={"status":"restored"}
            else:
                value=update_status(store)
            write_json(value)
        return 0
    except (NotesError,sqlite3.Error,OSError) as exc:
        reason=str(exc) if isinstance(exc,NotesError) else "local_io_failed"
        print(f"Notes: {reason}.",file=sys.stderr)
        return 2
    finally:
        if gui_root is not None:
            gui_root.destroy()


if __name__=="__main__":
    raise SystemExit(main())
