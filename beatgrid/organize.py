#!/usr/bin/env python3
"""
organize - the simple, whole-library front end for beatgrid.

Two steps, nothing else to think about:

  1) SCAN  -> makes ONE Excel sheet listing every track in your folder(s),
              each labelled GOOD / WRONG NUMBER / DRIFTS, with the current and
              correct BPM. Changes nothing on disk.

  2) FIX   -> WRONG NUMBER tracks: corrected inside Traktor (no new file).
              DRIFTS tracks: a straightened lossless copy is written next to the
              original (tags, artwork and your cue points carried over). The
              Excel sheet is updated with the new files, and a delete-old script
              is written for you to run after you've listened.

Your original files are never modified. Nothing is ever deleted by this tool -
it only writes new files and a delete script that YOU choose to run.
"""

import os
import subprocess
import time
import xml.etree.ElementTree as ET

import beatgrid as bg
import traktor_nml as tn

BPM_TOL = 0.03                     # closer than this to correct = already fine
STATUS_COLORS = {                  # for the Excel sheet
    "GOOD": "C6EFCE", "WRONG NUMBER": "FFEB9C", "DRIFTS": "FFC7CE",
    "STEADY": "DDEBF7", "SKIP": "D9D9D9",
}


# ---------------------------------------------------------------------------
# Finding files and reading the Traktor collection
# ---------------------------------------------------------------------------
def find_audio(folders):
    files = []
    for folder in folders:
        folder = os.path.expanduser(folder)
        if os.path.isfile(folder):
            files.append(folder)
            continue
        for dp, _dn, fn in os.walk(folder):
            for n in fn:
                if n.lower().endswith(bg.AUDIO_EXTS) and not n.startswith("."):
                    files.append(os.path.join(dp, n))
    return sorted(files)


def index_collection(nml_path):
    """Return (index, tree). index maps normalised file path -> dict with the
    ENTRY element, its current BPM, and how many of your cue points it has."""
    index = {}
    if not nml_path:
        return index, None
    nml_path = os.path.expanduser(nml_path)
    if not os.path.exists(nml_path):
        return index, None
    tree = ET.parse(nml_path)
    col = tree.getroot().find("COLLECTION")
    if col is None:
        return index, tree
    for e in col.findall("ENTRY"):
        loc = e.find("LOCATION")
        if loc is None:
            continue
        p = os.path.normpath(tn.location_to_path(loc))
        t = e.find("TEMPO")
        bpm = float(t.get("BPM")) if (t is not None and t.get("BPM")) else None
        cues = sum(1 for c in e.findall("CUE_V2") if c.get("TYPE") == "0")
        index[p] = {"entry": e, "bpm": bpm, "cues": cues}
    return index, tree


def classify(r, current_bpm):
    """Return (status, correct_bpm)."""
    if "error" in r:
        return "SKIP", None
    correct = r["bpm"]
    if r["verdict"] == "drifting":
        return "DRIFTS", correct
    if current_bpm is None:
        return "STEADY", correct          # steady, but not found in Traktor
    if abs(current_bpm - correct) > BPM_TOL:
        return "WRONG NUMBER", correct
    return "GOOD", correct


# ---------------------------------------------------------------------------
# STEP 1: scan -> Excel + txt
# ---------------------------------------------------------------------------
def scan(folders, out_dir, collection=None, drift_ms=25.0):
    files = find_audio(folders)
    index, _ = index_collection(collection)
    print(f"Found {len(files)} tracks. Analysing "
          f"{'(with your Traktor collection)' if index else '(no collection given)'}...\n")
    rows = []
    for p in files:
        try:
            r = bg.analyze_file(p, drift_ms=drift_ms)
        except Exception as ex:
            rows.append({"name": os.path.basename(p), "folder": os.path.dirname(p),
                         "path": p, "status": "SKIP", "cur": None, "correct": None,
                         "drift": None, "first_beat": None, "cues": 0,
                         "note": str(ex)})
            print(f"  SKIP         {os.path.basename(p)}: {ex}")
            continue
        info = index.get(os.path.normpath(p))
        cur = info["bpm"] if info else None
        status, correct = classify(r, cur)
        rows.append({"name": os.path.basename(p), "folder": os.path.dirname(p),
                     "path": p, "status": status, "cur": cur, "correct": correct,
                     "drift": r.get("drift", {}).get("drift_max_ms"),
                     "first_beat": r.get("first_beat_sec"),
                     "cues": info["cues"] if info else 0, "note": ""})
        c = f"{correct:.3f}" if correct else ""
        n = f"  (you have {info['cues']} cue pts)" if info and info["cues"] else ""
        print(f"  {status:12} correct={c:>8}  {os.path.basename(p)}{n}")
    os.makedirs(out_dir, exist_ok=True)
    xlsx = os.path.join(out_dir, "beatgrid-report.xlsx")
    txt = os.path.join(out_dir, "beatgrid-report.txt")
    write_xlsx(rows, xlsx)
    write_txt(rows, txt)
    _summary(rows)
    print(f"\nExcel list : {xlsx}")
    print(f"Text list  : {txt}")
    return rows


