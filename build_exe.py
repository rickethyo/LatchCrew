"""Controlled PyInstaller builds and SHA-256 payload manifests; no import-time builds."""
import argparse
import hashlib
from importlib.metadata import version
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent

def digest(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def source_hashes():
    paths = list(HERE.glob('*.py')) + list((HERE/'ui').rglob('*')) + list((HERE/'assets').rglob('*')) + list((HERE/'core').rglob('*'))
    return {p.relative_to(HERE).as_posix(): digest(p) for p in sorted(paths) if p.is_file() and '__pycache__' not in p.parts}

def write_manifest(payload, mode, sources):
    files = {p.relative_to(payload).as_posix(): digest(p) for p in sorted(payload.rglob('*')) if p.is_file() and p.relative_to(payload).as_posix() != 'manifest.json'}
    data = {'format': 1, 'mode': mode, 'entry': 'LatchCrew/LatchCrew.exe' if mode == 'onedir' else 'LatchCrew.exe',
            'python': platform.python_version(), 'dependencies': {p: version(p) for p in ('pyinstaller','pywebview','pythonnet','truststore')},
            'sources': sources, 'files': files}
    (payload/'manifest.json').write_text(json.dumps(data, indent=2, sort_keys=True)+'\n',encoding='utf-8')
    return data

def verify_manifest(payload):
    payload=Path(payload).resolve()
    data=json.loads((payload/'manifest.json').read_text(encoding='utf-8'))
    if data.get('format') != 1 or not data.get('files'): raise ValueError('invalid payload manifest')
    for name, expected in data['files'].items():
        target=(payload/name).resolve()
        if not target.is_relative_to(payload) or not target.is_file() or digest(target)!=expected:
            raise ValueError(f'payload file failed validation: {name}')
    actual={p.relative_to(payload).as_posix() for p in payload.rglob('*') if p.is_file() and p.relative_to(payload).as_posix()!='manifest.json'}
    if actual!=set(data['files']): raise ValueError('unlisted payload files')
    if data.get('entry') not in data['files']: raise ValueError('entry missing from manifest')
    return data

def build(mode):
    from install_v8 import CORE_FILES
    core=HERE/'core';core.mkdir(exist_ok=True)
    for name in CORE_FILES:
        source=(HERE/name) if (HERE/name).is_file() else next((d/name for d in (HERE.parent/'latchcrew',HERE.parent/'agentbus') if (d/name).is_file()),HERE.parent/'latchcrew'/name)
        import shutil
        if (HERE/name).is_file() or not (core/name).is_file(): shutil.copy2(source,core/name)
    # Compiled caches carry this machine's folder paths, so they never ship.
    import shutil
    for cache in [*core.rglob('__pycache__'), *(HERE/'ui').rglob('__pycache__'), *(HERE/'assets').rglob('__pycache__')]: shutil.rmtree(cache)
    before=source_hashes(); payload=HERE/'dist'/('v8-'+mode)
    if payload.exists(): raise ValueError(f'output already exists: {payload}; preserve or archive it before rebuilding')
    work=HERE/'build'/('v8-'+mode);work.mkdir(parents=True,exist_ok=True)
    command=[sys.executable,'-m','PyInstaller','--noconfirm','--clean','--windowed','--noupx','--'+mode,
        '--name','LatchCrew','--icon',str(HERE/'assets'/'latchcrew.ico'),'--distpath',str(payload),'--workpath',str(work/'work'),
        '--specpath',str(work),'--add-data',f'{HERE / "ui"}{os.pathsep}ui','--add-data',f'{HERE / "assets"}{os.pathsep}assets',
        '--add-data',f'{HERE / "core"}{os.pathsep}core','--hidden-import','webview.platforms.edgechromium','--hidden-import','clr',str(HERE/'app.py')]
    subprocess.run(command,cwd=HERE,env=dict(os.environ,PYTHONHASHSEED='0',SOURCE_DATE_EPOCH='1797033600'),check=True)
    if before!=source_hashes(): raise ValueError('sources changed during build; no verified manifest emitted')
    data=write_manifest(payload,mode,before);verify_manifest(payload)
    return payload,data

def benchmark(payload,bus_dir,samples=3):
    payload=Path(payload);data=verify_manifest(payload);results=[]
    for _ in range(samples):
        with tempfile.TemporaryDirectory(prefix='latchcrew-startup-') as tmp:
            report=Path(tmp)/'startup.json';began=time.perf_counter()
            proc=subprocess.Popen([str(payload/data['entry']),'--readonly','--bus-dir',str(bus_dir),'--startup-report',str(report),'--smoke-launch'],cwd=tmp)
            try:
                proc.wait(timeout=45)
                if proc.returncode or not report.exists(): raise RuntimeError('startup probe failed; close an existing readonly preview and inspect Logs\\desktop.log')
                loaded=json.loads(report.read_text());results.append({'process_to_window_loaded_seconds':loaded['loaded_clock']-began,'process_to_exit_seconds':time.perf_counter()-began,**loaded})
            finally:
                if proc.poll() is None: proc.kill();proc.wait()
    return results

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--mode',choices=('onefile','onedir'),default='onedir')
    p.add_argument('--onedir',action='store_true',help=argparse.SUPPRESS)
    p.add_argument('--benchmark',action='store_true');p.add_argument('--bus-dir',type=Path)
    a=p.parse_args()
    if a.benchmark and not a.bus_dir:p.error('--benchmark requires --bus-dir')
    payload,data=build('onedir' if a.onedir else a.mode);print('Verified payload:',payload,'files:',len(data['files']))
    if a.benchmark:print(json.dumps(benchmark(payload,a.bus_dir),indent=2))

if __name__=='__main__':main()
