"""`FORK-L0-MEASURE`: the two measuring tools of `infra/deploy/` -- `measure_load.py` and `embed_probe.py`.

`measure_load.py` reads cgroups; here a directory stands in for ``/sys/fs/cgroup/system.slice`` and ``/proc``. What is held:
the peak in the summary is the kernel's ``memory.peak``, not the largest sample; CPU is cores between samples, and a
container recreated in the window (its counter starts again) is not a negative reading; a file the kernel lacks is ``-1``,
not a crash; a run stopped by SIGTERM still writes its summary.

`embed_probe.py` runs in the norm-embed image; here a fake tokenizer and a fake service stand in. What is held: a text is
cut to the exact token count; the percentile is the nearest rank; ``once`` sends one request and nothing else; a failed
request is an error, never a time.
"""

from __future__ import annotations

import importlib.util
import os
import signal
import sys
import threading
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
MIB = 1024 * 1024


def _load(name: str) -> types.ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "infra" / "deploy" / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


ml = _load("measure_load")
ep = _load("embed_probe")


def _cgroup(path: Path, *, current: int, anon: int, peak: int, cpu_usec: int, max_events: int = 0, oom_kill: int = 0,
            swap: int | None = 0) -> None:
    path.mkdir(parents=True, exist_ok=True)
    (path / "memory.current").write_text(f"{current}\n")
    (path / "memory.stat").write_text(f"anon {anon}\nfile {current - anon}\nshmem 0\n")
    (path / "memory.peak").write_text(f"{peak}\n")
    if swap is not None:
        (path / "memory.swap.current").write_text(f"{swap}\n")
        (path / "memory.swap.peak").write_text(f"{swap}\n")
    (path / "cpu.stat").write_text(f"usage_usec {cpu_usec}\nuser_usec 0\nsystem_usec 0\n")
    (path / "memory.events").write_text(f"low 0\nhigh 0\nmax {max_events}\noom 0\noom_kill {oom_kill}\n")


def _proc(path: Path, available_mib: int, load: str) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    (path / "meminfo").write_text(f"MemTotal: 50000000 kB\nMemAvailable: {available_mib * 1024} kB\n"
                                  f"SwapTotal: 4194304 kB\nSwapFree: 2097152 kB\n")
    (path / "loadavg").write_text(f"{load} 1.00 1.00 1/100 1\n")
    return path


def _write(out: Path, rows: list[dict[str, object]]) -> None:
    out.mkdir(parents=True, exist_ok=True)
    with (out / "samples.tsv").open("w") as samples:
        samples.write("\t".join(ml.COLUMNS) + "\n")
        for row in rows:
            samples.write(ml._row(row, ml.HOST_COLUMNS if row["name"] == "host" else ml.COLUMNS))


def test_the_summary_takes_the_kernels_peak_and_counts_cores_between_samples(tmp_path: Path) -> None:
    worker = ml.Group("worker", tmp_path / "cg" / "docker-a.scope")
    rows = []
    for second, current, cpu in ((0, 300, 0), (10, 900, 15_000_000), (20, 500, 20_000_000)):
        _cgroup(worker.path, current=current * MIB, anon=(current - 50) * MIB, peak=1400 * MIB, cpu_usec=cpu,
                max_events=0, oom_kill=0)
        rows.append(ml.sample(worker, 1_000.0 + second))
        rows.append(ml.host(1_000.0 + second, _proc(tmp_path / "proc", 30_000 - current, f"{second / 10:.2f}")))
    _write(tmp_path / "out", rows)
    text = ml.summary(tmp_path / "out")
    worker_line = next(line for line in text.splitlines() if line.startswith("worker"))
    cells = worker_line.split()
    # max current 900, max anon 850, max swap 0, peak 1400 (the kernel's, above every sample), swap peak 0,
    # 20 CPU seconds, the busiest interval 1.5 cores, 1.0 on average, never at its limit, no oom kill
    assert cells[1:] == ["900", "850", "0", "1400", "0", "20", "1.50", "1.00", "0", "0"], worker_line
    assert "min MemAvailable 29100 MiB" in text and "max load1 2.00" in text
    assert (tmp_path / "out" / "summary.txt").read_text() == text


