"""Bounded child trees: Windows Job Object or a POSIX process group.

On Windows an isolated stdlib-only worker waits for a parent handshake before
starting the command. Assignment to the Job Object therefore precedes any
provider, browser or PDF subprocess. Closing the job kills every descendant.
"""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time


class _WindowsJob:
    def __init__(self):
        import ctypes as c
        from ctypes import wintypes as w

        class Basic(c.Structure):
            _fields_ = [('process_time', c.c_longlong), ('job_time', c.c_longlong),
                        ('flags', w.DWORD), ('min_working_set', c.c_size_t),
                        ('max_working_set', c.c_size_t), ('process_limit', w.DWORD),
                        ('affinity', c.c_size_t), ('priority', w.DWORD), ('scheduling', w.DWORD)]

        class IO(c.Structure):
            _fields_ = [(name, c.c_ulonglong) for name in
                        ('read_ops', 'write_ops', 'other_ops', 'read_bytes', 'write_bytes', 'other_bytes')]

        class Extended(c.Structure):
            _fields_ = [('basic', Basic), ('io', IO), ('process_memory', c.c_size_t),
                        ('job_memory', c.c_size_t), ('peak_process', c.c_size_t), ('peak_job', c.c_size_t)]

        self.c = c
        self.api = c.WinDLL('kernel32', use_last_error=True)
        signatures = {
            'CreateJobObjectW': ([c.c_void_p, w.LPCWSTR], w.HANDLE),
            'SetInformationJobObject': ([w.HANDLE, c.c_int, c.c_void_p, w.DWORD], w.BOOL),
            'AssignProcessToJobObject': ([w.HANDLE, w.HANDLE], w.BOOL),
            'TerminateJobObject': ([w.HANDLE, w.UINT], w.BOOL),
            'CloseHandle': ([w.HANDLE], w.BOOL),
        }
        for name, (args, result) in signatures.items():
            function = getattr(self.api, name)
            function.argtypes, function.restype = args, result
        self.handle = self.api.CreateJobObjectW(None, None)
        if not self.handle:
            raise c.WinError(c.get_last_error())
        limits = Extended()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not self.api.SetInformationJobObject(self.handle, 9, c.byref(limits), c.sizeof(limits)):
            error = c.WinError(c.get_last_error())
            self.close()
            raise error

    def assign(self, process):
        if not self.api.AssignProcessToJobObject(self.handle, int(process._handle)):
            raise self.c.WinError(self.c.get_last_error())

    def terminate(self):
        if not self.api.TerminateJobObject(self.handle, 1):
            raise self.c.WinError(self.c.get_last_error())

    def close(self):
        if self.handle:
            self.api.CloseHandle(self.handle)
            self.handle = None


def run_tree(command, timeout, *, env=None, cwd=None):
    """Return CompletedProcess; TimeoutExpired contains the final partial logs.

    The child's own exit decides completion, not the end of its output: a
    descendant left running may hold the pipes open, and is stopped once the
    child has exited. Waiting in short slices also lets Ctrl+C act promptly.
    """
    job, process, readers = None, None, []
    output = {'stdout': [], 'stderr': []}

    def read(stream, key):
        try:
            output[key].append(stream.read())
        except (OSError, ValueError):
            pass

    def stop_tree():
        try:
            if job:
                job.terminate()
            elif process:
                _kill_group(process)
        except OSError:
            pass

    try:
        if os.name == 'nt':
            job = _WindowsJob()
            worker = [sys.executable, '-I', '-S', str(Path(__file__).resolve()),
                      '--worker', json.dumps(list(command))]
            process = subprocess.Popen(worker, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='replace',
                creationflags=subprocess.CREATE_NO_WINDOW, env=env, cwd=cwd)
            job.assign(process)
            try:
                process.stdin.write('start\n')
                process.stdin.close()
            except OSError:
                pass  # The worker already exited; its exit code tells why.
        else:
            process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='replace',
                start_new_session=True, env=env, cwd=cwd)
        readers = [threading.Thread(target=read, args=(process.stdout, 'stdout'), daemon=True),
                   threading.Thread(target=read, args=(process.stderr, 'stderr'), daemon=True)]
        for reader in readers:
            reader.start()
        deadline = time.monotonic() + timeout
        timed_out = False
        while process.poll() is None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                timed_out = True
                break
            try:
                process.wait(timeout=min(1.0, remaining))
            except subprocess.TimeoutExpired:
                pass
        stop_tree()  # also releases pipes held by lingering descendants
        if timed_out:
            process.wait(timeout=5)
        for reader in readers:
            reader.join(timeout=5)
        stdout, stderr = ''.join(output['stdout']), ''.join(output['stderr'])
        if timed_out:
            raise subprocess.TimeoutExpired(command, timeout, output=stdout, stderr=stderr)
        return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)
    finally:
        stop_tree()
        if job:
            job.close()
        if process and process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        for stream in (process.stdout, process.stderr) if process else ():
            try:
                stream.close()
            except (OSError, ValueError):
                pass


def _kill_group(process):
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


if __name__ == '__main__':
    if len(sys.argv) != 3 or sys.argv[1] != '--worker':
        raise SystemExit('Internal process worker only')
    if sys.stdin.readline() != 'start\n':
        raise SystemExit(2)
    # Parent has assigned this worker to a kill-on-close Job Object.
    child = subprocess.Popen(json.loads(sys.argv[2]), stdin=subprocess.DEVNULL)
    raise SystemExit(child.wait())
