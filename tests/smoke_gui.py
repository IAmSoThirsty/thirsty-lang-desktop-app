"""Optional display smoke: real Tk map, entry, widget command and re-open."""
from pathlib import Path
import tempfile
from tkinter import ttk

from tl_desktop.store import Gate, Store
from tl_desktop.ui import Desktop, create_root

with tempfile.TemporaryDirectory() as temp:
    root=create_root()
    try:
        with Store(Path(temp),Gate()) as store:
            ui=Desktop(root,store)
            root.update()
            assert root.winfo_ismapped()
            assert root.winfo_width()>=640
            assert ui.title_entry.winfo_ismapped() and ui.body.winfo_ismapped()
            ui.title_entry.insert(0,"Verified from the Tk widget")
            ui.body.insert("1.0","Body entered through the actual Text widget")
            def children(parent):
                for widget in parent.winfo_children():
                    yield widget
                    yield from children(widget)
            save=next(w for w in children(root) if isinstance(w,ttk.Button) and w.cget("text")=="Save")
            save.invoke()
            root.update()
            ui.index.selection_set(0)
            ui.index.event_generate("<<ListboxSelect>>")
            root.update()
            assert ui.current["title"]=="Verified from the Tk widget"
            assert store.get(ui.current["id"])["body"]=="Body entered through the actual Text widget"
            print("PASS mapped real desktop window and saved/reopened using real Tk widgets")
    finally:
        root.destroy()
