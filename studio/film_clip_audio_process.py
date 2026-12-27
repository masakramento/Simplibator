"""Execute one offline acoustic worker with a deadline and observable CPU usage."""
import os
import subprocess
import time


def run_cpu(command,work,env,timeout,*,output=subprocess.DEVNULL):
    try:
        import psutil
    except ImportError:
        psutil=None
    started=time.monotonic()
    cpu=peak=0
    with subprocess.Popen(command,cwd=work,env=env,stdin=subprocess.DEVNULL,stdout=output,
                          stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0)) as proc:
        handle=None
        if psutil:
            try:
                handle=psutil.Process(proc.pid)
            except psutil.Error:
                pass
        try:
            while True:
                if handle:
                    try:
                        with handle.oneshot():
                            times=handle.cpu_times()
                            mem=handle.memory_info()
                            cpu=max(cpu,times.user+times.system)
                            peak=max(peak,getattr(mem,"peak_wset",0) or mem.rss)
                    except psutil.Error:
                        pass
                left=timeout-(time.monotonic()-started)
                if left<=0:
                    raise subprocess.TimeoutExpired(command,timeout)
                try:
                    code=proc.wait(timeout=min(.12,left))
                    break
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
    result={"exitCode":code,"wallSeconds":round(time.monotonic()-started,3)}
    if handle:
        result.update(cpuSecondsSampled=round(cpu,3),peakRssBytesSampled=peak,samplingMs=120)
    return result
