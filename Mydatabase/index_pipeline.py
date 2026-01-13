"""
第二阶段：医疗器械法规数据库索引管道

依赖安装（请先安装以下库）：
    pip install -q langchain-text-splitters sentence-transformers chromadb elasticsearch

说明：
- 读取第一阶段生成的 JSON 文件（List[Dict]），过滤 status=success 且 full_text 非空的条目。
- 使用 RecursiveCharacterTextSplitter 分块：chunk_size=700, chunk_overlap=100,
  separators=["\n\n", "\n", "。", "，", " ", ""].
- 使用 SentenceTransformer 计算文本块嵌入（默认模型 'moka-ai/m3e-base'）。
- 将嵌入、文本块与元数据写入 ChromaDB（PersistentClient）。
- 将源文档元数据写入 Elasticsearch（默认 http://localhost:9200）。
"""

from __future__ import annotations

import argparse
import json
import logging
import shutil
import torch
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from langchain_text_splitters import RecursiveCharacterTextSplitter
from sentence_transformers import SentenceTransformer
from chromadb import PersistentClient
from elasticsearch import Elasticsearch


# ------------------------------ 工具函数 ------------------------------
def load_entries(input_json_path: str | Path) -> List[Dict]:
    p = Path(input_json_path)
    if not p.exists():
        raise FileNotFoundError(f"输入 JSON 文件不存在：{input_json_path}")
    with open(p, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, list):
        raise ValueError("输入 JSON 格式错误：应为 List[Dict]")
    return data


def filter_valid_entries(entries: List[Dict]) -> List[Dict]:
    valid: List[Dict] = []
    for e in entries:
        status = e.get("status")
        full_text = e.get("full_text")
        if status == "success" and isinstance(full_text, str) and full_text.strip():
            valid.append(e)
        else:
            logging.info(
                "Skipping entry for %s due to status=%s or empty text.",
                e.get("filename"), status
            )
    return valid


def make_text_splitter() -> RecursiveCharacterTextSplitter:
    return RecursiveCharacterTextSplitter(
        chunk_size=700,
        chunk_overlap=100,
        separators=["\n\n", "\n", "。", "，", " ", ""],
    )


def split_text(text: str, splitter: RecursiveCharacterTextSplitter) -> List[str]:
    return splitter.split_text(text)


def resolve_device(device_spec: Optional[str]) -> str:
    """解析设备字符串并进行安全回退。

    支持："cpu"、"cuda"、"cuda:N"。当 CUDA 不可用或 index 超界时回退到 "cpu"。
    """
    spec = (device_spec or "cpu").strip()
    if spec.lower() == "cpu":
        return "cpu"
    if spec.lower().startswith("cuda"):
        if not torch.cuda.is_available():
            logging.warning("CUDA not available; falling back to CPU.")
            return "cpu"
        # 处理 cuda:N
        parts = spec.split(":", 1)
        if len(parts) == 2:
            try:
                idx = int(parts[1])
                if idx < 0 or idx >= torch.cuda.device_count():
                    logging.warning(
                        "Requested CUDA device index %s out of range; falling back to CUDA:0.", idx
                    )
                    return "cuda:0"
                return f"cuda:{idx}"
            except Exception:
                logging.warning("Invalid CUDA device spec '%s'; using CUDA:0.", spec)
                return "cuda:0"
        # 仅 'cuda' 情况，默认 0
        return "cuda:0"
    # 未知字符串，回退
    logging.warning("Unknown device spec '%s'; falling back to CPU.", spec)
    return "cpu"


def load_embedding_model(model_name: str = "moka-ai/m3e-base", device: Optional[str] = None) -> SentenceTransformer:
    dev = resolve_device(device)
    logging.info("Use pytorch device_name: %s", dev)
    model = SentenceTransformer(model_name, device=dev, local_files_only=True)
    return model


