"""A fixed, read-only example that uses the actual duplicate review and guardrails."""
from __future__ import annotations


def examples():
    return [
        {'name': '下载的副本', 'size': 10 << 20, 'files': [
            {'path': r'%USERPROFILE%\Documents\示例教程.pdf'},
            {'path': r'%USERPROFILE%\Downloads\示例教程 (1).pdf'}]},
        {'name': '工程素材', 'size': 3 << 20, 'files': [
            {'path': r'X:\SampleProject\src\logo.png', 'place': 'project',
             'refs': {'count': 4, 'searched': 100, 'complete': True}},
            {'path': r'X:\SampleProject\out\logo.png', 'place': 'build',
             'refs': {'count': 0, 'searched': 5, 'complete': False}}]},
        {'name': '程序组件', 'size': 5 << 20, 'files': [
            {'path': r'X:\SampleApp\helper.dll', 'place': 'program'},
            {'path': r'X:\Temp\helper.dll'}]},
    ]


def review(analyst, client, cancel):
    groups = examples()
    result = analyst.review_duplicates(groups, client, anonymize=False, use_cache=False, save_cache=False,
                                       max_requests=1, cancel=cancel)
    for g in groups:
        for f in g['files']:
            f['advice'] = result['copies'].get(f['path'])
    return {'groups': groups, 'model': client.model, 'usage': result['usage'], 'requests': result['requests'],
            'total': sum(len(g['files']) for g in groups), 'answered': len(result['copies']),
            'errors': result['errors']}
