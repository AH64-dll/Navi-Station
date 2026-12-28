import json
import tempfile
import tkinter as tk
from pathlib import Path
from unittest.mock import patch
import control
import ui

with tempfile.TemporaryDirectory() as tmp, patch.object(control, "ROOT", Path(tmp)), patch.object(control, "require_storage"):
    root = tk.Tk()
    def check():
        buttons = {w.cget("text"):w for bar in root.winfo_children()
                   for w in bar.winfo_children() if isinstance(w, tk.Button)}
        buttons["Settings"].invoke()
        dialog = next(w for w in root.winfo_children() if isinstance(w, tk.Toplevel))
        fields = [w for w in dialog.winfo_children() if isinstance(w, tk.Entry)]
        for field, value in zip(fields, ("14","7")):
            field.delete(0, "end")
            field.insert(0, value)
        next(w for w in dialog.winfo_children() if type(w) is tk.Button).invoke()
        assert control.commands(["settings"])["max_gib"] == 14
        buttons["Settings"].invoke()
        dialog = next(w for w in root.winfo_children() if isinstance(w, tk.Toplevel))
        assert [w.get() for w in dialog.winfo_children() if isinstance(w, tk.Entry)] == ["14","7"]
        root.ok = True
        root.destroy()
    root.after(350, check)
    root.after(6000, root.quit)
    with patch.object(tk,"Tk",return_value=root):
        ui.show(lambda args: json.dumps(control.commands(args)))
    assert root.ok
    print("Settings save/reopen passed")
