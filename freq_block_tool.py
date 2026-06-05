# -*- coding: utf-8 -*-
"""
频率块代码生成工具
------------------
根据用户输入的字段（卫星、转发器、上行/下行波束、极化、起止频率、带宽）
生成标准频率块代码，并给出一段便于人工核对的描述文字。

频率块代码格式（来自《通道基础信息和清单》中“通道分配状态/通道规划状态”表的公式）：
  {卫星}_BW{带宽:000.00}_U{上行极化}{下划线填充}{上行波束}_S{上行起频:00000.00}_E{上行止频:00000.00}
  _D{下行极化}{下划线填充}{下行波束}_S{下行起频:00000.00}_E{下行止频:00000.00}
其中 波束段 = 极化 + LEFT("_____", 5-LEN(波束)) 个下划线 + 波束（波束右对齐在5位宽内）。
转发器不进入代码，仅用于描述文字。
"""

import json
import os
import re
import sys
import tkinter as tk
from tkinter import ttk, messagebox


# ----------------------------------------------------------------------------
# 参考数据加载（支持脚本运行与 PyInstaller 打包后的 exe）
# ----------------------------------------------------------------------------
def resource_path(rel: str) -> str:
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel)


def load_reference():
    try:
        with open(resource_path("reference_data.json"), "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        # 找不到参考数据时退化为空，工具仍可纯手工输入
        return {"satellites": {}, "channels": {}}


REF = load_reference()
SATELLITES = REF.get("satellites", {})      # {代号: 名称}
CHANNELS = REF.get("channels", {})          # {卫星: {'R'/'T': {波束代号: [极化,...]}}}
BEAM_NAMES = REF.get("beam_names", {})       # {卫星: {'R'/'T': {波束代号: [中文名,...]}}}
KNOWN_LO = REF.get("known_lo", {})           # {卫星: [常见本振(MHz), ...]}
SAT_BAND_LO = REF.get("sat_band_lo", {})     # {卫星: {频段: [本振,...]}}
GLOBAL_BAND_LO = REF.get("global_band_lo", {})  # {频段: [本振,...]}

ALL_POLS = ["H", "V", "L", "R", "X", "Y"]
BANDS = ["C", "Ku", "EKu", "Ka"]
LO_TOL = 0.5  # 本振匹配容差(MHz)


def coarse_band(band: str) -> str:
    """把 EKu 归并到 Ku（本振规律一致）。"""
    return "Ku" if band in ("Ku", "EKu") else band


def _fmt_lo(v) -> str:
    return f"{v:g}"


def recommend_lo(sat: str, band: str):
    """按 卫星+频段 推荐本振列表；逐级回退到全局频段、本卫星全部本振。"""
    cb = coarse_band(band)
    vals = []
    if sat and band:
        vals = SAT_BAND_LO.get(sat, {}).get(cb, [])
    if not vals and cb:
        vals = GLOBAL_BAND_LO.get(cb, [])
    if not vals and sat:
        vals = KNOWN_LO.get(sat, [])
    return [_fmt_lo(v) for v in vals]


def _natural_key(s: str):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s)]


def _collect_beam_pairs(sat: str, tr: str):
    """收集某卫星某收发方向的 (显示, 代号) 列表。"""
    name_map = BEAM_NAMES.get(sat, {}).get(tr, {})
    codes = CHANNELS.get(sat, {}).get(tr, {})
    pairs = []  # (display, code)
    seen_codes = set()
    for code in codes:
        seen_codes.add(code)
        names = name_map.get(code) or []
        if names:
            for nm in names:
                pairs.append((f"{nm} ({code})", code))
        else:
            pairs.append((code, code))
    # 兜底：通道组里有名字但通道清单没列出的代号
    for code, names in name_map.items():
        if code in seen_codes:
            continue
        for nm in names:
            pairs.append((f"{nm} ({code})", code))
    return pairs


