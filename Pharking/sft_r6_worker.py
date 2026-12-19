"""Windows R6 worker. Keep the training session alive independently of the progress viewer."""
import getpass
import logging
import os
from pathlib import Path
import subprocess
import sys
import time
import traceback
from filelock import FileLock
from sft_r6 import CLOUD, safe_error, write

def worker():
    os.environ['PYTRIO_API_KEY']=sys.stdin.readline().strip()
    if not os.environ['PYTRIO_API_KEY']:raise SystemExit(1)
    logging.disable(logging.WARNING)
    with FileLock(str(CLOUD/'r6.lock'),timeout=0):
        from sft_r6_official import run
        run()

if __name__=='__main__':
    if sys.argv[1:]==['--worker']:
        try:
            worker()
            write(CLOUD/'worker.done',dict(at=time.time()))
        except Exception as exc:
            location=[f'{Path(f.filename).name}:{f.lineno}' for f in traceback.extract_tb(exc.__traceback__)]
            write(CLOUD/'errors.jsonl',dict(stage='verified',at=time.time(),error=safe_error(exc),
                                           location=location[-9:]),'a')
            raise SystemExit(1)
    elif sys.argv[1:]==['--confirm','R6-verified'] and sys.stdin.isatty():
        key=getpass.getpass('Pharking PyTRIO temporary input: ').strip()
        if not key:raise SystemExit(1)
        proc=subprocess.Popen([sys.executable,'-B','-X','utf8',str(Path(__file__).resolve()),'--worker'],
                              stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                              creationflags=subprocess.CREATE_NO_WINDOW|subprocess.CREATE_NEW_PROCESS_GROUP)
        proc.stdin.write((key+'\n').encode())
        proc.stdin.close()
        write(CLOUD/'worker.jsonl',dict(pid=proc.pid,at=time.time()),'a')
        print('Worker',proc.pid)
    else:raise SystemExit('Expected a confirmed R6 run')
