"""Combination Finder V3: desktop window for combi_engine_v3."""
import csv
import multiprocessing
import queue
import time
import tkinter as tk
from tkinter import filedialog, font, messagebox, ttk

import combi_engine_v3 as engine

BACKGROUND = "#f4f6f8"
CARD = "#ffffff"
TEXT = "#1f2933"
MUTED = "#5f6c7b"
BORDER = "#d5dbe1"
ACCENT = "#1f6feb"
ERROR = "#b42318"
STRIPE = "#f7f9fb"
CHIP = "#e3edfd"
CHIP_BORDER = "#9dbdf0"

STATUS_TEXT = {
    engine.MATCHED: "Matched",
    engine.IMPOSSIBLE: "No combination exists",
    engine.IN_USE: "Only with values already used",
    engine.NOT_FOUND: "Not found in the time limit",
}


def money(value):
    return f"{value:,f}"


def work(output, targets, small, use_negatives, time_limit):
    """Runs in a separate process, so the window never freezes."""
    try:
        result = engine.find_combinations(
            targets, small, use_negatives, time_limit,
            lambda *step: output.put(("progress", step)))
        output.put(("result", result))
    except Exception as error:
        output.put(("error", f"{type(error).__name__}: {error}"))


class AmountBox(ttk.Frame):
    """A card with a title, a text box and a live count and total."""

    def __init__(self, parent, title, hint, on_change):
        super().__init__(parent, style="Card.TFrame", padding=12)
        self.on_change = on_change
        self.use_negatives = lambda: False
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)
        header = ttk.Frame(self, style="Card.TFrame")
        header.grid(row=0, column=0, columnspan=2, sticky="ew")
        ttk.Label(header, text=title, style="Title.TLabel").pack(side="left")
        ttk.Button(header, text="Clear", command=self.clear, takefocus=False).pack(side="right")
        ttk.Label(self, text=hint, style="Muted.TLabel").grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(0, 6))
        self.text = tk.Text(self, width=30, height=9, undo=True, wrap="none", relief="flat",
                            highlightthickness=1, highlightbackground=BORDER,
                            highlightcolor=ACCENT, padx=8, pady=6, bg=CARD, fg=TEXT,
                            insertbackground=TEXT, font="TkFixedFont")
        self.text.grid(row=2, column=0, sticky="nsew")
        bar = ttk.Scrollbar(self, command=self.text.yview)
        bar.grid(row=2, column=1, sticky="ns")
        self.text.configure(yscrollcommand=bar.set)
        self.text.tag_configure("bad", background="#fde2e0", foreground=ERROR)
        self.summary = ttk.Label(self, style="Muted.TLabel")
        self.summary.grid(row=3, column=0, columnspan=2, sticky="w", pady=(6, 0))
        self.text.bind("<<Modified>>", self._modified)
        self.refresh()

    def clear(self):
        self.text.delete("1.0", "end")

    def _modified(self, _event):
        if self.text.edit_modified():
            self.text.edit_modified(False)
            self.refresh()
            self.on_change()

    def read(self):
        return engine.parse_lines(self.text.get("1.0", "end"))

    def refresh(self):
        amounts, errors = self.read()
        self.text.tag_remove("bad", "1.0", "end")
        for line, _ in errors:
            self.text.tag_add("bad", f"{line}.0", f"{line}.end")
        if errors:
            line, content = errors[0]
            more = f" (and {len(errors) - 1} more)" if len(errors) > 1 else ""
            self.summary.configure(foreground=ERROR,
                                   text=f"Line {line} is not a number: {content[:24]}{more}")
        else:
            total = sum(v if self.use_negatives() else abs(v) for v in amounts)
            self.summary.configure(foreground=MUTED,
                                   text=f"{len(amounts):,} values   Total {money(total)}")


