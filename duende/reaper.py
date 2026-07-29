"""Process reaper: nothing the agent starts outlives the run.

The gap was named in Session 5 and confirmed live in Session 10 (2026-07-25):
a run was stopped and SIX python helpers the agent had started were still
alive — static file servers and headless chromium from its own verify scripts,
holding ports 8000/8321/8899. A human had to hunt them down with Get-Process
and kill them by hand, and until he did, the next run's server could not bind.

They survive because they are not ours to kill. The agent starts them with
`Start-Process`, which DETACHES: the helper is not a child of the PowerShell
we spawned, so `taskkill /T /F` on that shell's tree never sees it, and it
outlives both the shell and the agent.

The fix belongs to the OS, not to a heuristic. We put the agent process into a
Windows Job Object with JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE. Every process the
agent starts — and every process THOSE start, detached or not — joins the job
automatically; CreateProcess escapes a job only with CREATE_BREAKAWAY_FROM_JOB,
which Start-Process does not use. When the agent exits for ANY reason — clean
return, unhandled crash, Ctrl+C, or `taskkill /F` from a supervisor — the last
handle to the job closes and Windows terminates whatever is left inside it.

Why that shape and not PID bookkeeping:
- no list to get out of sync, and no way to miss a grandchild we never saw;
- it cannot kill a process the agent did not start, because membership is by
  descent, not by a name/port/path guess. A heuristic sweep that matched on
  "python.exe running a server" would eventually kill the user's own work.

Deliberately NOT mid-run. A static server started on step 12 and probed on
step 30 is correct behaviour, not a leak; killing it between steps would break
exactly the verification we spent three sessions teaching the agent to do. The
contract is "nothing survives the RUN", which is what the human actually cares
about.

If the job cannot be created (non-Windows, or an outer job that forbids
nesting) the reaper reports itself INACTIVE and the run continues. A visible,
honest "leaks may survive" line beats a fallback that guesses which processes
were ours — this project's whole thesis is that a proxy you cannot trust is
worse than a gap you can see.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

# --- Win32 constants ---------------------------------------------------------
_JobObjectBasicProcessIdList = 3
_JobObjectExtendedLimitInformation = 9
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

# The live job handle. Module-global on purpose: if this is garbage collected
# the handle closes, the job "ends", and every helper dies mid-run.
_JOB = None


@dataclass(frozen=True)
class ReaperStatus:
    """What the reaper managed to do, in words a human can act on."""

    active: bool
    detail: str

    def __str__(self) -> str:  # pragma: no cover - trivial
        state = "active" if self.active else "INACTIVE"
        return f"process reaper {state}: {self.detail}"


def install() -> ReaperStatus:
    """Bind this process (and its whole future descent) to a kill-on-close job.

    Idempotent: a second call reports the existing job rather than creating a
    second one. Never raises — a harness that dies because its janitor failed
    is worse than a janitor that did not run.
    """
    global _JOB

    if _JOB is not None:
        return ReaperStatus(True, "already installed")
    if os.name != "nt":
        return ReaperStatus(
            False,
            f"job objects are Windows-only (os.name={os.name!r}); helper "
            "processes started by the agent may outlive this run",
        )

    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)

        class _IoCounters(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_ulonglong),
                ("WriteOperationCount", ctypes.c_ulonglong),
                ("OtherOperationCount", ctypes.c_ulonglong),
                ("ReadTransferCount", ctypes.c_ulonglong),
                ("WriteTransferCount", ctypes.c_ulonglong),
                ("OtherTransferCount", ctypes.c_ulonglong),
            ]

        class _BasicLimits(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", wintypes.LARGE_INTEGER),
                ("PerJobUserTimeLimit", wintypes.LARGE_INTEGER),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class _ExtendedLimits(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", _BasicLimits),
                ("IoInfo", _IoCounters),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
        k32.SetInformationJobObject.restype = wintypes.BOOL
        k32.SetInformationJobObject.argtypes = [
            wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD
        ]
        k32.AssignProcessToJobObject.restype = wintypes.BOOL
        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        k32.GetCurrentProcess.restype = wintypes.HANDLE

        job = k32.CreateJobObjectW(None, None)  # unnamed: no collisions
        if not job:
            return ReaperStatus(False, _why("CreateJobObject", ctypes))

        info = _ExtendedLimits()
        info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not k32.SetInformationJobObject(
            job, _JobObjectExtendedLimitInformation,
            ctypes.byref(info), ctypes.sizeof(info),
        ):
            return ReaperStatus(False, _why("SetInformationJobObject", ctypes))

        if not k32.AssignProcessToJobObject(job, k32.GetCurrentProcess()):
            # ERROR_ACCESS_DENIED (5) here almost always means "already in a
            # job that forbids nesting" — a CI runner or a sandbox, not a bug.
            return ReaperStatus(False, _why("AssignProcessToJobObject", ctypes))
    except Exception as e:  # ctypes/OS surprise: report, never crash the run
        return ReaperStatus(False, f"could not install ({e!r})")

    _JOB = job
    return ReaperStatus(
        True, "helper processes started by the agent die when this run ends"
    )


def _why(call: str, ctypes_mod) -> str:
    err = ctypes_mod.get_last_error()
    return f"{call} failed (WinError {err}); leaked helpers may survive this run"


def survivors() -> list[tuple[int, str]]:
    """PIDs (with image names) still alive in the job, excluding ourselves.

    Called just before exit, this is the leak report: it names what the agent
    started and never stopped. Empty list when the reaper is inactive — absence
    of evidence, so callers must not print "0 leaks" unless install() said
    active.
    """
    if _JOB is None or os.name != "nt":
        return []
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)

        cap = 1024

        class _PidList(ctypes.Structure):
            _fields_ = [
                ("NumberOfAssignedProcesses", wintypes.DWORD),
                ("NumberOfProcessIdsInList", wintypes.DWORD),
                ("ProcessIdList", ctypes.c_size_t * cap),
            ]

        k32.QueryInformationJobObject.restype = wintypes.BOOL
        k32.QueryInformationJobObject.argtypes = [
            wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID,
            wintypes.DWORD, wintypes.LPVOID,
        ]

        buf = _PidList()
        ok = k32.QueryInformationJobObject(
            _JOB, _JobObjectBasicProcessIdList,
            ctypes.byref(buf), ctypes.sizeof(buf), None,
        )
        if not ok:
            return []
        me = os.getpid()
        return [
            (pid, _image_name(pid))
            for pid in buf.ProcessIdList[: buf.NumberOfProcessIdsInList]
            if pid != me
        ]
    except Exception:
        return []


def _image_name(pid: int) -> str:
    """Best-effort image name — 'python.exe' is far more actionable than 8412."""
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]

        h = k32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            return "?"
        try:
            size = wintypes.DWORD(260)
            buf = ctypes.create_unicode_buffer(size.value)
            if not k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                return "?"
            return buf.value.rsplit("\\", 1)[-1] or "?"
        finally:
            k32.CloseHandle(h)
    except Exception:
        return "?"


def leak_report() -> str | None:
    """One line naming what leaked, or None when there is nothing to say."""
    left = survivors()
    if not left:
        return None
    names = sorted({name for _, name in left})
    return (
        f"{len(left)} helper process(es) the agent started were still running "
        f"at exit ({', '.join(names)}) — the reaper is terminating them. "
        "Servers and browsers must be stopped in the same turn that starts them."
    )


def _reset_for_tests() -> None:
    """Drop the handle WITHOUT killing anything (tests only).

    Closing the handle for real would terminate this process's own job, and
    the test runner is in it.
    """
    global _JOB
    _JOB = None
