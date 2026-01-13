#!/usr/bin/env python3
# pip install -U streamlit requests
# 运行前端服务：
# streamlit run frontend.py

import os
import json
import time
from datetime import datetime
from typing import Any, Dict, List

import streamlit as st
import requests


# -----------------------------
# 基础配置
# -----------------------------
API_BASE = os.getenv("FASTAPI_BASE_URL", "http://127.0.0.1:8000")

st.set_page_config(
    page_title="医疗器械法规知识平台",
    page_icon="🩺",
    layout="wide",
)


# -----------------------------
# 自定义样式（导航栏、主内容卡片、状态栏）
# -----------------------------
st.markdown(
    """
    <style>
    /* 整体浅色背景 */
    .stApp { background: #F8FAFC; }

    /* 顶部导航栏（淡蓝色） */
    .top-nav {
        position: sticky; top: 0; z-index: 1000;
        background: linear-gradient(90deg, #DBEAFE 0%, #BFDBFE 100%);
        padding: 0.6rem 1rem; border-bottom: 1px solid #93C5FD;
        border-radius: 10px;
    }
    .top-nav .brand { color: #0F172A; font-weight: 700; font-size: 1.05rem; }
    .top-nav .menu { color: #0F172A; }

    /* 主内容卡片 */
    .content-card {
        background: #FFFFFF; border: 1px solid #E5E7EB; border-radius: 12px;
        box-shadow: 0 6px 16px rgba(17,24,39,0.06); padding: 1rem 1.25rem; margin-top: 0.75rem;
    }

    /* 美化按钮 */
    div.stButton > button {
        background-color: #4F46E5; color: white; border: 0; padding: 0.45rem 0.9rem;
        border-radius: 8px; box-shadow: 0 2px 6px rgba(79,70,229,0.35);
    }
    div.stButton > button:hover { background-color: #6366F1; }

    /* 输入组件标题色 */
    .stTextInput label, .stTextArea label { color: #334155; font-weight: 600; }

    /* 底部状态栏（淡蓝色） */
    .status-bar {
        margin-top: 1rem; padding: 0.6rem 1rem; border-radius: 10px;
        background: #E0F2FE; color: #0F172A; border: 1px solid #93C5FD;
    }
    .status-ok { color: #059669; font-weight: 700; }
    .status-bad { color: #DC2626; font-weight: 700; }
    </style>
    """,
    unsafe_allow_html=True,
)

# -----------------------------
# Session State 初始化
# -----------------------------
if "nav_active" not in st.session_state:
    st.session_state.nav_active = "智能问答"
if "qa_history" not in st.session_state:
    st.session_state.qa_history = []  # [{time, question, answer_excerpt, sources_count}]
if "api_base" not in st.session_state:
    st.session_state.api_base = API_BASE
if "rag_timeout" not in st.session_state:
    st.session_state.rag_timeout = 60
if "es_timeout" not in st.session_state:
    st.session_state.es_timeout = 30
if "es_limit" not in st.session_state:
    st.session_state.es_limit = 10


def _post_json(url: str, payload: Dict[str, Any], timeout: int = 60) -> Dict[str, Any]:
    resp = requests.post(url, json=payload, timeout=timeout)
    resp.raise_for_status()
    return resp.json()


def _get_json(url: str, params: Dict[str, Any], timeout: int = 30) -> Any:
    resp = requests.get(url, params=params, timeout=timeout)
    resp.raise_for_status()
    return resp.json()


def _get_api_base() -> str:
    return st.session_state.get("api_base", API_BASE)


def _list_files(path: str, limit: int = 30) -> List[str]:
    try:
        files = [f for f in os.listdir(path) if os.path.isfile(os.path.join(path, f))]
        files.sort()
        return files[:limit]
    except Exception:
        return []


def _check_backend_status() -> Dict[str, str]:
    try:
        # 轻量健康探测：调用 ES 检索接口
        base = _get_api_base()
        _ = _get_json(f"{base}/search_metadata", {"q": "ping", "limit": 1}, timeout=3)
        return {"status": "在线", "cls": "status-ok"}
    except Exception:
        return {"status": "离线", "cls": "status-bad"}


