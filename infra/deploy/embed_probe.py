"""`FORK-L0-MEASURE` -- the latency of the run-time embedder ``norm-embed``, as the worker meets it. Run by ``embed-probe.sh``.

Runs inside a container of the norm-embed image (its tokenizer cuts each text to an exact number of tokens); the requests
are the worker's own (``POST /v1/embed`` with one text, ``auditmanager.norms.semantic.embed_text``), timed around the call.

    embed_probe.py series --url <url> --out <dir> --label <label> [--count 200] [--batches 5] [--seed s]
        a query series (128 tokens, the most a norm query has), a view series (512 tokens, a finding view and the
        service's truncation), then <batches> batches of 20 views sent one after another (as the worker sends them)
        and <batches> of 20 at once (they queue on the service's one lock); p50, p95 and max of each
    embed_probe.py once --url <url> --out <dir> --label <label>
        exactly one request of 128 tokens, and nothing else: the first request after the service sat idle

**The texts are made, not taken from the database**: sentences in the register of the findings and norm queries, in a seeded
order, cut by the model's tokenizer to the exact count with its two special tokens. Latency depends on the count, which is
what the targets are stated in; the words do not change the model's arithmetic.

Files in <dir>: ``<label>-latency.tsv`` (one row per request) and ``<label>-summary.txt``.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
import threading
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path

TOKENIZER = "/opt/norm-embed/model/tokenizer.json"
QUERY_TOKENS = 128
VIEW_TOKENS = 512
BATCH = 20
SENTENCES = (
    "Не указан класс бетона по прочности на сжатие для монолитной плиты перекрытия.",
    "Толщина защитного слоя бетона для рабочей арматуры колонн принята меньше требуемой.",
    "Отсутствует расчёт узла крепления стальной балки к железобетонной колонне.",
    "Минимальный катет углового сварного шва не соответствует толщине свариваемых элементов.",
    "Ширина марша лестницы в жилом доме меньше нормируемой для путей эвакуации.",
    "Не предусмотрена огнезащита несущих металлических конструкций покрытия.",
    "Сечение кабеля групповой сети освещения не проверено по допустимой потере напряжения.",
    "Автоматический выключатель вводного щита не согласован по селективности с отходящими линиями.",
    "Не указаны уклоны трубопроводов внутренней канализации в пределах технического подполья.",
    "Расход воды на внутреннее пожаротушение принят без учёта высоты здания и объёма пожарного отсека.",
    "Шаг поперечной арматуры в зоне анкеровки не соответствует требованиям к конструированию.",
    "Не приведены данные о воздухообмене в помещениях с постоянным пребыванием людей.",
    "Отметка низа фундамента принята выше расчётной глубины сезонного промерзания грунта.",
    "Отсутствует узел примыкания гидроизоляции к вводам инженерных коммуникаций.",
    "Длина нахлёста стержней арматуры в стыках без сварки принята меньше расчётной.",
    "Не указана степень огнестойкости здания и класс конструктивной пожарной опасности.",
    "В спецификации оборудования отсутствует марка противопожарного клапана.",
    "Предел огнестойкости перегородок, отделяющих коридоры от помещений, не обоснован.",
    "Не выполнена проверка прогиба балок перекрытия по эстетико-психологическим требованиям.",
    "Схема заземления системы электроснабжения не соответствует принятой на однолинейной схеме.",
)


def make_text(tokenizer: object, tokens: int, rng: random.Random) -> str:
    """A text the tokenizer reads as exactly ``tokens`` tokens, its two special tokens included."""
    parts: list[str] = []
    while True:
        parts.append(rng.choice(SENTENCES))
        candidate = " ".join(parts)
        encoding = tokenizer.encode(candidate)  # type: ignore[attr-defined]
        if len(encoding.ids) > tokens + 8:
            break
    # The last content token that keeps the count: offsets of the special tokens are (0, 0).
    offsets = [span for span in encoding.offsets if span != (0, 0)]
    # A cut inside a word can be read back as more or fewer pieces, so the nearest cuts on both sides are tried.
    for keep in sorted(range(max(1, tokens - 14), min(len(offsets), tokens + 6) + 1), key=lambda k: abs(k - (tokens - 2))):
        text = candidate[:offsets[keep - 1][1]]
        if len(tokenizer.encode(text).ids) == tokens:  # type: ignore[attr-defined]
            return text
    raise SystemExit(f"no text of exactly {tokens} tokens could be cut")


def post(url: str, text: str, timeout: float = 60.0) -> float:
    """The seconds one request of the worker's shape takes; a wrong answer is an error, never a time."""
    body = json.dumps({"texts": [text]}, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(url.rstrip("/") + "/v1/embed", data=body, method="POST",
                                     headers={"Content-Type": "application/json"})
    begun = time.perf_counter()
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 -- the probe's own target
        answer = json.loads(response.read().decode("utf-8"))
    took = time.perf_counter() - begun
    vectors = answer.get("vectors")
    if not isinstance(vectors, list) or len(vectors) != 1 or len(vectors[0]) != 1024:
        raise SystemExit("the service answered without one vector of 1024 numbers")
    return took


def wait_ready(url: str, seconds: float) -> None:
    """Until the service answers its health check (a fresh copy loads its model and checks itself first)."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            with urllib.request.urlopen(url.rstrip("/") + "/healthz", timeout=5) as response:  # noqa: S310
                if response.status == 200:
                    return
        except OSError:
            pass
        if time.monotonic() > deadline:
            raise SystemExit(f"the service did not answer its health check within {seconds:.0f}s")
        time.sleep(1)


def percentile(values: list[float], share: float) -> float:
    """The nearest-rank percentile: the smallest value at or above ``share`` of the values."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(share * len(ordered)) - 1)]


def describe(name: str, values: list[float]) -> str:
    return (f"{name}: n={len(values)} p50={percentile(values, 0.50):.3f}s p95={percentile(values, 0.95):.3f}s "
            f"max={max(values):.3f}s mean={sum(values) / len(values):.3f}s")


def at_once(send: Callable[[str], float], texts: list[str]) -> float:
    """Wall seconds until every one of ``texts``, sent together, has its answer."""
    errors: list[BaseException] = []

    def one(text: str) -> None:
        try:
            send(text)
        except BaseException as error:  # noqa: BLE001 -- reported below, never swallowed
            errors.append(error)

    threads = [threading.Thread(target=one, args=(text,)) for text in texts]
    begun = time.perf_counter()
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    if errors:
        raise SystemExit(f"{len(errors)} of {len(texts)} requests sent at once failed: {errors[0]!r}")
    return time.perf_counter() - begun


def series(send: Callable[[str], float], texts: Callable[[int], str], count: int, batches: int,
           log: Callable[[str, int, float], None]) -> list[str]:
    for _ in range(3):  # the first requests of a fresh process pay for its allocations; not counted
        send(texts(QUERY_TOKENS))
    queries = [send(texts(QUERY_TOKENS)) for _ in range(count)]
    for took in queries:
        log("query", QUERY_TOKENS, took)
    views = [send(texts(VIEW_TOKENS)) for _ in range(count)]
    for took in views:
        log("view", VIEW_TOKENS, took)
    one_by_one, together = [], []
    for _ in range(batches):
        batch = [texts(VIEW_TOKENS) for _ in range(BATCH)]
        begun = time.perf_counter()
        for text in batch:
            send(text)
        one_by_one.append(time.perf_counter() - begun)
        log("batch20-sequential", VIEW_TOKENS, one_by_one[-1])
        together.append(at_once(send, [texts(VIEW_TOKENS) for _ in range(BATCH)]))
        log("batch20-at-once", VIEW_TOKENS, together[-1])
    return [describe(f"query {QUERY_TOKENS} tokens", queries), describe(f"view {VIEW_TOKENS} tokens", views),
            describe(f"batch of {BATCH} views, one after another", one_by_one),
            describe(f"batch of {BATCH} views, sent at once", together)]


def main(argv: list[str], tokenizer_file: str = TOKENIZER, sender: Callable[[str, str], float] = post) -> int:
    parser = argparse.ArgumentParser(prog="embed_probe.py")
    parser.add_argument("mode", choices=("series", "once"))
    parser.add_argument("--url", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--label", required=True)
    parser.add_argument("--count", type=int, default=200)
    parser.add_argument("--batches", type=int, default=5)
    parser.add_argument("--seed", default="fork-l0")
    parser.add_argument("--wait", type=float, default=0.0, help="series only: seconds to wait for the health check")
    args = parser.parse_args(argv)
    if not 10 <= args.count <= 2000 or not 1 <= args.batches <= 50:
        parser.error("--count is 10..2000 and --batches 1..50")
    if args.mode == "once" and args.wait:
        parser.error("once sends exactly one request: no health check before it")
    from tokenizers import Tokenizer  # the norm-embed image has it; the checkout's environment need not

    tokenizer = Tokenizer.from_file(tokenizer_file)
    tokenizer.no_truncation()  # the probe counts the whole text; the service truncates at 512 as it always does
    tokenizer.no_padding()
    rng = random.Random(args.seed)
    args.out.mkdir(parents=True, exist_ok=True)
    rows = (args.out / f"{args.label}-latency.tsv").open("w", encoding="utf-8")

    def log(kind: str, tokens: int, took: float) -> None:
        rows.write(f"{kind}\t{tokens}\t{took:.4f}\n")

    def send(text: str) -> float:
        return sender(args.url, text)

    begun = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    if args.mode == "once":
        text = make_text(tokenizer, QUERY_TOKENS, rng)
        took = send(text)
        log("once", QUERY_TOKENS, took)
        lines = [f"one request of {QUERY_TOKENS} tokens: {took:.3f}s"]
    else:
        if args.wait:
            wait_ready(args.url, args.wait)
        lines = series(send, lambda n: make_text(tokenizer, n, rng), args.count, args.batches, log)
    rows.close()
    text = f"{args.label} {args.mode} {begun} {args.url}\n" + "\n".join(lines) + "\n"
    (args.out / f"{args.label}-summary.txt").write_text(text, encoding="utf-8")
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
