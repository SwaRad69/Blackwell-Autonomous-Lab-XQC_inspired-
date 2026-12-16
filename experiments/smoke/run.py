"""First guarded CUDA launch: one thread, one add, exact comparison."""

import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cuda_driver import Cuda, create_artifact, device_ptr


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    ptx = Path(__file__).with_name("smoke.ptx").read_text(encoding="ascii")
    with create_artifact(args.output) as output:
        result = {}
        try:
            with Cuda() as driver:
                result["device"] = driver.info
                result["ptx_sha256"] = hashlib.sha256(ptx.encode("ascii")).hexdigest()
                src = driver.allocate(4)
                dst = driver.allocate(4)
                driver.write(src, struct.pack("<I", 41))
                module = driver.load(ptx)
                kernel = driver.function(module, "add_one")
                driver.launch(kernel, 1, 1, (device_ptr(src), device_ptr(dst)))
                driver.synchronize()
                actual, = struct.unpack("<I", driver.read(dst, 4))
                result.update(expected=42, actual=actual)
                if actual != 42:
                    raise RuntimeError("Smoke result differs from exact integer reference")
            result["status"] = "passed"
        except Exception as exc:
            result.update(status="failed", error=str(exc))
            raise
        finally:
            output.write(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
