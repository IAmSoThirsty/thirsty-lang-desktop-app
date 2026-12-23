"""Actual Tk desktop widgets and optional Linux tray bridge."""
from __future__ import annotations

import queue
import sqlite3
from threading import Thread

from .store import NotesError


def create_root():
    try:
        import tkinter as tk
        root=tk.Tk(className="ThirstyNotes")
    except (ImportError,RuntimeError) as exc:
        raise NotesError("tk_unavailable") from exc
    except tk.TclError as exc:
        raise NotesError("desktop_display_unavailable") from exc
    root.title("Thirsty Notes")
    root.geometry("900x570")
    root.minsize(640,420)
    return root


class Desktop:
    def __init__(self,root,store):
        import tkinter as tk
        from tkinter import filedialog, messagebox, ttk

        self.root,self.store=root,store
        self.dialogs,self.box=filedialog,messagebox
        self.current=None
        self.clean=("","")
        self.rows=[]
        self.queued=queue.SimpleQueue()
        self.tray=None
        self.closing=False
        self.status=tk.StringVar(value="Offline · Private workspace")
        self.query=tk.StringVar()
        self.title=tk.StringVar()
        shell=ttk.Frame(root,padding=12)
        shell.pack(fill=tk.BOTH,expand=True)
        shell.columnconfigure(1,weight=1)
        shell.rowconfigure(1,weight=1)
        tools=ttk.Frame(shell)
        tools.grid(row=0,column=0,columnspan=2,sticky="ew",pady=(0,8))
        for label,handler in (("New",self.new),("Save",self.save),("Import",self.import_),
                              ("Export",self.export),("Backup",self.backup),("Restore",self.restore)):
            ttk.Button(tools,text=label,command=handler).pack(side=tk.LEFT,padx=(0,4))
        left=ttk.Frame(shell)
        left.grid(row=1,column=0,sticky="ns",padx=(0,12))
        ttk.Label(left,text="Search notes").pack(anchor="w")
        search=ttk.Entry(left,textvariable=self.query)
        search.pack(fill=tk.X)
        search.bind("<Return>",lambda _: self.refresh())
        ttk.Button(left,text="Search",command=self.refresh).pack(fill=tk.X,pady=4)
        list_frame=ttk.Frame(left)
        list_frame.pack(fill=tk.BOTH,expand=True)
        self.index=tk.Listbox(list_frame,width=24,exportselection=False)
        ybar=ttk.Scrollbar(list_frame,command=self.index.yview)
        self.index.configure(yscrollcommand=ybar.set)
        self.index.pack(side=tk.LEFT,fill=tk.BOTH,expand=True)
        ybar.pack(side=tk.RIGHT,fill=tk.Y)
        self.index.bind("<<ListboxSelect>>",self.select)
        right=ttk.Frame(shell)
        right.grid(row=1,column=1,sticky="nsew")
        ttk.Label(right,text="Title").pack(anchor="w")
        self.title_entry=ttk.Entry(right,textvariable=self.title)
        self.title_entry.pack(fill=tk.X,pady=(0,8))
        ttk.Label(right,text="Note").pack(anchor="w")
        body_frame=ttk.Frame(right)
        body_frame.pack(fill=tk.BOTH,expand=True)
        self.body=tk.Text(body_frame,wrap="word",undo=True)
        scrollbar=ttk.Scrollbar(body_frame,command=self.body.yview)
        self.body.configure(yscrollcommand=scrollbar.set)
        self.body.pack(side=tk.LEFT,fill=tk.BOTH,expand=True)
        scrollbar.pack(side=tk.RIGHT,fill=tk.Y)
        ttk.Label(shell,textvariable=self.status,anchor="w").grid(row=2,column=0,columnspan=2,sticky="ew",pady=(8,0))
        root.protocol("WM_DELETE_WINDOW",self.close)
        root.bind("<Control-s>",lambda _: self.save())
        root.bind("<Control-n>",lambda _: self.new())
        root.after(120,self.poll_tray)
        self.refresh()
        self.title_entry.focus_set()

    def apply(self,call):
        try:
            return call()
        except (NotesError,OSError,sqlite3.Error) as exc:
            detail=str(exc).replace("_"," ") if isinstance(exc,NotesError) else "Local storage is unavailable"
            self.status.set(detail[0:1].upper()+detail[1:]+".")
            return None

    def refresh(self):
        result=self.apply(lambda:self.store.search(self.query.get()))
        if result is None:
            return
        self.rows=result
        self.index.delete(0,"end")
        for note in self.rows:
            self.index.insert("end",note["title"])

    def read_editor(self):
        return self.title.get(),self.body.get("1.0","end-1c")

    def edit(self,note=None):
        self.current=note
        self.clean=(note["title"],note["body"]) if note else ("","")
        self.title.set(self.clean[0])
        self.body.delete("1.0","end")
        self.body.insert("1.0",self.clean[1])
        self.status.set("Note opened." if note else "New local note.")

    def can_leave(self):
        return (self.read_editor()==self.clean or
                self.box.askyesno("Discard changes?","Discard the unsaved changes in this editor?",parent=self.root))

    def select(self,_=None):
        selected=self.index.curselection()
        if not selected or not self.can_leave():
            return
        note=self.apply(lambda:self.store.get(self.rows[selected[0]]["id"]))
        if note:
            self.edit(note)

    def new(self):
        if self.can_leave():
            self.edit()
            self.title_entry.focus_set()

    def save(self):
        title,body=self.read_editor()
        args={} if self.current is None else {"note_id":self.current["id"],"rev":self.current["rev"]}
        note=self.apply(lambda:self.store.write_note(title,body,**args))
        if note:
            self.edit(note)
            self.refresh()
            self.status.set("Saved locally.")
        return "break"

    def import_(self):
        if not self.can_leave():
            return
        path=self.dialogs.askopenfilename(parent=self.root,title="Import one Thirsty note")
        if path and self.box.askyesno("Allow file read?",f"Read this one file?\n\n{path}",parent=self.root):
            note=self.apply(lambda:self.store.import_note(path,path))
            if note:
                self.edit(note)
                self.refresh()
                self.status.set("Imported as a new note.")

    def export(self):
        if self.current is None or self.read_editor()!=self.clean:
            self.status.set("Save the note before exporting.")
            return
        path=self.dialogs.asksaveasfilename(parent=self.root,title="Export note without overwriting",
                                           defaultextension=".json",confirmoverwrite=False)
        if path and self.box.askyesno("Allow file write?",f"Write a new note file at this exact path?\n\n{path}",parent=self.root):
            def action():
                self.store.export_note(self.current["id"],path,path)
                return True
            if self.apply(action):
                self.status.set("Exported a new file.")

    def backup(self):
        if self.box.askyesno("Local recovery copy","Replace the recovery copy with the current saved workspace?",
                            parent=self.root):
            def action():
                self.store.backup(True)
                return True
            if self.apply(action):
                self.status.set("Recovery copy updated.")

    def restore(self):
        if not self.can_leave():
            return
        if self.box.askyesno("Restore recovery copy","Replace the current saved workspace with its recovery copy?",
                            parent=self.root):
            def action():
                self.store.restore(True)
                self.store.open_database()
                return True
            if self.apply(action):
                self.edit()
                self.refresh()
                self.status.set("Workspace restored.")
            elif self.store.conn is None:
                self.apply(self.store.open_database)

    def enable_tray(self):
        def worker():
            try:
                import pystray
                from PIL import Image, ImageDraw
                icon_image=Image.new("RGBA",(48,48),(0,0,0,0))
                draw=ImageDraw.Draw(icon_image)
                draw.rounded_rectangle((4,4,43,43),radius=8,fill="#213354")
                for y in (15,23,31):
                    draw.line((12,y,36,y),fill="#dcecff",width=2)
                self.tray=pystray.Icon("tl-notes",icon_image,"Thirsty Notes",pystray.Menu(
                    pystray.MenuItem("Show Notes",lambda *_:self.queued.put("show"),default=True),
                    pystray.MenuItem("Quit",lambda *_:self.queued.put("quit"))))
                self.tray.run()
            except Exception:
                self.queued.put("tray_failed")
        Thread(target=worker,daemon=True,name="notes-tray").start()

    def poll_tray(self):
        try:
            while True:
                event=self.queued.get_nowait()
                if event=="show":
                    self.root.deiconify()
                    self.root.lift()
                elif event=="quit":
                    self.close()
                else:
                    self.status.set("System tray unavailable; the desktop app is still usable.")
        except queue.Empty:
            pass
        if not self.closing:
            self.root.after(120,self.poll_tray)

    def close(self):
        if self.can_leave():
            self.closing=True
            if self.tray is not None:
                self.tray.stop()
            self.root.quit()


def launch(root,store,use_tray=False):
    ui=Desktop(root,store)
    if use_tray:
        ui.enable_tray()
    root.mainloop()
    return 0
