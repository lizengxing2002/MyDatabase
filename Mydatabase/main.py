"""
使用说明（请先安装依赖并配置环境变量）

安装依赖（建议在虚拟环境内执行）：
    pip install -q fastapi uvicorn chromadb elasticsearch sentence-transformers openai torch

DeepSeek API 密钥（必须设置）：
    export DEEPSEEK_API_KEY='Your_DeepSeek_Key' sk-2dcc62b231724b15a5bedd8b0f4cc96a

可选：设置嵌入计算设备（如使用 GPU）：
    export EMBED_DEVICE='cuda:3'   # 支持 cpu / cuda / cuda:N

启动服务（默认 8000 端口）：
    uvicorn main:app --host 0.0.0.0 --port 8000 --reload

接口说明：
- POST /ask_ai：AI 辅助决策（RAG）。输入 {"question": "..."}，返回 {"answer": "...", "retrieved_context": [...]}。
- GET /search_metadata?q=关键词&limit=10：从 Elasticsearch 快速检索法规元数据。
"""

from __future__ import annotations

import os
import logging
from typing import Any, Dict, List, Optional

import torch
from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel
from sentence_transformers import SentenceTransformer
from chromadb import PersistentClient
from elasticsearch import Elasticsearch
from openai import OpenAI


# ------------------------------ 配置与常量 ------------------------------
CHROMA_PATH = "/ssd7tb1/lizengxing/Mydatabase/chroma_db_storage"
CHROMA_COLLECTION_BASE = "regulations_chunks"
ELASTIC_URL = "http://localhost:9200"
ELASTIC_INDEX = "regulations_metadata"
LLM_MODEL = "deepseek-chat"  # 或者使用 "deepseek-coder"

# (在 main.py 中)

# (在 main.py 中)

PROMPT_TEMPLATE = """
你是一个严谨、专业的医疗器械法规专家。
请你仅根据下面提供的、带有数字标识 [引用来源 x] 的上下文材料来回答用户的问题。

**重要引用规则:**
1. 你的回答必须基于上下文。
2. 你的回答必须是中文。
3. 在你回答的每一个关键点或总结句的末尾，必须使用方括号 [] 标明你参考的是哪一个 [引用来源 x]。
4. **(关键)** 在方括号中，你必须同时包含来源编号和该来源中的**具体条款编号**。
5. 你的引用格式必须是：`[引用来源 1, 第 2.15.1 条]` 或 `[引用来源 3, 第 4.26.2 款]` 或 `[引用来源 4, （一）]`。
6. 如果上下文分块中没有明确的条款号（例如它只是一段普通文字），请引用它开头的几个词，例如：`[引用来源 2, "库房温度、湿度..."]`。
7. 如果上下文中没有提到相关信息，请明确指出 "根据所提供的材料，未找到相关信息"。

上下文材料:
---
{context}
---

用户问题:
{question}

请根据上下文材料和上述引用规则，给出你的专业回答:
"""


# ------------------------------ 数据模型 ------------------------------
class AskRequest(BaseModel):
    question: str


class AskResponse(BaseModel):
    answer: str
    retrieved_context: List[Dict[str, Any]]


# ------------------------------ 应用初始化 ------------------------------
app = FastAPI(title="Medical Regulations RAG API")


def resolve_device(device_spec: Optional[str]) -> str:
    """解析设备字符串并进行安全回退。

    支持："cpu"、"cuda"、"cuda:N"。当 CUDA 不可用或 index 越界时回退到 "cpu"/"cuda:0"。
    可通过环境变量 EMBED_DEVICE 覆盖（例如：cuda:0）。
    """
    spec = (device_spec or os.environ.get("EMBED_DEVICE") or "cpu").strip()
    if spec.lower() == "cpu":
        return "cpu"
    if spec.lower().startswith("cuda"):
        if not torch.cuda.is_available():
            logging.warning("CUDA not available; falling back to CPU.")
            return "cpu"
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
        return "cuda:0"
    logging.warning("Unknown device spec '%s'; falling back to CPU.", spec)
    return "cpu"


