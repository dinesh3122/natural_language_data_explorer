"""Serve the Qwen3.5 Text2SQL checkpoint privately on Modal for HMDA evals."""

from __future__ import annotations

import subprocess
import time
from urllib.error import URLError
from urllib.request import urlopen

import modal


MODEL_ID = "mahernaija/Qwen3.5-27B-Text2SQL"
MODEL_REVISION = "a2133f4"
PORT = 8000
MINUTES = 60

app = modal.App("hmda-qwen35-27b-text2sql-eval")
hf_cache = modal.Volume.from_name(
    "hmda-qwen35-text2sql-hf-cache", create_if_missing=True
)

vllm_image = (
    modal.Image.from_registry(
        "nvidia/cuda:12.9.0-devel-ubuntu22.04", add_python="3.12"
    )
    .entrypoint([])
    .uv_pip_install("vllm==0.21.0", "transformers==5.8.1")
    .env({"HF_XET_HIGH_PERFORMANCE": "1"})
)


@app.server(
    image=vllm_image,
    gpu="H100:2",
    volumes={"/root/.cache/huggingface": hf_cache},
    port=PORT,
    startup_timeout=30 * MINUTES,
    scaledown_window=30 * MINUTES,
    max_containers=1,
    routing_region="us-west",
)
class QwenText2SQL:
    @modal.enter()
    def start(self) -> None:
        command = [
            "vllm",
            "serve",
            MODEL_ID,
            "--revision",
            MODEL_REVISION,
            "--served-model-name",
            MODEL_ID,
            "--host",
            "0.0.0.0",
            "--port",
            str(PORT),
            "--tensor-parallel-size",
            "2",
            "--dtype",
            "bfloat16",
            "--max-model-len",
            "16384",
            "--max-num-seqs",
            "3",
            "--gpu-memory-utilization",
            "0.9",
        ]
        self.process = subprocess.Popen(command)
        deadline = time.monotonic() + 30 * MINUTES
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError("vLLM exited before its health endpoint was ready")
            try:
                with urlopen(f"http://127.0.0.1:{PORT}/health", timeout=3):
                    return
            except (OSError, URLError):
                time.sleep(2)
        self.process.terminate()
        raise TimeoutError("vLLM did not become healthy within 30 minutes")

    @modal.exit()
    def stop(self) -> None:
        if getattr(self, "process", None) and self.process.poll() is None:
            self.process.terminate()