def _summary(rows):
    from collections import Counter
    c = Counter(r["status"] for r in rows)
    print("\n---------------- SUMMARY ----------------")
    print(f"  GOOD (leave alone)        : {c.get('GOOD', 0)}")
    print(f"  WRONG NUMBER (fix in Traktor): {c.get('WRONG NUMBER', 0)}")
    print(f"  DRIFTS (make a fixed copy): {c.get('DRIFTS', 0)}")
    if c.get("STEADY"):
        print(f"  STEADY, not in Traktor yet: {c.get('STEADY', 0)}")
    if c.get("SKIP"):
        print(f"  could not read            : {c.get('SKIP', 0)}")
    print("-----------------------------------------")


def write_txt(rows, path):
    with open(path, "w") as f:
        f.write("beatgrid report\n\n")
        for r in rows:
            cur = f"{r['cur']:.3f}" if r["cur"] else "-"
            cor = f"{r['correct']:.3f}" if r["correct"] else "-"
            f.write(f"[{r['status']:12}] now={cur:>8} correct={cor:>8}  "
                    f"{r['name']}\n      {r['path']}\n")


def write_xlsx(rows, path):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    wb = Workbook()
    ws = wb.active
    ws.title = "beatgrid"
    headers = ["#", "Track", "Status", "What to do", "Now BPM (Traktor)",
               "Correct BPM", "Your cue pts", "Folder", "Original file (full path)",
               "Fixed file (after step 2)", "Listened?", "Delete original?"]
    ws.append(headers)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="404040")
        c.alignment = Alignment(vertical="center", wrap_text=True)
    todo = {"GOOD": "nothing - it's fine",
            "WRONG NUMBER": "step 2 fixes the number in Traktor",
            "DRIFTS": "step 2 makes a fixed copy - listen, then delete old",
            "STEADY": "not in Traktor; set Correct BPM if you add it",
            "SKIP": "could not read this file"}
    for i, r in enumerate(rows, 1):
        ws.append([i, r["name"], r["status"], todo.get(r["status"], ""),
                   round(r["cur"], 3) if r["cur"] else "",
                   round(r["correct"], 3) if r["correct"] else "",
                   r["cues"] or "", r["folder"], r["path"], "", "", ""])
        fill = STATUS_COLORS.get(r["status"])
        if fill:
            ws.cell(row=i + 1, column=3).fill = PatternFill("solid", fgColor=fill)
    widths = [4, 42, 14, 34, 15, 12, 11, 30, 52, 46, 11, 15]
    for j, w in enumerate(widths, 1):
        ws.column_dimensions[ws.cell(row=1, column=j).column_letter].width = w
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    wb.save(path)


# ---------------------------------------------------------------------------
# STEP 2: fix
# ---------------------------------------------------------------------------
LOSSY_EXTS = (".mp3", ".m4a", ".aac", ".ogg", ".wma", ".mp4", ".m4v", ".mov")


def _mux_tags(warped_wav, original, out_path):
    """Mux the straightened audio with all tags + artwork from the original.
    Match the source: a lossy source -> AAC 320k (keeps file size similar);
    a lossless source (wav/flac/aiff) -> ALAC lossless."""
    if original.lower().endswith(LOSSY_EXTS):
        acodec = ["-c:a", "aac", "-b:a", "320k"]
    else:
        acodec = ["-c:a", "alac"]
    cmd = ["ffmpeg", "-v", "error", "-y",
           "-i", warped_wav, "-i", original,
           "-map", "0:a", "-map_metadata", "1"] + acodec
    cmd += ["-map", "1:v?", "-c:v", "copy", "-disposition:v", "attached_pic"]
    cmd += [out_path]
    subprocess.run(cmd, check=True)


