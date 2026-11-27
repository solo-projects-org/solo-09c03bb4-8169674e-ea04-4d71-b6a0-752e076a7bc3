"""根级 ASGI 入口别名：允许 `uvicorn main:app` 与 `python main.py`。"""
import uvicorn

from app.main import app, create_app  # noqa: F401

__all__ = ["app", "create_app"]


if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=False)
