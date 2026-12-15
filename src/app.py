"""
Main entry point for HisenseConverter.
"""
import sys
import tkinter as tk
try:
    import customtkinter as ctk
    HAS_CTK = True
except ImportError:
    HAS_CTK = False

from src.ui import HisenseConverterApp

def main():
    if HAS_CTK:
        root = ctk.CTk()
    else:
        root = tk.Tk()
    
    app = HisenseConverterApp(root)
    root.mainloop()

if __name__ == "__main__":
    main()