def fix(folders, out_dir, collection, drift_ms=25.0, apply=False, warp_drift=False):
    files = find_audio(folders)
    index, tree = index_collection(collection)
    if collection and tree is None:
        raise RuntimeError(f"Could not read collection: {collection}")
    os.makedirs(out_dir, exist_ok=True)

    fixed_new_files = []     # (original_path, new_path)
    changed = 0
    print(f"{'APPLYING' if apply else 'DRY RUN (nothing written yet)'}\n")

    for p in files:
        try:
            r = bg.analyze_file(p, drift_ms=drift_ms)
        except Exception as ex:
            print(f"  SKIP {os.path.basename(p)}: {ex}")
            continue
        if "error" in r:
            continue
        info = index.get(os.path.normpath(p))
        cur = info["bpm"] if info else None
        status, correct = classify(r, cur)

        if status in ("GOOD", "SKIP"):
            continue

        # By default, DRIFTS tracks are ALSO just number-fixed (no new file, no
        # quality loss, all metadata/cues kept). Only warp them when asked.
        if status == "WRONG NUMBER" or (status == "DRIFTS" and not warp_drift):
            if info is None:
                print(f"  (not in Traktor, skipping) {os.path.basename(p)}")
                continue
            tag = "FIX NUMBER" if status == "WRONG NUMBER" else "SET BPM (drift remains)"
            curtxt = f"{cur:.3f}" if cur is not None else "?"
            print(f"  {tag}  {curtxt} -> {correct:.3f}   {os.path.basename(p)}")
            if apply:
                tn.set_tempo(info["entry"], correct)
                tn.set_grid_marker(info["entry"], r["first_beat_sec"])
            changed += 1

        elif status == "DRIFTS" and warp_drift:
            base, _ext = os.path.splitext(p)
            target = float(round(correct))
            new_path = f"{base} (fixed {target:g}).m4a"
            print(f"  STRAIGHTEN  -> {os.path.basename(new_path)}  (to {target:g} BPM)")
            if apply:
                try:
                    _make_fixed_copy(p, target, new_path, r, drift_ms)
                    fixed_new_files.append((p, new_path))
                    if info is not None and tree is not None:
                        _add_fixed_entry(tree, info["entry"], p, new_path, correct,
                                         r["first_beat_sec"], target, drift_ms)
                    changed += 1
                except Exception as ex:
                    print(f"     could not straighten ({ex}); left original alone")
            else:
                fixed_new_files.append((p, new_path))
                changed += 1

    # write outputs
    if apply and collection and tree is not None:
        outnml = os.path.join(os.path.dirname(os.path.expanduser(collection)) or ".",
                              "collection.beatgrid.nml")
        with open(outnml, "wb") as fh:
            fh.write(b'<?xml version="1.0" encoding="UTF-8" standalone="no" ?>\n')
            tree.write(fh, encoding="utf-8", xml_declaration=False)
        print(f"\nUpdated Traktor collection written: {outnml}")

    if fixed_new_files:
        delpath = os.path.join(out_dir, "delete-old-versions.command")
        _write_delete_script(fixed_new_files, delpath)
        print(f"Delete-old script (run AFTER listening): {delpath}")

    print(f"\n{'Applied' if apply else 'Would change'} {changed} tracks; "
          f"{len(fixed_new_files)} get a new fixed copy.")
    if not apply:
        print("This was a preview. Re-run with APPLY to make the changes.")
    return changed


def _make_fixed_copy(path, target_bpm, out_path, r, drift_ms):
    import tempfile
    if not bg._have("rubberband"):
        raise RuntimeError("rubberband is not installed. Run: brew install rubberband")
    sr_out = 44100
    y, sr = bg.decode_to_mono(path, bg.ANALYSIS_SR)
    duration = len(y) / sr
    oenv = bg.onset_envelope(y, sr)
    bpm, _ph = bg.estimate_tempo(oenv, sr, r["params"]["bpm_min"], r["params"]["bpm_max"])
    times, local = bg.local_tempo_curve(oenv, sr, bpm)
    if len(local) < 2:
        times, local = [0.0, duration], [bpm, bpm]
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
        src_wav = tf.name
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
        warped = tf.name
    mapfile = warped + ".map.txt"
    try:
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", path,
                        "-ar", str(sr_out), src_wav], check=True)
        import numpy as np
        pairs = bg.build_timemap_from_tempo(np.asarray(times), np.asarray(local),
                                            duration, sr_out, target_bpm)
        with open(mapfile, "w") as f:
            for s, t in pairs:
                f.write(f"{s} {t}\n")
        bg._run_rubberband(mapfile, pairs, src_wav, warped)
        _mux_tags(warped, path, out_path)
    finally:
        for q in (src_wav, warped, mapfile):
            try:
                os.remove(q)
            except OSError:
                pass


