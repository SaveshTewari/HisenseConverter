"""
User Interface for HisenseConverter using CustomTkinter with a pure-Tk fallback.

Worker-thread callbacks are placed on a thread-safe queue and consumed by the
Tk main thread.  The UI never calls Tk directly from the conversion worker.
"""
from __future__ import annotations

import os
import queue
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
    MAX_LOG_LINES = 3000

    def __init__(self, root):
        self.root = root
        self.root.title("HisenseConverter - Dedicated Hisense 43A6000F Converter")
        self.root.geometry("820x620")
        self.root.minsize(680, 500)

        if HAS_CTK:
            ctk.set_appearance_mode("System")
            ctk.set_default_color_theme("blue")

        self._events = queue.Queue()
        self._closing = False
        self._poll_id = None
        self._last_logged_percent = -1
        self._progress_indeterminate = False

        self.input_files = []
        self.output_dir = os.path.join(os.path.expanduser("~"), "Videos", "Hisense")
        self.queue_manager = QueueManager(
            callback_progress=self.on_progress,
            callback_status=self.on_status,
            callback_completed=self.on_completed,
            callback_finished=self.on_finished,
        )
        self._build_widgets()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._set_running(False)
        self._poll_id = self.root.after(100, self._poll_events)

    # ------------------------------------------------------------------ widgets
    def _button(self, parent, text, command, accent=None):
        if HAS_CTK:
            kwargs = {"fg_color": accent} if accent else {}
            return ctk.CTkButton(parent, text=text, command=command, **kwargs)
        kwargs = {"bg": accent} if accent else {}
        return tk.Button(parent, text=text, command=command, **kwargs)

    def _build_widgets(self):
        frame_factory = ctk.CTkFrame if HAS_CTK else tk.Frame
        label_factory = ctk.CTkLabel if HAS_CTK else tk.Label
        text_factory = ctk.CTkTextbox if HAS_CTK else tk.Text

        main = frame_factory(self.root)
        main.pack(fill="both", expand=True, padx=12, pady=12)
        self.main = main

        header = label_factory(
            main,
            text="Hisense Video Converter",
            **({"font": ctk.CTkFont(size=20, weight="bold")} if HAS_CTK
               else {"font": ("TkDefaultFont", 18, "bold")}),
        )
        header.pack(pady=(6, 10))

        subtitle = label_factory(main, text="Optimised output for Hisense 43A6000F (H.264 / AAC / MP4)")
        subtitle.pack()

        files_frame = frame_factory(main)
        files_frame.pack(fill="x", padx=8, pady=8)
        self.btn_select = self._button(files_frame, "Select Videos", self.select_files)
        self.btn_select.pack(side="left", padx=4)
        self.lbl_files = label_factory(files_frame, text="No files selected")
        self.lbl_files.pack(side="left", padx=10)

        out_frame = frame_factory(main)
        out_frame.pack(fill="x", padx=8, pady=4)
        self.btn_output = self._button(out_frame, "Output Folder", self.select_output_dir)
        self.btn_output.pack(side="left", padx=4)
        self.lbl_out = label_factory(out_frame, text=self.output_dir)
        self.lbl_out.pack(side="left", padx=10)

        preset_frame = frame_factory(main)
        preset_frame.pack(fill="x", padx=8, pady=4)
        label_factory(preset_frame, text="Preset:").pack(side="left", padx=4)
        self.preset_var = tk.StringVar(value="Balanced (Recommended)")
        if HAS_CTK:
            self.preset_menu = ctk.CTkOptionMenu(
                preset_frame, variable=self.preset_var, values=list(PRESETS.keys())
            )
        else:
            self.preset_menu = tk.OptionMenu(
                preset_frame, self.preset_var, *PRESETS.keys()
            )
        self.preset_menu.pack(side="left", padx=4)

        if HAS_CTK:
            self.progress_bar = ctk.CTkProgressBar(main)
            self.progress_bar.pack(fill="x", padx=8, pady=12)
            self.progress_bar.set(0)
        else:
            self.progress_bar = ttk.Progressbar(main, mode="determinate", maximum=100, value=0)
            self.progress_bar.pack(fill="x", padx=8, pady=12)

        self.lbl_status = label_factory(main, text="Ready")
        self.lbl_status.pack(anchor="w", padx=12, pady=2)

        self.log = text_factory(main, height=10)
        self.log.pack(fill="both", expand=True, padx=8, pady=6)

        controls = frame_factory(main)
        controls.pack(fill="x", padx=8, pady=8)
        self.btn_start = self._button(
            controls, "Start Conversion", self.start_conversion, accent="green"
        )
        self.btn_start.pack(side="left", padx=4)
        self.btn_clear = self._button(controls, "Clear Queue", self.clear_queue)
        self.btn_clear.pack(side="left", padx=4)
        self.btn_cancel = self._button(
            controls, "Cancel", self.cancel_conversion, accent="red"
        )
        self.btn_cancel.pack(side="left", padx=4)

    # -------------------------------------------------------------- actions
    def select_files(self):
        if self.queue_manager.is_running:
            return
        files = filedialog.askopenfilenames(title="Select Video Files", filetypes=VIDEO_TYPES)
        if files:
            self.input_files = list(files)
            self.lbl_files.configure(text=f"{len(self.input_files)} file(s) selected")

    def select_output_dir(self):
        if self.queue_manager.is_running:
            return
        chosen = filedialog.askdirectory(title="Select Output Folder", initialdir=self.output_dir)
        if chosen:
            self.output_dir = chosen
            self.lbl_out.configure(text=self.output_dir)

    def clear_queue(self):
        cleared = self.queue_manager.clear_pending()
        if not self.queue_manager.is_running:
            self.input_files = []
            self.lbl_files.configure(text="No files selected")
        if cleared:
            self._append_log(f"Cleared {len(cleared)} pending job(s).")
        else:
            self._append_log("Selection cleared." if not self.queue_manager.is_running
                             else "No pending jobs to clear.")

    def start_conversion(self):
        if self.queue_manager.is_running:
            return
        if not self.input_files:
            messagebox.showwarning("Warning", "Please select at least one video file first.")
            return

        try:
            os.makedirs(self.output_dir, exist_ok=True)
        except OSError as exc:
            messagebox.showerror("Output Folder", f"Could not create the output folder:\n{exc}")
            return

        selected = list(self.input_files)
        preset = self.preset_var.get()
        added = 0
        for src in selected:
            base = os.path.splitext(os.path.basename(src))[0]
            dst = os.path.join(self.output_dir, f"{base}_hisense.mp4")
            if not self.queue_manager.add_task(src, dst, preset):
                break
            added += 1

        if added != len(selected) or not self.queue_manager.start():
            self.queue_manager.clear_pending()
            self.input_files = selected
            self.lbl_files.configure(text=f"{len(selected)} file(s) selected")
            self._append_log("Could not start the queue; the queue may already be running.")
            return

        self.input_files = []
        self.lbl_files.configure(text=f"Queued {len(selected)} file(s).")
        self._set_running(True)
        self.lbl_status.configure(text="Queue started")
        self._append_log(f"Queued {len(selected)} file(s) for conversion.")
        self._append_log("Existing outputs are never overwritten; collisions get a numeric suffix.")

    def cancel_conversion(self):
        if not self.queue_manager.is_running:
            self._append_log("No active conversion to cancel.")
            return
        dropped = self.queue_manager.stop()
        self.btn_cancel.configure(state="disabled")
        message = "Cancellation requested."
        if dropped:
            message += f" {len(dropped)} pending job(s) dropped."
        self._append_log(message)

    def _on_close(self):
        if self._closing:
            return
        self._closing = True
        if self._poll_id is not None:
            try:
                self.root.after_cancel(self._poll_id)
            except tk.TclError:
                pass
            self._poll_id = None
        self.queue_manager.shutdown(timeout=5.0)
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    # ------------------------------------------------------------ callbacks
    # These methods can be called from the worker thread.  They only enqueue
    # immutable event data; all Tk access happens in _poll_events on the main thread.
    def on_progress(self, progress, line):
        self._events.put(("progress", progress, line))

    def on_status(self, message):
        self._events.put(("status", str(message)))

    def on_completed(self, task):
        self._events.put(("completed", dict(task)))

    def on_finished(self):
        self._events.put(("finished",))

    def _poll_events(self):
        if self._closing:
            return
        try:
            for _ in range(250):
                event = self._events.get_nowait()
                kind = event[0]
                if kind == "progress":
                    self._handle_progress(event[1], event[2])
                elif kind == "status":
                    self._handle_status(event[1])
                elif kind == "completed":
                    self._handle_completed(event[1])
                elif kind == "finished":
                    self._handle_finished()
        except queue.Empty:
            pass
        finally:
            if not self._closing:
                try:
                    self._poll_id = self.root.after(100, self._poll_events)
                except tk.TclError:
                    self._poll_id = None

    def _handle_status(self, message):
        self.lbl_status.configure(text=message)
        if message.startswith("Converting:"):
            self._set_progress(0)
            self._last_logged_percent = -1

    def _handle_progress(self, progress, line):
        if progress is None:
            if not self._progress_indeterminate:
                self.progress_bar.configure(mode="indeterminate")
                self.progress_bar.start()
                self._progress_indeterminate = True
                self._append_log("Progress: source duration unavailable")
            return
        try:
            value = min(1.0, max(0.0, float(progress)))
        except (TypeError, ValueError):
            return
        self._set_progress(value)
        percent = int(value * 100)
        if percent != self._last_logged_percent:
            self._append_log(f"Progress: {percent}% ({line})")
            self._last_logged_percent = percent

    def _handle_completed(self, task):
        status = str(task.get("status", "Unknown"))
        if status == "Completed":
            output = task.get("output") or "(output path unavailable)"
            mode = str(task.get("mode") or "")
            line = f"{output} -> Completed"
            if mode:
                line += f" ({mode})"
            self._append_log(line)
            for notice in task.get("notices", []) or []:
                self._append_log(f"  Note: {notice}")
        else:
            source = task.get("input") or "(unknown input)"
            message = self._one_line(task.get("message") or task.get("error") or "")
            line = f"{source} -> {status}"
            if message:
                line += f": {message}"
            self._append_log(line)

    def _handle_finished(self):
        if self._progress_indeterminate:
            self._set_progress(0)
        self._set_running(False)
        self.lbl_files.configure(text="No files selected")

    def _set_progress(self, value):
        if self._progress_indeterminate:
            self.progress_bar.stop()
            self.progress_bar.configure(mode="determinate")
            self._progress_indeterminate = False
        if HAS_CTK:
            self.progress_bar.set(value)
        else:
            self.progress_bar["value"] = value * 100

    def _set_running(self, running):
        state = "disabled" if running else "normal"
        for button in (self.btn_select, self.btn_start):
            button.configure(state=state)
        self.btn_cancel.configure(state="normal" if running else "disabled")

    # --------------------------------------------------------------- logging
    def _append_log(self, message):
        text = str(message).rstrip("\n") + "\n"
        self.log.insert("end", text)
        self.log.see("end")
        try:
            line_count = int(self.log.index("end-1c").split(".", 1)[0])
            excess = line_count - self.MAX_LOG_LINES
            if excess > 0:
                self.log.delete("1.0", f"{excess + 1}.0")
        except (tk.TclError, ValueError):
            pass

    @staticmethod
    def _one_line(text, limit=600):
        cleaned = " | ".join(part.strip() for part in str(text).splitlines() if part.strip())
        if not cleaned:
            return ""
        return cleaned[:limit]
