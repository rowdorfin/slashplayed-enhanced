"""Offline session import, diagnostic summaries, and configuration comparison."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
from sessions import session_path

ROOT = Path(__file__).resolve().parents[2]
UNKNOWN = 'campo desconhecido'


def read_ips(path):
    text = Path(path).read_text(encoding='utf-8-sig')
    decoder = json.JSONDecoder()
    objects = []
    while text.strip():
        value, end = decoder.raw_decode(text.lstrip())
        objects.append(value)
        text = text.lstrip()[end:]
    if not objects or not all(isinstance(v, dict) for v in objects):
        raise ValueError('expected one or more JSON objects')
    return objects[-1]


def diagnostic(path):
    data = read_ips(path)
    exception = data.get('exception')
    termination = data.get('termination')
    processes = data.get('processes', [])
    if not isinstance(processes, list):
        processes = []
    page_size = data.get('pageSize')
    footprints = []
    for process in processes:
        if not isinstance(process, dict):
            continue
        pages = process.get('rpages')
        if isinstance(pages, (int, float)) and isinstance(page_size, (int, float)):
            footprints.append({'name': process.get('name', UNKNOWN), 'bytes': pages * page_size})
    return {'exception_type': exception.get('type', UNKNOWN) if isinstance(exception, dict) else UNKNOWN,
            'termination_reason': termination.get('reason', UNKNOWN) if isinstance(termination, dict) else UNKNOWN,
            'memory_limit': data.get('memoryLimit', UNKNOWN),
            'memory_limit_units': UNKNOWN,
            'largest_process': data.get('largestProcess', UNKNOWN),
            'process_footprints': footprints if footprints else UNKNOWN,
            'maximum_reported_process_footprint_bytes': max((p['bytes'] for p in footprints), default=UNKNOWN),
            'peak_over_time': UNKNOWN}


def ingest(source, root):
    source = Path(source).resolve()
    manifest = json.loads((source / 'manifest.json').read_text(encoding='utf-8'))
    dest = session_path(root, manifest['device'], manifest['commit'], manifest['session']).resolve()
    if source == dest or source in dest.parents or dest in source.parents:
        raise ValueError('source and destination must not overlap')
    if dest.exists():
        raise FileExistsError('session already exists: ' + str(dest))
    files = []
    for path in sorted(source.rglob('*')):
        if path.is_symlink():
            raise ValueError('symbolic links are not accepted')
        if not path.is_file() or path.name == 'manifest.json':
            continue
        if path.suffix.lower() == '.ips':
            kind = 'jetsam' if 'jetsam' in str(path.relative_to(source)).lower() else 'crash'
        elif path.suffix.lower() in ('.log', '.txt'):
            kind = 'logs'
        elif path.name == 'metrics.json':
            kind = 'metrics'
        else:
            continue
        files.append((path, Path(kind) / path.relative_to(source)))
    dest.mkdir(parents=True, exist_ok=False)
    shutil.copyfile(source / 'manifest.json', dest / 'manifest.json')
    for src, relative in files:
        target = dest / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        with src.open('rb') as inp, target.open('xb') as out:
            shutil.copyfileobj(inp, out)
    return {'session': str(dest), 'copied': [str(rel) for _, rel in files]}


def load_metrics(session):
    session = Path(session)
    logan = ROOT / 'scripts/logan/logan.py'
    logs = sorted(p for p in (session / 'logs').rglob('*') if p.is_file() and p.suffix.lower() in ('.log', '.txt')) if (session / 'logs').is_dir() else []
    logs += sorted(p for p in session.iterdir() if p.is_file() and p.suffix.lower() in ('.log', '.txt'))
    if logan.exists() and logs:
        result = subprocess.run([sys.executable, str(logan), '--json', str(logs[0])], check=True, capture_output=True, text=True)
        return json.loads(result.stdout), str(logs[0])
    for path in (session / 'metrics.json', session / 'metrics/metrics.json'):
        if path.exists():
            return json.loads(path.read_text(encoding='utf-8')), str(path)
    raise ValueError('provide metrics.json or a log and scripts/logan/logan.py')


def compare_configs(before, after):
    def load(path):
        path = Path(path)
        manifest = json.loads((path / 'manifest.json').read_text(encoding='utf-8'))
        if 'config' not in manifest:
            raise ValueError('manifest requires config: ' + str(path))
        metrics, source = load_metrics(path)
        return {'session': str(path), 'config': manifest['config'], 'metrics': metrics, 'metrics_source': source}
    a, b = load(before), load(after)
    # Return the full values; absent keys remain distinguishable from null.
    def flatten(value, prefix=''):
        out = {}
        for key, item in value.items():
            name = prefix + key
            if isinstance(item, dict):
                out.update(flatten(item, name + '.'))
            elif not isinstance(item, list):
                out[name] = item
        return out
    left, right = flatten(a['metrics']), flatten(b['metrics'])
    changes = {}
    for key in sorted(left.keys() | right.keys()):
        if key not in left or key not in right or left[key] != right[key]:
            row = {'before_present': key in left, 'after_present': key in right}
            if key in left: row['before'] = left[key]
            if key in right: row['after'] = right[key]
            if isinstance(left.get(key), (int, float)) and not isinstance(left.get(key), bool) and isinstance(right.get(key), (int, float)) and not isinstance(right.get(key), bool):
                row['delta'] = right[key] - left[key]
            changes[key] = row
    return {'before': {'session': a['session'], 'config': a['config'], 'metrics_source': a['metrics_source']},
            'after': {'session': b['session'], 'config': b['config'], 'metrics_source': b['metrics_source']}, 'metric_changes': changes}