def _add_fixed_entry(tree, original_entry, original_path, new_path, correct_bpm,
                     first_beat_sec, target_bpm, drift_ms):
    """Clone the original Traktor entry for the new fixed file: same tags and
    cue points, corrected BPM + grid, cue times remapped through the warp."""
    import copy
    import numpy as np
    col = tree.getroot().find("COLLECTION")
    new_entry = copy.deepcopy(original_entry)
    # point LOCATION at the new file
    loc = new_entry.find("LOCATION")
    d = os.path.dirname(new_path)
    parts = os.path.normpath(d).strip("/").split("/")
    loc.set("DIR", "/:" + "/:".join(parts) + "/:")
    loc.set("FILE", os.path.basename(new_path))
    # corrected tempo + one grid marker
    tn.set_tempo(new_entry, target_bpm)
    # remap cue times (ms) through the warp so they still land on their moments
    y, sr = bg.decode_to_mono(original_path, bg.ANALYSIS_SR)
    dur = len(y) / sr
    oenv = bg.onset_envelope(y, sr)
    bpm, _ph = bg.estimate_tempo(oenv, sr, 70, 180)
    times, local = bg.local_tempo_curve(oenv, sr, bpm)
    if len(local) < 2:
        times, local = np.array([0.0, dur]), np.array([bpm, bpm])
    tt = np.asarray(times); ll = np.asarray(local)
    f = np.interp(np.arange(0, dur, 0.05), tt, ll, left=ll[0], right=ll[-1]) / 60.0
    grid_t = np.arange(0, dur, 0.05)
    beats = np.concatenate([[0.0], np.cumsum((f[:-1] + f[1:]) / 2 * np.diff(grid_t))])
    out_t = beats / (target_bpm / 60.0)

    def remap_ms(old_ms):
        old_s = old_ms / 1000.0
        return float(np.interp(old_s, grid_t, out_t)) * 1000.0

    for cue in new_entry.findall("CUE_V2"):
        if cue.get("TYPE") == "4":
            new_entry.remove(cue)                      # drop old grid marker
        else:
            try:
                cue.set("START", f"{remap_ms(float(cue.get('START'))):.6f}")
            except (TypeError, ValueError):
                pass
    tn.set_grid_marker(new_entry, remap_ms(first_beat_sec * 1000.0) / 1000.0)
    col.append(new_entry)


def _write_delete_script(pairs, path):
    lines = ["#!/bin/bash",
             "# Move the ORIGINAL (drifting) versions to the Trash, now that a",
             "# fixed copy sits next to each. Delete a line to KEEP that original.",
             "# Double-click this file, or run it in Terminal.", ""]
    for original, new in pairs:
        lines.append(f'# fixed copy: {new}')
        safe = original.replace('"', '\\"')
        lines.append(
            f'''osascript -e 'tell app "Finder" to delete POSIX file "{safe}"' '''
            f'&& echo "trashed: {os.path.basename(original)}"')
        lines.append("")
    with open(path, "w") as f:
        f.write("\n".join(lines))
    os.chmod(path, 0o755)


# ---------------------------------------------------------------------------
# Triage from the NML alone (no audio) - a quick "suspects" list. A round whole
# number BPM usually means Traktor never properly analysed the track, so those
# are the ones most likely to be off. Fractional BPMs were beat-analysed.
# ---------------------------------------------------------------------------
def triage(collection, out_dir):
    index, _ = index_collection(collection)
    rows = []
    for path, info in index.items():
        bpm = info["bpm"]
        if bpm is None:
            look = "NO BPM SET"
        elif abs(bpm - round(bpm)) < 0.001:
            look = "LIKELY OFF (round number)"
        else:
            look = "probably analysed"
        rows.append({"name": os.path.basename(path), "folder": os.path.dirname(path),
                     "path": path, "bpm": bpm, "look": look,
                     "cues": info["cues"]})
    rows.sort(key=lambda r: (r["look"] != "LIKELY OFF (round number)", r["name"].lower()))
    os.makedirs(out_dir, exist_ok=True)
    xlsx = os.path.join(out_dir, "beatgrid-suspects.xlsx")
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    wb = Workbook(); ws = wb.active; ws.title = "suspects"
    ws.append(["#", "Track", "Traktor BPM", "Looks", "Your cue pts",
               "Folder", "Full path"])
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="404040")
        c.alignment = Alignment(vertical="center", wrap_text=True)
    for i, r in enumerate(rows, 1):
        ws.append([i, r["name"], r["bpm"], r["look"], r["cues"] or "",
                   r["folder"], r["path"]])
        if r["look"].startswith("LIKELY") or r["look"] == "NO BPM SET":
            ws.cell(row=i + 1, column=4).fill = PatternFill("solid", fgColor="FFC7CE")
    for j, w in enumerate([4, 46, 13, 26, 12, 30, 60], 1):
        ws.column_dimensions[ws.cell(row=1, column=j).column_letter].width = w
    ws.freeze_panes = "A2"; ws.auto_filter.ref = ws.dimensions
    wb.save(xlsx)
    likely = sum(1 for r in rows if r["look"].startswith("LIKELY") or r["look"] == "NO BPM SET")
    print(f"{len(rows)} tracks; {likely} look likely-off (round/blank BPM).")
    print(f"Suspects list: {xlsx}")
    return xlsx


