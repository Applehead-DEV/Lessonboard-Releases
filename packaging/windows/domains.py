"""Compile only unconditional host rules. Never widen path- or site-specific rules."""
import gzip
import json
from pathlib import Path
import re


def blocked_hosts(directory):
    hosts = set()
    prefix = r'^[a-z-]+://(?:[^/?#]+\.)?'
    suffix = '[^%.0-9a-z_-]'
    for path in directory.glob('*.json.gz'):
        with gzip.open(path) as source:
            rules = json.load(source)
        for rule in rules:
            trigger = rule['trigger']
            if rule['action']['type'] != 'block' or set(trigger) != {'url-filter'}:
                continue
            pattern = trigger['url-filter']
            if pattern.startswith(prefix) and pattern.endswith(suffix):
                name = pattern[len(prefix):-len(suffix)]
                if re.fullmatch(r'[a-z0-9-]+(?:\\\.[a-z0-9-]+)+', name):
                    hosts.add(name.replace('\\', ''))
    return hosts


if __name__ == '__main__':
    directory = Path(__file__).resolve().parents[2] / 'filters'
    domains = blocked_hosts(directory)
    assert 'ad.doubleclick.net' in domains and 'youtube.com' not in domains
    print('Blocking', len(domains), 'domains')
    Path('dist/Lessonboard/runtime/app/filters/hosts.txt').write_text(
        '\n'.join(sorted(domains)), encoding='ascii')

    runtime = Path("dist/Lessonboard/runtime")
    files = sorted(p.relative_to(runtime).as_posix() for p in runtime.rglob("*") if p.is_file())
    (runtime / "runtime-files.txt").write_text("\n".join(files), encoding="utf-8")
