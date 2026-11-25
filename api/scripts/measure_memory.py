"""Measure the API process memory with the lean index loaded (PRD v2: stay under 400 MB; host has 512 MB).

Runs in one fresh process and prints memory after each stage:
  1. import the FastAPI app (all routers)
  2. open the DuckDB warehouse and run the stats tools (the offline fallback path)
  3. load the lean index (no query yet)
  4. first search (loads the ONNX model)
  5. 50 more searches + 20 tool-SQL queries (steady state)
Windows: working set (the RSS equivalent), private bytes and peak working set, read with GetProcessMemoryInfo.
Linux: VmRSS and VmHWM from /proc/self/status.

Usage (repo root): api/.venv/Scripts/python.exe api/scripts/measure_memory.py [--no-duckdb]
"""
import argparse
import ctypes
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def memory_mb() -> dict:
    if os.name == "nt":
        from ctypes import wintypes

        class PMC(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
                        ("PrivateUsage", ctypes.c_size_t)]
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        k32.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
        k32.K32GetProcessMemoryInfo.restype = wintypes.BOOL
        c = PMC()
        c.cb = ctypes.sizeof(PMC)
        if not k32.K32GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(c), c.cb):
            raise OSError(ctypes.get_last_error())
        return {"rss": c.WorkingSetSize / 2**20, "private": c.PrivateUsage / 2**20, "peak": c.PeakWorkingSetSize / 2**20}
    status = Path("/proc/self/status").read_text()
    val = lambda k: int(next(line.split()[1] for line in status.splitlines() if line.startswith(k))) / 1024
    return {"rss": val("VmRSS:"), "private": val("RssAnon:"), "peak": val("VmHWM:")}


def report(stage: str, t0: float) -> None:
    m = memory_mb()
    print(f"{stage:48s} rss {m['rss']:6.0f} MB   private {m['private']:6.0f} MB   peak {m['peak']:6.0f} MB"
          f"   ({time.time() - t0:5.1f} s)", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-duckdb", action="store_true", help="skip the DuckDB stage (Neon in production)")
    a = ap.parse_args()
    t0 = time.time()
    report("0. python started", t0)
    from app.main import app  # noqa: F401
    report("1. FastAPI app imported", t0)
    if not a.no_duckdb:
        from app.tools.base import ToolContext, run_tool
        from app.tools.stats_tools import TOOLS_BY_NAME as T

        ctx = ToolContext()
        run_tool(ctx, T["resolve_entities"], {"mentions": ["Virat Kohli", "RCB", "Wankhede"]})
        run_tool(ctx, T["run_sql"], {"purpose": "m", "sql": "SELECT batter_id, SUM(runs_batter) AS runs FROM core_ball "
                                    "WHERE competition_id = 2 GROUP BY batter_id ORDER BY runs DESC LIMIT 10"})
        report("2. DuckDB warehouse + stats tools", t0)
    from app.rag.lean_index import get_index

    ix = get_index()
    report("3. lean index loaded", t0)
    ix.search("What does Law 41.3.4 say about replacing the ball?", k=5)
    report("4. first search (ONNX model loaded)", t0)
    qs = ["How was Quinton de Kock dismissed in KKR v RCB on 2025-03-22?", "What is a free hit?",
          "Impact Player rule in IPL", "Who won the 2024 IPL final report", "powerplay fielding restrictions"]
    for i in range(50):
        ix.search(qs[i % len(qs)], k=8)
    if not a.no_duckdb:
        for i in range(20):
            run_tool(ctx, T["run_sql"], {"purpose": "m", "sql": (
                "SELECT bowler_id, SUM(bowler_wickets) AS w, SUM(bowler_runs) AS r FROM core_ball "
                f"WHERE competition_id = {1 + i % 9} GROUP BY bowler_id ORDER BY w DESC LIMIT 20")})
    report("5. steady state (50 searches, 20 SQL)", t0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
