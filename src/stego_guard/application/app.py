"""Desktop entry point."""

import ctypes
import logging
import sys
import tkinter as tk

from .controller import Controller
from .storage.settings import app_directory
from .views.main_window import MainWindow


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    if sys.platform == "win32":
        # Tk 8.6 uses the system DPI to scale fonts and widget metrics.
        ctypes.windll.user32.SetProcessDPIAware()
    root = tk.Tk()
    window = MainWindow(root)
    controller = Controller(root, window, data_directory=app_directory())
    try:
        root.mainloop()
    finally:
        controller.worker.shutdown()
        controller.worker.join()
        controller.network.release()
        controller.data.stop()
    return 0
