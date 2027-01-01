"""Check that the Compose services are ready before CI tears them down."""

import argparse
import http.client
import json
import sys
import time


def check(port, path, *, require_products=False, require_stylist=False):
    connection = http.client.HTTPConnection("localhost", port, timeout=3)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        if response.status != 200:
            return f"HTTP {response.status}"
        if require_products:
            payload = json.load(response)
            total = payload.get("totalCount") if isinstance(payload, dict) else None
            if type(total) is not int or total <= 0:
                return "expected a positive integer totalCount"
        if require_stylist:
            payload = json.load(response)
            if (not isinstance(payload, dict) or payload.get("status") != "ok"
                    or type(payload.get("catalogCount")) is not int or payload["catalogCount"] <= 0
                    or type(payload.get("inStockCount")) is not int or payload["inStockCount"] <= 0):
                return "expected ready AI catalog"
        return None
    except (OSError, http.client.HTTPException, ValueError) as error:
        return str(error) or type(error).__name__
    finally:
        connection.close()


def wait_for(name, port, path, *, require_products=False, require_stylist=False):
    for attempt in range(1, 31):
        error = check(port, path, require_products=require_products, require_stylist=require_stylist)
        if error is None:
            print(f"{name} is ready", flush=True)
            return True
        print(f"{name} attempt {attempt}/30: {error}", flush=True)
        if attempt < 30:
            time.sleep(3)
    return False


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--backend-port', type=int, default=5000)
    parser.add_argument('--frontend-port', type=int, default=3001)
    args = parser.parse_args(argv)
    if not (1 <= args.backend_port <= 65535 and 1 <= args.frontend_port <= 65535):
        parser.error('ports must be between 1 and 65535')
    backend_ready = wait_for(
        'Backend', args.backend_port, '/api/products?pageSize=1', require_products=True
    )
    frontend_ready = backend_ready and wait_for('Frontend', args.frontend_port, '/')
    login_ready = frontend_ready and wait_for('Frontend login', args.frontend_port, '/login')
    stylist_ready = login_ready and wait_for(
        'AI Stylist through frontend proxy', args.frontend_port, '/stylist-api/health', require_stylist=True
    )
    return 0 if stylist_ready else 1


if __name__ == '__main__':
    sys.exit(main())
