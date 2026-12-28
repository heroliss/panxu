"""A self-contained browser return page. Never echo a query parameter."""
from __future__ import annotations

import base64
import hashlib


_STYLE = """
:root{color-scheme:light dark;--bg:#f5f7fb;--ink:#17243a;--soft:#52647c;--line:#d7e0ec;--accent:#345fcc}
@media(prefers-color-scheme:dark){
  :root{--bg:#111923;--ink:#e6effd;--soft:#abbdd3;--line:#304159;--accent:#9bbcff}
}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.75 "Segoe UI","Microsoft YaHei UI",sans-serif;
  display:grid;place-items:center;min-height:100vh;min-height:100svh;padding:24px}
main{width:min(100%,29rem);padding:24px 0 8vh}
header{display:flex;align-items:center;gap:12px;font-weight:650;font-size:19px}
i{width:34px;height:34px;border-radius:10px;background:#345fcc;display:grid;align-content:center;gap:4px;padding:8px}
b{height:3px;background:white;border-radius:3px}b:nth-child(2){width:75%}b:nth-child(3){width:50%}
span{border-left:1px solid var(--line);padding-left:12px;font-size:14px;font-weight:500;color:var(--soft)}
h1{font-size:clamp(25px,5vw,34px);line-height:1.35;letter-spacing:-.03em;margin:42px 0 16px}
p{color:var(--soft);margin:0}
footer{border-top:1px solid var(--line);margin-top:32px;padding-top:16px;color:var(--accent);font-size:14px}
"""
_CLEAN_URL = "history.replaceState(null,'',location.pathname);"


def _source(code):
    return "'sha256-" + base64.b64encode(hashlib.sha256(code.encode('utf-8')).digest()).decode('ascii') + "'"


def response(answer):
    """A browser redirect precedes identity verification. Never promise a successful login here."""
    if not answer:
        title = '这个链接已失效'
        detail = '请回到盘序，在「设置 → AI 与隐私」里重新发起登录。'
    elif answer.get('error') == 'access_denied':
        title = '你已取消这次授权'
        detail = '盘序会保留原有连接。需要使用订阅时，可以回到盘序重新登录。'
    elif 'error' in answer or not answer.get('code'):
        title = '授权未完成'
        detail = '请回到盘序查看提示，确认所选账号和工作区允许使用 ChatGPT 订阅。'
    else:
        title = '请返回盘序查看登录结果'
        detail = '盘序已收到浏览器的回复，正在核对账号和权限。连接后，在盘序中选择模型即可试用示例复核。'
    body = f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title} · 盘序</title><script>{_CLEAN_URL}</script><style>{_STYLE}</style></head>
<body><main><header><i aria-hidden="true"><b></b><b></b><b></b></i>盘序<span>ChatGPT 授权</span></header>
<h1>{title}</h1><p>{detail}</p><footer>可以关闭这个标签页。请勿分享授权链接。</footer>
</main></body></html>'''.encode('utf-8')
    status = '200 OK' if answer else '400 Bad Request'
    return (f'HTTP/1.1 {status}\r\nContent-Type: text/html; charset=utf-8\r\n'
            f'Content-Length: {len(body)}\r\nConnection: close\r\nCache-Control: no-store\r\n'
            'Referrer-Policy: no-referrer\r\nX-Content-Type-Options: nosniff\r\n'
            'Cross-Origin-Opener-Policy: same-origin\r\n'
            "Content-Security-Policy: default-src 'none'; frame-ancestors 'none'; base-uri 'none'; "
            f"form-action 'none'; script-src {_source(_CLEAN_URL)}; style-src {_source(_STYLE)}\r\n\r\n"
            ).encode('ascii') + body
