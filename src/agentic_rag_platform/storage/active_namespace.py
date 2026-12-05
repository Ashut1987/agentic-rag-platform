import json
import os
import tempfile
from pathlib import Path


class ConfigurationError(RuntimeError):
    pass


class ActiveNamespaceStore:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)

    def read(self, fallback: str) -> str:
        if not self.path.exists():
            return fallback
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise ConfigurationError(
                f"Could not read the active corpus manifest: {self.path}"
            ) from error
        namespace = data.get("namespace") if isinstance(data, dict) else None
        if not isinstance(namespace, str) or not namespace.strip():
            raise ConfigurationError(f"Active corpus manifest has no valid namespace: {self.path}")
        return namespace.strip()

    def promote(self, namespace: str) -> None:
        if not namespace or not namespace.strip() or len(namespace) > 512:
            raise ValueError("A valid Pinecone namespace is required.")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.path.parent,
                prefix=f"{self.path.name}.",
                suffix=".tmp",
                delete=False,
            ) as temporary_file:
                temporary_path = Path(temporary_file.name)
                json.dump({"namespace": namespace}, temporary_file)
                temporary_file.flush()
                os.fsync(temporary_file.fileno())
            temporary_path.replace(self.path)
        finally:
            if temporary_path is not None and temporary_path.exists():
                temporary_path.unlink()
