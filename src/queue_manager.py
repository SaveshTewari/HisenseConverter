"""
Sequential conversion queue for HisenseConverter.

One worker and one FFmpeg process run at a time.  Queue state is protected by a
condition variable; Stop cancels the active job and drops pending jobs with an
explicit "Cancelled" completion event.  A new Start is refused while a batch is
running, preventing accidental duplicate jobs.
"""
from __future__ import annotations

import os
import threading
from collections import deque

from src.ffmpeg_wrapper import FFmpegEngine
from src.reliability import logger


class QueueManager:
    def __init__(self, callback_progress=None, callback_status=None,
                 callback_completed=None, callback_finished=None):
        self._condition = threading.Condition()
        self._pending: deque[dict] = deque()
        self.engine = FFmpegEngine()
        self.is_running = False
        self.worker_thread = None
        self.current_task = None
        self.stop_requested = False

        self.callback_progress = callback_progress
        self.callback_status = callback_status
        self.callback_completed = callback_completed
        self.callback_finished = callback_finished

    def add_task(self, input_path: str, output_path: str, preset_name: str) -> bool:
        with self._condition:
            if self.is_running:
                return False
            task = {
                "input": input_path,
                "output": output_path,
                "preset": preset_name,
                "status": "Queued",
                "mode": "",
                "message": "",
                "notices": [],
            }
            self._pending.append(task)
        self._emit(self.callback_status, f"Added to queue: {input_path}")
        return True

    def pending_count(self) -> int:
        with self._condition:
            return len(self._pending)

    def start(self) -> bool:
        with self._condition:
            if self.is_running:
                return False
            if not self._pending:
                return False
            self.stop_requested = False
            self.engine.reset_cancel()
            self.is_running = True
            self.worker_thread = threading.Thread(
                target=self._process_queue, name="hisense-queue", daemon=True
            )
            worker = self.worker_thread
            worker.start()
        return True

    def stop(self):
        """Cancel active work and discard pending jobs deterministically."""
        with self._condition:
            if not self.is_running and not self._pending:
                return []
            self.stop_requested = True
            dropped = list(self._pending)
            self._pending.clear()
            self.engine.cancel()
            self._condition.notify_all()

        for task in dropped:
            task["status"] = "Cancelled"
            task["message"] = "Cancelled by user."
            self._emit(self.callback_completed, task)
        if dropped:
            self._emit(self.callback_status, f"Cancelled {len(dropped)} pending job(s).")
        return dropped

    def clear_pending(self):
        """Remove only jobs that have not started; leave an active job running."""
        with self._condition:
            cleared = list(self._pending)
            self._pending.clear()
        for task in cleared:
            task["status"] = "Cancelled"
            task["message"] = "Cleared from queue."
            self._emit(self.callback_completed, task)
        return cleared

    def shutdown(self, timeout: float = 5.0) -> bool:
        """Stop the batch, wait for the worker and make a best-effort join."""
        self.stop()
        worker = self.worker_thread
        if worker is not None and worker.is_alive():
            worker.join(timeout=timeout)
        if worker is not None and worker.is_alive():
            self.engine.cancel()
            worker.join(timeout=1.0)
        return not (worker is not None and worker.is_alive())

    # ------------------------------------------------------------------ worker
    def _process_queue(self):
        finish_message = "Queue processing finished."
        try:
            while True:
                with self._condition:
                    if self.stop_requested:
                        finish_message = "Queue cancelled."
                        break
                    if not self._pending:
                        break
                    task = self._pending.popleft()
                    self.current_task = task
                    task["status"] = "Converting"

                self._emit(self.callback_status, f"Converting: {task['input']}")

                def progress(progress_value, line, _task=task):
                    self._emit(self.callback_progress, progress_value, line)

                def status(message, _task=task):
                    self._emit(
                        self.callback_status,
                        f"{message}: {os.path.basename(_task['input'])}",
                    )

                success = self.engine.encode(
                    task["input"],
                    task["output"],
                    task["preset"],
                    progress_callback=progress,
                    status_callback=status,
                )
                result = self.engine.last_result
                task["mode"] = result.mode
                task["notices"] = list(result.notices)

                if success:
                    task["status"] = "Completed"
                    if result.output_path:
                        task["output"] = result.output_path
                elif result.cancelled:
                    task["status"] = "Cancelled"
                    task["message"] = result.message or "Cancelled by user."
                else:
                    task["status"] = "Failed"
                    task["message"] = result.message or "Conversion failed."

                with self._condition:
                    self.current_task = None
                self._emit(self.callback_completed, task)

                if result.cancelled or self._should_stop():
                    finish_message = "Queue cancelled."
                    break
        except Exception as exc:  # defensive: never leave is_running stuck
            logger.exception("Queue worker failed: %s", exc)
            finish_message = f"Queue stopped after an internal error: {exc}"
            with self._condition:
                if self.current_task is not None:
                    self.current_task["status"] = "Failed"
                    self.current_task["message"] = str(exc)
                    self._emit(self.callback_completed, self.current_task)
        finally:
            with self._condition:
                dropped = list(self._pending)
                self._pending.clear()
                self.current_task = None
                self.is_running = False
            for task in dropped:
                task["status"] = "Cancelled"
                task["message"] = "Queue stopped."
                self._emit(self.callback_completed, task)
            self._emit(self.callback_status, finish_message)
            self._emit(self.callback_finished)

    def _should_stop(self) -> bool:
        with self._condition:
            return self.stop_requested

    def _emit(self, callback, *args):
        if callback is None:
            return
        try:
            callback(*args)
        except Exception:
            logger.exception("Queue callback failed")
