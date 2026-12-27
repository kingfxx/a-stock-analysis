"""Sequential, non-overlapping timings scoped to one startup thread."""
from contextlib import contextmanager
from contextvars import ContextVar
from time import perf_counter


_report = ContextVar('nas_startup_report', default=None)


def checkpoint(label):
    report = _report.get()
    if report is not None:
        report(label)


@contextmanager
def startup_timing(enabled, *, label="NAS启动"):
    if not enabled:
        yield
        return
    start = previous = perf_counter()

    def report(stage):
        nonlocal previous
        now = perf_counter()
        print(f'[{label}] +{now - previous:.3f}s 累计 {now - start:.3f}s  {stage}', flush=True)
        previous = now

    token = _report.set(report)
    try:
        yield
    except BaseException:
        report('初始化中断')
        raise
    else:
        report('初始化结束')
    finally:
        _report.reset(token)
