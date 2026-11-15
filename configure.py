"""Configure an existing local service or executable without changing the system."""
import argparse
from pathlib import Path
import re
import shutil
from datetime import datetime
from local_settings import settings
from runtime_paths import RUNTIME, prepare_runtime
from retrieval_common import atomic_json


def main():
    p = argparse.ArgumentParser(description='配置保存在源码外的运行目录；不会安装 AutoCAD 或模型。')
    p.add_argument('--autocad', type=Path, help='本机 accoreconsole.exe 的完整路径')
    p.add_argument('--embedding-url', help='本机 Ollama 地址，例如 http://127.0.0.1:11434')
    p.add_argument('--lightrag-python', type=Path, help='已安装 LightRAG 的独立环境 Python')
    p.add_argument('--embedding-launcher-python', type=Path, help='可选：本机向量启动脚本使用的 Python')
    p.add_argument('--embedding-launcher-script', type=Path, help='可选：接受 start 参数的本机向量启动脚本')
    p.add_argument('--rule-document', help='已完成整理和切片的规范编号 doc-...')
    p.add_argument('--deepseek', action='store_true', help='在本机输入 DeepSeek 密钥，启用 Flash 总评与提问')
    args = p.parse_args(); value = settings()
    if args.embedding_launcher_python or args.embedding_launcher_script:
        if not (args.embedding_launcher_python and args.embedding_launcher_script):p.error('向量自动启动需同时指定 Python 和启动脚本。')
        python=args.embedding_launcher_python.resolve();script=args.embedding_launcher_script.resolve()
        if not python.is_file() or not script.is_file():p.error('向量启动器路径不存在。')
        value['embedding_launcher']={'python':str(python),'script':str(script)}
    for name, path in [('converter_executable', args.autocad), ('lightrag_python', args.lightrag_python)]:
        if path is not None:
            path = path.resolve()
            if not path.is_file(): p.error('文件不存在：' + str(path))
            if name == 'converter_executable' and path.name.lower() != 'accoreconsole.exe': p.error('DWG 转换器必须是 accoreconsole.exe。')
            value[name] = str(path)
    if args.embedding_url:
        from urllib.parse import urlparse
        u = urlparse(args.embedding_url.rstrip('/'))
        if u.scheme != 'http' or u.hostname not in ('127.0.0.1','localhost','::1') or u.username or u.password or u.path or u.query or u.fragment: p.error('向量地址只接受本机 HTTP 服务。')
        value['embedding_url'] = args.embedding_url.rstrip('/')
    if args.rule_document:
        if not re.fullmatch(r'doc-[0-9a-f]{24}', args.rule_document): p.error('规范编号格式无效。')
        value['rule_document_id'] = args.rule_document
    prepare_runtime(); target = RUNTIME / 'settings.json'
    if args.deepseek:
        from getpass import getpass
        key = getpass('DeepSeek API Key（输入不显示，直接粘贴后回车）：').strip()
        if not key or any(c.isspace() for c in key): p.error('密钥为空或含空白字符，请重新配置。')
        key_file=RUNTIME/'deepseek.env'
        key_file.write_text('LLM_BINDING_API_KEY='+key+'\n',encoding='utf-8')
        atomic_json(RUNTIME/'model-config.json',{'base_url':'https://api.deepseek.com',
                    'model':'deepseek-flash','key_reference_file':str(key_file)})
        print('DeepSeek Flash 已配置。点击 AI 总评或提问时调用，每天最多5次。')
    if value != settings():
        if target.exists(): shutil.copy2(target, target.with_name('settings.' + datetime.now().strftime('%Y%m%d-%H%M%S-%f') + '.bak.json'))
        atomic_json(target, value)
    print('配置位置：', target)
    for k,v in value.items(): print(k + ': ' + str(v))
    print('正在运行的工具需重启后采用新配置。')


if __name__ == '__main__': main()