def load_embed_model(model_name: str = "moka-ai/m3e-base", device: Optional[str] = None) -> SentenceTransformer:
    dev = resolve_device(device)
    logging.info("Loading SentenceTransformer '%s' on device=%s", model_name, dev)
    return SentenceTransformer(model_name, device=dev, local_files_only=True)


def get_embedding_dimension(model: SentenceTransformer) -> Optional[int]:
    try:
        return int(getattr(model, "get_sentence_embedding_dimension")())
    except Exception:
        try:
            dim = len(model.encode(["dim_probe"], batch_size=1, show_progress_bar=False)[0])
            return int(dim)
        except Exception:
            return None


def ensure_chroma_collection_for_query(
    client: PersistentClient,
    base_name: str,
    embedding_dimension: Optional[int],
):
    """获取匹配当前嵌入维度的集合。

    若基础集合维度与查询嵌入维度不一致，则切换到带维度后缀的集合：
    {base_name}_{embedding_dimension}
    """
    coll = client.get_or_create_collection(name=base_name)

    existing_dim: Optional[int] = None
    try:
        md = getattr(coll, "metadata", None) or {}
        if isinstance(md, dict):
            for key in ("dimension", "embedding_dimension", "embeddings_dimension"):
                if md.get(key) is not None:
                    existing_dim = int(md.get(key))
                    break
    except Exception:
        existing_dim = None

    if existing_dim is None:
        try:
            sample = coll.get(include=["embeddings"], limit=1)
            embs = sample.get("embeddings") if isinstance(sample, dict) else None
            if embs and len(embs) > 0 and hasattr(embs[0], "__len__"):
                existing_dim = len(embs[0])
        except Exception:
            existing_dim = None

    if embedding_dimension is not None and existing_dim is not None and existing_dim != int(embedding_dimension):
        new_name = f"{base_name}_{int(embedding_dimension)}"
        logging.warning(
            "Chroma collection '%s' dimension=%s mismatches embeddings=%s. Using '%s' for queries.",
            base_name, existing_dim, embedding_dimension, new_name,
        )
        coll = client.get_or_create_collection(name=new_name)

    return coll


@app.on_event("startup")
def on_startup():
    # 嵌入模型
    embed_model = load_embed_model("moka-ai/m3e-base")
    embed_dim = get_embedding_dimension(embed_model)

    # ChromaDB 客户端与集合
    chroma_client = PersistentClient(path=CHROMA_PATH)
    chroma_collection = ensure_chroma_collection_for_query(
        chroma_client, CHROMA_COLLECTION_BASE, embed_dim
    )

    # Elasticsearch 客户端
    es_client = Elasticsearch(
        ["http://127.0.0.1:9200"], 
        request_timeout=30, 
        retry_on_timeout=True,
        max_retries=3
    )

    # DeepSeek（OpenAI 兼容）客户端
    # 注意：请先在 Shell 中执行：export DEEPSEEK_API_KEY='Your_DeepSeek_Key'
    api_key = os.environ.get("DEEPSEEK_API_KEY")
    if not api_key:
        raise ValueError("请设置 DEEPSEEK_API_KEY 环境变量")
    llm_client = OpenAI(api_key=api_key, base_url="https://api.deepseek.com/v1")

    # 放入应用状态，提升后续请求性能
    app.state.embed_model = embed_model
    app.state.embed_dim = embed_dim
    app.state.chroma_client = chroma_client
    app.state.chroma_collection = chroma_collection
    app.state.es_client = es_client
    app.state.llm_client = llm_client


# ------------------------------ 工具函数 ------------------------------
def _embed_query(text: str) -> List[float]:
    model: SentenceTransformer = app.state.embed_model
    vec = model.encode([text], batch_size=1, show_progress_bar=False)[0]
    return vec.tolist()


def _query_chroma(query_vec: List[float], k: int = 5):
    coll = app.state.chroma_collection
    results = coll.query(
        query_embeddings=[query_vec],
        n_results=k,
        include=["documents", "metadatas", "distances"],  # 注意：不要在 include 中使用 'ids'
    )
    return results


