"""官方 PDF → Markdown：MinerU 云端解析，结果缓存到 data/processed/kb/<文档>.md。

写法对齐 hm-insurance/agent-service 的 RAGPipeline（解析 → Markdown 落盘 → 切分，
Markdown 命中缓存就不再调 MinerU）。唯一的不同是这里不做「大模型改写 Markdown」：
食养指南单本几十万字，一次塞不进上下文；而「数字不许被模型改写」这条红线，
也只能靠不重写来保证。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app.core.config import get_settings

# 从 rag 目录向上两层到后端根目录，再进 data 下的原件与解析缓存目录
_BACKEND_ROOT = Path(__file__).resolve().parents[2]
RAW_PDF_DIR = _BACKEND_ROOT / "data" / "raw" / "pdf"
PROCESSED_KB_DIR = _BACKEND_ROOT / "data" / "processed" / "kb"


class KnowledgePipeline:
    """PDF 解析器：只管把原件变成 Markdown，切分交给 app.rag.chunking。"""

    def __init__(self, output_dir: Path | None = None) -> None:
        self._output_dir = output_dir or PROCESSED_KB_DIR
        self._mineru: Any = None

    @property
    def mineru(self) -> Any:
        """懒加载 MinerU 客户端：后端服务不解析 PDF，启动时不该依赖这个包。"""
        if self._mineru is None:
            try:
                from mineru import MinerU
            except ImportError as exc:  # pragma: no cover - 只在缺依赖时触发
                raise RuntimeError("缺少 mineru-open-sdk，先执行：uv add mineru-open-sdk") from exc
            api_key = get_settings().mineru_api_key
            if not api_key:
                raise RuntimeError("缺少 MINERU_API_KEY，请在 backend/.env 里补上")
            self._mineru = MinerU(api_key)
        return self._mineru

    def markdown_path(self, stem: str) -> Path:
        return self._output_dir / f"{stem}.md"

    def parse(self, pdf_path: Path, *, force: bool = False) -> Path:
        """解析单个 PDF，返回 Markdown 路径；已有非空缓存时直接命中。"""
        target = self.markdown_path(pdf_path.stem)
        if not force and target.is_file() and target.stat().st_size > 0:
            return target

        try:
            result = self.mineru.extract(str(pdf_path), table=True)
        except Exception as exc:  # noqa: BLE001
            # 401/403 基本都是 token 无效或过期，直接说清楚，别让人对着 HTTPStatusError 猜
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status in (401, 403):
                raise RuntimeError(
                    f"MinerU 鉴权失败（HTTP {status}）：backend/.env 里的 MINERU_API_KEY 无效或已过期，"
                    "去 https://mineru.net/apiManage/token 重新申请"
                ) from exc
            raise
        if result.state != "done" or not result.markdown:
            raise RuntimeError(
                f"MinerU 解析失败：{pdf_path.name}（state={result.state} {result.error or ''}）"
            )
        self._output_dir.mkdir(parents=True, exist_ok=True)
        target.write_text(result.markdown, encoding="utf-8")
        return target

    def close(self) -> None:
        if self._mineru is not None:
            self._mineru.close()
            self._mineru = None