def embed_texts(model: SentenceTransformer, texts: List[str], batch_size: int = 32) -> List[List[float]]:
    # normalize_embeddings=False 默认即可；根据需要可开启归一化
    vectors = model.encode(texts, batch_size=batch_size, show_progress_bar=False)
    return [v.tolist() for v in vectors]


def ensure_chroma_collection(
    chroma_path: str | Path,
    collection_name: str = "regulations_chunks",
    embedding_dimension: Optional[int] = None,
):
    """获取或创建 Chroma 集合，并在维度不匹配时自动切换到后缀集合。

    - 如果现有集合的嵌入维度与当前模型不一致，则创建并使用
      名称为 ``{collection_name}_{embedding_dimension}`` 的集合，以避免报错。
    - 该策略不删除旧集合，最大限度保持已有数据与性能。
    """
    chroma_dir = Path(chroma_path)
    chroma_dir.mkdir(parents=True, exist_ok=True)
    client = PersistentClient(path=str(chroma_dir))

    # 先获取或创建基础集合
    coll = client.get_or_create_collection(name=collection_name)

    if embedding_dimension is not None:
        existing_dim: Optional[int] = None
        # 尝试从集合元数据读取维度（不同版本可能字段名不同）
        try:
            md = getattr(coll, "metadata", None) or {}
            if isinstance(md, dict):
                for key in ("dimension", "embedding_dimension", "embeddings_dimension"):
                    if md.get(key) is not None:
                        existing_dim = int(md.get(key))
                        break
        except Exception:
            existing_dim = None

        # 若元数据没有维度，采样一条嵌入推断维度
        if existing_dim is None:
            try:
                sample = coll.get(include=["embeddings"], limit=1)
                embs = sample.get("embeddings") if isinstance(sample, dict) else None
                if embs and len(embs) > 0 and hasattr(embs[0], "__len__"):
                    existing_dim = len(embs[0])
            except Exception:
                existing_dim = None

        # 如维度不匹配，切换到带维度后缀的新集合
        if existing_dim is not None and existing_dim != int(embedding_dimension):
            new_name = f"{collection_name}_{int(embedding_dimension)}"
            logging.warning(
                "Chroma collection '%s' dimension=%s mismatches embeddings=%s. Using '%s' instead.",
                collection_name, existing_dim, embedding_dimension, new_name,
            )
            coll = client.get_or_create_collection(
                name=new_name,
            )

    return client, coll


def ensure_elasticsearch_index(
    es_url: str = "http://localhost:9200",
    index_name: str = "regulations_metadata",
):
    es = Elasticsearch(es_url)
    try:
        if not es.indices.exists(index=index_name):
            es.indices.create(index=index_name, ignore=400)
    except Exception as e:
        logging.warning("Elasticsearch index check/create failed: %s", e)
    return es


def reset_chroma_storage(chroma_path: str | Path) -> None:
    """删除 ChromaDB 持久化目录，实现集合与嵌入的彻底清空。

    为避免误删，加入简单安全检查：
    - 路径必须存在且为目录；
    - 目录深度至少 2 层；
    - 目录不为空字符串；
    """
    p = Path(chroma_path).resolve()
    try:
        if not p.exists() or not p.is_dir():
            logging.info("Chroma path '%s' not exist or not a directory; no reset needed.", p)
            return
        # 简单安全检查
        if len(p.parts) < 2 or str(p) in {"/", ""}:
            logging.error("Refusing to reset unsafe path: %s", p)
            return
        logging.warning("Resetting ChromaDB storage at: %s", p)
        shutil.rmtree(p)
    except Exception as e:
        logging.error("Failed to reset ChromaDB storage at %s: %s", p, e)