# (在 main.py 中)

def _format_context_and_citations(results: Dict[str, Any]) -> tuple[str, List[Dict[str, Any]]]:
    documents = results.get("documents") or [[]]
    metadatas = results.get("metadatas") or [[]]
    # 展平第一查询批次
    docs: List[str] = documents[0] if documents else []
    metas: List[Dict[str, Any]] = metadatas[0] if metadatas else []

    context_parts = []
    retrieved = []

    seen_keys = set()  # 去重：同一文件只保留首段
    for i, (doc, meta) in enumerate(zip(docs, metas)):
        key_parts = [
            meta.get("source_file_path") or "",
            meta.get("source_document_id") or "",
            meta.get("source_title") or "",
        ]
        key = "|".join(key_parts).strip() or doc.strip()
        if key in seen_keys:
            continue
        seen_keys.add(key)

        rank = len(retrieved) + 1  # 去重后重新计算 rank
        context_parts.append(f"--- 引用来源 [{rank}] ---\n{doc}")

        retrieved.append({
            "rank": rank,  # 引用来源 [rank]
            "source_title": meta.get("source_title"),
            "source_document_id": meta.get("source_document_id"),
            "source_publish_date": meta.get("source_publish_date"),
            "source_file_path": meta.get("source_file_path"),
            # 可按需添加 chunk_text: doc
        })

    context = "\n\n".join(context_parts)
    return context, retrieved


def _call_llm_with_context(context: str, question: str) -> str:
    client: OpenAI = app.state.llm_client
    prompt = PROMPT_TEMPLATE.format(context=context, question=question)
    # 使用 chat.completions 接口，OpenAI 兼容
    completion = client.chat.completions.create(
        model=LLM_MODEL,
        temperature=0.2,
        messages=[
            {"role": "system", "content": "你是一个严谨、专业的医疗器械法规专家。"},
            {"role": "user", "content": prompt},
        ],
    )
    return completion.choices[0].message.content


# ------------------------------ 路由：AI 辅助决策 ------------------------------
@app.post("/ask_ai", response_model=AskResponse)
def ask_ai(payload: AskRequest):
    if not hasattr(app.state, "embed_model"):
        raise HTTPException(status_code=503, detail="Service not initialized")

    # 检索（R）
    try:
        qvec = _embed_query(payload.question)
        results = _query_chroma(qvec, k=10)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Chroma 查询失败: {e}")

    # 增强（A）
    context, retrieved = _format_context_and_citations(results)

    # 生成（G）
    try:
        answer = _call_llm_with_context(context, payload.question)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"LLM 调用失败: {e}")

    return AskResponse(answer=answer, retrieved_context=retrieved)


# ------------------------------ 路由：快速元数据检索 ------------------------------
@app.get("/search_metadata")
def search_metadata(q: str = Query(..., description="关键词"), limit: int = Query(10, ge=1, le=50)):
    if not hasattr(app.state, "es_client"):
        raise HTTPException(status_code=503, detail="Service not initialized")

    es: Elasticsearch = app.state.es_client
    try:
        resp = es.search(
            index=ELASTIC_INDEX,
            size=limit,
            query={
                "multi_match": {
                    "query": q,
                    "fields": ["title^2", "document_id", "filename"],
                    "type": "best_fields",
                }
            },
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Elasticsearch 查询失败: {e}")

    hits = resp.get("hits", {}).get("hits", [])
    results = []
    seen = set()
    for h in hits:
        src = h.get("_source", {}) or {}
        key = (src.get("file_path") or "", src.get("document_id") or "", src.get("title") or "")
        if key in seen:
            continue
        seen.add(key)
        results.append(src)
        if len(results) >= limit:
            break
    return results


# ------------------------------ 入口（仅作参考） ------------------------------
if __name__ == "__main__":
    # 作为脚本运行时：
    # uvicorn main:app --host 0.0.0.0 --port 8000 --reload
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)