class ResultTable(ttk.Frame):
    """Rows of text columns, then a last column of text or boxed values.

    Every value in a list gets its own box, and long lists wrap onto more
    lines, so it is always clear where one value ends and the next begins.
    """

    def __init__(self, parent, titles, centered=()):
        super().__init__(parent, style="Card.TFrame")
        self.titles, self.centered = titles, centered
        self.rows = []
        self.drawn_width = None
        self.pending = None
        self.font = font.nametofont("TkDefaultFont")
        self.bold = self.font.copy()
        self.bold.configure(weight="bold")
        self.line = self.font.metrics("linespace")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        self.head = tk.Canvas(self, height=self.line + 14, bg=BACKGROUND, highlightthickness=0)
        self.head.grid(row=0, column=0, columnspan=2, sticky="ew")
        self.body = tk.Canvas(self, width=700, height=(self.line + 18) * 7, bg=CARD,
                              highlightthickness=0, yscrollincrement=self.line)
        self.body.grid(row=1, column=0, sticky="nsew")
        bar = ttk.Scrollbar(self, command=self.body.yview)
        bar.grid(row=1, column=1, sticky="ns")
        self.body.configure(yscrollcommand=bar.set)
        self.body.bind("<Configure>", self._resized)
        self.body.bind("<MouseWheel>", lambda e: self._scroll(-1 if e.delta > 0 else 1))
        self.body.bind("<Button-4>", lambda _e: self._scroll(-1))
        self.body.bind("<Button-5>", lambda _e: self._scroll(1))

    def _scroll(self, direction):
        if self.body.yview() != (0.0, 1.0):
            self.body.yview_scroll(direction * 3, "units")

    def show(self, rows):
        """rows: tuples of strings; the last item may be a list of strings."""
        self.rows = rows
        self._draw()
        self.body.yview_moveto(0)

    def _resized(self, event):
        if event.width != self.drawn_width:
            if self.pending:
                self.after_cancel(self.pending)
            self.pending = self.after(60, self._draw)

    def _draw(self):
        self.pending = None
        self.drawn_width = width = self.body.winfo_width()
        body, head, pad = self.body, self.head, 14
        body.delete("all")
        head.delete("all")

        left = 0
        columns = []  # (x, anchor) of each text column
        for k, title in enumerate(self.titles[:-1]):
            size = 2 * pad + max([self.bold.measure(title)]
                                 + [self.font.measure(row[k]) for row in self.rows])
            columns.append((left + size // 2, "n") if k in self.centered
                           else (left + size - pad, "ne"))
            left += size
        left += pad
        for (x, anchor), title in zip([*columns, (left, "nw")], self.titles):
            head.create_text(x, 7, text=title, anchor=anchor, font=self.bold, fill=TEXT)

        y = 0
        for number, row in enumerate(self.rows):
            stripe = body.create_rectangle(0, 0, 0, 0, width=0,
                                           fill=CARD if number % 2 == 0 else STRIPE)
            row_top, top = y, y + 9
            for (x, anchor), text in zip(columns, row):
                body.create_text(x, top, text=text, anchor=anchor, font=self.font, fill=TEXT)
            if isinstance(row[-1], str):
                body.create_text(left, top, text=row[-1], anchor="nw", font=self.font, fill=TEXT)
            else:
                x = left
                for text in row[-1]:
                    size = self.font.measure(text) + 16
                    if x > left and x + size > width - pad:
                        x, top = left, top + self.line + 12
                    body.create_rectangle(x, top - 3, x + size, top + self.line + 3,
                                          fill=CHIP, outline=CHIP_BORDER)
                    body.create_text(x + 8, top, text=text, anchor="nw",
                                     font=self.font, fill=TEXT)
                    x += size + 8
            y = top + self.line + 9
            body.coords(stripe, 0, row_top, width, y)
        body.configure(scrollregion=(0, 0, width, max(y, 1)))


class App:
    def __init__(self, root):
        self.root = root
        self.process = None
        self.output = None
        self.result = None
        self.step, self.step_started = "", 0.0
        self.negatives = tk.BooleanVar(value=False)
        self.limit = tk.StringVar(value="300")
        root.title("Combination Finder V3")
        root.configure(bg=BACKGROUND)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self._style()
        self._build()
        root.update_idletasks()
        root.minsize(root.winfo_reqwidth(), min(root.winfo_reqheight(),
                                                root.winfo_screenheight() - 80))

    def _style(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")
        base = font.nametofont("TkDefaultFont")
        base.configure(size=10)
        font.nametofont("TkFixedFont").configure(size=10)
        self.bold = base.copy()
        self.bold.configure(weight="bold")
        style.configure(".", background=BACKGROUND, foreground=TEXT, bordercolor=BORDER,
                        lightcolor=CARD, darkcolor=BORDER)
        style.configure("Card.TFrame", background=CARD)
        style.configure("Title.TLabel", background=CARD, font=self.bold)
        style.configure("Muted.TLabel", background=CARD, foreground=MUTED)
        style.configure("Status.TLabel", foreground=MUTED)
        style.configure("TButton", padding=(10, 5), background=CARD)
        style.configure("Go.TButton", padding=(18, 8), font=self.bold,
                        background=ACCENT, foreground="white", bordercolor=ACCENT)
        style.map("Go.TButton", background=[("disabled", "#a9b4c0"), ("active", "#1a5fcc")],
                  foreground=[("disabled", "white")], bordercolor=[("disabled", "#a9b4c0")])
        style.configure("TNotebook", bordercolor=BORDER)
        style.configure("TNotebook.Tab", padding=(14, 6), background=BACKGROUND,
                        foreground=MUTED)
        style.map("TNotebook.Tab", background=[("selected", CARD)],
                  foreground=[("selected", TEXT)])
        for side in ("Vertical", "Horizontal"):
            style.configure(f"{side}.TScrollbar", background="#c3cbd4", troughcolor=BACKGROUND,
                            bordercolor=BACKGROUND, arrowcolor=MUTED, gripcount=0)
            style.map(f"{side}.TScrollbar", background=[("disabled", BACKGROUND)])
        style.configure("TProgressbar", background=ACCENT, troughcolor=BORDER)

    def _build(self):
        page = ttk.Frame(self.root, padding=14)
        page.pack(fill="both", expand=True)
        page.columnconfigure((0, 1), weight=1, uniform="boxes")
        page.rowconfigure(0, weight=2)
        page.rowconfigure(3, weight=3)

        hint = "One per line. You can paste a column from Excel."
        self.targets = AmountBox(page, "Large values (targets)", hint, self._edited)
        self.targets.grid(row=0, column=0, sticky="nsew", padx=(0, 7))
        self.small = AmountBox(page, "Smaller values", hint, self._edited)
        self.small.grid(row=0, column=1, sticky="nsew", padx=(7, 0))
        for box in (self.targets, self.small):
            box.use_negatives = self.negatives.get

        controls = ttk.Frame(page)
        controls.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(12, 6))
        controls.columnconfigure(3, weight=1)
        self.negative_check = ttk.Checkbutton(
            controls, text="Treat negative numbers as negative", variable=self.negatives,
            command=self._negatives_changed)
        self.negative_check.grid(row=0, column=0, padx=(0, 20))
        ttk.Label(controls, text="Time limit (seconds)").grid(row=0, column=1, padx=(0, 6))
        self.limit_box = ttk.Spinbox(controls, from_=5, to=3600, increment=5, width=6,
                                     textvariable=self.limit)
        self.limit_box.grid(row=0, column=2)
        self.stop = ttk.Button(controls, text="Cancel", command=self.cancel, state="disabled")
        self.stop.grid(row=0, column=4, padx=8)
        self.go = ttk.Button(controls, text="Find combinations", style="Go.TButton",
                             command=self.start)
        self.go.grid(row=0, column=5)

        state = ttk.Frame(page)
        state.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        state.columnconfigure(0, weight=1)
        self.status = ttk.Label(state, style="Status.TLabel",
                                text="Enter your values, then press Find combinations.")
        self.status.grid(row=0, column=0, sticky="w")
        self.bar = ttk.Progressbar(state, length=220)
        self.bar.grid(row=0, column=1, sticky="e")

        self.tabs = ttk.Notebook(page)
        self.tabs.grid(row=3, column=0, columnspan=2, sticky="nsew")
        self.matched = ResultTable(self.tabs, ("Target", "Count", "Smaller values used"),
                                   centered=(1,))
        self.unmatched = ResultTable(self.tabs, ("Target", "Reason"))
        self.unused = ResultTable(self.tabs, ("Smaller value",
                                              "Can be made from unmatched targets"))
        for table in (self.matched, self.unmatched, self.unused):
            self.tabs.add(table)
        self._tab_titles()

        actions = ttk.Frame(page)
        actions.grid(row=4, column=0, columnspan=2, sticky="e", pady=(10, 0))
        self.copy = ttk.Button(actions, text="Copy results", command=self.copy_results,
                               state="disabled")
        self.copy.pack(side="left", padx=(0, 8))
        self.save = ttk.Button(actions, text="Save as CSV", command=self.save_results,
                               state="disabled")
        self.save.pack(side="left")

    def _tab_titles(self, matched=0, unmatched=0, unused=0):
        for index, title in enumerate((f"Matched ({matched})", f"Unmatched targets ({unmatched})",
                                       f"Unused smaller values ({unused})")):
            self.tabs.tab(index, text=title)

    # --------------------------------------------------------------- running

    def _edited(self):
        if self.result and not self.process:
            self.status.configure(
                text="Values changed. Press Find combinations to update the results.")

    def _negatives_changed(self):
        self.targets.refresh()
        self.small.refresh()
        self._edited()

    def start(self):
        targets, bad_targets = self.targets.read()
        small, bad_small = self.small.read()
        if bad_targets or bad_small:
            messagebox.showerror("Check your values",
                                 "Some lines are not numbers. They are marked in red.")
            return
        if not targets or not small:
            messagebox.showinfo("Values needed", "Enter at least one value in both boxes.")
            return
        try:
            limit = int(self.limit.get())
            if not 1 <= limit <= 3600:
                raise ValueError
        except ValueError:
            messagebox.showerror("Check the time limit", "Enter whole seconds from 1 to 3600.")
            return
        self._show(None)
        self.output = multiprocessing.Queue()
        self.process = multiprocessing.Process(
            target=work, args=(self.output, targets, small, self.negatives.get(), limit),
            daemon=True)
        self.process.start()
        self._running(True)
        self.step, self.step_started = "Starting", time.monotonic()
        self.root.after(80, self._poll)

    def _running(self, running):
        self.go.configure(state="disabled" if running else "normal")
        self.stop.configure(state="normal" if running else "disabled")
        self.negative_check.configure(state="disabled" if running else "normal")
        self.limit_box.configure(state="disabled" if running else "normal")
        if not running:
            self.bar.configure(value=0)

    def _poll(self):
        if not self.process:
            return
        # Read this before the queue, so a last message is never missed.
        ended = not self.process.is_alive()
        try:
            while True:
                kind, data = self.output.get_nowait()
                if kind == "progress":
                    done, total, text = data
                    self.bar.configure(maximum=max(total, 1), value=done)
                    if text != self.step:
                        self.step, self.step_started = text, time.monotonic()
                else:
                    self._finish()
                    if kind == "result":
                        self._show(data)
                    else:
                        self.status.configure(text="The search stopped because of an error.")
                        messagebox.showerror("Search failed", data)
                    return
        except queue.Empty:
            pass
        if ended:
            self._finish()
            self.status.configure(text="The search stopped unexpectedly. Please try again.")
            return
        # The seconds restart with every target, so a slow one stands out.
        seconds = int(time.monotonic() - self.step_started)
        self.status.configure(text=self.step + (f"  ({seconds} s)" if seconds else ""))
        self.root.after(80, self._poll)

    def _finish(self):
        self.process = self.output = None
        self._running(False)

    def cancel(self):
        if self.process:
            self.process.terminate()
            self._finish()
            self.status.configure(text=f"Cancelled. Last step: {self.step}")

    def close(self):
        if self.process:
            self.process.terminate()
        self.root.destroy()

    # --------------------------------------------------------------- results

    def _show(self, result):
        self.result = result
        for table in (self.matched, self.unmatched, self.unused):
            table.show([])
        for button in (self.copy, self.save):
            button.configure(state="normal" if result else "disabled")
        if not result:
            self._tab_titles()
            return
        self.matched.show([(money(row.target), str(len(row.parts)), list(map(money, row.parts)))
                           for row in result.rows if row.parts])
        self.unmatched.show([(money(row.target), STATUS_TEXT[row.status])
                             for row in result.rows if not row.parts])
        reverse = result.reverse_rows
        self.unused.show([(money(value), list(map(money, reverse[k].parts)) if reverse else [])
                          for k, value in enumerate(result.unused)])
        matched = sum(bool(row.parts) for row in result.rows)
        self._tab_titles(matched, len(result.rows) - matched, len(result.unused))
        self.tabs.select(0 if matched else 1)
        text = (f"Done in {result.seconds:.1f} seconds. "
                f"{matched} of {len(result.rows)} targets matched.")
        unsure = sum(not row.topmost for row in result.rows)
        if unsure:
            text += (f" For {unsure} the sum is exact, but the upper-first order could"
                     " not be proven in the time limit.")
        self.status.configure(text=text)

    def _export_rows(self):
        yield ("Type", "Value", "Result", "Count", "Made from")
        for row in self.result.rows:
            yield ("Target", row.target, STATUS_TEXT[row.status], len(row.parts), *row.parts)
        reverse = self.result.reverse_rows
        for k, value in enumerate(self.result.unused):
            made = reverse[k].parts if reverse else []
            yield ("Unused smaller value", value,
                   "Made from unmatched targets" if made else "Unused", len(made), *made)

    def copy_results(self):
        self.root.clipboard_clear()
        self.root.clipboard_append("\n".join("\t".join(map(str, row))
                                             for row in self._export_rows()))
        self.status.configure(text="Results copied. You can paste them into Excel.")

    def save_results(self):
        path = filedialog.asksaveasfilename(defaultextension=".csv",
                                            filetypes=[("CSV file", "*.csv")],
                                            initialfile="combinations.csv")
        if not path:
            return
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as file:
                csv.writer(file).writerows(self._export_rows())
        except OSError as error:
            messagebox.showerror("Could not save", str(error))
        else:
            self.status.configure(text=f"Saved to {path}")


def main():
    try:  # sharp text on high resolution Windows screens
        from ctypes import windll
        windll.shcore.SetProcessDpiAwareness(1)
    except (ImportError, AttributeError, OSError):
        pass
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    multiprocessing.freeze_support()  # needed by the packaged .exe
    main()
