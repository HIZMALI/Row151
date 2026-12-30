import os
import uvicorn

if __name__ == "__main__":
    host = "0.0.0.0" if os.getenv("ROW151_SPRITE") == "1" else "127.0.0.1"
    uvicorn.run("row151.web:app", host=host, port=8080, workers=1, proxy_headers=False,
                access_log=False, server_header=False, limit_concurrency=32, timeout_keep_alive=5)
