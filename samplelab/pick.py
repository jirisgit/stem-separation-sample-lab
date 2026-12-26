"""Native open dialog in its own process: prints the chosen paths, one per line."""
import sys
import tkinter as tk
from tkinter import filedialog

from .store import AUDIO, VIDEO

root = tk.Tk()
root.withdraw()
root.attributes("-topmost", True)
if sys.argv[1] == "files":
    every = " ".join(f"*{x}" for x in sorted(AUDIO | VIDEO))
    picked = filedialog.askopenfilenames(parent=root, title="Add recordings",
                                         filetypes=[("Audio and video", every), ("All files", "*.*")])
else:
    title = "Choose the sample folder" if sys.argv[1] == "library" else "Add a folder of recordings"
    picked = [filedialog.askdirectory(parent=root, title=title)]
print("\n".join(p for p in picked if p))
