"""Local server entry point. Set BARISTAI_TOKEN only on a trusted host."""

import os

from waitress import serve

from baristai.web import create_app

if __name__ == "__main__":
    port = int(os.getenv("PORT", "5000"))
    print(f"BaristAI listening at http://127.0.0.1:{port}", flush=True)
    serve(create_app(), host="127.0.0.1", port=port, threads=12, max_request_body_size=8192)