def beam_display_options(sat: str, tr: str):
    """返回 (显示列表, {显示: 代号})。显示形如“中文名 (代号)”。

    若该卫星无通道数据（或未选卫星），回退为全部卫星合并的波束清单，
    保证下拉框始终有选项可选/可参考。
    """
    pairs = _collect_beam_pairs(sat, tr) if sat else []
    if not pairs:
        # 全局回退：合并所有卫星
        merged = {}
        for s in set(CHANNELS) | set(BEAM_NAMES):
            for disp, code in _collect_beam_pairs(s, tr):
                merged[disp] = code
        pairs = list(merged.items())
    else:
        # 去重（同名同代号只留一个）
        pairs = list({d: c for d, c in pairs}.items())
    pairs.sort(key=lambda x: _natural_key(x[0]))
    return [d for d, _ in pairs], {d: c for d, c in pairs}


def beam_names_of(sat: str, tr: str, code: str) -> str:
    """给定代号返回中文名（多名用、连接）。"""
    names = BEAM_NAMES.get(sat, {}).get(tr, {}).get(code) or []
    return "、".join(names)


def resolve_beam_code(value: str, mapping: dict) -> str:
    """把下拉显示值还原为波束代号。"""
    value = value.strip()
    if value in mapping:
        return mapping[value]
    m = re.search(r"\(([^()]*)\)\s*$", value)
    if m:
        return m.group(1).strip()
    return value


# ----------------------------------------------------------------------------
# 核心：频率块代码生成
# ----------------------------------------------------------------------------
def beam_seg(pol: str, beam: str) -> str:
    """极化 + 下划线填充 + 波束（波束右对齐在5位宽内）。"""
    pad = "_" * max(0, 5 - len(beam))
    return f"{pol}{pad}{beam}"


def generate_code(sat, bw, up_pol, up_beam, up_s, up_e, dn_pol, dn_beam, dn_s, dn_e) -> str:
    return (
        f"{sat}_BW{bw:06.2f}"
        f"_U{beam_seg(up_pol, up_beam)}_S{up_s:08.2f}_E{up_e:08.2f}"
        f"_D{beam_seg(dn_pol, dn_beam)}_S{dn_s:08.2f}_E{dn_e:08.2f}"
    )


POL_NAME = {"H": "水平", "V": "垂直", "L": "左旋", "R": "右旋", "X": "X", "Y": "Y"}


def _beam_disp(sat, tr, code):
    names = beam_names_of(sat, tr, code)
    return f"{names}（{code}）" if names else code


def build_description(sat, transponder, bw, up_pol, up_beam, up_s, up_e,
                      dn_pol, dn_beam, dn_s, dn_e) -> str:
    sat_name = SATELLITES.get(sat, "")
    sat_disp = f"{sat}（{sat_name}）" if sat_name else sat
    tp = transponder.strip() or "—"
    up_pol_disp = f"{up_pol}({POL_NAME.get(up_pol, up_pol)})"
    dn_pol_disp = f"{dn_pol}({POL_NAME.get(dn_pol, dn_pol)})"
    lo = up_s - dn_s
    return (
        f"本频率块位于 {sat_disp}，转发器 {tp}，带宽 {bw:.2f} MHz，本振 {lo:.2f} MHz。\n"
        f"上行：波束 {_beam_disp(sat, 'R', up_beam)}，极化 {up_pol_disp}，"
        f"频率 {up_s:.2f}~{up_e:.2f} MHz（带宽 {up_e - up_s:.2f} MHz）。\n"
        f"下行：波束 {_beam_disp(sat, 'T', dn_beam)}，极化 {dn_pol_disp}，"
        f"频率 {dn_s:.2f}~{dn_e:.2f} MHz（带宽 {dn_e - dn_s:.2f} MHz）。"
    )