# -----------------------------
# 顶部导航栏
# -----------------------------
with st.container():
    st.markdown(
        """
        <div class="top-nav">
            <span class="brand">🩺 医疗器械法规知识平台</span>
        </div>
        """,
        unsafe_allow_html=True,
    )
    nav_cols = st.columns([1, 1, 1, 1, 1])
    with nav_cols[0]:
        st.button("首页", key="nav_home", use_container_width=True, on_click=lambda: st.session_state.update({"nav_active": "首页"}))
    with nav_cols[1]:
        st.button("智能问答", key="nav_ask", use_container_width=True, on_click=lambda: st.session_state.update({"nav_active": "智能问答"}))
    with nav_cols[2]:
        st.button("元数据检索", key="nav_search", use_container_width=True, on_click=lambda: st.session_state.update({"nav_active": "元数据检索"}))
    with nav_cols[3]:
        st.button("用户中心", key="nav_user", use_container_width=True, on_click=lambda: st.session_state.update({"nav_active": "用户中心"}))
    with nav_cols[4]:
        st.markdown(" ")


#############################
# 侧边栏：分类与记录
#############################
st.sidebar.title("导航与分类")
with st.sidebar.expander("法规目录", expanded=False):
    regs_path = "/ssd7tb1/lizengxing/Mydatabase/医疗器械法规/医疗器械法规"
    st.caption(f"路径：{regs_path}")
    show_regs = st.checkbox("显示部分文件", key="show_regs")
    if show_regs:
        limit_regs = st.slider("显示数量", 5, 50, 15, key="limit_regs")
        regs_files = _list_files(regs_path, limit=limit_regs)
        st.write("示例文件：")
        for f in regs_files:
            st.text(f)

with st.sidebar.expander("标准目录", expanded=False):
    stds_path = "/ssd7tb1/lizengxing/Mydatabase/医疗器械标准/医疗器械标准/标准原文"
    st.caption(f"路径：{stds_path}")
    show_stds = st.checkbox("显示部分文件", key="show_stds")
    if show_stds:
        limit_stds = st.slider("显示数量", 5, 50, 15, key="limit_stds")
        stds_files = _list_files(stds_path, limit=limit_stds)
        st.write("示例文件：")
        for f in stds_files:
            st.text(f)

with st.sidebar.expander("问答记录", expanded=True):
    if st.session_state.qa_history:
        # 兼容旧记录：缺少 answer_full 时用 excerpt 回填
        normalized_history = []
        for item in st.session_state.qa_history:
            rec = dict(item)
            if "answer_full" not in rec:
                ans = rec.get("answer_excerpt") or rec.get("answer") or ""
                rec["answer_full"] = ans
                rec["answer_excerpt"] = ans
            normalized_history.append(rec)
        try:
            import pandas as pd
            df = pd.DataFrame(normalized_history)
            st.dataframe(df, width='stretch')
        except Exception:
            st.json(normalized_history)
    else:
        st.info("暂无问答记录。")


