"""Start/stop only this personal CAD app, using its dedicated environment."""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.request

from runtime_paths import SOURCE, RUNTIME, prepare_runtime

URL = 'http://127.0.0.1:9630'
PID_FILE = RUNTIME / 'server.json'


def own_process():
    import psutil
    try:
        saved = json.loads(PID_FILE.read_text(encoding='utf-8'))
        process = psutil.Process(saved['pid'])
        command = process.cmdline()
        if (abs(process.create_time()-saved['created']) < 0.01
                and Path(process.exe()).resolve() == Path(sys.executable).resolve()
                and 'uvicorn' in command and 'app:app' in command
                and process.cwd() == str(SOURCE)):
            return process
    except (OSError, ValueError, KeyError, psutil.Error):
        pass
    return None


def healthy():
    try:
        direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with direct.open(URL + '/api/health', timeout=2) as response:
            return json.load(response).get('stage') == 'CAD_ATTRIBUTE_INSPECTION'
    except Exception:
        return False


def start(open_browser=True):
    prepare_runtime()
    from local_settings import settings
    embedding=settings().get('embedding_launcher')
    if embedding and (RUNTIME/'knowledge/semantic').is_dir():
        executable=Path(embedding['python']);script=Path(embedding['script'])
        try:
            subprocess.run([str(executable),'-B',str(script),'start'],
                cwd=script.parent,check=True,timeout=45,stdin=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
        except (OSError,subprocess.SubprocessError):
            print('本地向量服务未启动；规范检索仍可明确选用“只用词项”。')
    if not (own_process() and healthy()):
        with socket.socket() as probe:
            if probe.connect_ex(('127.0.0.1', 9630)) == 0:
                raise RuntimeError('端口 9630 正被其他程序占用，没有停止该程序。')
        environment = os.environ.copy()
        environment.update(CAD_ASSISTANT_RUNTIME=str(RUNTIME),
            PYTHONUTF8='1', PYTHONIOENCODING='utf-8', PYTHONDONTWRITEBYTECODE='1',
            TEMP=str(RUNTIME/'temp'), TMP=str(RUNTIME/'temp'))
        with (RUNTIME/'logs/server.log').open('ab') as log:
            process = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'app:app',
                '--host', '127.0.0.1', '--port', '9630', '--no-access-log'],
                cwd=SOURCE, env=environment, stdin=subprocess.DEVNULL,
                stdout=log, stderr=log,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        import psutil
        PID_FILE.write_text(json.dumps({'pid': process.pid,
            'created': psutil.Process(process.pid).create_time()}), encoding='utf-8')
        for _ in range(35):
            if process.poll() is not None:
                raise RuntimeError('启动失败，请查看独立运行目录 logs/server.log。')
            if healthy():
                break
            time.sleep(1)
        else:
            raise RuntimeError('启动超时，请查看独立运行目录日志。')
    print('道路线形核对已启动：' + URL + '/start')
    if open_browser:
        import webbrowser
        webbrowser.open(URL + '/start')


def stop():
    process = own_process()
    if not process:
        print('这个个人工具当前没有运行。')
        return
    import psutil
    processes = process.children(recursive=True) + [process]
    for item in reversed(processes):
        try:
            item.terminate()
        except psutil.NoSuchProcess:
            pass
    _, alive = psutil.wait_procs(processes, timeout=8)
    for item in alive:
        item.kill()
    print('已停止个人 CAD 工具，上传文件和读取记录均已保留。')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['start', 'stop', 'status'])
    parser.add_argument('--no-browser', action='store_true')
    options = parser.parse_args()
    try:
        if options.action == 'start':
            start(not options.no_browser)
        elif options.action == 'stop':
            stop()
        else:
            print(json.dumps({'running': bool(own_process()) and healthy(), 'url': URL}))
    except Exception as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1)
