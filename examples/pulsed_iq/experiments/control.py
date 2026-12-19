"""Outside client: send parameter changes to the modeled ARM, not to FPGA registers."""
import argparse
import json
import socket

def request(op, values=None, port=8873):
    payload = {"op": op}
    if values is not None: payload["values"] = values
    with socket.create_connection(("127.0.0.1", port), timeout=5) as conn:
        conn.sendall(json.dumps(payload, allow_nan=False).encode() + b"\n")
        with conn.makefile("rb") as stream:
            reply = json.loads(stream.readline(65537))
    if not reply["ok"]: raise ValueError(reply["error"])
    return reply["result"]

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("op", choices=["configure", "status"])
    parser.add_argument("values", nargs="?", type=json.loads)
    parser.add_argument("--port", type=int, default=8873)
    args = parser.parse_args()
    print(json.dumps(request(args.op, args.values, args.port), indent=2))
