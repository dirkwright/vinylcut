"""VinylCut: step-by-step DXF to vinyl cutter (USCutter Titan 3 / SAGA Cutter Plotter)."""
import os, sys, queue, time, tkinter as tk
from tkinter import ttk, filedialog, messagebox, colorchooser
from shapely.geometry import Point, Polygon, box as sbox
from . import __version__, config, dxf_import, geometry as G, job as J, cutter, projects

STEPS = ["Artwork", "Colors", "Material", "Size & copies", "Preview", "Machine setup", "Cut"]
PALETTE = ["#222222", "#c8102e", "#f5c400", "#1f5fbf", "#2e8b3c", "#7a3fb0", "#ff7f00"]
PRESETS = [("Left chest", 3.5), ("Full front", 10.0), ("Sleeve", 3.0), ("Sticker", 4.0)]
BG = "#ffffff"
PAD = dict(padx=8, pady=4)


def fnum(var, default=0.0):
    try:
        return float(var.get())
    except (ValueError, tk.TclError):
        return default


# ---------------------------------------------------------------- canvas
class View(tk.Canvas):
    """Canvas with a fitted world->screen mapping. mode 'art': x right, y up (DXF).
    mode 'cutter': screen x = across roll (Y), screen y = along roll (X)."""

    def __init__(self, master, mode="art", **kw):
        super().__init__(master, bg=BG, highlightthickness=1, highlightbackground="#ccc", **kw)
        self.mode, self.world, self.k, self.ox, self.oy = mode, (0, 0, 1, 1), 1, 0, 0
        self.redraw = None
        self.bind("<Configure>", lambda e: self.redraw and self.redraw())

    def fit(self, b, margin=16):
        self.world = b
        w, h = max(self.winfo_width(), 50), max(self.winfo_height(), 50)
        if self.mode == "art":
            ww, wh = b[2] - b[0], b[3] - b[1]
        else:
            ww, wh = b[3] - b[1], b[2] - b[0]
        self.k = min((w - 2 * margin) / max(ww, 1e-9), (h - 2 * margin) / max(wh, 1e-9))
        self.ox = (w - ww * self.k) / 2
        self.oy = (h - wh * self.k) / 2

    def s(self, x, y):
        b = self.world
        if self.mode == "art":
            return self.ox + (x - b[0]) * self.k, self.oy + (b[3] - y) * self.k
        return self.ox + (y - b[1]) * self.k, self.oy + (x - b[0]) * self.k

    def w(self, sx, sy):
        b = self.world
        if self.mode == "art":
            return b[0] + (sx - self.ox) / self.k, b[3] - (sy - self.oy) / self.k
        return b[0] + (sy - self.oy) / self.k, b[1] + (sx - self.ox) / self.k

    def coords_of(self, pts):
        out = []
        for x, y in pts:
            out += self.s(x, y)
        return out

    def poly(self, g, fill="", outline="#333", width=1, dash=None, tags=()):
        for p in G.polys_of(g):
            self.create_polygon(self.coords_of(p.exterior.coords), fill=fill, outline=outline,
                                width=width, dash=dash, tags=tags)
            for r in p.interiors:
                self.create_polygon(self.coords_of(r.coords), fill=BG if fill else "", outline=outline,
                                    width=width, dash=dash, tags=tags)

    def line(self, pts, **kw):
        if len(pts) >= 2:
            self.create_line(self.coords_of(pts), **kw)