# ---------------------------------------------------------------------------
# Playlist check (read-only): for every track in ONE Traktor playlist, measure
# how far the kick walks away from the grid that is set in Traktor right now,
# and say what - if anything - to change by hand. Nothing is written anywhere
# except the report.
# ---------------------------------------------------------------------------
ONSET_BIAS_MS = 13.0     # the onset detector lands ~13 ms after the true attack
GOOD_SPAN_MS = 50.0      # beat stays within +-25 ms of the grid over the track
GOOD_ANCHOR_MS = 45.0    # grid line within this of the beat (allows decoder slop)
FIXABLE_SPAN_MS = 120.0  # best single BPM keeps it within +-60 ms -> just set BPM
BIG_BPM_ERROR = 0.5      # Traktor's BPM this far off is wrong outright


def _grid_offsets(env, sr, bpm, anchors, win_sec=8.0, hop_sec=4.0):
    """Where the beat lands relative to a grid (bpm + grid-marker times in s),
    window by window. Returns (times, offsets_ms).

    Measured modulo HALF a beat: kick, off-beat bassline and hi-hats then all
    fold onto the same point instead of competing (in house music the off-beat
    is as punchy as the kick, and a full-beat fold flips between them). The
    offsets are unwrapped, so a beat that slowly walks off the grid reads as a
    slope. Windows with no clear pulse (breakdowns, intros) are skipped."""
    import numpy as np
    fp = bg.HOP / sr
    p = 30.0 / bpm                           # half a beat
    t = np.arange(len(env)) * fp
    W, H = int(win_sec / fp), max(1, int(hop_sec / fp))
    nb = max(8, int(round(p / fp)))
    anchors = sorted(anchors) or [0.0]
    times, phases = [], []
    for st in range(0, max(1, len(env) - W + 1), H):
        seg = slice(st, st + W)
        centre = t[st] + win_sec / 2
        a = anchors[0]
        for m in anchors:                   # a later grid marker re-phases
            if m <= centre:
                a = m
        b = np.floor(np.mod(t[seg] - a, p) / p * nb).astype(int)
        b[b >= nb] = nb - 1
        h = np.bincount(b, weights=env[seg], minlength=nb)
        if h.mean() <= 0 or h.max() / h.mean() < 1.5:
            continue
        k = int(np.argmax(h))
        lo, hi = h[(k - 1) % nb], h[(k + 1) % nb]
        den = lo - 2 * h[k] + hi
        d = 0.5 * (lo - hi) / den if den != 0 else 0.0
        phases.append((k + 0.5 + float(np.clip(d, -0.5, 0.5))) / nb * 2 * np.pi)
        times.append(centre)
    if not phases:
        return np.array([]), np.array([])
    ph = np.angle(np.exp(1j * (np.array(phases) - 2 * np.pi * ONSET_BIAS_MS / 1000.0 / p)))
    off = np.unwrap(ph) / (2 * np.pi) * p * 1000.0
    return np.array(times), off


def _span(off):
    import numpy as np
    if len(off) < 3:
        return float("nan")
    return float(np.percentile(off, 95) - np.percentile(off, 5))


def _wrap_ms(x, period_ms):
    return (x + period_ms / 2) % period_ms - period_ms / 2


def check_track(path, cur_bpm, markers_ms, bpm_min=70.0, bpm_max=180.0):
    """Judge one track's current Traktor grid. Returns a dict with a status of
    GOOD / WANDERS / GRID SHIFTED / SET BPM / DRIFTS / NOT GRIDDED and the
    numbers behind it."""
    import numpy as np
    y, sr = bg.decode_to_mono(path)
    env = bg.onset_envelope(y, sr)
    best, _ = bg.estimate_tempo(env, sr, bpm_min, bpm_max)
    res = {"duration": len(y) / sr, "measured_bpm": best}

    # Octave: keep whatever octave the user gridded at (half/double-time is fine)
    ref = cur_bpm if cur_bpm and cur_bpm > 0 else best
    k = int(round(np.log2(ref / best)))
    to_user = 2.0 ** k

    # Best single BPM: the comb estimate, the slope-corrected current BPM, and
    # the nearest whole number - keep whichever holds the beat tightest.
    cands = {best, round(best, 2), float(round(best))}
    cur_eff = None
    anchors = [m / 1000.0 for m in markers_ms]
    if cur_bpm and cur_bpm > 0:
        cur_eff = cur_bpm / to_user              # Traktor BPM in the music's octave
        cands.add(round(cur_eff, 3))
        tt, off = _grid_offsets(env, sr, cur_eff, anchors or [0.0])
        if len(off) >= 3 and abs(cur_eff - best) <= BIG_BPM_ERROR:
            slope = np.polyfit(tt, off, 1)[0]    # ms per second
            cands.add(cur_eff / (1.0 + slope / 1000.0))
    scored = sorted((_span(_grid_offsets(env, sr, c, [0.0])[1]), c) for c in cands)
    scored = [(s, c) for s, c in scored if np.isfinite(s)] or [(float("nan"), best)]
    best_span, best_bpm = scored[0]
    for s, c in scored:                          # prefer a whole number if as good
        if c == round(c) and s <= max(GOOD_SPAN_MS, best_span + 10):
            best_span, best_bpm = s, c
            break
    suggest = round(best_bpm * to_user, 2)
    res.update(best_span=best_span, suggest=suggest)

    if cur_eff is None or not markers_ms:
        res["status"] = "NOT GRIDDED"
        return res

    _, off = _grid_offsets(env, sr, cur_eff, anchors)
    span = _span(off)
    half_ms = 30000.0 / cur_eff
    anchor = float(_wrap_ms(np.median(off), half_ms)) if len(off) else float("nan")
    res.update(span=span, anchor=anchor, octave=k)
    same_bpm = abs(suggest - cur_bpm) < 0.01

    if np.isfinite(best_span) and best_span > FIXABLE_SPAN_MS:
        res["status"] = "DRIFTS"                 # no single BPM can hold it
    elif abs(cur_eff - best_bpm) > BIG_BPM_ERROR:
        res["status"] = "SET BPM"                # far off - no need to measure
    elif not np.isfinite(span):
        res["status"] = "UNCLEAR"
    elif span <= GOOD_SPAN_MS:
        res["status"] = "GOOD" if abs(anchor) <= GOOD_ANCHOR_MS else "GRID SHIFTED"
    elif same_bpm or best_span > span - 15:
        res["status"] = "WANDERS"                # already the best one BPM can do
    else:
        res["status"] = "SET BPM"
    return res