def test_a_recreated_container_is_not_a_negative_reading_and_a_missing_file_is_minus_one(tmp_path: Path) -> None:
    api = ml.Group("api", tmp_path / "cg" / "docker-b.scope")
    _cgroup(api.path, current=200 * MIB, anon=150 * MIB, peak=250 * MIB, cpu_usec=50_000_000, swap=None)
    first = ml.sample(api, 0.0)
    assert first["swap"] == -1 and first["swap_peak"] == -1
    _cgroup(api.path, current=100 * MIB, anon=80 * MIB, peak=120 * MIB, cpu_usec=1_000_000, oom_kill=2)
    _write(tmp_path / "out", [first, ml.sample(api, 10.0)])
    api_line = next(line for line in ml.summary(tmp_path / "out").splitlines() if line.startswith("api"))
    cells = api_line.split()
    assert cells[6:9] == ["0", "0.00", "0.00"], api_line  # the counter went back: no reading, not a negative one
    assert cells[-1] == "2", "the oom kills of the newest container are shown"


def test_a_run_stopped_by_sigterm_writes_its_summary(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    group = ml.Group("web", tmp_path / "cg" / "docker-c.scope")
    _cgroup(group.path, current=100 * MIB, anon=90 * MIB, peak=110 * MIB, cpu_usec=0)
    proc = _proc(tmp_path / "proc", 20_000, "0.50")
    timer = threading.Timer(1.5, lambda: os.kill(os.getpid(), signal.SIGTERM))
    previous = signal.getsignal(signal.SIGTERM)
    timer.start()
    try:
        assert ml.run(tmp_path / "out", lambda: [group], interval=1.0, seconds=30.0, proc=proc) == 0
    finally:
        timer.cancel()
        signal.signal(signal.SIGTERM, previous)
        signal.signal(signal.SIGINT, signal.default_int_handler)
    assert "web" in capsys.readouterr().out
    assert (tmp_path / "out" / "summary.txt").exists()
    assert "web\tdocker-c.scope" in (tmp_path / "out" / "meta.tsv").read_text()


class _Encoding:
    def __init__(self, text: str) -> None:
        spans, start = [], 0
        for word in text.split(" "):
            for piece in range(0, len(word), 3):  # a word is read as pieces of three characters
                spans.append((start + piece, start + min(piece + 3, len(word))))
            start += len(word) + 1
        self.offsets = [(0, 0), *spans, (0, 0)]
        self.ids = list(range(len(self.offsets)))


class _Tokenizer:
    def encode(self, text: str) -> _Encoding:
        return _Encoding(text)


@pytest.mark.parametrize("tokens", [128, 512])
def test_a_text_is_cut_to_the_exact_token_count(tokens: int) -> None:
    text = ep.make_text(_Tokenizer(), tokens, ep.random.Random("t"))
    assert len(_Tokenizer().encode(text).ids) == tokens


def test_the_percentile_is_the_nearest_rank() -> None:
    values = [float(v) for v in range(1, 101)]
    assert ep.percentile(values, 0.95) == 95.0 and ep.percentile(values, 0.50) == 50.0
    assert ep.percentile([3.0], 0.95) == 3.0


def test_once_sends_exactly_one_request(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[str] = []
    fake = types.ModuleType("tokenizers")
    fake.Tokenizer = types.SimpleNamespace(from_file=lambda path: types.SimpleNamespace(  # type: ignore[attr-defined]
        encode=_Tokenizer().encode, no_truncation=lambda: None, no_padding=lambda: None))
    monkeypatch.setitem(sys.modules, "tokenizers", fake)
    assert ep.main(["once", "--url", "http://x", "--out", str(tmp_path), "--label", "cold"],
                   sender=lambda url, text: sent.append(text) or 0.25) == 0
    assert len(sent) == 1
    assert (tmp_path / "cold-latency.tsv").read_text() == "once\t128\t0.2500\n"
    with pytest.raises(SystemExit):
        ep.main(["once", "--url", "http://x", "--out", str(tmp_path), "--label", "c", "--wait", "5"])


def test_a_series_counts_what_it_says_and_a_failed_request_is_an_error() -> None:
    logged: list[tuple[str, int]] = []
    lines = ep.series(lambda text: 0.1 if text == "q" else 0.5, lambda n: "q" if n == ep.QUERY_TOKENS else "v",
                      count=10, batches=2, log=lambda kind, tokens, took: logged.append((kind, tokens)))
    assert [kind for kind, _ in logged].count("query") == 10 and [kind for kind, _ in logged].count("view") == 10
    assert [kind for kind, _ in logged].count("batch20-at-once") == 2
    assert lines[0].startswith("query 128 tokens: n=10 p50=0.100s p95=0.100s")

    def broken(text: str) -> float:
        raise OSError("refused")

    with pytest.raises(SystemExit, match="20 of 20 requests sent at once failed"):
        ep.at_once(broken, ["v"] * 20)
