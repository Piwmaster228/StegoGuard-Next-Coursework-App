"""Graphite palette and Tk styling."""

import tkinter as tk
from tkinter import ttk


BG = "#111827"
SIDEBAR = "#0D1423"
CARD = "#1E293B"
WELL = "#141F31"
BORDER = "#35455D"
TEXT = "#F1F5F9"
MUTED = "#A6B6CE"
ACCENT = "#2563EB"
BLUE = "#9BBEFF"
FONT = "Segoe UI"


def configure(root):
    root.configure(background=BG)
    root.option_add("*Font", (FONT, 10))
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", font=(FONT, 10), background=BG, foreground=TEXT, troughcolor=WELL)
    style.configure("TButton", background="#293950", foreground=TEXT, bordercolor=BORDER,
                    relief="flat", padding=(13, 8), lightcolor=BORDER, darkcolor=BORDER)
    style.map("TButton", background=[("disabled", CARD), ("active", "#344B6C")],
              foreground=[("disabled", "#8393AC")], bordercolor=[("focus", BLUE)])
    style.configure("Accent.TButton", background=ACCENT, bordercolor="#518BFF")
    style.map("Accent.TButton", background=[("disabled", CARD), ("active", "#1D4ED8"), ("!disabled", ACCENT)])
    style.configure("Nav.TButton", background=SIDEBAR, bordercolor=SIDEBAR, lightcolor=SIDEBAR,
                    darkcolor=SIDEBAR, anchor="w", padding=(11, 7))
    style.map("Nav.TButton", background=[("disabled", SIDEBAR), ("active", "#263854")])
    style.configure("Selected.Nav.TButton", background="#203962", foreground=TEXT, bordercolor="#365487")
    style.configure("Mode.TRadiobutton", background=CARD, foreground=TEXT, indicatorcolor=WELL, padding=(0, 3))
    style.map("Mode.TRadiobutton", background=[("active", CARD)],
              indicatorcolor=[("selected", "#5A96FF")], foreground=[("disabled", MUTED)])
    style.configure("Mode.TCheckbutton", background=CARD, foreground=TEXT, indicatorcolor=WELL)
    style.map("Mode.TCheckbutton", background=[("active", CARD)], indicatorcolor=[("selected", ACCENT)],
              foreground=[("disabled", MUTED)])
    style.configure("Treeview", background=WELL, fieldbackground=WELL, foreground=TEXT, rowheight=24,
                    bordercolor=BORDER)
    style.map("Treeview", background=[("selected", "#284A77")], foreground=[("selected", TEXT)])
    style.configure("Treeview.Heading", background="#293950", foreground=TEXT, bordercolor=BORDER,
                    relief="flat", padding=(4, 6))
    style.map("Treeview.Heading", background=[("active", "#344B6C")])
    style.configure("TCombobox", fieldbackground=WELL, foreground=TEXT, arrowcolor=TEXT)
    style.map("TCombobox", fieldbackground=[("readonly", WELL)], foreground=[("readonly", TEXT)])
    style.configure("Horizontal.TProgressbar", background=ACCENT, troughcolor=WELL, bordercolor=WELL,
                    lightcolor=ACCENT, darkcolor=ACCENT, thickness=4)
    style.configure("Vertical.TScrollbar", background=BORDER, bordercolor=BG, arrowcolor=TEXT,
                    lightcolor=BORDER, darkcolor=BORDER, width=13)


def label(parent, text="", *, bg=CARD, fg=TEXT, size=10, bold=False, wrap=False, **kwargs):
    widget = tk.Label(parent, text=text, bg=bg, fg=fg, anchor="w", justify="left",
                      font=(FONT, size, "bold" if bold else "normal"), **kwargs)
    if wrap:
        widget.configure(wraplength=250)
        widget.bind("<Configure>", lambda event: widget.configure(wraplength=max(1, event.width - 4)))
    return widget


def card(parent):
    return tk.Frame(parent, bg=CARD, padx=17, pady=14, highlightthickness=1,
                    highlightbackground=BORDER)


def line(parent, *, pady=8):
    tk.Frame(parent, bg=BORDER, height=1).pack(fill="x", pady=pady)