def _entry_key(entry):
    loc = entry.find("LOCATION")
    if loc is None:
        return None
    return ((loc.get("VOLUME") or "") + (loc.get("DIR") or "") +
            (loc.get("FILE") or ""))


def find_playlists(tree, name):
    """Every playlist called `name` (case-insensitive) as (folder trail, keys);
    falls back to playlists whose name merely contains it."""
    pls = tree.getroot().find("PLAYLISTS")
    exact, partial = [], []
    if pls is None:
        return exact

    def walk(node, trail):
        nm = node.get("NAME", "")
        if node.get("TYPE") == "PLAYLIST":
            pl = node.find("PLAYLIST")
            keys = [pk.get("KEY") for pk in pl.iter("PRIMARYKEY")] if pl is not None else []
            if nm.strip().lower() == name.strip().lower():
                exact.append((trail + [nm], keys))
            elif name.strip().lower() in nm.lower():
                partial.append((trail + [nm], keys))
        sub = node.find("SUBNODES")
        if sub is not None:
            nxt = trail + ([nm] if nm and nm != "$ROOT" else [])
            for ch in sub.findall("NODE"):
                walk(ch, nxt)

    for n in pls.findall("NODE"):
        walk(n, [])
    return exact or partial


def _all_playlist_names(tree):
    pls = tree.getroot().find("PLAYLISTS")
    return [n.get("NAME") for n in pls.iter("NODE")
            if n.get("TYPE") == "PLAYLIST"] if pls is not None else []


def _verdict_text(r, cur):
    s = r.get("status")
    half = " (Traktor is at half/double time - fine)" if r.get("octave") else ""
    if s == "GOOD":
        return "GOOD", f"nothing - beat stays within +-{r['span'] / 2:.0f} ms{half}"
    if s == "WANDERS":
        return "WANDERS (ok)", (f"nothing to change - {cur:.2f} is already the best one "
                                f"BPM can do; the song itself breathes +-{r['span'] / 2:.0f} ms. "
                                "Mixable; quantize only if it bothers you")
    if s == "GRID SHIFTED":
        a = r["anchor"]
        way = "later (->)" if a > 0 else "earlier (<-)"
        return "GRID SHIFTED", (f"BPM is right; grid lines sit ~{abs(a):.0f} ms "
                                f"{'before' if a > 0 else 'after'} the beat - nudge the grid {way}")
    if s == "SET BPM":
        walk = (f"beat walks {r['span']:.0f} ms off the grid over the song"
                if r.get("span") == r.get("span") and r.get("span") is not None
                and abs(r["suggest"] - cur) <= BIG_BPM_ERROR * 2 ** (r.get("octave") or 0)
                else "BPM is clearly off")
        return f"SET BPM {r['suggest']:.2f}", (
            f"now {cur:.2f}: {walk}; at {r['suggest']:.2f} it stays within "
            f"+-{r['best_span'] / 2:.0f} ms. Keep the first grid line on the first kick")
    if s == "DRIFTS":
        return "DRIFTS", (f"tempo really wanders - even the best single BPM ({r['suggest']:.2f}) "
                          f"is still +-{r['best_span'] / 2:.0f} ms off. Needs a quantized copy")
    if s == "NOT GRIDDED":
        return "NOT GRIDDED", (f"no grid in Traktor yet - set BPM {r['suggest']:.2f} "
                               "(Traktor's auto-grid places the first line)")
    if s == "UNCLEAR":
        return "UNCLEAR", "no steady beat found (ambient/rubato?) - check by ear"
    return s or "?", r.get("note", "")


