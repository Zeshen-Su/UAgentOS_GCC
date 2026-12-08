"""One-shot device observations using optional, attributed upstream libraries."""
from __future__ import annotations

import argparse
import asyncio
import json
import multiprocessing as mp
import os
import time
from datetime import datetime, timezone


def observe(args):
    if args.kind == 'camera':
        import cv2
        source = args.index if args.index is not None else os.environ[args.url_env]
        capture = cv2.VideoCapture(source)
        try:
            opened = capture.isOpened()
            ok, frame = capture.read() if opened else (False, None)
            return {'opened': opened, 'frame_received': bool(ok and frame is not None),
                    'shape': list(frame.shape) if ok and frame is not None else None}
        finally:
            capture.release()
    if args.kind == 'adb':
        from adbutils import AdbClient
        client = AdbClient(host=args.host, port=args.port)
        devices = client.device_list()
        selected = [d for d in devices if args.serial is None or d.serial == args.serial]
        return {'device_count': len(devices), 'matching_count': len(selected),
                'states': [d.get_state() for d in selected]}
    if args.kind == 'ble':
        from bleak import BleakClient
        async def read():
            async with BleakClient(args.address, timeout=args.timeout) as client:
                value = await client.read_gatt_char(args.characteristic)
                return {'connected': client.is_connected, 'value_hex': bytes(value).hex()}
        return asyncio.run(read())
    raise ValueError('Unknown probe kind')


def worker(args, connection):
    try:
        connection.send({'status': 'observed', 'observation': observe(args)})
    except Exception as error:
        # Exception text can contain a stream URL with embedded credentials.
        connection.send({'status': 'error', 'error_type': type(error).__name__})
    finally:
        connection.close()


def bounded_observation(args):
    context = mp.get_context('spawn')
    receiving, sending = context.Pipe(duplex=False)
    process = context.Process(target=worker, args=(args, sending))
    start = time.monotonic()
    process.start()
    sending.close()
    try:
        if receiving.poll(args.timeout):
            try:
                result = receiving.recv()
            except EOFError:
                result = {'status': 'error', 'error_type': 'WorkerExited'}
        else:
            result = {'status': 'timeout'}
    finally:
        if process.is_alive():
            process.join(0.2)
        if process.is_alive():
            process.terminate()
        process.join()
        receiving.close()
    return dict(result, kind=args.kind, elapsed_seconds=round(time.monotonic()-start, 4),
                observed_at=datetime.now(timezone.utc).isoformat())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--timeout', type=float, default=15,
                        help='Per-probe process deadline, not a recovery guarantee')
    sub = parser.add_subparsers(dest='kind', required=True)
    camera = sub.add_parser('camera')
    source = camera.add_mutually_exclusive_group(required=True)
    source.add_argument('--index', type=int)
    source.add_argument('--url-env', help='Environment variable containing stream URL')
    adb = sub.add_parser('adb')
    adb.add_argument('--host', default='127.0.0.1')
    adb.add_argument('--port', type=int, default=5037)
    adb.add_argument('--serial')
    ble = sub.add_parser('ble')
    ble.add_argument('--address', required=True)
    ble.add_argument('--characteristic', required=True)
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error('--timeout must be positive')
    result = bounded_observation(args)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result['status'] == 'observed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
