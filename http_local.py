"""Shared local write-origin guard; independent of legacy review workflows."""
from fastapi import HTTPException, Request


def same_origin(request: Request):
    origin = request.headers.get('origin')
    if origin and origin not in ('http://127.0.0.1:9630', 'http://localhost:9630'):
        raise HTTPException(403, '仅接受本机工作台的操作。')