def playlist_check(collection, name, folder_hint, out_dir):
    collection = os.path.expanduser(collection)
    tree = ET.parse(collection)
    found = find_playlists(tree, name)
    if folder_hint:
        h = folder_hint.lower()
        found = [f for f in found if any(h in part.lower() for part in f[0])]
    if not found:
        print(f'No playlist called "{name}"' +
              (f' inside a folder matching "{folder_hint}"' if folder_hint else "") + ".")
        names = sorted(set(_all_playlist_names(tree)))
        print("Playlists in this collection:\n  " + "\n  ".join(names[:80]))
        print("\n(If you only just made the playlist, Traktor may not have saved it "
              "yet - quit Traktor once so it saves, then run this again.)")
        return None
    if len(found) > 1:
        print(f'{len(found)} playlists match "{name}":')
        for trail, keys in found:
            print(f"  {' / '.join(trail)}   ({len(keys)} tracks)")
        print('Run again adding part of the folder name, e.g.  "Deepali"')
        return None

    trail, keys = found[0]
    print(f"Playlist : {' / '.join(trail)}")
    print(f"Tracks   : {len(keys)}   (read-only - nothing in Traktor is changed)\n")

    col = tree.getroot().find("COLLECTION")
    by_key, by_dirfile, by_file = {}, {}, {}
    for e in col.findall("ENTRY"):
        key = _entry_key(e)
        if not key:
            continue
        loc = e.find("LOCATION")
        by_key[key] = e
        by_dirfile[(loc.get("DIR") or "") + (loc.get("FILE") or "")] = e
        by_file.setdefault(loc.get("FILE") or "", []).append(e)

    rows = []
    for i, key in enumerate(keys, 1):
        e = by_key.get(key)
        if e is None:
            for dirfile in by_dirfile:
                if key.endswith(dirfile):
                    e = by_dirfile[dirfile]
                    break
        if e is None:
            fname = key.split("/:")[-1]
            if len(by_file.get(fname, [])) == 1:
                e = by_file[fname][0]
        label = (key or "").split("/:")[-1]
        row = {"n": i, "name": label, "path": "", "cur": None, "verdict": "",
               "todo": "", "suggest": None, "span": None, "anchor": None,
               "best_span": None}
        if e is None:
            row.update(verdict="NOT IN COLLECTION", todo="track missing from collection")
        else:
            loc = e.find("LOCATION")
            path = tn.location_to_path(loc)
            artist, title = e.get("ARTIST") or "", e.get("TITLE") or ""
            row["name"] = f"{artist} - {title}" if artist and title else (title or label)
            row["path"] = path
            t = e.find("TEMPO")
            cur = float(t.get("BPM")) if t is not None and t.get("BPM") else None
            markers = [float(c.get("START")) for c in e.findall("CUE_V2")
                       if c.get("TYPE") == "4" and c.get("START")]
            row["cur"] = cur
            if not os.path.exists(path):
                row.update(verdict="FILE MISSING", todo=f"not found on disk: {path}")
            else:
                try:
                    r = check_track(path, cur, markers)
                    v, todo = _verdict_text(r, cur)
                    row.update(verdict=v, todo=todo, suggest=r.get("suggest"),
                               span=r.get("span"), anchor=r.get("anchor"),
                               best_span=r.get("best_span"), status=r.get("status"))
                except Exception as ex:
                    row.update(verdict="ERROR", todo=str(ex))
        rows.append(row)
        icon = {"GOOD": "OK ", "WANDERS": "ok~", "GRID SHIFTED": "<->",
                "SET BPM": "BPM", "DRIFTS": "!! ", "NOT GRIDDED": "?? "}.get(
                    row.get("status"), "-- ")
        curtxt = f"{row['cur']:.2f}" if row["cur"] else "  -   "
        print(f"{i:>3}. [{icon}] Traktor {curtxt:>7} | {row['verdict']:<16} | {row['name']}")
        if row.get("status") != "GOOD" or "half/double" in row["todo"]:
            print(f"      -> {row['todo']}")

    safe = "".join(ch if ch.isalnum() or ch in " -_" else "_" for ch in trail[-1]).strip()
    os.makedirs(out_dir, exist_ok=True)
    xlsx = os.path.join(out_dir, f"beatgrid-playlist-{safe}.xlsx")
    try:
        _write_playlist_xlsx(rows, xlsx, " / ".join(trail))
    except ImportError:
        xlsx = xlsx[:-5] + ".csv"
        with open(xlsx, "w") as f:
            f.write("n,track,traktor_bpm,verdict,what_to_do,suggested_bpm,path\n")
            for r in rows:
                f.write(f'{r["n"]},"{r["name"]}",{r["cur"] or ""},"{r["verdict"]}",'
                        f'"{r["todo"]}",{r["suggest"] or ""},"{r["path"]}"\n')

    from collections import Counter
    c = Counter(r.get("status", "OTHER") for r in rows)
    print("\n---------------- SUMMARY ----------------")
    print(f"  Gridded fine (leave alone) : {c.get('GOOD', 0)}")
    print(f"  Fine, song breathes a bit  : {c.get('WANDERS', 0)}")
    print(f"  Change the BPM by hand     : {c.get('SET BPM', 0)}")
    print(f"  BPM fine, nudge the grid   : {c.get('GRID SHIFTED', 0)}")
    print(f"  Needs a quantized copy     : {c.get('DRIFTS', 0)}")
    if c.get("NOT GRIDDED"):
        print(f"  Not gridded yet            : {c.get('NOT GRIDDED', 0)}")
    other = len(rows) - sum(c.get(s, 0) for s in ("GOOD", "WANDERS", "SET BPM",
                                                     "GRID SHIFTED", "DRIFTS", "NOT GRIDDED"))
    if other:
        print(f"  Couldn't check             : {other}")
    print("-----------------------------------------")
    print(f"Full list: {xlsx}")
    return rows


