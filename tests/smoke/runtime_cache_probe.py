"""One-off disposable-VM tracing of the unchanged pre-fix openHAB startup."""
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

assert os.environ.get('CI') == os.environ.get('GITHUB_ACTIONS') == 'true'
assert os.geteuid() == 0 and Path('/proc/1/comm').read_text().strip() == 'systemd'
report=Path(sys.argv[1]);report.mkdir(parents=True,exist_ok=True)
running=True
tracer=None
observations=[]
seen={}
threads={}
def stop(*_):
    global running
    running=False
signal.signal(signal.SIGTERM,stop)
try:
    while running:
        group=Path('/sys/fs/cgroup/system.slice/openhab.service/cgroup.procs')
        pids=group.read_text().split() if group.exists() else []
        for pid in pids:
            try:
                args=Path('/proc',pid,'cmdline').read_bytes().split(b'\0')
                identity='Main' if b'org.apache.karaf.main.Main' in args else 'Stop' if b'org.apache.karaf.main.Stop' in args else 'launcher'
                if identity == 'Main':
                    for task in Path('/proc',pid,'task').iterdir():
                        threads.setdefault(task.name, {'tgid':int(pid),'first_seen':time.time()})
                key=(pid,identity)
                if key not in seen:
                    seen[key]=True
                    observations.append({'time':time.time(),'pid':int(pid),'kind':identity})
            except FileNotFoundError:
                pass
        if pids and tracer is None:
            command=['strace','-f','-ttt','-s','256','-e','trace=process,unlink,unlinkat,rename,renameat,renameat2,rmdir','-o',str(report/'cache-unlinks.trace')]
            for pid in pids:
                command+=['-p',pid]
            stderr=(report/'strace-attach.log').open('w')
            tracer=subprocess.Popen(command,stdout=subprocess.DEVNULL,stderr=stderr)
        (report/'thread-owners.json').write_text(json.dumps(threads,indent=2))
        (report/'process-observations.json').write_text(json.dumps(observations,indent=2))
        time.sleep(0.02)
finally:
    if tracer is not None:
        tracer.send_signal(signal.SIGINT)
        try:tracer.wait(timeout=10)
        except subprocess.TimeoutExpired:tracer.kill();tracer.wait()
        (report/'tracer-exit.txt').write_text(str(tracer.returncode))
