"""Find the separate environment and run the local application."""
import subprocess
import sys
from runtime_paths import RUNTIME, SOURCE

if __name__ == '__main__':
    python = RUNTIME / '.venv' / ('Scripts/python.exe' if sys.platform == 'win32' else 'bin/python')
    if not python.is_file(): raise SystemExit('尚未安装。请先运行：python setup_local.py')
    raise SystemExit(subprocess.call([str(python), '-B', str(SOURCE / 'launcher.py'), *(sys.argv[1:] or ['start'])], cwd=SOURCE))