# ---------------------------------------------------------------- app
def icon_path():
    """assets/vinylcut.ico next to the package, or inside the PyInstaller bundle."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base, "assets", "vinylcut.ico")


class App(tk.Tk):
    def _set_icon(self):
        try:   # own taskbar button + icon instead of Python's
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Team5419.VinylCut")
        except (AttributeError, OSError):
            pass
        if os.path.exists(icon_path()):
            try:
                self.iconbitmap(default=icon_path())
            except tk.TclError:
                pass

    def __init__(self):
        super().__init__()
        self.title(f"VinylCut {__version__}")
        self._set_icon()
        self.sc = max(1.0, self.winfo_fpixels("1i") / 96)   # display scaling
        # fit the screen, leaving room for the taskbar so the Back/Next row is never hidden
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w, h = min(int(1180 * self.sc), sw - 40), min(int(760 * self.sc), sh - int(110 * self.sc))
        self.geometry(f"{w}x{h}+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 2 - int(30 * self.sc))}")
        self.minsize(min(int(1000 * self.sc), w), min(int(600 * self.sc), h))
        self.s = config.load()
        self.data = None
        self.path = None
        self.project_name = None     # name the job is saved under for re-cuts
        self.source_path = None      # where the DXF originally came from
        self.recent = []             # saved projects shown in the dropdown
        self.regions = []
        self.layers = [J.LayerDef("Color 1", PALETTE[0])]
        self.sel = set()
        self.plan = None
        self.plan_key = None
        self.step = 0
        self.q = queue.Queue()
        self.sender = None
        self.run_layer = 0           # index into plan.layers being set up / cut
        self.layer_done = set()
        self.layer_skip = set()      # plan.layers indices the user chose not to cut this time
        self.start_x = None
        self.tests_cut = 0
        self.setup_sub = 0

        self.v = {k: tk.StringVar(value=str(self.s[k])) for k in
                  ("roll_width", "edge_margin", "material_length", "blade_offset_mm", "overcut_mm",
                   "join_gap_mm", "frame_wall", "weed_margin", "weed_spacing", "copy_gap")}
        self.vb = {k: tk.BooleanVar(value=self.s[k]) for k in
                   ("weed_box", "weed_lines", "reg_marks", "center_ticks", "pause_after_first")}
        self.v_material = tk.StringVar(value=self.s["material"])
        self.v_units = tk.StringVar(value="in")
        self.v_width = tk.StringVar(value="3.5")
        self.v_height = tk.StringVar(value="")
        self.v_copies = tk.StringVar(value="1")
        self.v_rotate = tk.BooleanVar(value=False)
        self.v_style = tk.StringVar(value="solid")
        self.v_side = tk.StringVar(value="in")
        self.v_prev_layer = tk.IntVar(value=0)

        self._build_shell()
        self.pages = [self._page_artwork(), self._page_colors(), self._page_material(), self._page_size(),
                      self._page_preview(), self._page_setup(), self._page_cut()]
        self.show(0)
        self.after(150, self._poll_queue)
        self.after(300, self._poll_cutter)
        self.after(400, self._startup)
        self.protocol("WM_DELETE_WINDOW", self.on_close)

    # ------------------------------------------------ shell
    def _build_shell(self):
        st = ttk.Style(self)
        st.configure("Step.TLabel", padding=(14, 7), font=("Segoe UI", 10))
        st.configure("StepOn.TLabel", padding=(14, 7), font=("Segoe UI", 10, "bold"), background="#dfe9f7")
        st.configure("H.TLabel", font=("Segoe UI", 13, "bold"))
        st.configure("Hint.TLabel", foreground="#555")
        st.configure("Warn.TLabel", foreground="#a33")
        st.configure("Big.TButton", font=("Segoe UI", 10, "bold"), padding=(14, 6))

        top = ttk.Frame(self, padding=(10, 6))
        top.pack(fill="x")
        ttk.Label(top, text="VinylCut", font=("Segoe UI", 14, "bold")).pack(side="left")
        self.lbl_file = ttk.Label(top, text="", style="Hint.TLabel")
        self.lbl_file.pack(side="left", padx=16)
        self.lbl_cutter = tk.Label(top, text="Cutter: checking...", font=("Segoe UI", 9, "bold"), padx=8, pady=2)
        self.lbl_cutter.pack(side="right")
        ttk.Separator(self).pack(fill="x")

        body = ttk.Frame(self)
        body.pack(fill="both", expand=True)
        side = ttk.Frame(body, width=int(170 * self.sc), padding=(0, 8))
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        self.step_lbls = []
        for i, name in enumerate(STEPS):
            l = ttk.Label(side, text=f"{i + 1}  {name}", style="Step.TLabel", cursor="hand2")
            l.pack(fill="x")
            l.bind("<Button-1>", lambda e, i=i: self.goto(i))
            self.step_lbls.append(l)
        ttk.Separator(body, orient="vertical").pack(side="left", fill="y")
        self.content = ttk.Frame(body, padding=12)
        self.content.pack(side="left", fill="both", expand=True)

        ttk.Separator(self).pack(fill="x")
        nav = ttk.Frame(self, padding=(10, 8))
        nav.pack(fill="x")
        self.btn_back = ttk.Button(nav, text="< Back", command=lambda: self.goto(self.step - 1))
        self.btn_back.pack(side="left")
        self.lbl_status = ttk.Label(nav, text="", style="Hint.TLabel")
        self.lbl_status.pack(side="left", padx=14)
        self.btn_next = ttk.Button(nav, text="Next >", style="Big.TButton", command=lambda: self.goto(self.step + 1))
        self.btn_next.pack(side="right")

    def page(self, title, hint=""):
        f = ttk.Frame(self.content)
        ttk.Label(f, text=title, style="H.TLabel").pack(anchor="w")
        if hint:
            ttk.Label(f, text=hint, style="Hint.TLabel", wraplength=900, justify="left").pack(anchor="w", pady=(2, 8))
        return f

    def show(self, i):
        for p in self.pages:
            p.pack_forget()
        self.step = i
        self.pages[i].pack(fill="both", expand=True)
        for k, l in enumerate(self.step_lbls):
            l.configure(style="StepOn.TLabel" if k == i else "Step.TLabel")
        self.btn_back.state(["!disabled"] if i > 0 else ["disabled"])
        self.btn_next.state(["!disabled"] if i < len(STEPS) - 1 else ["disabled"])
        getattr(self, f"_enter_{i}", lambda: None)()

    def goto(self, i):
        if i < 0 or i >= len(STEPS) or i == self.step:
            return
        if self.sender:
            messagebox.showinfo("Cutting", "Wait for the job to finish, or stop it, before leaving this step.")
            return
        if i > self.step:
            for k in range(self.step, i):
                err = self.check_step(k)
                if err:
                    messagebox.showwarning(STEPS[k], err)
                    self.show(k) if k != self.step else None
                    return
        self.save_settings()
        self.show(i)

    def check_step(self, k):
        if k == 0 and not self.regions:
            return "Open a DXF file with closed shapes first."
        if k == 1 and not any(r.layer is not None for r in self.regions):
            return "Every area is excluded. Assign at least one area to a color."
        if k in (3, 4):
            p = self.get_plan()
            if p.errors:
                return "\n\n".join(p.errors)
        if k == 4 and p.layers and len(self.layer_skip) >= len(p.layers):
            return "Every color is unticked. Tick at least one color to cut."
        if k == 4 and self.run_layer in self.layer_skip and self._pending():
            self.run_layer = self._pending()[0]
        return None

    def set_status(self, text):
        self.lbl_status.configure(text=text)

    def save_settings(self):
        for k, var in self.v.items():
            self.s[k] = fnum(var, self.s[k])
        for k, var in self.vb.items():
            self.s[k] = bool(var.get())
        self.s["material"] = self.v_material.get()
        config.save(self.s)

    # ------------------------------------------------ plan
    def unit_scale(self):
        return dxf_import.TO_INCH.get(self.v_units.get(), 1.0)

    def copies(self):
        try:
            return max(1, min(500, int(float(self.v_copies.get()))))
        except ValueError:
            return 1

    def get_plan(self):
        self.save_settings()
        key = (tuple((id(r), r.layer, r.style, r.frame_side) for r in self.regions),
               tuple((l.name, l.color) for l in self.layers), self.v_units.get(), self.v_width.get(),
               self.copies(), self.v_rotate.get(), self.start_x, tuple(sorted(self.s.items())))
        if key != self.plan_key:
            self.plan = J.plan(self.regions, self.layers, self.unit_scale(), max(fnum(self.v_width, 1), 0.1),
                               self.s, self.copies(), self.v_rotate.get(), self.start_x)
            self.plan_key = key
        return self.plan

    # ================================================ 1 artwork
    def _page_artwork(self):
        f = self.page("1. Artwork", "Open the DXF drawing to cut. Lines, arcs, circles, splines and polylines are "
                                    "used; text must be converted to curves in your CAD program first.")
        row = ttk.Frame(f)
        row.pack(fill="x")
        ttk.Button(row, text="Open DXF...", style="Big.TButton", command=self.open_dxf).pack(side="left")
        ttk.Label(row, text="Drawing units:").pack(side="left", padx=(20, 4))
        cb = ttk.Combobox(row, textvariable=self.v_units, values=["in", "mm", "cm"], width=5, state="readonly")
        cb.pack(side="left")
        cb.bind("<<ComboboxSelected>>", lambda e: self._art_refresh())
        self.lbl_units = ttk.Label(row, text="", style="Hint.TLabel")
        self.lbl_units.pack(side="left", padx=6)
        self.lbl_size = ttk.Label(row, text="", style="Hint.TLabel")
        self.lbl_size.pack(side="left", padx=12)
        rec = ttk.Frame(f)
        rec.pack(fill="x", pady=(8, 0))
        ttk.Label(rec, text="Or re-cut a past project:").pack(side="left")
        self.v_recent = tk.StringVar()
        self.cb_recent = ttk.Combobox(rec, textvariable=self.v_recent, state="readonly", width=70)
        self.cb_recent.pack(side="left", padx=6)
        self.cb_recent.bind("<<ComboboxSelected>>", lambda e: self._pick_recent())
        ttk.Button(rec, text="Remove from list", command=self._remove_recent).pack(side="left")
        ttk.Label(f, text="Projects are saved automatically each time you start a cut. A re-cut brings back the "
                          "colors, size, copies and extras; check the Material step for what's loaded now.",
                  style="Hint.TLabel").pack(anchor="w", pady=(2, 0))

        main = ttk.Frame(f)
        main.pack(fill="both", expand=True, pady=(8, 0))
        right = ttk.Frame(main, width=int(300 * self.sc))
        right.pack(side="right", fill="y", padx=(10, 0))
        right.pack_propagate(False)
        ttk.Label(right, text="DXF layers to use", font=("Segoe UI", 10, "bold")).pack(anchor="w")
        self.layer_box = ttk.Frame(right)
        self.layer_box.pack(fill="x", pady=(2, 10))
        ttk.Label(right, text="What was found", font=("Segoe UI", 10, "bold")).pack(anchor="w")
        self.txt_report = tk.Text(right, height=14, wrap="word", relief="flat", bg="#f6f6f6", font=("Segoe UI", 9))
        self.txt_report.pack(fill="both", expand=True)
        self.cv_art = View(main, "art")
        self.cv_art.pack(side="left", fill="both", expand=True)
        self.cv_art.redraw = self._draw_art
        self.dxf_layer_vars = {}
        return f

    def _startup(self):
        self._refresh_recent()
        if self.recent:
            self.set_status("Open a DXF, or pick a past project to re-cut.")
        else:
            self.open_dxf()

    def _enter_0(self):
        self._refresh_recent()

    def open_dxf(self):
        if self.sender:
            return
        p = filedialog.askopenfilename(title="Open DXF artwork", filetypes=[("DXF drawings", "*.dxf")],
                                       initialdir=self.s.get("last_dir") or os.path.expanduser("~"))
        if not p:
            return
        if self._load_dxf(p):
            self.s["last_dir"] = os.path.dirname(p)
            self.project_name = os.path.splitext(os.path.basename(p))[0]
            self.source_path = p
            self.lbl_file.configure(text=os.path.basename(p))
            self.v_recent.set("")
            self.show(0)

    def _load_dxf(self, p):
        try:
            data = dxf_import.load(p)
        except Exception as e:
            messagebox.showerror("Could not read DXF", f"{os.path.basename(p)}:\n{e}")
            return False
        if not data.loops and not data.chains:
            messagebox.showerror("No line work", "That DXF has no lines, arcs, curves or polylines to cut.")
            return False
        self.path, self.data = p, data
        self.v_units.set(data.units)
        self.lbl_units.configure(text="(from file)" if data.units_from_file else "(guessed, check this)")
        for w in self.layer_box.winfo_children():
            w.destroy()
        self.dxf_layer_vars = {}
        for name, n in sorted(data.layers.items()):
            var = tk.BooleanVar(value=True)
            ttk.Checkbutton(self.layer_box, text=f"{name}  ({n})", variable=var,
                            command=self._rebuild_regions).pack(anchor="w")
            self.dxf_layer_vars[name] = var
        self.layers = [J.LayerDef("Color 1", PALETTE[0])]
        self.layer_done.clear()
        self.start_x, self.tests_cut = None, 0
        self.layer_done.clear()
        self.layer_skip.clear()
        self.run_layer = 0
        self.v_height.set("")
        self._rebuild_regions()
        return True

    # ------------------------------------------------ saved projects
    def _refresh_recent(self):
        self.recent = projects.list_all()
        self.cb_recent.configure(values=[projects.label(m) for m in self.recent])
        if not self.recent:
            self.v_recent.set("")

    def _pick_recent(self):
        i = self.cb_recent.current()
        if 0 <= i < len(self.recent):
            self.load_project(self.recent[i])

    def _remove_recent(self):
        i = self.cb_recent.current()
        if not (0 <= i < len(self.recent)):
            messagebox.showinfo("Remove project", "Pick a project in the list first.")
            return
        m = self.recent[i]
        if messagebox.askyesno("Remove project", f"Remove '{m['name']}' from the list?\n\n"
                                                 "Your original DXF file is not touched."):
            projects.remove(m)
            self.v_recent.set("")
            self._refresh_recent()

    def project_state(self):
        return {
            "units": self.v_units.get(),
            "dxf_layers": sorted(k for k, v in self.dxf_layer_vars.items() if v.get()),
            "layers": [[l.name, l.color] for l in self.layers],
            "regions": [[r.layer, r.style, r.frame_side] for r in self.regions],
            "width": fnum(self.v_width, 3.5),
            "rotate": bool(self.v_rotate.get()),
            "copies": self.copies(),
            "design": {k: self.s[k] for k in projects.DESIGN_KEYS},
            "source": self.source_path or "",
        }

    def save_project(self):
        if not (self.path and self.regions and self.project_name):
            return
        try:
            projects.save(self.project_name, self.path, self.project_state())
        except OSError as e:
            self.log(f"Could not save the project for re-cuts: {e}")

    def load_project(self, m):
        if self.sender or not self._load_dxf(m["dxf"]):
            return
        self.v_units.set(m.get("units", self.v_units.get()))
        self.lbl_units.configure(text="(saved with project)")
        wanted = set(m.get("dxf_layers", []))
        if wanted:
            for k, var in self.dxf_layer_vars.items():
                var.set(k in wanted)
            self._rebuild_regions()
        self.layers = [J.LayerDef(n, c) for n, c in m.get("layers", [])] or [J.LayerDef("Color 1", PALETTE[0])]
        saved = m.get("regions", [])
        if len(saved) == len(self.regions):
            for r, rec in zip(self.regions, saved):
                layer, style = rec[0], rec[1]
                side = rec[2] if len(rec) > 2 else "in"
                r.layer = layer if layer is None or layer < len(self.layers) else None
                r.style = style if style in ("solid", "frame") else "solid"
                r.frame_side = side if side in G.FRAME_SIDES else "in"
        else:
            messagebox.showwarning("Project changed", "The saved color choices don't match this artwork any more. "
                                                      "Check the Colors step.")
        for k, val in m.get("design", {}).items():
            if k in self.vb:
                self.vb[k].set(bool(val))
            elif k in self.v:
                self.v[k].set(str(val))
            self.s[k] = val
        self.v_rotate.set(bool(m.get("rotate", False)))
        self.v_copies.set(str(m.get("copies", 1)))
        self._set_width(float(m.get("width", 3.5)))
        self.project_name, self.source_path = m["name"], m.get("source") or None
        self.lbl_file.configure(text=f"Project: {m['name']}")
        projects.touch(m)
        self.plan_key = None
        self._draw_art()
        self.show(0)
        self.set_status(f"Loaded '{m['name']}'. Check the Material step for what's loaded now, then continue.")

    def _rebuild_regions(self):
        en = {k for k, v in self.dxf_layer_vars.items() if v.get()}
        self.regions, report = G.build_regions(self.data, en)
        self.sel.clear()
        self.txt_report.delete("1.0", "end")
        self.txt_report.insert("end", "\n\n".join(report))
        self._art_refresh()

    def _art_refresh(self):
        b = J.source_bounds(self.regions) if self.regions else None
        if b:
            u = self.unit_scale()
            w, h = (b[2] - b[0]) * u, (b[3] - b[1]) * u
            self.lbl_size.configure(text=f"Drawing size: {w:.2f} x {h:.2f} in")
            if not self.v_height.get():
                self._set_width(fnum(self.v_width, 3.5))
        self._draw_art()

    def _draw_art(self):
        c = self.cv_art
        c.delete("all")
        if not self.regions:
            c.create_text(20, 20, anchor="nw", text="Open a DXF to begin.", fill="#888", font=("Segoe UI", 11))
            return
        allb = [r.geom.bounds for r in self.regions]
        c.fit((min(b[0] for b in allb), min(b[1] for b in allb), max(b[2] for b in allb), max(b[3] for b in allb)))
        for r in self.regions:
            c.poly(r.geom, fill="#d9d9d9" if r.layer is not None else "", outline="#333")

    # ================================================ 2 colors
    def _page_colors(self):
        f = self.page("2. Colors and areas",
                      "Each color is cut from its own vinyl. Click an area (Ctrl+click to add, drag a box to select "
                      "several), then choose its color and style. 'Frame' turns an area into an outline band with "
                      "the wall thickness below (e.g. honeycomb cells), placed inside the line, centered on it, or "
                      "outside it. Exclude anything that isn't artwork.")
        main = ttk.Frame(f)
        main.pack(fill="both", expand=True)
        right = ttk.Frame(main, width=int(320 * self.sc))
        right.pack(side="right", fill="y", padx=(10, 0))
        right.pack_propagate(False)

        ttk.Label(right, text="Colors (bottom layer first)", font=("Segoe UI", 10, "bold")).pack(anchor="w")
        self.layer_rows = ttk.Frame(right)
        self.layer_rows.pack(fill="x", pady=(2, 2))
        ttk.Button(right, text="+ Add color", command=self.add_layer).pack(anchor="w", pady=(0, 10))

        ttk.Label(right, text="Selected areas", font=("Segoe UI", 10, "bold")).pack(anchor="w")
        self.lbl_sel = ttk.Label(right, text="None selected", style="Hint.TLabel")
        self.lbl_sel.pack(anchor="w")
        self.assign_box = ttk.Frame(right)
        self.assign_box.pack(fill="x", pady=4)
        sr = ttk.Frame(right)
        sr.pack(fill="x", pady=2)
        ttk.Label(sr, text="Style:").pack(side="left")
        for val, txt in (("solid", "Solid"), ("frame", "Frame")):
            ttk.Radiobutton(sr, text=txt, value=val, variable=self.v_style,
                            command=lambda: self.apply_sel(style=self.v_style.get())).pack(side="left", padx=4)
        fr = ttk.Frame(right)
        fr.pack(fill="x", pady=2)
        ttk.Label(fr, text="Frame:").pack(side="left")
        for val, txt in (("in", "Inside line"), ("center", "Centered"), ("out", "Outside line")):
            ttk.Radiobutton(fr, text=txt, value=val, variable=self.v_side,
                            command=self._set_side).pack(side="left", padx=4)
        sb = ttk.Frame(right)
        sb.pack(fill="x", pady=(6, 10))
        ttk.Button(sb, text="Select all", command=lambda: self.select([i for i in range(len(self.regions))])).pack(side="left")
        ttk.Button(sb, text="Shapes", command=lambda: self.select(
            [i for i, r in enumerate(self.regions) if r.source == "shape"])).pack(side="left", padx=4)
        ttk.Button(sb, text="Line areas", command=lambda: self.select(
            [i for i, r in enumerate(self.regions) if r.source == "area"])).pack(side="left")

        grid = ttk.Frame(right)
        grid.pack(fill="x")
        for r, (k, label) in enumerate((("frame_wall", "Frame wall (in)"),
                                        ("join_gap_mm", "Join gaps narrower than (mm)"))):
            ttk.Label(grid, text=label).grid(row=r, column=0, sticky="w", pady=2)
            e = ttk.Entry(grid, textvariable=self.v[k], width=7)
            e.grid(row=r, column=1, padx=6)
            e.bind("<FocusOut>", lambda ev: self._draw_colors())
        ttk.Label(right, text="Join gaps closes hairline gaps between pieces of the same color (letters "
                              "exported in parts). Set 0 to keep deliberate stencil gaps.",
                  style="Hint.TLabel", wraplength=300, justify="left").pack(anchor="w", pady=(6, 0))

        self.cv_col = View(main, "art", cursor="crosshair")
        self.cv_col.pack(side="left", fill="both", expand=True)
        self.cv_col.redraw = self._draw_colors
        self.cv_col.bind("<ButtonPress-1>", self._col_press)
        self.cv_col.bind("<B1-Motion>", self._col_drag)
        self.cv_col.bind("<ButtonRelease-1>", self._col_release)
        self._drag = None
        return f

    def _enter_1(self):
        self._layer_rows()
        self._draw_colors()

    def _layer_rows(self):
        for w in self.layer_rows.winfo_children():
            w.destroy()
        for i, ld in enumerate(self.layers):
            r = ttk.Frame(self.layer_rows)
            r.pack(fill="x", pady=1)
            sw = tk.Label(r, bg=ld.color, width=3, relief="solid", bd=1, cursor="hand2")
            sw.pack(side="left")
            sw.bind("<Button-1>", lambda e, i=i: self.pick_color(i))
            var = tk.StringVar(value=ld.name)
            e = ttk.Entry(r, textvariable=var, width=14)
            e.pack(side="left", padx=4)
            var.trace_add("write", lambda *a, i=i, var=var: self._rename(i, var.get()))
            ttk.Button(r, text="^", width=2, command=lambda i=i: self.move_layer(i, -1)).pack(side="left")
            ttk.Button(r, text="v", width=2, command=lambda i=i: self.move_layer(i, 1)).pack(side="left")
            if len(self.layers) > 1:
                ttk.Button(r, text="x", width=2, command=lambda i=i: self.remove_layer(i)).pack(side="left")
        for w in self.assign_box.winfo_children():
            w.destroy()
        for i, ld in enumerate(self.layers):
            ttk.Button(self.assign_box, text=f"Set to {ld.name}",
                       command=lambda i=i: self.apply_sel(layer=i)).pack(fill="x", pady=1)
        ttk.Button(self.assign_box, text="Exclude (don't cut)",
                   command=lambda: self.apply_sel(layer=None)).pack(fill="x", pady=1)

    def _rename(self, i, name):
        if i < len(self.layers):
            self.layers[i].name = name.strip() or f"Color {i + 1}"
            for w, ld in zip(self.assign_box.winfo_children(), self.layers):
                w.configure(text=f"Set to {ld.name}")

    def add_layer(self):
        n = len(self.layers)
        self.layers.append(J.LayerDef(f"Color {n + 1}", PALETTE[n % len(PALETTE)]))
        self._layer_rows()

    def remove_layer(self, i):
        for r in self.regions:
            if r.layer == i:
                r.layer = 0 if i != 0 else (1 if len(self.layers) > 1 else 0)
            if r.layer is not None and r.layer > i:
                r.layer -= 1
        del self.layers[i]
        for r in self.regions:
            if r.layer is not None and r.layer >= len(self.layers):
                r.layer = len(self.layers) - 1
        self._layer_rows()
        self._draw_colors()

    def move_layer(self, i, d):
        j = i + d
        if not (0 <= j < len(self.layers)):
            return
        self.layers[i], self.layers[j] = self.layers[j], self.layers[i]
        for r in self.regions:
            if r.layer == i:
                r.layer = j
            elif r.layer == j:
                r.layer = i
        self._layer_rows()
        self._draw_colors()

    def pick_color(self, i):
        c = colorchooser.askcolor(self.layers[i].color, title=f"Color for {self.layers[i].name}")
        if c and c[1]:
            self.layers[i].color = c[1]
            self._layer_rows()
            self._draw_colors()

    def select(self, idx, add=False):
        self.sel = (self.sel | set(idx)) if add else set(idx)
        if self.sel:
            styles = {self.regions[i].style for i in self.sel}
            self.v_style.set(styles.pop() if len(styles) == 1 else "")
            sides = {self.regions[i].frame_side for i in self.sel if self.regions[i].style == "frame"}
            self.v_side.set(sides.pop() if len(sides) == 1 else "")
        self.lbl_sel.configure(text=f"{len(self.sel)} area(s) selected" if self.sel else "None selected")
        self._draw_colors()

    def apply_sel(self, **kw):
        if not self.sel:
            messagebox.showinfo("Select areas", "Click areas in the drawing first.")
            return
        for i in self.sel:
            for k, v in kw.items():
                setattr(self.regions[i], k, v)
        self._draw_colors()

    def _set_side(self):
        # picking a frame position makes the selection a frame
        self.v_style.set("frame")
        self.apply_sel(style="frame", frame_side=self.v_side.get())

    def _hit(self, wx, wy):
        p = Point(wx, wy)
        hits = [(r.geom.area, i) for i, r in enumerate(self.regions)
                if (Polygon(r.geom.exterior) if isinstance(r.geom, Polygon) else r.geom).contains(p)]
        return min(hits)[1] if hits else None

    def _col_press(self, e):
        self._drag = (e.x, e.y, None)

    def _col_drag(self, e):
        if not self._drag:
            return
        x0, y0, rid = self._drag
        if rid:
            self.cv_col.delete(rid)
        rid = self.cv_col.create_rectangle(x0, y0, e.x, e.y, outline="#1e6fd9", dash=(3, 2))
        self._drag = (x0, y0, rid)

    def _col_release(self, e):
        if not self._drag:
            return
        x0, y0, rid = self._drag
        self._drag = None
        add = bool(e.state & 0x0004) or bool(e.state & 0x0001)   # Ctrl or Shift
        if rid:
            self.cv_col.delete(rid)
        if abs(e.x - x0) > 4 or abs(e.y - y0) > 4:
            ax, ay = self.cv_col.w(x0, y0)
            bx, by = self.cv_col.w(e.x, e.y)
            rect = sbox(min(ax, bx), min(ay, by), max(ax, bx), max(ay, by))
            self.select([i for i, r in enumerate(self.regions) if rect.contains(r.geom)], add)
        else:
            i = self._hit(*self.cv_col.w(e.x, e.y))
            if i is None:
                self.select([], add) if not add else None
            elif add and i in self.sel:
                self.sel.discard(i)
                self.select(list(self.sel))
            else:
                self.select([i], add)

    def _draw_colors(self):
        c = self.cv_col
        c.delete("all")
        if not self.regions:
            return
        allb = [r.geom.bounds for r in self.regions]
        c.fit((min(b[0] for b in allb), min(b[1] for b in allb), max(b[2] for b in allb), max(b[3] for b in allb)))
        wall_src = fnum(self.v["frame_wall"], 0.06) / max(self._scale_inch(), 1e-9)
        # bottom colour first, excluded on top as dashed outlines so they stay clickable-visible
        order = sorted(range(len(self.regions)), key=lambda i: (
            -1 if self.regions[i].layer is None else self.regions[i].layer, -self.regions[i].geom.area))
        drawn = set()
        for i in order:
            r = self.regions[i]
            if r.layer is None:
                c.poly(r.geom, fill="", outline="#aaa", dash=(3, 3))
            elif r.style == "frame":
                if r.layer in drawn:
                    continue
                drawn.add(r.layer)   # all frames of a color together, so shared walls show as cut
                col = self.layers[r.layer].color
                band = G.compose_layer([(q.geom, "frame", q.frame_side) for q in self.regions
                                        if q.layer == r.layer and q.style == "frame"], wall_src, 0)
                c.poly(band, fill=col, outline=col)
            else:
                col = self.layers[r.layer].color
                c.poly(r.geom, fill=col, outline="#000" if col.lower() in ("#ffffff", "#fff") else col)
        for i in self.sel:
            c.poly(self.regions[i].geom, fill="", outline="#1e6fd9", width=2.5)

    def _scale_inch(self):
        """Finished inches per source unit at the chosen size."""
        b = J.source_bounds(self.regions)
        if not b:
            return 1
        return fnum(self.v_width, 3.5) / max(b[2] - b[0], 1e-9)

    # ================================================ 3 material
    def _page_material(self):
        f = self.page("3. Material", "Tell VinylCut what's loaded. Heat-transfer (iron-on) vinyl is cut mirrored, "
                                     "with the shiny carrier side down; adhesive vinyl is cut as drawn.")
        box = ttk.LabelFrame(f, text="Vinyl type", padding=10)
        box.pack(fill="x", pady=6)
        ttk.Radiobutton(box, text="Adhesive vinyl (stickers, decals)", value="sticker",
                        variable=self.v_material).pack(anchor="w", pady=2)
        ttk.Radiobutton(box, text="Heat-transfer / iron-on vinyl (shirts) - artwork is mirrored automatically",
                        value="htv", variable=self.v_material).pack(anchor="w", pady=2)
        dim = ttk.LabelFrame(f, text="Material size", padding=10)
        dim.pack(fill="x", pady=6)
        rows = [("roll_width", "Roll or sheet width (in)", "Across the cutter."),
                ("edge_margin", "Keep clear of edges (in)", "Nothing is cut closer than this to any edge. 0.25 in recommended."),
                ("material_length", "Length available (in)", "0 = a roll (no limit). For sheets, enter the sheet length.")]
        for r, (k, label, hint) in enumerate(rows):
            ttk.Label(dim, text=label).grid(row=r, column=0, sticky="w", pady=3)
            ttk.Entry(dim, textvariable=self.v[k], width=8).grid(row=r, column=1, padx=8)
            ttk.Label(dim, text=hint, style="Hint.TLabel").grid(row=r, column=2, sticky="w")
        blade = ttk.LabelFrame(f, text="Blade", padding=10)
        blade.pack(fill="x", pady=6)
        rows = [("blade_offset_mm", "Blade offset (mm)", "From the calibration grid. 0.45 mm for the current blade; re-check after changing blades."),
                ("overcut_mm", "Overcut (mm)", "Closed shapes are cut this far past their start so corners separate cleanly.")]
        for r, (k, label, hint) in enumerate(rows):
            ttk.Label(blade, text=label).grid(row=r, column=0, sticky="w", pady=3)
            ttk.Entry(blade, textvariable=self.v[k], width=8).grid(row=r, column=1, padx=8)
            ttk.Label(blade, text=hint, style="Hint.TLabel").grid(row=r, column=2, sticky="w")
        return f

    # ================================================ 4 size & copies
    def _page_size(self):
        f = self.page("4. Size and copies", "Set the finished size, how many copies, and the extras that make weeding "
                                            "and layering easier. Copies are packed across the roll to save vinyl.")
        top = ttk.Frame(f)
        top.pack(fill="x")
        sz = ttk.LabelFrame(top, text="Finished size", padding=10)
        sz.pack(side="left", fill="y")
        ttk.Label(sz, text="Width (in)").grid(row=0, column=0, sticky="w")
        ew = ttk.Entry(sz, textvariable=self.v_width, width=8)
        ew.grid(row=0, column=1, padx=6, pady=3)
        ttk.Label(sz, text="Height (in)").grid(row=1, column=0, sticky="w")
        eh = ttk.Entry(sz, textvariable=self.v_height, width=8)
        eh.grid(row=1, column=1, padx=6, pady=3)
        ew.bind("<KeyRelease>", lambda e: self._set_width(fnum(self.v_width, 0), from_entry=True))
        eh.bind("<KeyRelease>", lambda e: self._set_height(fnum(self.v_height, 0)))
        pr = ttk.Frame(sz)
        pr.grid(row=2, column=0, columnspan=2, pady=(6, 0), sticky="w")
        for i, (name, w) in enumerate(PRESETS):
            ttk.Button(pr, text=f"{name} {w:g}\"", command=lambda w=w: self._set_width(w)).grid(
                row=i // 2, column=i % 2, sticky="ew", padx=1, pady=1)

        cp = ttk.LabelFrame(top, text="Copies and layout", padding=10)
        cp.pack(side="left", fill="y", padx=10)
        ttk.Label(cp, text="Copies").grid(row=0, column=0, sticky="w")
        sp = ttk.Spinbox(cp, from_=1, to=500, textvariable=self.v_copies, width=6, command=self._size_refresh)
        sp.grid(row=0, column=1, padx=6, pady=3, sticky="w")
        sp.bind("<KeyRelease>", lambda e: self._size_refresh())
        ttk.Radiobutton(cp, text="As drawn", value=False, variable=self.v_rotate,
                        command=self._size_refresh).grid(row=1, column=0, columnspan=2, sticky="w")
        ttk.Radiobutton(cp, text="Rotated 90 degrees", value=True, variable=self.v_rotate,
                        command=self._size_refresh).grid(row=2, column=0, columnspan=2, sticky="w")
        self.lbl_orient = ttk.Label(cp, text="", style="Hint.TLabel", justify="left")
        self.lbl_orient.grid(row=3, column=0, columnspan=2, sticky="w", pady=(4, 0))

        ad = ttk.LabelFrame(top, text="Weeding and layering extras", padding=10)
        ad.pack(side="left", fill="both", expand=True)
        rows = [("weed_box", "Weed box around each copy", "weed_margin", "margin (in)"),
                ("weed_lines", "Weeding lines through the waste", "weed_spacing", "spacing (in)"),
                ("reg_marks", "Registration marks (2+ colors)", None, ""),
                ("center_ticks", "Center ticks on the weed box", None, "")]
        for r, (bk, label, vk, vl) in enumerate(rows):
            ttk.Checkbutton(ad, text=label, variable=self.vb[bk], command=self._size_refresh).grid(row=r, column=0, sticky="w", pady=2)
            if vk:
                ttk.Label(ad, text=vl).grid(row=r, column=1, sticky="e", padx=(10, 4))
                e = ttk.Entry(ad, textvariable=self.v[vk], width=6)
                e.grid(row=r, column=2)
                e.bind("<FocusOut>", lambda ev: self._size_refresh())
        ttk.Label(ad, text="Space between copies without a weed box (in)").grid(row=4, column=0, sticky="w", pady=2)
        e = ttk.Entry(ad, textvariable=self.v["copy_gap"], width=6)
        e.grid(row=4, column=2)
        e.bind("<FocusOut>", lambda ev: self._size_refresh())
        self.marks_warn = ttk.Frame(ad)
        self.marks_warn.grid(row=6, column=0, columnspan=3, sticky="w", pady=(6, 0))
        ttk.Label(self.marks_warn, text="Registration marks need a weed-box margin of 0.25 in or more; "
                                        "with this margin they will NOT be cut.", style="Warn.TLabel",
                  wraplength=300, justify="left").pack(side="left")
        ttk.Button(self.marks_warn, text="Set margin to 0.25", command=self._fix_margin).pack(side="left", padx=6)
        ttk.Label(ad, text="Weed boxes of neighboring copies share edges: those lines are your scissor "
                           "guides for cutting copies apart.", style="Hint.TLabel", wraplength=380,
                  justify="left").grid(row=5, column=0, columnspan=3, sticky="w", pady=(6, 0))

        self.txt_summary = tk.Text(f, height=9, wrap="word", relief="flat", bg="#f6f6f6", font=("Segoe UI", 10))
        self.txt_summary.pack(fill="both", expand=True, pady=(10, 0))
        return f

    def _fix_margin(self):
        self.v["weed_margin"].set("0.25")
        self._size_refresh()

    def _marks_dropped(self):
        return (self.vb["reg_marks"].get() and self.vb["weed_box"].get() and fnum(self.v["weed_margin"], 0.3) < 0.25
                and len({r.layer for r in self.regions if r.layer is not None}) > 1)

    def _aspect(self):
        b = J.source_bounds(self.regions)
        return (b[3] - b[1]) / (b[2] - b[0]) if b and b[2] > b[0] else 1

    def _set_width(self, w, from_entry=False):
        if w <= 0:
            return
        if not from_entry:
            self.v_width.set(f"{w:g}")
        self.v_height.set(f"{w * self._aspect():.3f}".rstrip("0").rstrip("."))
        if self.step == 3:
            self._size_refresh()

    def _set_height(self, h):
        if h <= 0:
            return
        self.v_width.set(f"{h / self._aspect():.3f}".rstrip("0").rstrip("."))
        self._size_refresh()

    def _enter_3(self):
        if not self.v_height.get():
            self._set_width(fnum(self.v_width, 3.5))
        self._size_refresh()

    def _size_refresh(self):
        if self.step != 3 or not self.regions:
            return
        if self._marks_dropped():
            self.marks_warn.grid()
        else:
            self.marks_warn.grid_remove()
        p = self.get_plan()
        t = self.txt_summary
        t.delete("1.0", "end")
        # compare orientations
        try:
            alt = J.plan(self.regions, self.layers, self.unit_scale(), max(fnum(self.v_width, 1), 0.1), self.s,
                         self.copies(), not self.v_rotate.get(), self.start_x)
            def desc(pp):
                if pp.errors:
                    return "doesn't fit"
                return f"{pp.cols} across, {pp.layers[0].length_used:.1f} in of roll per color"
            cur, oth = desc(p), desc(alt)
            self.lbl_orient.configure(text=f"This way: {cur}\nOther way: {oth}")
        except Exception:
            pass
        if p.errors:
            t.insert("end", "Can't lay this out:\n\n" + "\n".join(p.errors))
            return
        w, h = p.art_size
        t.insert("end", f"Finished artwork: {w:.2f} in across x {h:.2f} in along the roll"
                        f"{'  (mirrored for iron-on)' if self.s['material'] == 'htv' else ''}\n")
        t.insert("end", f"Layout: {p.cols} across x {p.rows} row(s); each copy takes {p.cell[1]:.2f} x {p.cell[0]:.2f} in\n")
        for L in p.layers:
            t.insert("end", f"  {L.name}: uses {L.length_used:.1f} in of roll from the origin; "
                            f"cut length {L.cut_length:.0f} in\n")
        if p.warnings:
            t.insert("end", "\nCheck:\n" + "\n".join("  - " + w for w in p.warnings))

    # ================================================ 5 preview
    def _page_preview(self):
        f = self.page("5. Preview", "How the job sits on the material, one color at a time. The origin is the "
                                    "corner you set with the cutter's arrow keys. Grey bands are the edge margins.")
        bar = ttk.Frame(f)
        bar.pack(fill="x")
        self.prev_layers = ttk.Frame(bar)
        self.prev_layers.pack(side="left")
        cut_row = ttk.Frame(f)
        cut_row.pack(fill="x", pady=(6, 0))
        ttk.Label(cut_row, text="Cut these colors:", font=("Segoe UI", 10, "bold")).pack(side="left")
        self.cut_checks = ttk.Frame(cut_row)
        self.cut_checks.pack(side="left", padx=6)
        ttk.Label(cut_row, text="Untick a color to skip it (e.g. a re-cut of one color). The layout stays the "
                                "same, so it still lines up with the other colors.", style="Hint.TLabel").pack(side="left", padx=8)
        ttk.Button(bar, text="Save cut file (.plt)...", command=self.export_plt).pack(side="right")
        main = ttk.Frame(f)
        main.pack(fill="both", expand=True, pady=(6, 0))
        self.txt_prev = tk.Text(main, width=40, wrap="word", relief="flat", bg="#f6f6f6", font=("Segoe UI", 9))
        self.txt_prev.pack(side="right", fill="y", padx=(10, 0))
        self.cv_prev = View(main, "cutter")
        self.cv_prev.pack(side="left", fill="both", expand=True)
        self.cv_prev.redraw = self._draw_preview
        return f

    def _enter_4(self):
        p = self.get_plan()
        for w in self.prev_layers.winfo_children():
            w.destroy()
        if self.v_prev_layer.get() >= len(p.layers):
            self.v_prev_layer.set(0)
        for i, L in enumerate(p.layers):
            ttk.Radiobutton(self.prev_layers, text=L.name, value=i, variable=self.v_prev_layer,
                            command=self._draw_preview).pack(side="left", padx=4)
        for w in self.cut_checks.winfo_children():
            w.destroy()
        self.layer_skip = {i for i in self.layer_skip if i < len(p.layers)}
        for i, L in enumerate(p.layers):
            var = tk.BooleanVar(value=i not in self.layer_skip)
            ttk.Checkbutton(self.cut_checks, text=L.name, variable=var,
                            command=lambda i=i, var=var: self._toggle_cut(i, var.get())).pack(side="left", padx=4)
        self._draw_preview()

    def _toggle_cut(self, i, on):
        (self.layer_skip.discard if on else self.layer_skip.add)(i)
        if self.run_layer in self.layer_skip or self.run_layer in self.layer_done:
            todo = self._pending()
            if todo:
                self.run_layer = todo[0]
                self.start_x, self.tests_cut, self.setup_sub = None, 0, 0

    def _pending(self):
        """Colors still to cut this session, in layer order."""
        n = len(self.plan.layers) if self.plan else 0
        return [i for i in range(n) if i not in self.layer_done and i not in self.layer_skip]

    def _draw_preview(self):
        c = self.cv_prev
        c.delete("all")
        p = self.plan
        if not p or p.errors or not p.layers:
            return
        L = p.layers[min(self.v_prev_layer.get(), len(p.layers) - 1)]
        rw, m = self.s["roll_width"], self.s["edge_margin"]
        length = max(L.length_used + 1.0, 6.0)
        if self.s["material_length"]:
            length = max(length, self.s["material_length"])
        c.fit((-0.6, -0.2, length, rw + 0.2))
        c.poly(sbox(0, 0, length, rw), fill="#f7f7f2", outline="#999")
        if self.s["material_length"]:
            c.line([(self.s["material_length"], 0), (self.s["material_length"], rw)], fill="#a33", width=2)
        for band in (sbox(0, 0, length, m), sbox(0, rw - m, length, rw), sbox(0, 0, m, rw)):
            c.poly(band, fill="#e4e4e4", outline="")
        col = L.color
        for art in L.art:
            c.poly(art, fill=col, outline="#000" if col.lower() in ("#ffffff", "#fff") else col)
        if L.thin is not None and not L.thin.is_empty:
            c.poly(L.thin, fill="#ff00ff", outline="#ff00ff")
        for mk in L.marks:
            c.poly(mk, fill="#000", outline="#000")
        for l in L.weed:
            c.line(l, fill="#3a7bd5")
        for l in L.ticks:
            c.line(l, fill="#2e8b3c", width=2)
        for l in L.boxes:
            c.line(l, fill="#333", dash=(4, 3))
        ox, oy = c.s(0, 0)
        c.create_oval(ox - 5, oy - 5, ox + 5, oy + 5, fill="#d22", outline="")
        c.create_text(ox + 8, oy - 8, text="origin", anchor="sw", fill="#d22", font=("Segoe UI", 9, "bold"))
        ax, ay = c.s(length * 0.5, -0.35)
        c.create_text(ax, ay, text="along the roll (vinyl feeds this way)", angle=90, fill="#666", font=("Segoe UI", 9))
        bx, by = c.s(-0.35, rw / 2)
        c.create_text(bx, by, text=f"across the roll: {rw:g} in", fill="#666", font=("Segoe UI", 9))

        t = self.txt_prev
        t.delete("1.0", "end")
        w, h = p.art_size
        t.insert("end", f"{L.name}\n", ("b",))
        t.tag_configure("b", font=("Segoe UI", 10, "bold"))
        t.insert("end", f"{len(L.art)} copies, {p.cols} across x {p.rows} row(s)\n"
                        f"Artwork {w:.2f} x {h:.2f} in{' (mirrored)' if self.s['material'] == 'htv' else ''}\n"
                        f"Roll used: {L.length_used:.1f} in from the origin\n"
                        f"Cut length: {L.cut_length:.0f} in\n\n"
                        "Key: blue = weeding lines, dashed = weed box / cut-apart, green = center ticks, "
                        "black squares = registration marks, magenta = narrower than 1 mm\n")
        if p.warnings:
            t.insert("end", "\nCheck:\n" + "\n".join("- " + x for x in p.warnings))

    def export_plt(self):
        p = self.get_plan()
        if p.errors or not p.layers:
            return
        base = os.path.splitext(os.path.basename(self.path or "job"))[0]
        d = filedialog.askdirectory(title="Folder for cut files", initialdir=self.s.get("last_dir") or None)
        if not d:
            return
        names = []
        for L in p.layers:
            fn = os.path.join(d, f"{base} - {L.name}.plt")
            with open(fn, "w", encoding="ascii") as fh:
                fh.write("".join(seg[1] for seg in L.segments))
            names.append(os.path.basename(fn))
        messagebox.showinfo("Saved", "Saved HPGL cut files:\n" + "\n".join(names))

    # ================================================ 6 machine setup
    SETUP = [
        ("Load the vinyl",
         "1. Lift the pinch-roller lever.\n"
         "2. Feed the {name} vinyl in from the back, shiny carrier side {side}, until it reaches the cutting strip.\n"
         "3. Square it up using the guide marks so it feeds straight (a skewed load walks sideways on long jobs).\n"
         "4. Put the pinch rollers about 1/2 in in from each edge, over the white/black grit squares on the bar.\n"
         "5. Lower the lever."),
        ("Pressure and speed",
         "Set these on the cutter's panel with the FORCE and SPEED keys.\n\n"
         "Starting points: adhesive vinyl about 100 g at 400-500 mm/s; heat-transfer vinyl a little less force. "
         "Raise the force if the test cut doesn't weed; lower it if the backing is scored through.\n\n"
         "VinylCut doesn't change force or speed; the panel settings are used."),
        ("Set the origin",
         "Use the arrow keys to move the blade to the starting corner of fresh vinyl (just past any earlier "
         "cuts if this roll was used before), then press OK on the cutter.\n\n"
         "Everything is measured from this point, and the {margin:g} in edge margin is added automatically."),
        ("Test cut",
         "Cuts a 0.6 in square with a triangle inside at the origin. Peel the triangle and the square's waste:\n"
         "  - Clean release, backing only lightly marked: good.\n"
         "  - Vinyl stretches or tears: raise force (or the blade is dull / too short).\n"
         "  - Backing is cut through: lower force or shorten the blade.\n"
         "  - Corners rounded or not closed: adjust the blade offset below."),
    ]

    def _page_setup(self):
        f = self.page("6. Machine setup", "")
        self.lbl_setup_layer = ttk.Label(f, text="", font=("Segoe UI", 11, "bold"))
        self.lbl_setup_layer.pack(anchor="w", pady=(0, 6))
        self.setup_tabs = ttk.Frame(f)
        self.setup_tabs.pack(fill="x")
        self.setup_lbls = []
        for i, (name, _) in enumerate(self.SETUP):
            l = ttk.Label(self.setup_tabs, text=f"{i + 1}. {name}", style="Step.TLabel")
            l.pack(side="left")
            self.setup_lbls.append(l)
        box = ttk.Frame(f, padding=(4, 12))
        box.pack(fill="both", expand=True)
        self.lbl_setup = ttk.Label(box, text="", wraplength=820, justify="left", font=("Segoe UI", 10))
        self.lbl_setup.pack(anchor="w")
        self.test_box = ttk.Frame(box)
        tb1 = ttk.Frame(self.test_box)
        tb1.pack(anchor="w", pady=(10, 4))
        self.btn_test = ttk.Button(tb1, text="Cut test", style="Big.TButton", command=self.cut_test)
        self.btn_test.pack(side="left")
        ttk.Label(tb1, text="Blade offset (mm)").pack(side="left", padx=(16, 4))
        ttk.Spinbox(tb1, from_=0, to=1.5, increment=0.05, textvariable=self.v["blade_offset_mm"], width=6).pack(side="left")
        self.lbl_test = ttk.Label(self.test_box, text="", style="Hint.TLabel")
        self.lbl_test.pack(anchor="w")
        sx = self.sx_row = ttk.Frame(box)
        sx.pack(anchor="w", pady=(14, 0))
        ttk.Label(sx, text="Start the job this far from the origin along the roll (in):").pack(side="left")
        self.v_startx = tk.StringVar()
        e = ttk.Entry(sx, textvariable=self.v_startx, width=7)
        e.pack(side="left", padx=6)
        e.bind("<FocusOut>", lambda ev: self._set_startx())
        ttk.Label(sx, text="(moves past any test cuts automatically)", style="Hint.TLabel").pack(side="left")
        nav = ttk.Frame(f)
        nav.pack(fill="x", side="bottom")
        ttk.Button(nav, text="Skip setup, go to Cut", command=self._skip_setup).pack(side="left")
        self.btn_sub_next = ttk.Button(nav, text="Done, next >", style="Big.TButton",
                                       command=lambda: self._setup_go(self.setup_sub + 1))
        self.btn_sub_next.pack(side="right")
        self.btn_sub_back = ttk.Button(nav, text="< Previous", command=lambda: self._setup_go(self.setup_sub - 1))
        self.btn_sub_back.pack(side="right", padx=6)
        return f

    def _enter_5(self):
        p = self.get_plan()
        if not p.layers:
            return
        self.run_layer = min(self.run_layer, len(p.layers) - 1)
        L = p.layers[self.run_layer]
        n = len(p.layers)
        cutting = [i for i in range(n) if i not in self.layer_skip]
        pos = cutting.index(self.run_layer) + 1 if self.run_layer in cutting else 1
        skipped = f"   (skipping {', '.join(p.layers[i].name for i in sorted(self.layer_skip))})" if self.layer_skip else ""
        self.lbl_setup_layer.configure(text=f"Color {pos} of {len(cutting)}: {L.name}{skipped}")
        self.v_startx.set(f"{self.start_x if self.start_x is not None else self.s['edge_margin']:g}")
        self._setup_go(self.setup_sub)

    def _skip_setup(self):
        self.journal(f"Machine setup skipped at '{self.SETUP[self.setup_sub][0]}'.")
        self.goto(6)

    def _setup_go(self, i):
        if i > self.setup_sub:
            self.journal(f"Setup: '{self.SETUP[self.setup_sub][0]}' done.")
        if i >= len(self.SETUP):
            self.goto(6)
            return
        self.setup_sub = max(0, i)
        p = self.plan
        name = p.layers[self.run_layer].name if p and p.layers else ""
        for k, l in enumerate(self.setup_lbls):
            l.configure(style="StepOn.TLabel" if k == self.setup_sub else "Step.TLabel")
        txt = self.SETUP[self.setup_sub][1].format(
            name=name, side="down" if self.s["material"] == "htv" else "down (paper backing down)",
            margin=self.s["edge_margin"])
        self.lbl_setup.configure(text=txt)
        if self.setup_sub == 3:
            self.test_box.pack(anchor="w", fill="x", before=self.sx_row)
        else:
            self.test_box.pack_forget()
        self.btn_sub_back.state(["!disabled"] if self.setup_sub > 0 else ["disabled"])
        self.btn_sub_next.configure(text="Done, go to Cut >" if self.setup_sub == len(self.SETUP) - 1 else "Done, next >")

    def _set_startx(self):
        self.start_x = max(fnum(self.v_startx, self.s["edge_margin"]), self.s["edge_margin"])
        self.v_startx.set(f"{self.start_x:g}")

    def cut_test(self):
        self.save_settings()
        m = self.s["edge_margin"]
        x = m + self.tests_cut * 0.85
        data = J.test_cut(x, m, self.s["blade_offset_mm"], self.s["overcut_mm"])
        self.tests_cut += 1
        self.start_x = round(m + self.tests_cut * 0.85 + 0.15, 2)
        self.v_startx.set(f"{self.start_x:g}")
        self.lbl_test.configure(text="Sending test cut...")
        self.journal(f"Test cut {self.tests_cut} at {x:g} in, blade offset {self.s['blade_offset_mm']:g} mm.")
        self._send(data, "test")

    # ================================================ 7 cut
    def _page_cut(self):
        f = self.page("7. Cut", "Cuts the current color. With 'pause after first copy', the cutter stops after the "
                                "first copy so you can check it before the rest is cut.")
        self.lbl_cut_layer = ttk.Label(f, text="", font=("Segoe UI", 11, "bold"))
        self.lbl_cut_layer.pack(anchor="w")
        self.cut_layers = ttk.Frame(f)
        self.cut_layers.pack(anchor="w", pady=4)
        row = ttk.Frame(f)
        row.pack(fill="x", pady=6)
        self.btn_start = ttk.Button(row, text="Start cutting", style="Big.TButton", command=self.start_cut)
        self.btn_start.pack(side="left")
        self.btn_stop = ttk.Button(row, text="Stop", command=self.stop_cut)
        self.btn_stop.pack(side="left", padx=8)
        self.btn_stop.state(["disabled"])
        ttk.Checkbutton(row, text="Pause after the first copy for a check", variable=self.vb["pause_after_first"]
                        ).pack(side="left", padx=16)
        self.pb = ttk.Progressbar(f, maximum=1000)
        self.pb.pack(fill="x", pady=(6, 2))
        self.lbl_prog = ttk.Label(f, text="", style="Hint.TLabel")
        self.lbl_prog.pack(anchor="w")
        self.check_box = ttk.Frame(f, padding=10, relief="solid")
        ttk.Label(self.check_box, text="Check the first copy", font=("Segoe UI", 11, "bold")).pack(anchor="w")
        ttk.Label(self.check_box, text="Wait until the cutter stops moving. Peel a corner of the waste next to the "
                                       "first copy: it should lift cleanly without tearing the artwork or cutting the "
                                       "backing. Small details should be fully cut.", wraplength=820,
                  justify="left").pack(anchor="w", pady=4)
        cb = ttk.Frame(self.check_box)
        cb.pack(anchor="w")
        ttk.Button(cb, text="Looks good, cut the rest", style="Big.TButton", command=self.continue_cut).pack(side="left")
        ttk.Button(cb, text="Stop here", command=self.abandon_cut).pack(side="left", padx=8)
        self.txt_log = tk.Text(f, height=10, wrap="word", relief="flat", bg="#f6f6f6", font=("Segoe UI", 9))
        self.txt_log.pack(fill="both", expand=True, pady=(8, 0))
        self.next_box = ttk.Frame(f)
        self.next_box.pack(fill="x", pady=(8, 0))
        return f

    def _enter_6(self):
        p = self.get_plan()
        for w in self.cut_layers.winfo_children():
            w.destroy()
        for i, L in enumerate(p.layers):
            mark = ("skipped" if i in self.layer_skip else "done" if i in self.layer_done
                    else "current" if i == self.run_layer else "")
            ttk.Label(self.cut_layers, text=f"{L.name}{'  (' + mark + ')' if mark else ''}",
                      font=("Segoe UI", 9, "bold" if i == self.run_layer else "normal")).pack(side="left", padx=(0, 14))
        L = p.layers[self.run_layer]
        self.lbl_cut_layer.configure(text=f"Cutting {L.name}: {len(L.art)} copies, {L.cut_length:.0f} in of cutting, "
                                          f"starting {self.start_x if self.start_x is not None else self.s['edge_margin']:g} in from the origin")
        self._next_actions()

    def log(self, msg):
        self.txt_log.insert("end", time.strftime("%H:%M:%S  ") + msg + "\n")
        self.txt_log.see("end")
        self.journal(msg)

    def journal(self, msg):
        """Append to Documents\\VinylCut\\cut_log.txt, a record of what was set up and cut."""
        try:
            with open(os.path.join(config.data_dir(), "cut_log.txt"), "a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  [{self.project_name or '-'}]  {msg}\n")
        except OSError:
            pass

    def start_cut(self):
        if self.sender:
            return
        self.plan_key = None              # re-plan with the current pause setting and start position
        p = self.get_plan()
        if p.errors:
            messagebox.showwarning("Can't cut", "\n".join(p.errors))
            return
        if not cutter.find_cutter():
            messagebox.showwarning("Cutter not found", "The cutter isn't connected. Check the USB cable and power.")
            return
        self.save_project()
        L = p.layers[self.run_layer]
        self.segments = list(L.segments)
        self.seg_i = 0
        self.cut_t0 = time.time()
        self.journal(f"Job: {self.s['material']} vinyl, roll {self.s['roll_width']:g} in, art {p.art_size[1]:.2f} x "
                     f"{p.art_size[0]:.2f} in, {p.cols} across x {p.rows} rows, start {self.start_x if self.start_x is not None else self.s['edge_margin']:g} in, "
                     f"tests cut {self.tests_cut}, marks {len(L.marks)}, weeding lines {len(L.weed)}, pause after first "
                     f"{'on' if self.s['pause_after_first'] else 'off'}.")
        if self.layer_skip:
            self.journal("Skipping: " + ", ".join(p.layers[i].name for i in sorted(self.layer_skip)) + ".")
        self.log(f"Started {L.name}: {len(L.art)} copies.")
        self._send_segment()

    def _send_segment(self):
        label, data, length = self.segments[self.seg_i]
        self.log(f"Sending {label.lower()} ({length:.0f} in of cutting)...")
        self.btn_start.state(["disabled"])
        self.btn_stop.state(["!disabled"])
        self._send(data, "job")

    def continue_cut(self):
        self.check_box.pack_forget()
        self.journal("First copy approved, cutting the rest.")
        self.seg_i += 1
        self._send_segment()

    def abandon_cut(self):
        self.check_box.pack_forget()
        self.log("Stopped after the first copy.")
        self.btn_start.state(["!disabled"])
        self.btn_stop.state(["disabled"])

    def stop_cut(self):
        if self.sender:
            self.sender.cancel()
            self.log("Stopping... (press PAUSE on the cutter to halt immediately)")

    def _next_actions(self):
        for w in self.next_box.winfo_children():
            w.destroy()
        p = self.plan
        if not p or not p.layers:
            return
        pending = self._pending()
        if self.run_layer in self.layer_done and pending:
            nxt = pending[0]
            ttk.Button(self.next_box, text=f"Next color: {p.layers[nxt].name}  (load vinyl, set origin) >",
                       style="Big.TButton", command=lambda: self._next_layer(nxt)).pack(side="left")
        elif not pending:
            msg = "All colors are cut." if not self.layer_skip else \
                f"Done. Skipped: {', '.join(p.layers[i].name for i in sorted(self.layer_skip))}."
            if len(p.layers) > 1 and self.s["material"] == "htv" and not self.layer_skip:
                msg += ("\n\nLayering iron-on: weed every color, keeping the registration marks on the carrier. "
                        f"Press {p.layers[0].name} for only a few seconds, peel, then lay the next color so its marks "
                        "sit exactly on the first color's marks. Pick the mark squares off before the final full press.")
            ttk.Label(self.next_box, text=msg, wraplength=880, justify="left").pack(anchor="w")
        if self.run_layer in self.layer_done:
            ttk.Button(self.next_box, text="Cut this color again", command=self._recut).pack(side="right")

    def _next_layer(self, i):
        self.run_layer = i
        self.start_x, self.tests_cut, self.setup_sub = None, 0, 0
        self.goto(5)

    def _recut(self):
        self.layer_done.discard(self.run_layer)
        self.start_x, self.tests_cut, self.setup_sub = None, 0, 0
        self.goto(5)

    # ------------------------------------------------ sending / queue
    def _send(self, data, kind):
        self.sender = cutter.Sender(data, progress=lambda a, b: self.q.put(("prog", kind, a, b)),
                                    done=lambda ok, msg: self.q.put(("done", kind, ok, msg)))
        self.sender.start()

    def _poll_queue(self):
        try:
            while True:
                ev = self.q.get_nowait()
                if ev[0] == "prog" and ev[1] == "job":
                    _, _, a, b = ev
                    done_before = sum(len(s[1]) for s in self.segments[:self.seg_i])
                    tot = sum(len(s[1]) for s in self.segments)
                    self.pb["value"] = 1000 * (done_before + a) / max(tot, 1)
                    el = time.time() - self.cut_t0
                    self.lbl_prog.configure(text=f"{100 * (done_before + a) / max(tot, 1):.0f}% sent, "
                                                 f"{int(el // 60)}:{int(el % 60):02d} elapsed")
                elif ev[0] == "done":
                    _, kind, ok, msg = ev
                    self.sender = None
                    if kind == "test":
                        self.lbl_test.configure(text=("Test cut sent. Check it, then 'Done' or cut again."
                                                      if ok else msg))
                    else:
                        self._job_segment_done(ok, msg)
        except queue.Empty:
            pass
        self.after(100, self._poll_queue)

    def _job_segment_done(self, ok, msg):
        if not ok:
            self.log(msg)
            self.btn_start.state(["!disabled"])
            self.btn_stop.state(["disabled"])
            return
        if self.seg_i < len(self.segments) - 1:
            self.log("First copy sent. Waiting for your check.")
            self.check_box.pack(fill="x", pady=6, before=self.txt_log)
            self.btn_stop.state(["disabled"])
            return
        el = time.time() - self.cut_t0
        self.log(f"All data sent in {int(el // 60)}:{int(el % 60):02d}. The cutter finishes its last moves, "
                 f"then parks past the job.")
        self.pb["value"] = 1000
        self.layer_done.add(self.run_layer)
        self.btn_start.state(["!disabled"])
        self.btn_stop.state(["disabled"])
        self._enter_6()

    def _poll_cutter(self):
        ok = bool(cutter.find_cutter())
        self.lbl_cutter.configure(text="Cutter connected" if ok else "Cutter not found",
                                  bg="#d8f0d8" if ok else "#f6d6d6", fg="#185c18" if ok else "#8a1c1c")
        self.after(3000, self._poll_cutter)

    def on_close(self):
        if self.sender and not messagebox.askyesno("Cutting", "A job is still being sent. Stop it and quit?"):
            return
        if self.sender:
            self.sender.cancel()
        self.save_settings()
        self.destroy()


def main():
    try:
        ctypes_dpi()
    except Exception:
        pass
    App().mainloop()


def ctypes_dpi():
    import ctypes
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