#############################
# 主内容区域（根据导航切换）
#############################
content = st.container()
with content:
    st.markdown('<div class="content-card">', unsafe_allow_html=True)
    if st.session_state.nav_active == "首页":
        st.subheader("首页")
        st.write("欢迎使用医疗器械法规知识平台。可在上方导航选择功能。")
        # 小型指标卡
        regs_count = len(_list_files("/ssd7tb1/lizengxing/Mydatabase/医疗器械法规/医疗器械法规", limit=9999))
        stds_count = len(_list_files("/ssd7tb1/lizengxing/Mydatabase/医疗器械标准/医疗器械标准/标准原文", limit=9999))
        cols = st.columns(3)
        cols[0].metric("法规样本数", regs_count)
        cols[1].metric("标准样本数", stds_count)
        cols[2].metric("问答记录", len(st.session_state.qa_history))

    elif st.session_state.nav_active == "智能问答":
        st.subheader("🧠 智能问答（RAG）")
        question = st.text_area("请输入您的问题：", key="rag_question")
        submit_rag = st.button("提交问题", key="rag_submit")
        if submit_rag:
            if not question or not question.strip():
                st.warning("请输入问题后再提交。")
            else:
                with st.spinner("正在思考中，请稍候..."):
                    try:
                        data = _post_json(f"{_get_api_base()}/ask_ai", {"question": question}, timeout=st.session_state.get("rag_timeout", 60))
                        answer_text = data.get("answer") or data.get("response") or ""
                        if not answer_text:
                            answer_text = "后端未返回答案内容。"
                        st.markdown(f"💡 **回答**\n\n{answer_text}")

                        retrieved_context = data.get("retrieved_context") or data.get("context") or []
                        with st.expander("📚 查看引用来源"):
                            if isinstance(retrieved_context, list) and len(retrieved_context) > 0:
                                try:
                                    import pandas as pd
                                    df = pd.DataFrame(retrieved_context)
                                    st.dataframe(df, width='stretch')
                                except Exception:
                                    st.json(retrieved_context)
                            else:
                                st.info("检索结果为空或未提供引用上下文。")

                        # 写入问答记录（存完整答案；保留 excerpt 但不再截断）
                        st.session_state.qa_history.append({
                            "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                            "question": question.strip(),
                            "answer_full": answer_text,
                            "answer_excerpt": answer_text,
                            "sources_count": len(retrieved_context) if isinstance(retrieved_context, list) else 0,
                        })

                    except requests.RequestException as e:
                        st.error(f"调用后端失败：{e}")
                    except ValueError as e:
                        st.error(f"解析后端返回失败：{e}")

    elif st.session_state.nav_active == "元数据检索":
        st.subheader("🔎 快速元数据检索")
        es_query = st.text_input("请输入文件名或文号中的关键词：", key="es_query")
        submit_es = st.button("搜索", key="es_submit")
        if submit_es:
            if not es_query or not es_query.strip():
                st.warning("请输入检索关键词后再搜索。")
            else:
                with st.spinner("正在检索..."):
                    try:
                        result = _get_json(
                            f"{_get_api_base()}/search_metadata",
                            {"q": es_query, "limit": st.session_state.get("es_limit", 10)},
                            timeout=st.session_state.get("es_timeout", 30),
                        )
                        if isinstance(result, list):
                            if len(result) == 0:
                                st.info("未检索到相关元数据。")
                            else:
                                try:
                                    import pandas as pd
                                    df = pd.DataFrame(result)
                                    st.dataframe(df, width='stretch')
                                except Exception:
                                    st.json(result)
                        else:
                            st.json(result)
                    except requests.RequestException as e:
                        st.error(f"调用后端失败：{e}")
                    except ValueError as e:
                        st.error(f"解析后端返回失败：{e}")

    elif st.session_state.nav_active == "用户中心":
        st.subheader("👤 用户中心")
        st.write("配置前端参数、查看与导出问答记录，并测试后端连通性。")

        # 设置项
        new_base = st.text_input("后端地址", value=_get_api_base(), help="例如：http://localhost:8000")
        col_set = st.columns(3)
        with col_set[0]:
            rag_timeout = st.number_input("问答超时 (秒)", min_value=5, max_value=180, value=st.session_state.get("rag_timeout", 60))
        with col_set[1]:
            es_timeout = st.number_input("检索超时 (秒)", min_value=3, max_value=60, value=st.session_state.get("es_timeout", 30))
        with col_set[2]:
            es_limit = st.number_input("检索条数", min_value=1, max_value=50, value=st.session_state.get("es_limit", 10))

        col_btn = st.columns(3)
        with col_btn[0]:
            if st.button("保存设置", use_container_width=True):
                st.session_state.api_base = new_base.strip() or _get_api_base()
                st.session_state.rag_timeout = int(rag_timeout)
                st.session_state.es_timeout = int(es_timeout)
                st.session_state.es_limit = int(es_limit)
                st.success("设置已保存")
        with col_btn[1]:
            if st.button("测试连接", use_container_width=True):
                status = _check_backend_status()
                st.info(f"后端状态：{status['status']} | 地址：{_get_api_base()}")
        with col_btn[2]:
            if st.button("清空问答记录", use_container_width=True):
                st.session_state.qa_history = []
                st.success("已清空问答记录")

        # 导出问答记录
        # 导出完整问答记录（兼容旧数据）
        export_ready = []
        for item in st.session_state.qa_history:
            rec = dict(item)
            if "answer_full" not in rec:
                ans = rec.get("answer_excerpt") or rec.get("answer") or ""
                rec["answer_full"] = ans
                rec["answer_excerpt"] = ans
            export_ready.append(rec)
        export_data = json.dumps(export_ready, ensure_ascii=False, indent=2)
        st.download_button("导出问答记录 JSON", data=export_data, file_name="qa_history.json", mime="application/json")
        st.caption(f"当前后端地址：{_get_api_base()}")
    else:
        st.info("请选择上方导航中的功能。")
    st.markdown('</div>', unsafe_allow_html=True)


#############################
# 底部状态栏
#############################
status = _check_backend_status()
st.markdown(
    f"""
    <div class="status-bar">
        <span>服务状态：<span class="{status['cls']}">{status['status']}</span></span>
        &nbsp;&nbsp;|&nbsp;&nbsp; 后端地址：<code>{_get_api_base()}</code>
        &nbsp;&nbsp;|&nbsp;&nbsp; 联系方式：<a href="mailto:support@example.com">support@example.com</a>
    </div>
    """,
    unsafe_allow_html=True,
)