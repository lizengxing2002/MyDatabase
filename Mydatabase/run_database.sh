#!/bin/bash

# -------------------------------------------------------------------------
# 启动所有服务和设置环境的脚本
# 使用方法:
# 1. 授予执行权限: chmod +x start_all_services.sh
# 2. 运行脚本: ./start_all_services.sh
# -------------------------------------------------------------------------

# 1. 启动 Elasticsearch
echo "1. 正在后台启动 Elasticsearch..."
# -d: 后台运行; -p: 写入PID文件
/data/lizengxing/Mydatabase/elasticsearch-8.17.2/bin/elasticsearch -d -p /data/lizengxing/Mydatabase/elasticsearch-8.17.2/es.pid

# 等待 10 秒，确保 Elasticsearch 彻底启动并可用
echo "等待 10 秒，确保 Elasticsearch 完成启动..."
sleep 10

# 2. 设置 Hugging Face 镜像端点
echo "2. 设置 HF_ENDPOINT 环境变量..."
export HF_ENDPOINT=https://hf-mirror.com

# 3. 运行索引管道脚本
echo "3. 运行 python index_pipeline.py --reset-chroma..."
python index_pipeline.py --reset-chroma

# 4. 设置 DEEPSEEK API Key
echo "4. 设置 DEEPSEEK_API_KEY 环境变量..."
# 注意: 这里的密钥仅在本脚本的当前 shell 会话中有效
export DEEPSEEK_API_KEY='sk-2dcc62b231724b15a5bedd8b0f4cc96a'

# 5. 启动 Uvicorn Web 服务 (在后台运行，不阻塞脚本)
echo "5. 正在后台启动 Uvicorn Web 服务于 http://0.0.0.0:8000..."
# --reload: 启用自动重载; & 符号使其在后台运行
uvicorn main:app --host 0.0.0.0 --port 8000 --reload &

# 6. 等待 10 秒，确保 Uvicorn 核心服务有足够的时间启动
echo "6. 等待 10 秒，确保 Uvicorn 核心服务启动完成..."
sleep 10

echo "后端Uvicorn服务已启动,请新建一个终端到Mydatabase路径下运行streamlit run frontend.py启动前端服务指令"

# 脚本立即结束，但后台的 Uvicorn 和 Elasticsearch 仍在运行
echo "所有后台服务 (Elasticsearch, Uvicorn) 已启动。"
echo "请检查弹出的新终端窗口以查看 Streamlit 前端服务。"
echo "如果您想停止 Uvicorn，请使用 'killall uvicorn' 或查找其进程ID手动终止。"