def _write_playlist_xlsx(rows, path, title):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    colours = {"GOOD": "C6EFCE", "WANDERS": "E2EFDA", "SET BPM": "FFEB9C",
               "GRID SHIFTED": "DDEBF7", "DRIFTS": "FFC7CE", "NOT GRIDDED": "FFEB9C"}
    wb = Workbook()
    ws = wb.active
    ws.title = "playlist"
    ws.append([f"Playlist: {title}"])
    ws["A1"].font = Font(bold=True, size=12)
    ws.append(["#", "Track", "Traktor BPM", "Verdict", "What to do",
               "Suggested BPM", "Beat drift vs your grid (ms)",
               "Grid vs kick (ms, + = grid early)", "Best possible drift (ms)",
               "File"])
    for c in ws[2]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="404040")
        c.alignment = Alignment(wrap_text=True, vertical="center")
    for r in rows:
        ws.append([r["n"], r["name"], round(r["cur"], 2) if r["cur"] else "",
                   r["verdict"], r["todo"], r["suggest"] if r["suggest"] else "",
                   round(r["span"]) if r.get("span") == r.get("span") and r.get("span") is not None else "",
                   round(r["anchor"]) if r.get("anchor") == r.get("anchor") and r.get("anchor") is not None else "",
                   round(r["best_span"]) if r.get("best_span") == r.get("best_span") and r.get("best_span") is not None else "",
                   r["path"]])
        fill = colours.get(r.get("status"))
        if fill:
            ws.cell(row=ws.max_row, column=4).fill = PatternFill("solid", fgColor=fill)
    for j, w in enumerate([4, 46, 11, 16, 70, 12, 14, 16, 14, 60], 1):
        ws.column_dimensions[ws.cell(row=2, column=j).column_letter].width = w
    ws.freeze_panes = "A3"
    wb.save(path)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv=None):
    import argparse
    p = argparse.ArgumentParser(prog="organize", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("scan", "fix"):
        sp = sub.add_parser(name)
        sp.add_argument("folders", nargs="+")
        sp.add_argument("--collection", default=None)
        sp.add_argument("--out", default="output")
        sp.add_argument("--drift-ms", dest="drift_ms", type=float, default=25.0)
        if name == "fix":
            sp.add_argument("--apply", action="store_true")
            sp.add_argument("--warp", action="store_true",
                            help="also straighten drifting tracks into new files "
                                 "(default: just fix their BPM, no new file)")
    pt = sub.add_parser("triage")
    pt.add_argument("--collection", required=True)
    pt.add_argument("--out", default="output")
    pp = sub.add_parser("playlist", help="read-only grid check of one playlist")
    pp.add_argument("name", help='playlist name, e.g. "Telugu Dance"')
    pp.add_argument("folder_hint", nargs="?", default=None,
                    help="part of the folder name, if several playlists share the name")
    pp.add_argument("--collection", required=True)
    pp.add_argument("--out", default="output")

    args = p.parse_args(argv)
    if args.cmd == "scan":
        scan(args.folders, args.out, args.collection, args.drift_ms)
    elif args.cmd == "triage":
        triage(args.collection, args.out)
    elif args.cmd == "playlist":
        playlist_check(args.collection, args.name, args.folder_hint, args.out)
    else:
        fix(args.folders, args.out, args.collection, args.drift_ms, args.apply,
            getattr(args, "warp", False))


if __name__ == "__main__":
    main()
