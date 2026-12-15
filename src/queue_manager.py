"""
Queue management and batch processing for HisenseConverter.
Ensures single-process execution for system stability on low-spec hardware.
"""
import threading
import queue
import time
from src.ffmpeg_wrapper import FFmpegEngine
from src.validator import validate_output
from src.reliability import logger

class QueueManager:
    def __init__(self, callback_progress=None, callback_status=None, callback_completed=None):
        self.task_queue = queue.Queue()
        self.engine = FFmpegEngine()
        self.is_running = False
        self.worker_thread = None
        self.current_task = None
        
        self.callback_progress = callback_progress
        self.callback_status = callback_status
        self.callback_completed = callback_completed

    def add_task(self, input_path, output_path, preset_name):
        task = {
            "input": input_path,
            "output": output_path,
            "preset": preset_name,
            "status": "Queued"
        }
        self.task_queue.put(task)
        if self.callback_status:
            self.callback_status(f"Added to queue: {input_path}")

    def start(self):
        if self.is_running:
            return
        self.is_running = True
        self.worker_thread = threading.Thread(target=self._process_queue, daemon=True)
        self.worker_thread.start()

    def stop(self):
        self.is_running = False
        self.engine.cancel()

    def _process_queue(self):
        while self.is_running:
            try:
                task = self.task_queue.get(timeout=0.5)
            except queue.Empty:
                continue

            self.current_task = task
            task["status"] = "Converting"
            if self.callback_status:
                self.callback_status(f"Converting: {task['input']}")

            def prog_cb(progress, line):
                if self.callback_progress:
                    self.callback_progress(progress, line)

            success = self.engine.encode(task["input"], task["output"], task["preset"], prog_cb)

            if success:
                valid, msg = validate_output(task["output"])
                if valid:
                    task["status"] = "Completed"
                    logger.info(f"Task completed & validated: {task['output']}")
                else:
                    task["status"] = f"Validation Failed: {msg}"
                    logger.warning(task["status"])
            else:
                task["status"] = "Failed"

            if self.callback_completed:
                self.callback_completed(task)

            self.task_queue.task_done()
            self.current_task = None

        self.is_running = False
        if self.callback_status:
            self.callback_status("Queue processing finished.")