def reset_es_index(es_url: str, index_name: str) -> None:
    """删除 Elasticsearch 索引以清空旧数据（若服务不可达则记录警告）。"""
    try:
        es = Elasticsearch(es_url)
        if es.indices.exists(index=index_name):
            es.indices.delete(index=index_name, ignore=[400, 404])
            logging.warning("Resetting Elasticsearch index '%s' at %s", index_name, es_url)
    except Exception as e:
        logging.warning("Failed to reset ES index '%s': %s", index_name, e)


def sanitize_id(raw_id: str) -> str:
    # 简单替换回车与空白，避免部分后端对ID解析问题
    return raw_id.replace("\n", " ").strip()


def _to_str_or_empty(v) -> str:
    """将值规范化为字符串，None -> 空串，其他类型 -> str(v)。
    以避免 ChromaDB 对元数据类型的严格限制（不允许 None）。
    """
    if v is None:
        return ""
    try:
        return str(v)
    except Exception:
        return ""


def store_chunks_to_chroma(
    collection,
    entry: Dict,
    chunks: List[str],
    embeddings: List[List[float]],
) -> None:
    file_path = entry.get("file_path") or ""
    metadata = entry.get("metadata") or {}
    ids = [sanitize_id(f"{file_path}_chunk_{i}") for i in range(len(chunks))]
    metadatas = []
    for i in range(len(chunks)):
        meta = {
            "source_title": _to_str_or_empty(metadata.get("title")),
            "source_document_id": _to_str_or_empty(metadata.get("document_id")),
            "source_publish_date": _to_str_or_empty(metadata.get("publish_date")),
            "source_file_path": _to_str_or_empty(file_path),
            "chunk_text": chunks[i],
        }
        metadatas.append(meta)

    collection.add(
        ids=ids,
        embeddings=embeddings,
        documents=chunks,
        metadatas=metadatas,
    )


def store_metadata_to_es(
    es: Elasticsearch,
    index_name: str,
    entry: Dict,
) -> None:
    doc = {
        "title": (entry.get("metadata") or {}).get("title"),
        "document_id": (entry.get("metadata") or {}).get("document_id"),
        "publish_date": (entry.get("metadata") or {}).get("publish_date"),
        "file_path": entry.get("file_path"),
        "filename": entry.get("filename"),
    }
    doc_id = sanitize_id(entry.get("file_path") or entry.get("filename") or "")
    try:
        es.index(index=index_name, id=doc_id, document=doc)
    except Exception as e:
        # 若 _id 非法或连接失败，尝试哈希；仍失败则记录并跳过
        try:
            import hashlib
            hashed_id = hashlib.sha1(doc_id.encode("utf-8")).hexdigest()
            logging.warning(
                "ES index with raw id failed, using hashed id=%s; err=%s",
                hashed_id, e,
            )
            es.index(index=index_name, id=hashed_id, document=doc)
        except Exception as e2:
            logging.warning(
                "ES index failed even with hashed id; skipping file=%s; err=%s",
                entry.get("filename"), e2,
            )


