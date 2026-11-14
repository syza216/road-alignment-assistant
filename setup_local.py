"""Install into a separate environment and optionally generate product examples."""
import argparse,os,subprocess,sys,venv
from runtime_paths import RUNTIME,SOURCE,prepare_runtime

if __name__=='__main__':
    parser=argparse.ArgumentParser(description='安装主程序，运行文件置于源码之外。')
    parser.add_argument('--check-only',action='store_true')
    parser.add_argument('--example',action='store_true',help='在空运行目录生成自制示例资料与图纸')
    parser.add_argument('--ocr',action='store_true',help='同时安装可选的本地 OCR 依赖')
    args=parser.parse_args()
    if sys.version_info[:2]!=(3,12):raise SystemExit('请用 Python 3.12 运行此安装脚本。')
    print('源码：',SOURCE,flush=True);print('运行数据：',RUNTIME,flush=True)
    if args.check_only:raise SystemExit(0)
    if args.example and any((RUNTIME/name).exists() for name in ('documents','rule-library','projects','example-install.json')):
        raise SystemExit('运行目录已有数据，不会覆盖。请去掉 --example，或设置 CAD_ASSISTANT_RUNTIME 为新目录。')
    prepare_runtime();target=RUNTIME/'.venv';python=target/('Scripts/python.exe' if sys.platform=='win32' else 'bin/python')
    if not python.exists():venv.EnvBuilder(with_pip=True).create(target)
    env={**os.environ,'CAD_ASSISTANT_RUNTIME':str(RUNTIME),'PYTHONUTF8':'1','PYTHONDONTWRITEBYTECODE':'1'}
    subprocess.run([str(python),'-m','pip','install','-r',str(SOURCE/'requirements.lock.txt')],env=env,check=True)
    if args.ocr:subprocess.run([str(python),'-m','pip','install','-r',str(SOURCE/'requirements-ocr.txt')],env=env,check=True)
    subprocess.run([str(python),'-B',str(SOURCE/'prepare_tokenizer.py')],env=env,check=True)
    if args.example:subprocess.run([str(python),'-B',str(SOURCE/'bootstrap_example.py')],env=env,check=True)
    print('安装完成。启动：python run.py start')
    print('DWG 需配置本机 AutoCAD；向量和 LightRAG 为可选依赖，参见 docs/安装与复现.md。')
