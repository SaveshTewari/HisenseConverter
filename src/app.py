"""Main entry point and startup diagnostics for HisenseConverter."""
from __future__ import annotations

import sys


def _show_startup_error(tk_module, title: str, message: str) -> None:
    print(f"{title}: {message}", file=sys.stderr)
    try:
        root = tk_module.Tk()
        root.withdraw()
        from tkinter import messagebox

        messagebox.showerror(title, message)
        root.destroy()
    except Exception:
        pass


def main() -> int:
    if sys.version_info < (3, 10):
        print("HisenseConverter requires Python 3.10 or newer.", file=sys.stderr)
        return 1

    try:
        import tkinter as tk
        from tkinter import messagebox
    except ImportError as exc:
        print(f"HisenseConverter requires Tkinter: {exc}", file=sys.stderr)
        return 1

    customtkinter = None
    try:
        import customtkinter as customtkinter
    except ImportError:
        pass
    except Exception as exc:  # a broken optional GUI package should not block fallback
        print(f"CustomTkinter is unavailable ({exc}); using Tk fallback.", file=sys.stderr)

    from src.preflight import check_environment

    errors, warnings = check_environment()
    if errors:
        _show_startup_error(
            tk,
            "HisenseConverter cannot start",
            "Required dependencies are missing:\n\n" + "\n".join(f"- {e}" for e in errors),
        )
        return 1

    try:
        from src.ui import HisenseConverterApp
    except ImportError as exc:
        _show_startup_error(
            tk,
            "HisenseConverter cannot start",
            f"The GUI module could not be loaded: {exc}",
        )
        return 1

    try:
        root = customtkinter.CTk() if customtkinter is not None else tk.Tk()
    except tk.TclError as exc:
        print(
            "HisenseConverter could not open a graphical display: "
            f"{exc}. Start it from a desktop session or set DISPLAY.",
            file=sys.stderr,
        )
        return 1

    if warnings:
        try:
            messagebox.showwarning("HisenseConverter", "\n".join(warnings))
        except Exception:
            pass

    try:
        app = HisenseConverterApp(root)
    except Exception as exc:
        print(f"HisenseConverter could not initialise the interface: {exc}", file=sys.stderr)
        try:
            root.destroy()
        except Exception:
            pass
        return 1

    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
