import os
import threading

# Must match the model jobs/wikipedia_embed_extracts.py embedded the species
# extracts with - query and species vectors are only comparable in one space.
MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
DIM = 384

_model = None
_model_lock = threading.Lock()


def _load_model():
    from fastembed import TextEmbedding

    # EMBEDDING_MODEL_CACHE_DIR points at the weights baked into the Docker
    # image, so a cold container never downloads them from HuggingFace.
    return TextEmbedding(
        model_name=MODEL_NAME, cache_dir=os.environ.get("EMBEDDING_MODEL_CACHE_DIR")
    )


def get_model():
    global _model
    if _model is None:
        with _model_lock:
            if _model is None:
                _model = _load_model()
    return _model


def embed_query(text: str) -> list[float]:
    vector = next(iter(get_model().embed([text])))
    return [float(v) for v in vector]


def reset() -> None:
    global _model
    with _model_lock:
        _model = None
