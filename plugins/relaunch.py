"""One-shot KiCad restart. This process must outlive the IPC plugin."""
from pathlib import Path
import os
import subprocess
import sys
import time
import uuid


def clean_environment():
    env = os.environ.copy()
    for key in ("KICAD_API_SOCKET", "KICAD_API_TOKEN", "VIRTUAL_ENV", "PYTHONHOME", "PYTHONPATH"):
        env.pop(key, None)
    return env


def launch_project(executable, project):
    if not project.is_file():
        raise FileNotFoundError(f"Project no longer exists: {project}")
    return subprocess.Popen([str(executable), str(project)], env=clean_environment(),
                            cwd=str(executable.parent), start_new_session=sys.platform != "win32",
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def start_helper(host, executable, project, settings):
    """Wait for a positive acknowledgement before requesting a normal close."""
    ticket = settings / f"reopen-{uuid.uuid4().hex}.pending"
    ticket.touch(exist_ok=False)
    try:
        args = [sys.executable, "-I", "-B", str(Path(__file__).resolve()), str(ticket),
                str(host.pid), str(host.create_time()), str(executable), str(project)]
        flags = (subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
                 if sys.platform == "win32" else 0)
        process = subprocess.Popen(args, cwd=str(executable.parent), env=clean_environment(),
                                   creationflags=flags, start_new_session=sys.platform != "win32",
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 6
        while process.poll() is None and time.monotonic() < deadline:
            if ticket.is_file() and ticket.stat().st_size:
                return ticket
            time.sleep(.04)
        raise RuntimeError("The restart helper could not start. KiCad was left open. Check reopen.log.")
    except Exception:
        ticket.unlink(missing_ok=True)
        raise


def run(ticket, pid, created, executable, project):
    import psutil

    def log(message):
        with (ticket.parent / "reopen.log").open("a", encoding="utf-8") as out:
            print(time.strftime("%Y-%m-%d %H:%M:%S"), message, file=out)

    ready = False
    try:
        host = psutil.Process(pid)
        if (host.create_time() != created or Path(host.exe()) != executable
                or executable.name.lower() not in ("kicad", "kicad.exe")
                or project.suffix.lower() != ".kicad_pro" or not project.is_file()):
            raise ValueError("KiCad session or project changed")
        log(f"Waiting for KiCad PID {pid}")
        # Never recreate a ticket after the caller cancelled or timed out.
        with ticket.open("r+b") as output:
            output.write(b"ready")
        ready = True
        deadline = time.monotonic() + 150
        while ticket.exists() and time.monotonic() < deadline:
            try:
                host.wait(timeout=.2)
            except psutil.TimeoutExpired:
                continue
            except psutil.NoSuchProcess:
                pass
            # Give the old application time to release its project and IPC locks.
            time.sleep(.75)
            try:
                ticket.unlink()
            except FileNotFoundError:
                break
            child = launch_project(executable, project)
            log(f"Started KiCad PID {child.pid}")
            try:
                code = child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                return
            if code:
                raise RuntimeError(f"KiCad exited with code {code}")
            return
        log("Cancelled or timed out")
    except Exception as error:
        log(f"Restart failed: {error}")
        if ready and sys.platform == "win32":
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, f"Could not reopen {project.name}.\n{error}",
                                            "Component Importer", 0x10)
        raise
    finally:
        ticket.unlink(missing_ok=True)


if __name__ == "__main__":
    run(Path(sys.argv[1]), int(sys.argv[2]), float(sys.argv[3]), Path(sys.argv[4]), Path(sys.argv[5]))