# ----------------------------------------------------------------------------
# GUI
# ----------------------------------------------------------------------------
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("频率块代码生成工具")
        self.geometry("780x800")
        self.minsize(720, 720)
        try:
            self.call("tk", "scaling", 1.2)
        except Exception:
            pass

        self._build_widgets()
        self._refresh_beams()
        self._refresh_lo_options()

    # --- 构建界面 ---
    def _build_widgets(self):
        pad = {"padx": 6, "pady": 4}
        frm = ttk.Frame(self, padding=12)
        frm.pack(fill="both", expand=True)

        # 变量
        self.var_sat = tk.StringVar()
        self.var_tp = tk.StringVar()
        self.var_up_beam = tk.StringVar()
        self.var_up_pol = tk.StringVar()
        self.var_up_s = tk.StringVar()
        self.var_up_e = tk.StringVar()
        self.var_dn_beam = tk.StringVar()
        self.var_dn_pol = tk.StringVar()
        self.var_dn_s = tk.StringVar()
        self.var_dn_e = tk.StringVar()
        self.var_bw = tk.StringVar()
        self.var_band = tk.StringVar()
        self.var_lo = tk.StringVar()
        self._active_side = "上行"   # 最近编辑的一侧，作为联算的源

        sat_values = sorted(set(SATELLITES) | set(CHANNELS))

        r = 0
        ttk.Label(frm, text="卫星 *").grid(row=r, column=0, sticky="e", **pad)
        self.cb_sat = ttk.Combobox(frm, textvariable=self.var_sat, values=sat_values, width=22)
        self.cb_sat.grid(row=r, column=1, sticky="w", **pad)
        self.cb_sat.bind("<<ComboboxSelected>>", lambda e: self._refresh_beams())
        self.lbl_sat = ttk.Label(frm, text="", foreground="#666")
        self.lbl_sat.grid(row=r, column=2, columnspan=2, sticky="w", **pad)
        self.var_sat.trace_add("write", lambda *a: self._refresh_beams())

        ttk.Label(frm, text="转发器").grid(row=r, column=4, sticky="e", **pad)
        ttk.Entry(frm, textvariable=self.var_tp, width=14).grid(row=r, column=5, sticky="w", **pad)

        # 频段 + 本振 + 输入侧
        r += 1
        ttk.Label(frm, text="频段").grid(row=r, column=0, sticky="e", **pad)
        self.cb_band = ttk.Combobox(frm, textvariable=self.var_band, values=BANDS, width=20, state="readonly")
        self.cb_band.grid(row=r, column=1, sticky="w", **pad)
        self.var_band.trace_add("write", lambda *a: self._on_band_change())
        ttk.Label(frm, text="本振(MHz)").grid(row=r, column=2, sticky="e", **pad)
        self.cb_lo = ttk.Combobox(frm, textvariable=self.var_lo, width=12)
        self.cb_lo.grid(row=r, column=3, sticky="w", **pad)
        self.cb_lo.bind("<<ComboboxSelected>>", lambda e: self._recompute())
        self.var_lo.trace_add("write", lambda *a: self._recompute())
        ttk.Label(frm, text="（按卫星+频段推荐，可自定义）", foreground="#666").grid(
            row=r, column=4, columnspan=2, sticky="w", **pad)

        r += 1
        ttk.Label(frm, text="填本振后，在上行或下行任一侧输入频率，另一侧自动按本振计算"
                           "（下行=上行-本振）。", foreground="#666").grid(
            row=r, column=0, columnspan=6, sticky="w", **pad)

        # 上行
        r += 1
        ttk.Separator(frm, orient="horizontal").grid(row=r, column=0, columnspan=6, sticky="ew", pady=8)
        r += 1
        ttk.Label(frm, text="上行（U）", font=("", 10, "bold")).grid(row=r, column=0, columnspan=6, sticky="w", **pad)
        r += 1
        ttk.Label(frm, text="上行波束 *").grid(row=r, column=0, sticky="e", **pad)
        self.cb_up_beam = ttk.Combobox(frm, textvariable=self.var_up_beam, width=30)
        self.cb_up_beam.grid(row=r, column=1, sticky="w", **pad)
        self.cb_up_beam.bind("<<ComboboxSelected>>", lambda e: self._refresh_pols("R"))
        ttk.Label(frm, text="上行极化 *").grid(row=r, column=2, sticky="e", **pad)
        self.cb_up_pol = ttk.Combobox(frm, textvariable=self.var_up_pol, width=10, values=ALL_POLS)
        self.cb_up_pol.grid(row=r, column=3, sticky="w", **pad)
        r += 1
        ttk.Label(frm, text="上行起频率(MHz) *").grid(row=r, column=0, sticky="e", **pad)
        self.e_up_s = ttk.Entry(frm, textvariable=self.var_up_s, width=22)
        self.e_up_s.grid(row=r, column=1, sticky="w", **pad)
        ttk.Label(frm, text="上行止频率(MHz) *").grid(row=r, column=2, sticky="e", **pad)
        self.e_up_e = ttk.Entry(frm, textvariable=self.var_up_e, width=12)
        self.e_up_e.grid(row=r, column=3, sticky="w", **pad)
        self.e_up_s.bind("<FocusIn>", lambda e: setattr(self, "_active_side", "上行"))
        self.e_up_e.bind("<FocusIn>", lambda e: setattr(self, "_active_side", "上行"))
        self.var_up_s.trace_add("write", lambda *a: self._recompute())
        self.var_up_e.trace_add("write", lambda *a: self._recompute())

        # 下行
        r += 1
        ttk.Separator(frm, orient="horizontal").grid(row=r, column=0, columnspan=6, sticky="ew", pady=8)
        r += 1
        ttk.Label(frm, text="下行（D）", font=("", 10, "bold")).grid(row=r, column=0, columnspan=6, sticky="w", **pad)
        r += 1
        ttk.Label(frm, text="下行波束 *").grid(row=r, column=0, sticky="e", **pad)
        self.cb_dn_beam = ttk.Combobox(frm, textvariable=self.var_dn_beam, width=30)
        self.cb_dn_beam.grid(row=r, column=1, sticky="w", **pad)
        self.cb_dn_beam.bind("<<ComboboxSelected>>", lambda e: self._refresh_pols("T"))
        ttk.Label(frm, text="下行极化 *").grid(row=r, column=2, sticky="e", **pad)
        self.cb_dn_pol = ttk.Combobox(frm, textvariable=self.var_dn_pol, width=10, values=ALL_POLS)
        self.cb_dn_pol.grid(row=r, column=3, sticky="w", **pad)
        r += 1
        ttk.Label(frm, text="下行起频率(MHz) *").grid(row=r, column=0, sticky="e", **pad)
        self.e_dn_s = ttk.Entry(frm, textvariable=self.var_dn_s, width=22)
        self.e_dn_s.grid(row=r, column=1, sticky="w", **pad)
        ttk.Label(frm, text="下行止频率(MHz) *").grid(row=r, column=2, sticky="e", **pad)
        self.e_dn_e = ttk.Entry(frm, textvariable=self.var_dn_e, width=12)
        self.e_dn_e.grid(row=r, column=3, sticky="w", **pad)
        self.e_dn_s.bind("<FocusIn>", lambda e: setattr(self, "_active_side", "下行"))
        self.e_dn_e.bind("<FocusIn>", lambda e: setattr(self, "_active_side", "下行"))
        self.var_dn_s.trace_add("write", lambda *a: self._recompute())
        self.var_dn_e.trace_add("write", lambda *a: self._recompute())

        # 带宽
        r += 1
        ttk.Separator(frm, orient="horizontal").grid(row=r, column=0, columnspan=6, sticky="ew", pady=8)
        r += 1
        ttk.Label(frm, text="带宽(MHz) *").grid(row=r, column=0, sticky="e", **pad)
        ttk.Entry(frm, textvariable=self.var_bw, width=22).grid(row=r, column=1, sticky="w", **pad)
        ttk.Label(frm, text="（自动按起止频率计算，可手动修改）", foreground="#666").grid(
            row=r, column=2, columnspan=4, sticky="w", **pad)

        # 按钮
        r += 1
        btns = ttk.Frame(frm)
        btns.grid(row=r, column=0, columnspan=6, sticky="w", pady=(10, 4))
        ttk.Button(btns, text="生成频率块代码", command=self.on_generate).pack(side="left", padx=4)
        ttk.Button(btns, text="清空", command=self.on_clear).pack(side="left", padx=4)

        # 输出：代码
        r += 1
        ttk.Label(frm, text="频率块代码", font=("", 10, "bold")).grid(row=r, column=0, columnspan=6, sticky="w", **pad)
        r += 1
        self.var_code = tk.StringVar()
        out_code = ttk.Entry(frm, textvariable=self.var_code, font=("Consolas", 10))
        out_code.grid(row=r, column=0, columnspan=5, sticky="ew", **pad)
        ttk.Button(frm, text="复制代码", command=self.copy_code).grid(row=r, column=5, sticky="w", **pad)

        # 输出：描述
        r += 1
        ttk.Label(frm, text="描述信息（供人工核对）", font=("", 10, "bold")).grid(
            row=r, column=0, columnspan=6, sticky="w", **pad)
        r += 1
        self.txt_desc = tk.Text(frm, height=6, wrap="word", font=("", 10))
        self.txt_desc.grid(row=r, column=0, columnspan=5, sticky="ew", **pad)
        self.txt_desc.configure(state="disabled")
        ttk.Button(frm, text="复制描述", command=self.copy_desc).grid(row=r, column=5, sticky="nw", **pad)

        # 状态栏
        r += 1
        self.var_status = tk.StringVar(value="请填写带 * 的必填项后点击“生成频率块代码”。")
        self.lbl_status = ttk.Label(frm, textvariable=self.var_status, foreground="#1a7f37", wraplength=720)
        self.lbl_status.grid(row=r, column=0, columnspan=6, sticky="w", **pad)

        for c in range(6):
            frm.columnconfigure(c, weight=1 if c in (1, 4) else 0)

    # --- 联动 ---
    def _on_sat_text(self):
        sat = self.var_sat.get().strip()
        name = SATELLITES.get(sat, "")
        self.lbl_sat.configure(text=f"（{name}）" if name else "")

    def _refresh_beams(self):
        sat = self.var_sat.get().strip()
        up_disp, self.up_beam_map = beam_display_options(sat, "R")
        dn_disp, self.dn_beam_map = beam_display_options(sat, "T")
        self.cb_up_beam.configure(values=up_disp)
        self.cb_dn_beam.configure(values=dn_disp)
        self._refresh_pols("R")
        self._refresh_pols("T")
        self._on_sat_text()
        if hasattr(self, "cb_lo"):
            self._refresh_lo_options()

    def _on_band_change(self):
        self._refresh_lo_options()
        self._recompute()

    def _refresh_lo_options(self):
        """根据 卫星+频段 刷新本振推荐值（不覆盖用户已填本振）。"""
        sat = self.var_sat.get().strip()
        band = self.var_band.get().strip()
        opts = recommend_lo(sat, band)
        self.cb_lo.configure(values=opts)
        # 若用户还没填本振，且推荐唯一，则自动带入
        if not self.var_lo.get().strip() and len(opts) == 1:
            self.var_lo.set(opts[0])

    def _refresh_pols(self, tr):
        sat = self.var_sat.get().strip()
        ch = CHANNELS.get(sat, {}).get(tr, {})
        if tr == "R":
            code = resolve_beam_code(self.var_up_beam.get(), getattr(self, "up_beam_map", {}))
            vals = ch.get(code) or sorted({p for ps in ch.values() for p in ps}) or ALL_POLS
            self.cb_up_pol.configure(values=vals)
        else:
            code = resolve_beam_code(self.var_dn_beam.get(), getattr(self, "dn_beam_map", {}))
            vals = ch.get(code) or sorted({p for ps in ch.values() for p in ps}) or ALL_POLS
            self.cb_dn_pol.configure(values=vals)

    @staticmethod
    def _tofloat(s):
        try:
            return float(s)
        except (ValueError, TypeError):
            return None

    def _recompute(self):
        """频率/本振变动时：按输入侧用本振推算另一侧，并刷新带宽。"""
        if getattr(self, "_syncing", False):
            return
        self._syncing = True
        try:
            lo = self._tofloat(self.var_lo.get())
            side = self._active_side
            if side == "上行":
                s = self._tofloat(self.var_up_s.get())
                e = self._tofloat(self.var_up_e.get())
                if lo is not None:
                    self.var_dn_s.set(f"{s - lo:.2f}" if s is not None else "")
                    self.var_dn_e.set(f"{e - lo:.2f}" if e is not None else "")
            else:
                s = self._tofloat(self.var_dn_s.get())
                e = self._tofloat(self.var_dn_e.get())
                if lo is not None:
                    self.var_up_s.set(f"{s + lo:.2f}" if s is not None else "")
                    self.var_up_e.set(f"{e + lo:.2f}" if e is not None else "")
            # 带宽 = 输入侧止-起
            if s is not None and e is not None:
                self.var_bw.set(f"{e - s:.2f}")
        finally:
            self._syncing = False

    # --- 生成 ---
    def _num(self, var, name, errors):
        try:
            return float(var.get())
        except ValueError:
            errors.append(f"{name} 必须为数字")
            return None

    def on_generate(self):
        errors = []
        sat = self.var_sat.get().strip()
        if not sat:
            errors.append("卫星 不能为空")
        up_beam = resolve_beam_code(self.var_up_beam.get(), getattr(self, "up_beam_map", {}))
        dn_beam = resolve_beam_code(self.var_dn_beam.get(), getattr(self, "dn_beam_map", {}))
        up_pol = self.var_up_pol.get().strip().upper()
        dn_pol = self.var_dn_pol.get().strip().upper()
        if not up_beam:
            errors.append("上行波束 不能为空")
        if not dn_beam:
            errors.append("下行波束 不能为空")
        if not up_pol:
            errors.append("上行极化 不能为空")
        if not dn_pol:
            errors.append("下行极化 不能为空")

        up_s = self._num(self.var_up_s, "上行起频率", errors)
        up_e = self._num(self.var_up_e, "上行止频率", errors)
        dn_s = self._num(self.var_dn_s, "下行起频率", errors)
        dn_e = self._num(self.var_dn_e, "下行止频率", errors)
        bw = self._num(self.var_bw, "带宽", errors)

        if errors:
            self._set_status("，".join(errors), error=True)
            return

        # 逻辑校验（软提示，不阻断）
        warns = []
        if up_e <= up_s:
            warns.append("上行止频率应大于上行起频率")
        if dn_e <= dn_s:
            warns.append("下行止频率应大于下行起频率")
        if abs((up_e - up_s) - bw) > 0.005:
            warns.append(f"带宽({bw:.2f}) 与上行频率跨度({up_e - up_s:.2f}) 不一致")
        if abs((dn_e - dn_s) - bw) > 0.005:
            warns.append(f"带宽({bw:.2f}) 与下行频率跨度({dn_e - dn_s:.2f}) 不一致")
        # 本振(LO)校验：本振 = 上行频率 - 下行频率，起/止两端应一致
        lo_s = up_s - dn_s
        lo_e = up_e - dn_e
        if abs(lo_s - lo_e) > 0.01:
            warns.append(
                f"上下行本振不一致：起点本振({lo_s:.2f}) ≠ 终点本振({lo_e:.2f})，"
                f"可能上/下行频率或频段不匹配")
        else:
            lo = lo_s
            # 与“本振”输入框比对
            lo_field = self._tofloat(self.var_lo.get())
            if lo_field is not None and abs(lo_field - lo) > 0.01:
                warns.append(f"本振输入({lo_field:.2f}) 与上下行频率差({lo:.2f}) 不一致")
            # 与该卫星+频段常见本振比对
            band = self.var_band.get().strip()
            ref_los = SAT_BAND_LO.get(sat, {}).get(coarse_band(band), []) if band else []
            if not ref_los:
                ref_los = KNOWN_LO.get(sat, [])
            if ref_los and min(abs(lo - k) for k in ref_los) > LO_TOL:
                klist = "、".join(f"{k:g}" for k in ref_los)
                tip = f"{sat} {band} 常见本振" if band else f"{sat} 常见本振"
                warns.append(f"本振 {lo:.2f}MHz 与 {tip}({klist}) 不符，请核对频率/频段")
        # 波束/极化存在性校验
        ch = CHANNELS.get(sat, {})
        if ch:
            if up_beam not in ch.get("R", {}):
                warns.append(f"上行波束 {up_beam} 不在 {sat} 的接收(R)通道列表中")
            if dn_beam not in ch.get("T", {}):
                warns.append(f"下行波束 {dn_beam} 不在 {sat} 的发射(T)通道列表中")
        if len(up_beam) > 5 or len(dn_beam) > 5:
            warns.append("波束代码超过5位，代码填充宽度可能异常，请核对")

        code = generate_code(sat, bw, up_pol, up_beam, up_s, up_e, dn_pol, dn_beam, dn_s, dn_e)
        desc = build_description(sat, self.var_tp.get(), bw, up_pol, up_beam, up_s, up_e,
                                 dn_pol, dn_beam, dn_s, dn_e)
        self.var_code.set(code)
        self.txt_desc.configure(state="normal")
        self.txt_desc.delete("1.0", "end")
        self.txt_desc.insert("1.0", desc)
        self.txt_desc.configure(state="disabled")

        if warns:
            self._set_status("已生成，但请注意：" + "；".join(warns), error=True)
        else:
            self._set_status(f"已生成 ✔ 校验通过（带宽 {bw:.2f}MHz，本振 {lo_s:.2f}MHz）。", error=False)

    def _set_status(self, msg, error=False):
        self.var_status.set(msg)
        self.lbl_status.configure(foreground="#b3261e" if error else "#1a7f37")

    # --- 复制 ---
    def _copy(self, text, what):
        if not text.strip():
            self._set_status(f"没有可复制的{what}，请先生成。", error=True)
            return
        self.clipboard_clear()
        self.clipboard_append(text)
        self.update()  # 确保剪贴板写入
        self._set_status(f"已复制{what}到剪贴板。", error=False)

    def copy_code(self):
        self._copy(self.var_code.get(), "频率块代码")

    def copy_desc(self):
        self._copy(self.txt_desc.get("1.0", "end").strip(), "描述信息")

    def on_clear(self):
        self._syncing = True
        try:
            for v in (self.var_tp, self.var_up_beam, self.var_up_pol, self.var_up_s, self.var_up_e,
                      self.var_dn_beam, self.var_dn_pol, self.var_dn_s, self.var_dn_e, self.var_bw,
                      self.var_lo, self.var_code):
                v.set("")
        finally:
            self._syncing = False
        self.txt_desc.configure(state="normal")
        self.txt_desc.delete("1.0", "end")
        self.txt_desc.configure(state="disabled")
        self._set_status("已清空。", error=False)


if __name__ == "__main__":
    App().mainloop()
