-------------------------数据准备（已经准备好后就不需要运行这部分内容）-------------------------
step1: python extract_regulations.py
step2：运行ES服务：./Mydatabase/elasticsearch-8.17.2/bin/elasticsearch -d -p ./Mydatabase/elasticsearch-8.17.2/es.pid
step3: export HF_ENDPOINT=https://hf-mirror.com 后再执行 python index_pipeline.py --reset-chroma（重置数据库开关）

-------------------------程序运行------------------------------------------------------------
step4: 设置API：export DEEPSEEK_API_KEY='' 运行后端服务：uvicorn main:app --host 0.0.0.0 --port 8000 --reload 运行后新建一个终端
step5: 运行前端界面：streamlit run frontend.py 
step6: 运行结束后关闭ES服务：ps aux | grep elasticsearch 查到进程PID后 kill pid

-----------------------------------------About----------------------------------------------
About main.py:
- 确认你的 ES 服务在 127.0.0.1:9200 已启动（无认证模式），否则 GET /search_metadata 会报连接错误。
- 如果你想限定使用某一块 GPU，使用 export EMBED_DEVICE='cuda:N' 并重启服务。
- 如需调整检索条数（默认 5），可以改 _query_chroma(qvec, k=5) 的 k 值或在接口上开放可选参数。
使用说明（请先安装依赖并配置环境变量）
安装依赖（建议在虚拟环境内执行）：
    pip install -q fastapi uvicorn chromadb elasticsearch sentence-transformers openai torch
DeepSeek API 密钥（必须设置）：
    export DEEPSEEK_API_KEY='Your_DeepSeek_Key'
可选：设置嵌入计算设备（如使用 GPU）：
    export EMBED_DEVICE='cuda:3'   # 支持 cpu / cuda / cuda:N
启动服务（默认 8000 端口）：
    uvicorn main:app --host 0.0.0.0 --port 8000 --reload
接口说明：
- POST /ask_ai：AI 辅助决策（RAG）。输入 {"question": "..."}，返回 {"answer": "...", "retrieved_context": [...]}。
- GET /search_metadata?q=关键词&limit=10：从 Elasticsearch 快速检索法规元数据。

About fronted.py:
如何运行
- 安装依赖： pip install -U streamlit requests
- 启动服务： streamlit run frontend.py
- 如需自定义后端地址：设置 FASTAPI_BASE_URL 环境变量，例如 FASTAPI_BASE_URL=http://localhost:8000 streamlit run frontend.py