# ------------------------------ 主流程 ------------------------------
def process_and_store(
    input_json_path: str,
    chroma_path: str = "./chroma_db_storage",
    chroma_collection: str = "regulations_chunks",
    es_url: str = "http://localhost:9200",
    es_index: str = "regulations_metadata",
    model_name: str = "moka-ai/m3e-base",
    reset_chroma: bool = False,
    skip_es: bool = False,
    reset_es: bool = False,
    device: str = "cuda",
) -> Dict[str, int]:
    logging.info("Loading entries from: %s", input_json_path)
    entries = load_entries(input_json_path)
    valid_entries = filter_valid_entries(entries)
    logging.info("Valid entries: %d / %d", len(valid_entries), len(entries))

    # 是否重置 Chroma 持久化目录
    if reset_chroma:
        reset_chroma_storage(chroma_path)

    splitter = make_text_splitter()
    model = load_embedding_model(model_name, device=device)
    # 推断当前模型的嵌入维度
    try:
        embedding_dim = int(getattr(model, "get_sentence_embedding_dimension")())
    except Exception:
        # 兼容少数模型未提供维度方法的情况
        try:
            embedding_dim = len(model.encode(["dim_probe"], batch_size=1, show_progress_bar=False)[0])
        except Exception:
            embedding_dim = None

    client, coll = ensure_chroma_collection(
        chroma_path,
        chroma_collection,
        embedding_dimension=embedding_dim,
    )

    # 处理 ES 行为：跳过或重置后再使用
    es = None
    if not skip_es:
        if reset_es:
            reset_es_index(es_url, es_index)
        es = ensure_elasticsearch_index(es_url, es_index)

    processed_files = 0
    skipped_files = len(entries) - len(valid_entries)
    total_chunks = 0
    es_docs = 0

    for e in valid_entries:
        filename = e.get("filename")
        full_text = e.get("full_text") or ""
        # 分块
        chunks = split_text(full_text, splitter)
        if not chunks:
            logging.info("No chunks for %s; skipping.", filename)
            continue
        # 嵌入
        embeddings = embed_texts(model, chunks)
        # 写入 ChromaDB
        store_chunks_to_chroma(coll, e, chunks, embeddings)
        total_chunks += len(chunks)
        # 写入 ES（每文件一个元数据文档）
        if es is not None:
            store_metadata_to_es(es, es_index, e)
            es_docs += 1
        processed_files += 1
        logging.info("Successfully processed and stored chunks for: %s (chunks=%d)", filename, len(chunks))

    summary = {
        "processed_files": processed_files,
        "skipped_files": skipped_files,
        "total_chunks": total_chunks,
        "es_docs": es_docs,
    }
    print(
        "Summary => processed_files: {processed_files}, skipped_files: {skipped_files}, "
        "total_chunks: {total_chunks}, es_docs: {es_docs}".format(**summary)
    )
    return summary


def main():
    default_input = "/ssd7tb1/lizengxing/Mydatabase/regulations_extracted.json"
    default_chroma_path = "/ssd7tb1/lizengxing/Mydatabase/chroma_db_storage"
    parser = argparse.ArgumentParser(description="法规索引管道：过滤、分块、嵌入、入库ChromaDB与Elasticsearch")
    parser.add_argument("input", nargs="?", default=default_input, help="输入 JSON 文件路径")
    parser.add_argument("--chroma-path", default=default_chroma_path, help="ChromaDB 持久化目录")
    parser.add_argument("--chroma-collection", default="regulations_chunks", help="ChromaDB 集合名")
    parser.add_argument("--es-url", default="http://localhost:9200", help="Elasticsearch URL")
    parser.add_argument("--es-index", default="regulations_metadata", help="Elasticsearch 索引名")
    parser.add_argument("--model", default="moka-ai/m3e-base", help="SentenceTransformer 模型名")
    parser.add_argument("--device", default="cuda:3", help="设备选择：cpu / cuda / cuda:N")
    parser.add_argument("--log-level", default="INFO", help="日志级别：DEBUG/INFO/WARNING/ERROR")
    parser.add_argument("--reset-chroma", action="store_true", help="运行前清空 ChromaDB 持久化目录")
    parser.add_argument("--skip-es", action="store_true", help="跳过 Elasticsearch 写入")
    parser.add_argument("--reset-es", action="store_true", help="运行前删除并重建 ES 索引（需 ES 服务可用）")
    args = parser.parse_args()

    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.INFO),
        format="%(asctime)s - %(levelname)s - %(message)s",
    )

    process_and_store(
        input_json_path=args.input,
        chroma_path=args.chroma_path,
        chroma_collection=args.chroma_collection,
        es_url=args.es_url,
        es_index=args.es_index,
        model_name=args.model,
        device=args.device,
        reset_chroma=args.reset_chroma,
        skip_es=args.skip_es,
        reset_es=args.reset_es,
    )


if __name__ == "__main__":
    main()