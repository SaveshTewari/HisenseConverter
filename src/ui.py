"""
User Interface for HisenseConverter using CustomTkinter with a pure-Tk fallback.
Lightweight design for low-spec hardware; optional drag-and-drop via tkdnd.
"""
import os
import tkinter as tk
import tkinter.ttk as ttk
from tkinter import filedialog, messagebox

try:
    import customtkinter as ctk
    HAS_CTK = True
except ImportError:  # pragma: no cover - depends on environment
    ctk = None
    HAS_CTK = False

from src.compatibility import PRESETS
from src.queue_manager import QueueManager

VIDEO_TYPES = [
    ("Video Files", "*.mp4 *.mkv *.avi *.mov *.m4v *.webm *.ts *.mts *.wmv"),
    ("All Files", "*.*"),
]


class HisenseConverterApp:
    def __init__(self, root):
        self.root = root
        self.root.title("HisenseConverter - Dedicated Hisense 43A6000F Converter")
        self.root.geometry("820x620")
        self.root.minsize(680, 500)

        if HAS_CTK:
            ctk.set_appearance_mode("System")
            ctk.set_default_color_theme("blue")

        self.queue_manager = QueueManager(
            callback_progress=self.on_progress,
            callback_status=self.on_status,
            callback_completed=self.on_completed,
        )
        self.input_files = []
        self.output_dir = os.path.join(os.path.expanduser("~"), "Videos", "Hisense")
        self._build_widgets()
        self._enable_drop_target()

    # ------------------------------------------------------------------ UI
    def _build_widgets(self):
        F = ctk.CTkFrame if HAS_CTK else tk.Frame
        B = ctk.CTkButton if HAS_CTK else tk.Button
        L = ctk.CTkLabel if HAS_CTK else tk.Label
        O = ctk.CTkOptionMenu if HAS_CTK else lambda m, **kw: self._legacy_menu(m, kw)
        T = ctk.CTkTextbox if HAS_CTK else tk.Text

        main = F(self.root)
        main.pack(fill="both", expand=True, padx=12, pady=12)
        self.main = main

        header = L(main, text="Hisense Video Converter",
                   **({"font": ctk.CTkFont(size=20, weight="bold")} if HAS_CTK
                      else {"font": ("TkDefaultFont", 18, "bold")}))
        header.pack(pady=(6, 10))

        subtitle = L(main, text="Optimised output for Hisense 43A6000F (H.264 / AAC / MP4)")
        subtitle.pack()

        files_frame = F(main)
        files_frame.pack(fill="x", padx=8, pady=8)
        B(files_frame, text="Select Videos", command=self.select_files).pack(side="left", padx=4)
        self.lbl_files = L(files_frame, text="No files selected (or drop files here)")
        self.lbl_files.pack(side="left", padx=10)

        out_frame = F(main)
        out_frame.pack(fill="x", padx=8, pady=4)
        B(out_frame, text="Output Folder", command=self.select_output_dir).pack(side="left", padx=4)
        self.lbl_out = L(out_frame, text=self.output_dir)
        self.lbl_out.pack(side="left", padx=10)

        preset_frame = F(main)
        preset_frame.pack(fill="x", padx=8, pady=4)
        L(preset_frame, text="Preset:").pack(side="left", padx=4)
        self.preset_var = tk.StringVar(value="Balanced (Recommended)")
        self.preset_menu = O(
            preset_frame, variable=self.preset_var,
            values=list(PRESETS.keys()),
        )
        if HAS_CTK:
            self.preset_menu.pack(side="left", padx=4)
        else:
            self.preset_menu["menu"].delete(0, "end")
            for name in PRESETS:
                self.preset_menu["menu"].add_command(
                    label=name, command=tk._setit(self.preset_var, name)
                )
            self.preset_menu.pack(side="left", padx=4)

        if HAS_CTK:
            self.progress_bar = ctk.CTkProgressBar(main)
            self.progress_bar.pack(fill="x", padx=8, pady=12)
            self.progress_bar.set(0)
        else:
            self.progress_bar = ttk.Progressbar(main, mode="determinate", maximum=100, value=0)
            self.progress_bar.pack(fill="x", padx=8, pady=12)

        self.lbl_status = L(main, text="Ready")
        self.lbl_status.pack(anchor="w", padx=12, pady=2)

        self.log = T(main, height=10)
        self.log.pack(fill="both", expand=True, padx=8, pady=6)

        controls = F(main)
        controls.pack(fill="x", padx=8, pady=8)
        B(controls, text="Start Conversion", fg_color="green" if HAS_CTK else None,
          command=self.start_conversion).pack(side="left", padx=4)
        B(controls, text="Clear Queue", command=self.clear_queue).pack(side="left", padx=4)
        B(controls, text="Cancel", fg_color="red" if HAS_CTK else None,
          command=self.cancel_conversion).pack(side="left", padx=4)

    def _legacy_menu(self, master, kw):
        var = kw.pop("variable")
        values = kw.pop("values")
        return tk.OptionMenu(master, var, *values)

    def _enable_drop_target(self):
        """Register a tkdnd drop target when the optional extension is present."""
        try:
            self.root.tk.call("package", "require", "tkdnd")
            self.root.drop_target_register("DND_Files")
            self.root.dnd_bind("<<Drop>>", self._on_drop)
        except tk.TclError:
            pass  # Drag-and-drop unavailable; file picker remains fully functional.

    def _on_drop(self, event):
        paths = self.root.tk.splitlist(event.data)
        added = [p for p in paths if os.path.isfile(p)]
        if added:
            self.input_files = added
            self.lbl_files.configure(text=f"{len(self.input_files)} file(s) selected (dropped)")
            self._log(f"Added {len(added)} file(s) via drag-and-drop.")

    # -------------------------------------------------------------- actions
    def select_files(self):
        files = filedialog.askopenfilenames(title="Select Video Files", filetypes=VIDEO_TYPES)
        if files:
            self.input_files = list(files)
            self.lbl_files.configure(text=f"{len(self.input_files)} file(s) selected")

    def select_output_dir(self):
        chosen = filedialog.askdirectory(title="Select Output Folder", initialdir=self.output_dir)
        if chosen:
            self.output_dir = chosen
            self.lbl_out.configure(text=self.output_dir)

    def clear_queue(self):
        self.input_files = []
        self.lbl_files.configure(text="No files selected (or drop files here)")
        self._log("Queue cleared.")

    def start_conversion(self):
        if not self.input_files:
            messagebox.showwarning("Warning", "Please select at least one video file first.")
            return
        os.makedirs(self.output_dir, exist_ok=True)
        preset = self.preset_var.get()
        for src in self.input_files:
            base = os.path.splitext(os.path.basename(src))[0]
            dst = os.path.join(self.output_dir, f"{base}_hisense.mp4")
            self.queue_manager.add_task(src, dst, preset)
        self.queue_manager.start()
        self._log(f"Queued {len(self.input_files)} file(s) for conversion.")

    def cancel_conversion(self):
        self.queue_manager.stop()
        self._log("Cancellation requested.")

    # ------------------------------------------------------------ callbacks
    def on_progress(self, progress, line):
        self.root.after(0, lambda: self._update_progress(progress, line))

    def _update_progress(self, progress, line):
        if HAS_CTK:
            self.progress_bar.set(progress)
        else:
            self.progress_bar["value"] = progress * 100
        self._log(line)

    def on_status(self, msg):
        self.root.after(0, lambda: self.lbl_status.configure(text=msg))

    def on_completed(self, task):
        self.root.after(0, lambda: self._log(f"{task['output']} -> {task['status']}"))

    def _log(self, msg):
        self.log.insert("end", f"{msg}\n")
        self.log.see("end")
