"""Keep uploaded drawings and the Python environment outside the source tree."""
import os
from pathlib import Path

SOURCE = Path(__file__).resolve().parent
RUNTIME = Path(os.environ.get('CAD_ASSISTANT_RUNTIME',
    str(SOURCE.parent / '个人项目运行环境' / 'CAD规范助手'))).resolve()
UPLOADS = RUNTIME / 'uploads'
REPORTS = RUNTIME / 'reports'


def prepare_runtime():
    if RUNTIME == SOURCE or RUNTIME.is_relative_to(SOURCE):
        raise RuntimeError('运行数据必须放在源码目录之外。')
    for folder in (UPLOADS, REPORTS, RUNTIME / 'logs', RUNTIME / 'temp'):
        folder.mkdir(parents=True, exist_ok=True)
