#!/usr/bin/env python3
"""Timing & memory benchmark helper for ReqLab."""

import asyncio
import gc
import json
from pathlib import Path
import resource
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from scripts.perf.seed_db import seed  # noqa: E402
from scripts.perf.server import PerfHandler, ThreadingHTTPServer  # noqa: E402
from src.core.http_client import HttpClient  # noqa: E402
from src.core.request_builder import RequestConfig  # noqa: E402
from src.core.response_parser import parse_response  # noqa: E402
from src.database.repository import ReqLabRepository  # noqa: E402


def rss_mb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


def run_benchmarks():
    server = ThreadingHTTPServer(('127.0.0.1', 0), PerfHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    client = HttpClient()
    results = {}

    try:
        # 1 MB JSON send + parse
        t0 = time.perf_counter()
        res_1m = asyncio.run(client.send(RequestConfig(url=f'http://127.0.0.1:{port}/json?mb=1')))
        t_net_1m = (time.perf_counter() - t0) * 1000.0
        t1 = time.perf_counter()
        parsed_1m = parse_response(res_1m)
        t_parse_1m = (time.perf_counter() - t1) * 1000.0
        results['1mb_net_ms'] = round(t_net_1m, 1)
        results['1mb_parse_ms'] = round(t_parse_1m, 1)
        results['1mb_total_ms'] = round(t_net_1m + t_parse_1m, 1)
        del res_1m, parsed_1m

        # 10 MB JSON send + parse
        t0 = time.perf_counter()
        res_10m = asyncio.run(client.send(RequestConfig(url=f'http://127.0.0.1:{port}/json?mb=10')))
        t_net_10m = (time.perf_counter() - t0) * 1000.0
        t1 = time.perf_counter()
        parsed_10m = parse_response(res_10m)
        t_parse_10m = (time.perf_counter() - t1) * 1000.0
        results['10mb_net_ms'] = round(t_net_10m, 1)
        results['10mb_parse_ms'] = round(t_parse_10m, 1)
        results['10mb_total_ms'] = round(t_net_10m + t_parse_10m, 1)
        del res_10m, parsed_10m

        # 20 MB response memory check
        gc.collect()
        rss_before = rss_mb()
        res_20m = asyncio.run(client.send(RequestConfig(url=f'http://127.0.0.1:{port}/json?mb=20')))
        _ = parse_response(res_20m)
        rss_peak = rss_mb()
        del res_20m, _
        gc.collect()
        results['20mb_rss_before_mb'] = round(rss_before, 1)
        results['20mb_rss_peak_mb'] = round(rss_peak, 1)

        # DB benchmarks on a COPY in temp dir
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / 'reqlab-perf.db'
            seed(db_path, n_collections=50, n_requests=10_000, n_history=100_000)
            repo = ReqLabRepository(db_path)

            t0 = time.perf_counter()
            hist_rows = repo.list_history(limit=200)
            results['db_history_200_ms'] = round((time.perf_counter() - t0) * 1000.0, 2)
            results['db_history_count_returned'] = len(hist_rows)

            t0 = time.perf_counter()
            all_reqs = repo.list_requests()
            results['db_requests_10k_ms'] = round((time.perf_counter() - t0) * 1000.0, 2)
            results['db_requests_count_returned'] = len(all_reqs)

            repo.close()
    finally:
        server.shutdown()
        server.server_close()

    print(json.dumps(results, indent=2))


if __name__ == '__main__':
    run_benchmarks()
