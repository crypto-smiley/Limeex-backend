import time
import itertools

_seq = itertools.count(1)

def now_ts() -> float:
    return time.time()

def next_seq() -> int:
    return next(_seq)