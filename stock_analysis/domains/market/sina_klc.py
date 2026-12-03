"""Run the vendored Sina KLC decoder for index and ETF historical prices."""

from pathlib import Path


def history_decoder():
    from py_mini_racer import MiniRacer

    engine = MiniRacer()
    script = Path(__file__).parent / 'resources' / 'sina_index_history.js'
    engine.eval(script.read_text(encoding='utf-8'))
    return engine
