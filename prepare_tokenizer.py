"""Download tiktoken's public vocabulary once, then enforce its pinned digest."""
import os
from runtime_paths import RUNTIME

if __name__=='__main__':
    cache=RUNTIME/'cache/tiktoken';cache.mkdir(parents=True,exist_ok=True)
    os.environ['TIKTOKEN_CACHE_DIR']=str(cache)
    import tiktoken
    tiktoken.get_encoding('o200k_base')
    from norm_chunker import TokenCounter
    TokenCounter()
    print('本地切片词表就绪：o200k_base；不是模型权重，不产生 API 费用。')
